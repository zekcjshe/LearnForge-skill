#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
LearnForge 运行时持久化与 CLI 单元测试

覆盖：
  1. attempts.jsonl 的 Append-only 特性
  2. 重启持久化 (Restart persistence)
  3. state.json 损坏自愈 (Corrupted snapshot recovery via attempts.jsonl replay)
  4. runtime.db 索引全量重建 (SQLite rebuild from scratch)
  5. State Hydration Context 提取
  6. CLI 命令行调用测试 (context, record, state, replay)
"""

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from core.cli import main as cli_main
from core.entities import Assessment, Attempt, KnowledgeItem
from core.runtime import Runtime


class TestRuntime(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.vault_path = Path(self.temp_dir.name)
        self.runtime = Runtime(vault_path=self.vault_path)
        self.kid = "lf.algo.dp.knapsack_01.space_optimization"
        self.topic_id = "algo.dp.knapsack_01"

        # 注册测试主题与知识点
        self.runtime.register_topic(self.topic_id, "0-1背包问题")
        self.runtime.register_knowledge_item(
            KnowledgeItem(
                knowledge_id=self.kid,
                topic_id=self.topic_id,
                name="一维空间倒序",
                required_dimensions=["recognition", "recall", "transfer"],
            )
        )

    def tearDown(self):
        try:
            self.temp_dir.cleanup()
        except Exception:
            pass

    def test_append_only_attempts(self):
        att1 = Attempt(
            attempt_id="att_1",
            session_id="s1",
            timestamp="2026-09-30T10:00:00+00:00",
            knowledge_id=self.kid,
            question_id="q1",
            question_type="concept",
            user_answer="ans 1",
            assessment=Assessment(result="wrong", score=0.0, dimension="recall"),
        )
        att2 = Attempt(
            attempt_id="att_2",
            session_id="s1",
            timestamp="2026-09-30T10:10:00+00:00",
            knowledge_id=self.kid,
            question_id="q2",
            question_type="scenario",
            user_answer="ans 2",
            assessment=Assessment(result="correct", score=1.0, dimension="recall"),
        )

        self.runtime.record_attempt(att1)
        self.runtime.record_attempt(att2)

        attempts = self.runtime.load_attempts()
        self.assertEqual(len(attempts), 2)
        self.assertEqual(attempts[0].attempt_id, "att_1")
        self.assertEqual(attempts[1].attempt_id, "att_2")

    def test_restart_persistence(self):
        att = Attempt(
            attempt_id="att_1",
            session_id="s1",
            timestamp="2026-09-30T10:00:00+00:00",
            knowledge_id=self.kid,
            question_id="q1",
            question_type="concept",
            user_answer="ans 1",
            assessment=Assessment(result="correct", score=1.0, dimension="recall"),
        )
        self.runtime.record_attempt(att)

        # 模拟重启进程：新建 Runtime 实例读取同一 vault_path
        new_runtime = Runtime(vault_path=self.vault_path)
        states = new_runtime.load_all_states()
        self.assertIn(self.kid, states)
        self.assertEqual(states[self.kid].attempt_count, 1)
        self.assertEqual(states[self.kid].correct_count, 1)

    def test_corrupted_snapshot_recovery(self):
        att = Attempt(
            attempt_id="att_1",
            session_id="s1",
            timestamp="2026-09-30T10:00:00+00:00",
            knowledge_id=self.kid,
            question_id="q1",
            question_type="concept",
            user_answer="ans 1",
            assessment=Assessment(result="correct", score=1.0, dimension="recall"),
        )
        self.runtime.record_attempt(att)

        # 恶意损坏 state.json
        self.runtime.state_path.write_text("{CORRUPTED_JSON", encoding="utf-8")

        # 尝试重新读取状态：应触发 attempts.jsonl 重放自愈
        recovered_states = self.runtime.load_all_states()
        self.assertIn(self.kid, recovered_states)
        self.assertEqual(recovered_states[self.kid].attempt_count, 1)

    def test_runtime_db_rebuild(self):
        att = Attempt(
            attempt_id="att_1",
            session_id="s1",
            timestamp="2026-09-30T10:00:00+00:00",
            knowledge_id=self.kid,
            question_id="q1",
            question_type="concept",
            user_answer="ans 1",
            assessment=Assessment(result="correct", score=1.0, dimension="recall"),
        )
        self.runtime.record_attempt(att)

        # 删除 SQLite 数据库文件
        if self.runtime.db_path.exists():
            self.runtime.db_path.unlink()

        # 执行 replay_all 重建
        self.runtime.replay_all()

        self.assertTrue(self.runtime.db_path.exists())
        conn = sqlite3.connect(str(self.runtime.db_path))
        try:
            cur = conn.cursor()
            cur.execute("SELECT COUNT(*) FROM attempts")
            count = cur.fetchone()[0]
            self.assertEqual(count, 1)
        finally:
            conn.close()

    def test_topic_context_hydration(self):
        att = Attempt(
            attempt_id="att_1",
            session_id="s1",
            timestamp="2026-09-30T10:00:00+00:00",
            knowledge_id=self.kid,
            question_id="q1",
            question_type="concept",
            user_answer="以为正序就行",
            assessment=Assessment(
                result="wrong",
                score=0.0,
                dimension="recall",
                missing=["reverse_iteration_order"],
                diagnosis="混淆了0-1背包与完全背包的遍历方向",
            ),
        )
        self.runtime.record_attempt(att)

        ctx = self.runtime.get_topic_context(self.topic_id)
        self.assertEqual(ctx["target_topic"], self.topic_id)
        self.assertEqual(ctx["topic_title"], "0-1背包问题")
        self.assertEqual(ctx["overall_status"], "LEARNING")
        self.assertEqual(len(ctx["gaps"]), 1)
        self.assertIn("reverse_iteration_order", ctx["current_weaknesses"])
        self.assertEqual(len(ctx["recent_failures"]), 1)
        self.assertEqual(ctx["recent_failures"][0]["diagnosis"], "混淆了0-1背包与完全背包的遍历方向")

    def test_cli_commands(self):
        att_data = {
            "attempt_id": "att_cli_01",
            "session_id": "sess_cli",
            "timestamp": "2026-09-30T11:00:00+00:00",
            "knowledge_id": self.kid,
            "question_id": "q_cli",
            "question_type": "concept",
            "user_answer": "cli answer",
            "assessment": {
                "result": "correct",
                "score": 1.0,
                "dimension": "recall",
                "missing": [],
                "diagnosis": "good",
            },
        }

        # CLI: record
        ret = cli_main(["--vault", str(self.vault_path), "record", json.dumps(att_data)])
        self.assertEqual(ret, 0)

        # CLI: context
        ret = cli_main(["--vault", str(self.vault_path), "context", self.topic_id])
        self.assertEqual(ret, 0)

        # CLI: state
        ret = cli_main(["--vault", str(self.vault_path), "state", self.topic_id, "--json"])
        self.assertEqual(ret, 0)

    def test_record_attempt_when_snapshot_corrupted(self):
        """Bug 1 专项测试：当快照损坏时，record_attempt 绝不能将当前 attempt 计算两遍。"""
        # 1. 产生已有历史 att_0
        att_0 = Attempt(
            attempt_id="att_0",
            session_id="s1",
            timestamp="2026-09-30T10:00:00+00:00",
            knowledge_id=self.kid,
            question_id="q0",
            question_type="concept",
            user_answer="ans 0",
            assessment=Assessment(result="correct", score=1.0, dimension="recall"),
        )
        self.runtime.record_attempt(att_0)

        # 2. 故意损坏 state.json
        self.runtime.state_path.write_text("{CORRUPTED_JSON", encoding="utf-8")

        # 3. 记录新的 att_1
        att_1 = Attempt(
            attempt_id="att_1",
            session_id="s1",
            timestamp="2026-09-30T10:10:00+00:00",
            knowledge_id=self.kid,
            question_id="q1",
            question_type="scenario",
            user_answer="ans 1",
            assessment=Assessment(result="correct", score=1.0, dimension="recall"),
        )
        st, delta = self.runtime.record_attempt(att_1)

        # 核心断言：总做题次数必须是 2（att_0 和 att_1 各一次），绝不能是 3！
        self.assertEqual(st.attempt_count, 2)
        self.assertEqual(st.correct_count, 2)

    def test_duplicate_attempt_rejected(self):
        """Bug 2 专项测试：重复的 attempt_id 必须被立即拒绝，杜绝事实源与索引不一致。"""
        att = Attempt(
            attempt_id="att_unique_01",
            session_id="s1",
            timestamp="2026-09-30T10:00:00+00:00",
            knowledge_id=self.kid,
            question_id="q1",
            question_type="concept",
            user_answer="ans 1",
            assessment=Assessment(result="correct", score=1.0, dimension="recall"),
        )
        self.runtime.record_attempt(att)

        # 再次尝试记录相同 attempt_id -> 必须抛出 ValueError
        with self.assertRaises(ValueError) as ctx:
            self.runtime.record_attempt(att)
        self.assertIn("重复的 attempt_id 被拒绝", str(ctx.exception))

    def test_corrupt_jsonl_strict_handling(self):
        """Bug 4 专项测试：attempts.jsonl 坏行不得静默忽略。"""
        # 手工写入一行损坏的非 JSON 内容
        with open(self.runtime.attempts_path, "w", encoding="utf-8") as f:
            f.write("VALID_JSON_SHOULD_BE_HERE_BUT_NOT\n")

        # 严格模式下必须抛出 RuntimeError 报警
        with self.assertRaises(RuntimeError) as ctx:
            self.runtime.load_attempts(strict=True)
        self.assertIn("损坏", str(ctx.exception))

        # 非严格模式下隔离至 attempts.corrupted.jsonl
        attempts = self.runtime.load_attempts(strict=False)
        self.assertEqual(len(attempts), 0)
        corrupt_log = self.runtime.learner_dir / "attempts.corrupted.jsonl"
        self.assertTrue(corrupt_log.exists())

    def test_replay_incremental_consistency(self):
        """验证增量执行 record 与全量 replay 得到的最终状态完全一致。"""
        for i in range(4):
            att = Attempt(
                attempt_id=f"att_cons_{i}",
                session_id="s_cons",
                timestamp=f"2026-09-30T10:{i*15:02d}:00+00:00",
                knowledge_id=self.kid,
                question_id=f"q_{i}",
                question_type="concept" if i % 2 == 0 else "scenario",
                user_answer=f"ans {i}",
                assessment=Assessment(
                    result="correct" if i != 1 else "wrong",
                    score=1.0 if i != 1 else 0.0,
                    dimension="recall" if i < 2 else "transfer",
                ),
            )
            self.runtime.record_attempt(att)

        incremental_state = self.runtime.load_all_states()[self.kid]
        replayed_states = self.runtime.replay_all()
        replayed_state = replayed_states[self.kid]

        self.assertEqual(incremental_state.recall, replayed_state.recall)
        self.assertEqual(incremental_state.transfer, replayed_state.transfer)
        self.assertEqual(incremental_state.recognition, replayed_state.recognition)
        self.assertEqual(incremental_state.attempt_count, replayed_state.attempt_count)
        self.assertEqual(incremental_state.status, replayed_state.status)

    def test_atomic_session_lifecycle(self):
        """Phase 1.3: 验证原子会话 start -> submit_answer 完整闭环。"""
        # 1. Start Session
        sess_info = self.runtime.start_session(self.topic_id)
        session_id = sess_info["session_id"]
        self.assertTrue(session_id.startswith("sess_"))
        self.assertEqual(sess_info["topic_id"], self.topic_id)
        self.assertIn("next_action", sess_info)

        # 2. Atomic Submit Answer
        from core.entities import Question
        q = Question(
            question_id="knapsack.q01",
            knowledge_id=self.kid,
            dimension="transfer",
            question_type="scenario",
            prompt="一维空间倒序原因？",
            expected_points=["避免重复计算", "倒序"],
        )
        res = self.runtime.submit_answer(
            session_id=session_id,
            question=q,
            user_answer="必须倒序，避免重复计算",
            llm_caller=None,  # 启发式离线规则
        )

        self.assertEqual(res["status"], "success")
        self.assertEqual(res["session_id"], session_id)
        self.assertEqual(res["dimension"], "transfer")
        self.assertGreater(res["effective_state"]["transfer"], 0.10)

        # 验证底层事实源已经自动写入
        attempts = self.runtime.load_attempts()
        self.assertEqual(len(attempts), 1)
        self.assertEqual(attempts[0].session_id, session_id)

    def test_session_cli_commands(self):
        """测试 CLI 中的 session start 和 session answer 命令。"""
        # 1. CLI session start
        ret = cli_main(["--vault", str(self.vault_path), "session", "start", self.topic_id])
        self.assertEqual(ret, 0)

        # 2. CLI session answer
        q_json = json.dumps({
            "question_id": "q_cli_01",
            "knowledge_id": self.kid,
            "dimension": "recall",
            "question_type": "concept",
            "prompt": "what is knapsack?",
            "expected_points": ["dp"],
        })
        ret = cli_main([
            "--vault", str(self.vault_path),
            "session", "answer",
            "--session", "sess_cli_test",
            "--question", q_json,
            "--answer", "dp based method",
        ])
        self.assertEqual(ret, 0)


if __name__ == "__main__":
    unittest.main()

