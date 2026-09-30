#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
StateEngine 单元测试

覆盖：
  1. Cold start / First attempt
  2. Correct attempt
  3. Wrong attempt
  4. Partial attempt
  5. Repeated attempts leading to STABLE
  6. Timestamp half-life decay
  7. Deterministic Replay consistency
  8. Algorithm versioning
"""

import datetime
import unittest

from core.entities import Assessment, Attempt, LearnerState
from core.state_engine import StateEngine


class TestStateEngine(unittest.TestCase):
    def setUp(self):
        self.kid = "lf.algo.dp.knapsack_01.space_optimization"
        self.initial_state = LearnerState(knowledge_id=self.kid)

    def test_first_attempt_cold_start(self):
        self.assertEqual(self.initial_state.status, "UNSEEN")
        self.assertEqual(self.initial_state.attempt_count, 0)
        self.assertEqual(self.initial_state.recognition, 0.10)

    def test_correct_attempt(self):
        assess = Assessment(
            result="correct",
            score=1.0,
            dimension="recall",
            missing=[],
            diagnosis="完全掌握一维空间倒序机理",
        )
        t0 = "2026-09-30T10:00:00+00:00"
        state, delta = StateEngine.update(self.initial_state, assess, timestamp=t0, question_type="scenario")

        self.assertEqual(state.attempt_count, 1)
        self.assertEqual(state.correct_count, 1)
        self.assertGreater(state.recall, 0.10)
        self.assertEqual(state.status, "LEARNING")
        self.assertIn("scenario", state.passed_question_types)
        self.assertEqual(delta["status_before"], "UNSEEN")
        self.assertEqual(delta["status_after"], "LEARNING")
        self.assertGreater(delta["delta"]["recall"], 0.0)

    def test_wrong_attempt(self):
        assess = Assessment(
            result="wrong",
            score=0.0,
            dimension="recall",
            missing=["reverse_iteration_order"],
            diagnosis="正序更新导致同一物品多次计算",
        )
        t0 = "2026-09-30T10:00:00+00:00"
        state, delta = StateEngine.update(self.initial_state, assess, timestamp=t0, question_type="scenario")

        self.assertEqual(state.attempt_count, 1)
        self.assertEqual(state.correct_count, 0)
        self.assertLess(state.recall, 0.10)
        self.assertIn("reverse_iteration_order", state.current_weaknesses)
        self.assertNotIn("正序更新导致同一物品多次计算", state.current_weaknesses)
        self.assertEqual(state.status, "LEARNING")

    def test_partial_attempt(self):
        assess = Assessment(
            result="partial",
            score=0.55,
            dimension="transfer",
            missing=["unbounded_knapsack_equivalence"],
            diagnosis="知道正序会重复放，但不知道这正是完全背包",
        )
        t0 = "2026-09-30T10:00:00+00:00"
        state, delta = StateEngine.update(self.initial_state, assess, timestamp=t0, question_type="code_bug")

        self.assertEqual(state.attempt_count, 1)
        self.assertEqual(state.correct_count, 0)
        self.assertGreater(state.transfer, 0.10)
        self.assertIn("unbounded_knapsack_equivalence", state.current_weaknesses)

    def test_repeated_attempts_leading_to_stable(self):
        state = LearnerState(knowledge_id=self.kid)
        t_base = datetime.datetime(2026, 9, 30, 10, 0, 0, tzinfo=datetime.timezone.utc)

        # 答对 3 次 recall (不同时间)
        for i in range(3):
            t = (t_base + datetime.timedelta(minutes=10 * i)).isoformat()
            assess = Assessment(result="correct", score=1.0, dimension="recall")
            state, _ = StateEngine.update(state, assess, timestamp=t, question_type="concept")

        # 答对 2 次 transfer (不同题型)
        for i in range(2):
            t = (t_base + datetime.timedelta(minutes=30 + 10 * i)).isoformat()
            assess = Assessment(result="correct", score=1.0, dimension="transfer")
            state, _ = StateEngine.update(state, assess, timestamp=t, question_type="scenario")

        self.assertGreaterEqual(state.recall, StateEngine.STABLE_RECALL_THRESHOLD)
        self.assertGreaterEqual(state.transfer, StateEngine.STABLE_TRANSFER_THRESHOLD)
        self.assertGreaterEqual(len(state.passed_question_types), 2)
        self.assertEqual(state.status, "STABLE")

    def test_timestamp_half_life_decay(self):
        state = LearnerState(knowledge_id=self.kid, recognition=0.80, recall=0.80, transfer=0.80)
        t0 = "2026-09-01T10:00:00+00:00"
        state.last_attempt_at = t0

        # 过去 7 天 (等于 recall 的半衰期)
        t_7d = "2026-09-08T10:00:00+00:00"
        decayed = StateEngine.apply_decay(
            LearnerState.from_dict(state.to_dict()),
            current_time_str=t_7d,
        )

        # 7 天后 recall 约等于 0.80 * 0.5 = 0.40
        self.assertAlmostEqual(decayed.recall, 0.40, delta=0.05)
        # recognition 半衰期 14 天，7 天应为 0.80 * (2^(-0.5)) ≈ 0.566
        self.assertGreater(decayed.recognition, decayed.recall)
        # transfer 半衰期 5 天，7 天应衰减得比 recall 更厉害
        self.assertLess(decayed.transfer, decayed.recall)

    def test_deterministic_replay_consistency(self):
        attempts = [
            Attempt(
                attempt_id=f"att_{i}",
                session_id="sess_1",
                timestamp=f"2026-09-30T10:{10*i:02d}:00+00:00",
                knowledge_id=self.kid,
                question_id=f"q_{i}",
                question_type="concept" if i % 2 == 0 else "scenario",
                user_answer="ans",
                assessment=Assessment(result="correct", score=1.0 if i > 0 else 0.4, dimension="recall"),
            )
            for i in range(5)
        ]

        # 第一次重放
        replayed_1 = StateEngine.replay(attempts)
        st1 = replayed_1[self.kid]

        # 第二次重放
        replayed_2 = StateEngine.replay(attempts)
        st2 = replayed_2[self.kid]

        self.assertEqual(st1.recall, st2.recall)
        self.assertEqual(st1.transfer, st2.transfer)
        self.assertEqual(st1.recognition, st2.recognition)
        self.assertEqual(st1.status, st2.status)
        self.assertEqual(st1.attempt_count, st2.attempt_count)

    def test_decay_recomputes_status(self):
        # 构造一个处于 STABLE 状态的记录
        state = LearnerState(
            knowledge_id=self.kid,
            recognition=0.85,
            recall=0.80,
            transfer=0.70,
            attempt_count=5,
            correct_count=5,
            status="STABLE",
            last_attempt_at="2026-09-01T10:00:00+00:00",
            passed_question_types=["concept", "scenario"],
        )
        self.assertEqual(state.status, "STABLE")

        # 过去 20 天，recall 经过近 3 个半衰期，必然跌破 0.75 门禁
        t_future = "2026-09-21T10:00:00+00:00"
        effective = StateEngine.effective_state(state, current_time_str=t_future)

        self.assertLess(effective.recall, StateEngine.STABLE_RECALL_THRESHOLD)
        # 核心断言：衰减后 status 必须重新计算为 LEARNING，绝不能假装依然 STABLE
        self.assertEqual(effective.status, "LEARNING")

    def test_state_engine_golden_vectors(self):
        """
        锁定 StateEngine v1.0.0 的数值黄金回归向量。
        固定输入序列 -> 固定输出数值（精准到 4 位小数），算法升级时用于防退化比对。
        """
        st = LearnerState(knowledge_id="lf.golden.vector", recognition=0.10, recall=0.10, transfer=0.10)

        # 1. t0: recall 满分答对
        a1 = Assessment(result="correct", score=1.0, dimension="recall", missing=[], diagnosis="ok")
        st, _ = StateEngine.update(st, a1, timestamp="2026-09-01T10:00:00+00:00", question_type="concept")
        self.assertEqual(st.recall, 0.4667)
        self.assertEqual(st.recognition, 0.2467)
        self.assertEqual(st.transfer, 0.1000)
        self.assertEqual(st.status, "LEARNING")

        # 2. t1: 1天后 transfer 答错 (score=0.0)
        a2 = Assessment(result="wrong", score=0.0, dimension="transfer", missing=["edge_case"], diagnosis="fail")
        st, _ = StateEngine.update(st, a2, timestamp="2026-09-02T10:00:00+00:00", question_type="scenario")
        # 1 天衰减 + transfer 做错后验
        self.assertEqual(st.transfer, 0.0513)
        self.assertEqual(st.attempt_count, 2)
        self.assertEqual(st.correct_count, 1)

        # 3. t2: 3天后 recall 部分分 (score=0.5)
        a3 = Assessment(result="partial", score=0.5, dimension="recall", missing=["details"], diagnosis="partial")
        st, _ = StateEngine.update(st, a3, timestamp="2026-09-05T10:00:00+00:00", question_type="derivation")
        self.assertEqual(st.attempt_count, 3)
        self.assertIn("edge_case", st.current_weaknesses)
        self.assertIn("details", st.current_weaknesses)
        self.assertEqual(st.status, "LEARNING")

        # 锁定最终向量数值（版本 v1.0.0 回归锁）
        self.assertEqual(round(st.recognition, 4), 0.2024)
        self.assertEqual(round(st.recall, 4), 0.4273)
        self.assertEqual(round(st.transfer, 4), 0.0500)

    def test_algorithm_version(self):
        self.assertEqual(StateEngine.ALGORITHM, "bkt-lite")
        self.assertEqual(StateEngine.ALGORITHM_VERSION, "v1.0.0")


if __name__ == "__main__":
    unittest.main()

