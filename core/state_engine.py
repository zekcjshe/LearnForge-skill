#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
LearnForge 状态计算引擎 (StateEngine)

核心算法：BKT-lite (贝叶斯知识追踪轻量版) + 半衰期时间衰减 (Half-life Decay)
职责边界：
  - 纯 Python 确定性计算，独立于具体 LLM
  - 状态更新仅依赖结构化 Assessment，不接受自然语言作为计算输入
  - 支持历史 Attempt 全量重放 (Replay)，算法带版本号
"""

from __future__ import annotations

import datetime
import math
from typing import Any, Dict, List, Optional, Tuple

from core.entities import Assessment, Attempt, LearnerState


class StateEngine:
    ALGORITHM = "bkt-lite"
    ALGORITHM_VERSION = "v1.0.0"

    # --- BKT-lite 参数配置 ---
    P_SLIP = 0.10        # 掌握了但失误的概率 P(S)
    P_GUESS = 0.20       # 未掌握但猜对的概率 P(G)
    P_TRANSIT = 0.20     # 一次练习从未掌握跃迁到掌握的学习率 P(T)

    P_MIN = 0.05         # 掌握度概率下界
    P_MAX = 0.99         # 掌握度概率上界

    # --- 时间衰减半衰期 (单位: 秒) ---
    HALF_LIFE_RECOGNITION = 14.0 * 86400  # 概念再认较持久 (14天)
    HALF_LIFE_RECALL = 7.0 * 86400        # 主动回忆衰减快 (7天)
    HALF_LIFE_TRANSFER = 5.0 * 86400      # 迁移应用技能衰减最快 (5天)

    # --- 掌握度稳定门禁阈值 ---
    STABLE_RECALL_THRESHOLD = 0.75
    STABLE_TRANSFER_THRESHOLD = 0.60
    STABLE_MIN_QUESTION_TYPES = 2

    @classmethod
    def _parse_iso(cls, ts_str: Optional[str]) -> Optional[datetime.datetime]:
        if not ts_str:
            return None
        try:
            return datetime.datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
        except Exception:
            return None

    @classmethod
    def apply_decay(cls, state: LearnerState, current_time_str: Optional[str] = None) -> LearnerState:
        """根据距上次练习的时间间隔，对掌握度执行半衰期衰减。"""
        if not state.last_attempt_at or not current_time_str:
            return state

        t_last = cls._parse_iso(state.last_attempt_at)
        t_now = cls._parse_iso(current_time_str)
        if not t_last or not t_now or t_now <= t_last:
            return state

        delta_sec = (t_now - t_last).total_seconds()
        if delta_sec <= 0:
            return state

        decay_rec = math.pow(2.0, -delta_sec / cls.HALF_LIFE_RECOGNITION)
        decay_rcl = math.pow(2.0, -delta_sec / cls.HALF_LIFE_RECALL)
        decay_trf = math.pow(2.0, -delta_sec / cls.HALF_LIFE_TRANSFER)

        state.recognition = max(cls.P_MIN, round(state.recognition * decay_rec, 4))
        state.recall = max(cls.P_MIN, round(state.recall * decay_rcl, 4))
        state.transfer = max(cls.P_MIN, round(state.transfer * decay_trf, 4))
        state.status = cls._compute_status(state)
        return state

    @classmethod
    def effective_state(cls, stored_state: LearnerState, current_time_str: Optional[str] = None) -> LearnerState:
        """克隆并计算指定时间点的有效掌握度状态（投影衰减与有效状态重算，不修改存储原对象）。"""
        clone = LearnerState.from_dict(stored_state.to_dict())
        if current_time_str:
            return cls.apply_decay(clone, current_time_str)
        return clone

    @classmethod
    def _bkt_posterior(cls, p_prior: float, score: float) -> float:
        """根据做题得分计算 BKT 后验概率并叠加跃迁学习率。"""
        p_prior = max(cls.P_MIN, min(cls.P_MAX, p_prior))

        # P(L | correct) = P(L)(1 - P_s) / (P(L)(1 - P_s) + (1 - P(L))P_g)
        p_num_c = p_prior * (1.0 - cls.P_SLIP)
        p_den_c = p_num_c + (1.0 - p_prior) * cls.P_GUESS
        post_correct = p_num_c / p_den_c if p_den_c > 0 else p_prior

        # P(L | wrong) = P(L)P_s / (P(L)P_s + (1 - P(L))(1 - P_g))
        p_num_w = p_prior * cls.P_SLIP
        p_den_w = p_num_w + (1.0 - p_prior) * (1.0 - cls.P_GUESS)
        post_wrong = p_num_w / p_den_w if p_den_w > 0 else p_prior

        # 线性插值处理 partial 分数
        score_clamped = max(0.0, min(1.0, score))
        post_obs = score_clamped * post_correct + (1.0 - score_clamped) * post_wrong

        # 跃迁学习率 P(T): 获得一次有效学习机会后的掌握跃迁
        learning_weight = max(score_clamped, 0.20)
        p_next = post_obs + (1.0 - post_obs) * cls.P_TRANSIT * learning_weight

        return max(cls.P_MIN, min(cls.P_MAX, round(p_next, 4)))

    @classmethod
    def _compute_status(cls, state: LearnerState) -> str:
        """确定性规则推导状态：UNSEEN / LEARNING / STABLE。"""
        if state.attempt_count == 0:
            return "UNSEEN"
        if (
            state.recall >= cls.STABLE_RECALL_THRESHOLD
            and state.transfer >= cls.STABLE_TRANSFER_THRESHOLD
            and len(state.passed_question_types) >= cls.STABLE_MIN_QUESTION_TYPES
        ):
            return "STABLE"
        return "LEARNING"

    @classmethod
    def update(
        cls,
        state: LearnerState,
        assessment: Assessment,
        timestamp: Optional[str] = None,
        question_type: str = "concept",
    ) -> Tuple[LearnerState, Dict[str, Any]]:
        """
        核心状态更新函数：
          StateEngine.update(state, assessment, timestamp, question_type) -> (new_state, delta_info)
        """
        now_ts = timestamp or datetime.datetime.now(datetime.timezone.utc).isoformat()

        # 记录更新前快照
        before_snapshot = {
            "recognition": state.recognition,
            "recall": state.recall,
            "transfer": state.transfer,
            "status": state.status,
            "attempt_count": state.attempt_count,
        }

        # 1. 执行时间衰减
        cls.apply_decay(state, now_ts)

        # 2. 确定本次练习的主考察维度
        dim = (assessment.dimension or "recall").lower()
        if dim not in {"recognition", "recall", "transfer"}:
            dim = "recall"

        score = float(assessment.score)

        # 3. 维度更新与跨维度耦合 (Spillover)
        prev_dim_val = getattr(state, dim)
        new_dim_val = cls._bkt_posterior(prev_dim_val, score)
        setattr(state, dim, new_dim_val)
        dim_delta = new_dim_val - prev_dim_val

        if dim == "transfer":
            if score >= 0.7:
                state.recall = min(cls.P_MAX, round(state.recall + 0.3 * max(0.0, dim_delta), 4))
                state.recognition = min(cls.P_MAX, round(state.recognition + 0.2 * max(0.0, dim_delta), 4))
        elif dim == "recall":
            if score >= 0.7:
                state.recognition = min(cls.P_MAX, round(state.recognition + 0.4 * max(0.0, dim_delta), 4))
            elif score <= 0.3:
                # 回忆严重缺失时，迁移上限被回忆卡死
                state.transfer = min(state.transfer, round(state.recall + 0.15, 4))
        elif dim == "recognition":
            if score <= 0.3:
                # 概念辨识都错时，回忆与迁移亦相应受阻
                state.recall = min(state.recall, round(state.recognition + 0.20, 4))
                state.transfer = min(state.transfer, round(state.recognition + 0.10, 4))

        # 4. 更新元统计
        state.attempt_count += 1
        if score >= 0.7:
            state.correct_count += 1
            if question_type and question_type not in state.passed_question_types:
                state.passed_question_types.append(question_type)

        state.last_attempt_at = now_ts

        # 5. 更新弱点与盲区 (Current Weaknesses: 严格仅存储结构化标签 ID，不掺杂自然语言 diagnosis)
        new_weaknesses = set(state.current_weaknesses)
        if score < 0.7:
            for item in assessment.missing:
                new_weaknesses.add(item)
            for item in assessment.misconceptions:
                new_weaknesses.add(item)
        else:
            # 答对后，清除已攻克的 missing 与 misconceptions
            for item in assessment.missing:
                new_weaknesses.discard(item)
            for item in assessment.misconceptions:
                new_weaknesses.discard(item)

        state.current_weaknesses = sorted(list(new_weaknesses))

        # 6. 计算判定状态
        status_before = state.status
        state.status = cls._compute_status(state)
        status_after = state.status

        # 7. 构造可追踪 Delta
        delta_info = {
            "knowledge_id": state.knowledge_id,
            "algorithm": cls.ALGORITHM,
            "algorithm_version": cls.ALGORITHM_VERSION,
            "before": {
                "recognition": before_snapshot["recognition"],
                "recall": before_snapshot["recall"],
                "transfer": before_snapshot["transfer"],
            },
            "after": {
                "recognition": state.recognition,
                "recall": state.recall,
                "transfer": state.transfer,
            },
            "delta": {
                "recognition": round(state.recognition - before_snapshot["recognition"], 4),
                "recall": round(state.recall - before_snapshot["recall"], 4),
                "transfer": round(state.transfer - before_snapshot["transfer"], 4),
            },
            "status_before": status_before,
            "status_after": status_after,
            "status_changed": (status_before != status_after),
            "attempt_count": state.attempt_count,
        }

        return state, delta_info

    @classmethod
    def replay(
        cls,
        attempts: List[Attempt],
        algorithm_version: str = ALGORITHM_VERSION,
    ) -> Dict[str, LearnerState]:
        """
        基于不可变历史 Attempt 事件流全量重建当前所有知识点的掌握度状态。
        保证多次重放结果完全确定、幂等。
        """
        # 严格按时间戳递增排序
        sorted_attempts = sorted(attempts, key=lambda a: a.timestamp)
        states: Dict[str, LearnerState] = {}

        for att in sorted_attempts:
            kid = att.knowledge_id
            if kid not in states:
                states[kid] = LearnerState(knowledge_id=kid)
            state = states[kid]
            cls.update(
                state=state,
                assessment=att.assessment,
                timestamp=att.timestamp,
                question_type=att.question_type,
            )

        return states
