#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
LearnForge 运行时持久化引擎 (Runtime Engine)

管理 Obsidian Vault 根目录下的 `_LearnForge/`：
  _LearnForge/
  ├── registry.json             # 客观世界：知识库、题目、证据清单
  ├── state.json                # 派生缓存：计算得到的最新掌握度快照
  ├── evidence/                 # 结构化证据切片
  ├── transcripts/              # 原始全量转录文本
  ├── runtime.db                # SQLite 运行时快速查询索引（可完全重建）
  └── learner/
      └── attempts.jsonl        # 真实事实源：不可变事件流 (Append-only)

数据真相原则：
  attempts.jsonl 与 registry.json 是唯一事实源；
  state.json 与 runtime.db 允许任意时刻通过 replay 全量重新生成。
"""

from __future__ import annotations

import contextlib
import datetime
import json
import os
import sqlite3
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, Generator, List, Optional, Tuple

from core.entities import Assessment, Attempt, KnowledgeItem, LearnerState, Question
from core.evaluator import AssessmentAdapter
from core.state_engine import StateEngine

DEFAULT_VAULT_PATH = Path(r"F:\文档\Notion_Obsidian\Notion\备考\笔记簿")


class Runtime:
    def __init__(self, vault_path: Optional[Path | str] = None):
        if vault_path:
            self.vault_path = Path(vault_path).resolve()
        elif "LEARNFORGE_VAULT" in os.environ:
            self.vault_path = Path(os.environ["LEARNFORGE_VAULT"]).resolve()
        elif DEFAULT_VAULT_PATH.exists():
            self.vault_path = DEFAULT_VAULT_PATH.resolve()
        else:
            self.vault_path = Path.cwd().resolve()

        self.lf_dir = self.vault_path / "_LearnForge"
        self.registry_path = self.lf_dir / "registry.json"
        self.state_path = self.lf_dir / "state.json"
        self.evidence_dir = self.lf_dir / "evidence"
        self.transcripts_dir = self.lf_dir / "transcripts"
        self.learner_dir = self.lf_dir / "learner"
        self.attempts_path = self.learner_dir / "attempts.jsonl"
        self.db_path = self.lf_dir / "runtime.db"

        self.ensure_layout()

    @contextlib.contextmanager
    def _db(self) -> Generator[sqlite3.Connection, None, None]:
        """安全管理 SQLite 连接生命周期，规避 Windows 文件占用锁。"""
        conn = sqlite3.connect(str(self.db_path))
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def ensure_layout(self) -> None:
        """确保 _LearnForge 目录骨架存在。"""
        self.lf_dir.mkdir(parents=True, exist_ok=True)
        self.evidence_dir.mkdir(parents=True, exist_ok=True)
        self.transcripts_dir.mkdir(parents=True, exist_ok=True)
        self.learner_dir.mkdir(parents=True, exist_ok=True)

        if not self.registry_path.exists():
            self.registry_path.write_text(
                json.dumps({"version": "v1.0.0", "topics": {}, "knowledge_items": {}}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )

        if not self.state_path.exists():
            self.state_path.write_text(
                json.dumps({
                    "algorithm": StateEngine.ALGORITHM,
                    "algorithm_version": StateEngine.ALGORITHM_VERSION,
                    "generated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                    "states": {},
                }, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )

        if not self.attempts_path.exists():
            self.attempts_path.touch()

        self._init_sqlite_db()

    def _init_sqlite_db(self) -> None:
        """初始化 SQLite 查询索引表结构。"""
        with self._db() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS attempts (
                    attempt_id TEXT PRIMARY KEY,
                    session_id TEXT,
                    timestamp TEXT,
                    knowledge_id TEXT,
                    question_id TEXT,
                    question_type TEXT,
                    user_answer TEXT,
                    assessment_json TEXT,
                    evaluator_json TEXT
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS knowledge_states (
                    knowledge_id TEXT PRIMARY KEY,
                    recognition REAL,
                    recall REAL,
                    transfer REAL,
                    attempt_count INTEGER,
                    correct_count INTEGER,
                    status TEXT,
                    last_attempt_at TEXT,
                    weaknesses_json TEXT,
                    passed_types_json TEXT,
                    updated_at TEXT
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS topics (
                    topic_id TEXT PRIMARY KEY,
                    title TEXT,
                    metadata_json TEXT
                )
            """)

    # =================================================================
    # 1. 客观知识库操作 (Registry)
    # =================================================================

    def load_registry(self) -> Dict[str, Any]:
        try:
            return json.loads(self.registry_path.read_text(encoding="utf-8"))
        except Exception:
            return {"version": "v1.0.0", "topics": {}, "knowledge_items": {}}

    def save_registry(self, data: Dict[str, Any]) -> None:
        self.registry_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def register_topic(self, topic_id: str, title: str, metadata: Optional[Dict[str, Any]] = None) -> None:
        reg = self.load_registry()
        reg.setdefault("topics", {})
        meta = metadata or {}
        meta["title"] = title
        meta["topic_id"] = topic_id
        reg["topics"][topic_id] = meta
        self.save_registry(reg)

        with self._db() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO topics (topic_id, title, metadata_json) VALUES (?, ?, ?)",
                (topic_id, title, json.dumps(meta, ensure_ascii=False)),
            )

    def register_knowledge_item(self, item: KnowledgeItem) -> None:
        reg = self.load_registry()
        reg.setdefault("knowledge_items", {})
        reg["knowledge_items"][item.knowledge_id] = item.to_dict()
        self.save_registry(reg)

    # =================================================================
    # 2. 状态读写与事件流追加 (State & Attempt)
    # =================================================================

    def load_all_states(self) -> Dict[str, LearnerState]:
        """从 state.json 读取所有掌握度快照。若不存在或损坏则自动尝试从 attempts.jsonl 重建。"""
        try:
            raw = json.loads(self.state_path.read_text(encoding="utf-8"))
            states_dict = raw.get("states", {})
            return {k: LearnerState.from_dict(v) for k, v in states_dict.items()}
        except Exception:
            # 快照损坏时自动执行重放自愈
            return self.replay_all()

    def save_all_states(self, states: Dict[str, LearnerState]) -> None:
        """原子写入 state.json 快照。"""
        payload = {
            "algorithm": StateEngine.ALGORITHM,
            "algorithm_version": StateEngine.ALGORITHM_VERSION,
            "generated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "states": {k: v.to_dict() for k, v in states.items()},
        }
        temp_file = self.state_path.with_suffix(".tmp")
        temp_file.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        temp_file.replace(self.state_path)

    def has_attempt_id(self, attempt_id: str) -> bool:
        """检查指定 attempt_id 是否已存在。"""
        if self.db_path.exists():
            try:
                with self._db() as conn:
                    cur = conn.cursor()
                    cur.execute("SELECT 1 FROM attempts WHERE attempt_id = ?", (attempt_id,))
                    if cur.fetchone():
                        return True
            except Exception:
                pass
        if self.attempts_path.exists():
            with open(self.attempts_path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        data = json.loads(line)
                        if data.get("attempt_id") == attempt_id:
                            return True
                    except Exception:
                        continue
        return False

    def load_attempts(self, strict: bool = True) -> List[Attempt]:
        """
        读取所有不可变 Attempt 历史事件。
        严格模式 (strict=True)：若发现坏行直接抛出异常报警，防止假装没发生；
        非严格模式 (strict=False)：将坏行隔离至 attempts.corrupted.jsonl。
        """
        if not self.attempts_path.exists():
            return []
        attempts = []
        with open(self.attempts_path, "r", encoding="utf-8") as f:
            for line_num, line in enumerate(f, start=1):
                line = line.strip()
                if not line:
                    continue
                try:
                    data = json.loads(line)
                    attempts.append(Attempt.from_dict(data))
                except Exception as e:
                    err_msg = f"Attempt 事实源日志第 {line_num} 行损坏: {e} (内容: {line[:50]}...)"
                    if strict:
                        raise RuntimeError(err_msg)
                    else:
                        corrupt_log = self.learner_dir / "attempts.corrupted.jsonl"
                        with open(corrupt_log, "a", encoding="utf-8") as cf:
                            cf.write(json.dumps({"line": line_num, "error": str(e), "raw": line}, ensure_ascii=False) + "\n")
        return attempts

    def record_attempt(self, attempt: Attempt) -> Tuple[LearnerState, Dict[str, Any]]:
        """
        核心作答记录流程：
          1. 杜绝重复：遇相同 attempt_id 立即拒绝，维护不可变日志与索引一致性
          2. 加载当前状态快照（若快照损坏，此时仅重放历史记录，避免双重计算）
          3. Append-only 追加写入 attempts.jsonl
          4. StateEngine 确定性计算新状态与 Delta
          5. 写入 state.json 快照
          6. 写入 SQLite 索引 (runtime.db)
        """
        # 1. 检查重复 ID
        if self.has_attempt_id(attempt.attempt_id):
            raise ValueError(f"重复的 attempt_id 被拒绝: {attempt.attempt_id}")

        # 2. 获取旧状态（必须在追加日志之前，防止快照损坏时 replay 将当前 attempt 算两遍）
        all_states = self.load_all_states()
        kid = attempt.knowledge_id
        if kid not in all_states:
            all_states[kid] = LearnerState(knowledge_id=kid)
        state = all_states[kid]

        # 3. Append-only 写入日志
        attempt_line = json.dumps(attempt.to_dict(), ensure_ascii=False)
        with open(self.attempts_path, "a", encoding="utf-8") as f:
            f.write(attempt_line + "\n")

        # 4. StateEngine 计算状态增量
        new_state, delta_info = StateEngine.update(
            state=state,
            assessment=attempt.assessment,
            timestamp=attempt.timestamp,
            question_type=attempt.question_type,
        )
        all_states[kid] = new_state

        # 5. 持久化 state.json
        self.save_all_states(all_states)

        # 6. 更新 SQLite 索引
        with self._db() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO attempts (
                    attempt_id, session_id, timestamp, knowledge_id, question_id,
                    question_type, user_answer, assessment_json, evaluator_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    attempt.attempt_id,
                    attempt.session_id,
                    attempt.timestamp,
                    attempt.knowledge_id,
                    attempt.question_id,
                    attempt.question_type,
                    attempt.user_answer,
                    json.dumps(attempt.assessment.to_dict(), ensure_ascii=False),
                    json.dumps(attempt.evaluator, ensure_ascii=False),
                ),
            )
            conn.execute(
                """
                INSERT OR REPLACE INTO knowledge_states (
                    knowledge_id, recognition, recall, transfer, attempt_count,
                    correct_count, status, last_attempt_at, weaknesses_json,
                    passed_types_json, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    new_state.knowledge_id,
                    new_state.recognition,
                    new_state.recall,
                    new_state.transfer,
                    new_state.attempt_count,
                    new_state.correct_count,
                    new_state.status,
                    new_state.last_attempt_at,
                    json.dumps(new_state.current_weaknesses, ensure_ascii=False),
                    json.dumps(new_state.passed_question_types, ensure_ascii=False),
                    datetime.datetime.now(datetime.timezone.utc).isoformat(),
                ),
            )

        return new_state, delta_info

    def replay_all(self) -> Dict[str, LearnerState]:
        """
        基于不可变事实源 attempts.jsonl 全量重建 state.json 与 runtime.db。
        """
        self._init_sqlite_db()
        attempts = self.load_attempts()
        rebuilt_states = StateEngine.replay(attempts)

        # 覆盖保存 state.json
        self.save_all_states(rebuilt_states)

        # 清空并重建 SQLite
        with self._db() as conn:
            conn.execute("DELETE FROM attempts")
            conn.execute("DELETE FROM knowledge_states")
            for att in attempts:
                conn.execute(
                    """
                    INSERT INTO attempts (
                        attempt_id, session_id, timestamp, knowledge_id, question_id,
                        question_type, user_answer, assessment_json, evaluator_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        att.attempt_id,
                        att.session_id,
                        att.timestamp,
                        att.knowledge_id,
                        att.question_id,
                        att.question_type,
                        att.user_answer,
                        json.dumps(att.assessment.to_dict(), ensure_ascii=False),
                        json.dumps(att.evaluator, ensure_ascii=False),
                    ),
                )
            for st in rebuilt_states.values():
                conn.execute(
                    """
                    INSERT INTO knowledge_states (
                        knowledge_id, recognition, recall, transfer, attempt_count,
                        correct_count, status, last_attempt_at, weaknesses_json,
                        passed_types_json, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        st.knowledge_id,
                        st.recognition,
                        st.recall,
                        st.transfer,
                        st.attempt_count,
                        st.correct_count,
                        st.status,
                        st.last_attempt_at,
                        json.dumps(st.current_weaknesses, ensure_ascii=False),
                        json.dumps(st.passed_question_types, ensure_ascii=False),
                        datetime.datetime.now(datetime.timezone.utc).isoformat(),
                    ),
                )

        return rebuilt_states

    # =================================================================
    # 3. State Hydration (给 Agent 注入最小上下文)
    # =================================================================

    def get_topic_context(self, topic_id: str) -> Dict[str, Any]:
        """
        生成给 Agent / LLM 消费的最小 Learner Context：
          - target: topic_id
          - topic_title: 人类可读标题
          - known: 已经达到 STABLE 的知识点
          - gaps: 处于 LEARNING 状态或掌握度较低的薄弱项
          - unseen: 尚未练习过的知识点
          - current_weaknesses: 具体盲区/诊断标签聚合
          - recent_failures: 最近做错的具体题型与诊断
          - last_attempt_at: 该主题最近练习时间
        """
        reg = self.load_registry()
        topic_meta = reg.get("topics", {}).get(topic_id, {})
        all_kitems = reg.get("knowledge_items", {})

        # 筛选属于该 topic 的所有 knowledge_ids
        topic_k_ids = [
            kid for kid, item in all_kitems.items()
            if item.get("topic_id") == topic_id
        ]

        states = self.load_all_states()
        attempts = self.load_attempts()

        known = []
        gaps = []
        unseen = []
        all_weaknesses = set()
        latest_attempt_ts = None

        now_str = datetime.datetime.now(datetime.timezone.utc).isoformat()

        for kid in topic_k_ids:
            st = states.get(kid)
            if not st or st.attempt_count == 0:
                unseen.append(kid)
                continue

            # 对当前状态按当前时间进行瞬时衰减投影（不持久化）
            decayed = StateEngine.apply_decay(
                LearnerState.from_dict(st.to_dict()),
                current_time_str=now_str
            )

            if decayed.last_attempt_at:
                if not latest_attempt_ts or decayed.last_attempt_at > latest_attempt_ts:
                    latest_attempt_ts = decayed.last_attempt_at

            for w in decayed.current_weaknesses:
                all_weaknesses.add(w)

            if decayed.status == "STABLE":
                known.append({
                    "knowledge_id": kid,
                    "recall": decayed.recall,
                    "transfer": decayed.transfer,
                })
            else:
                gaps.append({
                    "knowledge_id": kid,
                    "status": decayed.status,
                    "recall": decayed.recall,
                    "transfer": decayed.transfer,
                    "weaknesses": decayed.current_weaknesses,
                })

        # 提取针对该 topic 最近的 3 次错误作答
        topic_attempts = [
            a for a in attempts
            if a.knowledge_id in topic_k_ids and a.assessment.score < 0.7
        ]
        recent_failures = []
        for a in reversed(topic_attempts[-5:]):
            recent_failures.append({
                "knowledge_id": a.knowledge_id,
                "question_type": a.question_type,
                "score": a.assessment.score,
                "diagnosis": a.assessment.diagnosis,
                "missing": a.assessment.missing,
                "timestamp": a.timestamp,
            })

        overall_status = "STABLE" if (known and not gaps and not unseen) else ("UNSEEN" if not known and not gaps else "LEARNING")

        return {
            "target_topic": topic_id,
            "topic_title": topic_meta.get("title", topic_id),
            "overall_status": overall_status,
            "known": known,
            "gaps": gaps,
            "unseen": unseen,
            "current_weaknesses": sorted(list(all_weaknesses)),
            "recent_failures": recent_failures[:3],
            "last_attempt_at": latest_attempt_ts,
            "generated_at": now_str,
        }

    # =================================================================
    # 4. Atomic Session API (Phase 1.3: 评估 -> 校验 -> 落盘 -> 状态更新原子闭环)
    # =================================================================

    def start_session(self, topic_id: str) -> Dict[str, Any]:
        """
        开启一个学习 Session：
          1. 分配唯一 session_id
          2. 注入当前时刻的有效学习者上下文 (effective_state & effective_status)
          3. 给出基于弱点/未学考点的针对性行动指引 (next_action)
        """
        now = datetime.datetime.now(datetime.timezone.utc)
        session_id = f"sess_{now.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
        ctx = self.get_topic_context(topic_id)

        gaps = ctx.get("gaps", [])
        unseen = ctx.get("unseen", [])

        if gaps:
            # 优先推荐有活跃误区/弱点标签 (weaknesses) 或掌握度较低的薄弱项
            sorted_gaps = sorted(
                gaps,
                key=lambda g: (
                    0 if g.get("weaknesses") else 1,
                    min(g.get("recall", 0.0), g.get("transfer", 0.0)),
                ),
            )
            target_gap = sorted_gaps[0]
            target_kid = target_gap["knowledge_id"]
            if target_gap.get("recall", 0.0) < 0.70:
                rec_dim = "recall"
                rec_action = f"针对薄弱点 [{target_kid}] 进行主动回忆与核心推导"
            else:
                rec_dim = "transfer"
                rec_action = f"针对薄弱点 [{target_kid}] 进行变式场景与迁移挑战"
        elif unseen:
            target_kid = unseen[0]
            rec_dim = "recognition"
            rec_action = f"针对全新考点 [{target_kid}] 建立概念心智模型与基础辨析"
        else:
            target_kid = ctx.get("known", [{}])[0].get("knowledge_id", topic_id) if ctx.get("known") else topic_id
            rec_dim = "transfer"
            rec_action = f"所有考点均已达到 STABLE，进行综合变式演练"

        return {
            "session_id": session_id,
            "topic_id": topic_id,
            "started_at": now.isoformat(),
            "context": ctx,
            "recommended_focus": target_kid,
            "recommended_dimension": rec_dim,
            "next_action": rec_action,
        }

    def submit_assessment(
        self,
        session_id: str,
        question: Question,
        user_answer: str,
        assessment: Union[str, Dict[str, Any], Assessment],
        evaluator_meta: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        原子闭环提交 Agent 认知评估结果：
          Agent Assessment -> AssessmentAdapter.process_agent_assessment(question, assessment)
          (刚性校验：维度客观继承、NaN/Inf拦截、0.0~1.0数值边界、评分一致性)
          -> 构造唯一不可变 Attempt -> 追加 attempts.jsonl -> StateEngine.update
          -> 原子写回 state.json 与 runtime.db -> 返回最新有效状态与 Delta
        """
        # 1. 契约校验与客观维度继承
        validated_assessment = AssessmentAdapter.process_agent_assessment(question, assessment)

        # 2. 构造唯一不可变 Attempt
        now_ts = datetime.datetime.now(datetime.timezone.utc).isoformat()
        attempt_id = f"att_{datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
        eval_meta = evaluator_meta or {"type": "agent", "model": "current_host", "rubric_version": "v1.0"}

        attempt = Attempt(
            attempt_id=attempt_id,
            session_id=session_id,
            timestamp=now_ts,
            knowledge_id=question.knowledge_id,
            question_id=question.question_id,
            question_type=question.question_type,
            user_answer=user_answer,
            assessment=validated_assessment,
            evaluator=eval_meta,
        )

        # 3. 确定性更新状态并落盘
        new_state, delta = self.record_attempt(attempt)

        # 4. 提取当前有效状态
        effective = StateEngine.effective_state(new_state, current_time_str=now_ts)

        return {
            "status": "success",
            "session_id": session_id,
            "attempt_id": attempt_id,
            "knowledge_id": question.knowledge_id,
            "dimension": question.dimension,
            "assessment": validated_assessment.to_dict(),
            "delta": delta,
            "effective_state": effective.to_dict(),
        }

    def submit_answer(
        self,
        session_id: str,
        question: Question,
        user_answer: str,
        assessment: Optional[Union[str, Dict[str, Any], Assessment]] = None,
        llm_caller: Optional[Callable[[str], str]] = None,
        evaluator_meta: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """向后兼容的 submit_answer 包装器。优先使用 Agent Assessment，缺省时支持离线启发式评估。"""
        if assessment is None:
            assessment = AssessmentAdapter.offline_heuristic_evaluate(question, user_answer)
        return self.submit_assessment(
            session_id=session_id,
            question=question,
            user_answer=user_answer,
            assessment=assessment,
            evaluator_meta=evaluator_meta,
        )
