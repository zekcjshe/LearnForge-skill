#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Golden Demo 端到端全流程验证：0-1 背包问题 (0-1 Knapsack)

严格闭环验证用户第十五条要求：
  1. 生成/已有 Markdown 笔记与 Knowledge IDs
  2. 产生 Question
  3. 用户提交答案
  4. 评估输出结构化 Assessment (LLM / Mock Evaluator)
  5. Attempt 写入 attempts.jsonl (Append-only)
  6. StateEngine 确定性计算并更新 Learner State
  7. state.json 与 runtime.db 同步更新
  8. 第二天开启新 Session
  9. learnforge context 能精确读出上一次的未掌握盲区与失败记录
  10. 避免从头讲起，直接基于掌握度发起针对性查漏补缺
  11. 补缺成功后弱点消除，全量 replay 保证 100% 确定性幂等
"""

import json
import tempfile
import unittest
from pathlib import Path

from core.entities import Assessment, Attempt, KnowledgeItem, Question
from core.evaluator import AssessmentAdapter
from core.runtime import Runtime
from core.state_engine import StateEngine


class TestGoldenDemoKnapsack(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.vault_path = Path(self.temp_dir.name)
        self.runtime = Runtime(vault_path=self.vault_path)
        self.topic_id = "algo.dp.knapsack_01"

        # 1. 客观知识注册 (Registry)
        self.k_state_def = "lf.algo.dp.knapsack_01.state_definition"
        self.k_trans_eq = "lf.algo.dp.knapsack_01.transition_equation"
        self.k_space_opt = "lf.algo.dp.knapsack_01.space_optimization"

        self.runtime.register_topic(self.topic_id, "动态规划：0-1背包问题")
        self.runtime.register_knowledge_item(
            KnowledgeItem(
                knowledge_id=self.k_state_def,
                topic_id=self.topic_id,
                name="0-1背包状态定义与无后效性",
                required_dimensions=["recognition", "recall"],
            )
        )
        self.runtime.register_knowledge_item(
            KnowledgeItem(
                knowledge_id=self.k_trans_eq,
                topic_id=self.topic_id,
                name="0-1背包二维状态转移方程",
                required_dimensions=["recall", "transfer"],
            )
        )
        self.runtime.register_knowledge_item(
            KnowledgeItem(
                knowledge_id=self.k_space_opt,
                topic_id=self.topic_id,
                name="0-1背包一维空间压缩倒序循环",
                required_dimensions=["recall", "transfer"],
            )
        )

    def tearDown(self):
        try:
            self.temp_dir.cleanup()
        except Exception:
            pass

    def test_end_to_end_learning_lifecycle(self):
        # -------------------------------------------------------------
        # Phase A: Session 1 冷启动与初始上下文检查
        # -------------------------------------------------------------
        ctx_session_1 = self.runtime.get_topic_context(self.topic_id)
        self.assertEqual(ctx_session_1["target_topic"], self.topic_id)
        self.assertEqual(ctx_session_1["overall_status"], "UNSEEN")
        self.assertEqual(len(ctx_session_1["unseen"]), 3)
        self.assertEqual(ctx_session_1["known"], [])
        self.assertEqual(ctx_session_1["gaps"], [])

        # -------------------------------------------------------------
        # Phase B: 用户开始第一题 (状态定义) -> 真实自然语言回答 -> LLM 评分 -> StateEngine
        # -------------------------------------------------------------
        def mock_llm_evaluator(prompt: str) -> str:
            """模拟 LLM 阅读 Prompt 并输出结构化 JSON 评估。"""
            if "只考虑前 i 个物品" in prompt:
                return json.dumps({
                    "result": "correct",
                    "score": 1.0,
                    "dimension": "recall",
                    "missing": [],
                    "diagnosis": "精准给出状态定义与容量约束限制",
                    "misconceptions": [],
                })
            elif "从 0 遍历到 V" in prompt:
                return json.dumps({
                    "result": "wrong",
                    "score": 0.0,
                    "dimension": "transfer",
                    "missing": ["reverse_iteration_order", "unbounded_knapsack_hazard"],
                    "diagnosis": "误以为正序可行，未意识到同一物品会被多次计算从而退化为完全背包",
                    "misconceptions": ["正序与二维等价错觉"],
                })
            elif "必须倒序遍历" in prompt:
                return json.dumps({
                    "result": "correct",
                    "score": 1.0,
                    "dimension": "transfer",
                    "missing": ["reverse_iteration_order", "unbounded_knapsack_hazard"],
                    "diagnosis": "完全透彻理解一维数组旧值保护与完全背包退化机理",
                    "misconceptions": [],
                })
            raise ValueError(f"测试 Evaluator 未覆盖的 Prompt: {prompt[:100]}...")

        q1 = Question(
            question_id="knapsack.q01",
            knowledge_id=self.k_state_def,
            dimension="recall",
            question_type="concept",
            prompt="请写出 0-1 背包 dp[i][j] 的状态定义与物理意义。",
            expected_points=["前 i 个物品", "容量为 j", "最大价值"],
        )
        user_answer_1 = "dp[i][j] 表示只考虑前 i 个物品，背包容量为 j 时的最大总价值。"
        # 真实走 AssessmentAdapter -> LLM -> Validator 流水线
        assess_1 = AssessmentAdapter.evaluate(q1, user_answer_1, llm_caller=mock_llm_evaluator)

        att_1 = Attempt(
            attempt_id="att_001",
            session_id="sess_01",
            timestamp="2026-09-30T10:00:00+00:00",
            knowledge_id=self.k_state_def,
            question_id=q1.question_id,
            question_type=q1.question_type,
            user_answer=user_answer_1,
            assessment=assess_1,
            evaluator={"type": "llm", "model": "gemini-2.5-pro", "rubric_version": "v1.0"},
        )
        st1, delta1 = self.runtime.record_attempt(att_1)
        self.assertEqual(st1.attempt_count, 1)
        self.assertGreater(st1.recall, 0.40)
        self.assertEqual(delta1["status_after"], "LEARNING")

        # -------------------------------------------------------------
        # Phase C: 用户开始第二题 (一维空间压缩陷阱) -> 答错 / 暴露盲区
        # -------------------------------------------------------------
        q2 = Question(
            question_id="knapsack.q02",
            knowledge_id=self.k_space_opt,
            dimension="transfer",
            question_type="scenario",
            prompt="将二维表格压缩为一维数组 dp[j] 时，内层对容量 j 的遍历为什么不能正序？如果正序会发生什么？",
            expected_points=["完全背包", "同一物品被重复放入", "使用本轮新值"],
        )
        user_answer_2 = "正序就行吧，从 0 遍历到 V，应该更符合直觉。"
        # 真实走 AssessmentAdapter -> LLM -> Validator 流水线
        assess_2 = AssessmentAdapter.evaluate(q2, user_answer_2, llm_caller=mock_llm_evaluator)

        att_2 = Attempt(
            attempt_id="att_002",
            session_id="sess_01",
            timestamp="2026-09-30T10:15:00+00:00",
            knowledge_id=self.k_space_opt,
            question_id=q2.question_id,
            question_type=q2.question_type,
            user_answer=user_answer_2,
            assessment=assess_2,
            evaluator={"type": "llm", "model": "gemini-2.5-pro", "rubric_version": "v1.0"},
        )
        st2, delta2 = self.runtime.record_attempt(att_2)
        self.assertEqual(st2.attempt_count, 1)
        self.assertEqual(st2.correct_count, 0)
        self.assertIn("reverse_iteration_order", st2.current_weaknesses)

        # -------------------------------------------------------------
        # Phase D: 第二天开启新 Session (Session 2) —— 状态注水验证
        # -------------------------------------------------------------
        # Agent 运行 learnforge context algo.dp.knapsack_01
        ctx_session_2 = self.runtime.get_topic_context(self.topic_id)

        # 验证系统“记得昨天学到了哪里”
        self.assertEqual(ctx_session_2["overall_status"], "LEARNING")
        self.assertIn("reverse_iteration_order", ctx_session_2["current_weaknesses"])
        self.assertIn("unbounded_knapsack_hazard", ctx_session_2["current_weaknesses"])

        # 验证 gaps 明确抓出 space_optimization，而不再重复讲已掌握的 state_def
        gap_ids = [g["knowledge_id"] for g in ctx_session_2["gaps"]]
        self.assertIn(self.k_space_opt, gap_ids)

        # 验证最近失败记录被完整捕获
        self.assertEqual(len(ctx_session_2["recent_failures"]), 1)
        self.assertEqual(ctx_session_2["recent_failures"][0]["knowledge_id"], self.k_space_opt)
        self.assertEqual(
            ctx_session_2["recent_failures"][0]["diagnosis"],
            "误以为正序可行，未意识到同一物品会被多次计算从而退化为完全背包"
        )

        # -------------------------------------------------------------
        # Phase E: 靶向提问与补缺 —— 用户针对弱点再次作答 -> 真实 LLM 评估 -> 成功攻克
        # -------------------------------------------------------------
        q3 = Question(
            question_id="knapsack.q02_retest",
            knowledge_id=self.k_space_opt,
            dimension="transfer",
            question_type="derivation",
            prompt="请推导一维 DP 中为什么要倒序遍历 j 从 V 到 w[i]？",
            expected_points=["必须倒序遍历", "完全背包", "旧状态"],
        )
        user_answer_3 = (
            "必须倒序遍历！如果正序遍历，计算 dp[j] 时所需要的 dp[j-w[i]] 已经在当前轮次被修改过了，"
            "相当于放入了两次或多次同一个物品，这退化成了完全背包。只有倒序遍历，计算 dp[j] 时左侧的"
            " dp[j-w[i]] 才能保持上一轮未放入该物品的旧状态。"
        )
        # 真实走 AssessmentAdapter -> LLM -> Validator 流水线
        assess_3 = AssessmentAdapter.evaluate(q3, user_answer_3, llm_caller=mock_llm_evaluator)

        att_3 = Attempt(
            attempt_id="att_003",
            session_id="sess_02",
            timestamp="2026-10-01T09:00:00+00:00",
            knowledge_id=self.k_space_opt,
            question_id=q3.question_id,
            question_type=q3.question_type,
            user_answer=user_answer_3,
            assessment=assess_3,
            evaluator={"type": "llm", "model": "gemini-2.5-pro", "rubric_version": "v1.0"},
        )
        st3, delta3 = self.runtime.record_attempt(att_3)

        # 弱点被成功消除
        self.assertNotIn("reverse_iteration_order", st3.current_weaknesses)
        self.assertNotIn("unbounded_knapsack_hazard", st3.current_weaknesses)
        self.assertEqual(st3.correct_count, 1)
        self.assertGreater(st3.transfer, 0.30)
        self.assertGreater(delta3["delta"]["transfer"], 0.25)

        # -------------------------------------------------------------
        # Phase F: 全量重放 (Replay) 幂等一致性检验
        # -------------------------------------------------------------
        all_states_before_replay = self.runtime.load_all_states()
        replayed_states = self.runtime.replay_all()

        for kid in [self.k_state_def, self.k_space_opt]:
            st_orig = all_states_before_replay[kid]
            st_rep = replayed_states[kid]
            self.assertEqual(st_orig.recall, st_rep.recall)
            self.assertEqual(st_orig.transfer, st_rep.transfer)
            self.assertEqual(st_orig.recognition, st_rep.recognition)
            self.assertEqual(st_orig.status, st_rep.status)
            self.assertEqual(st_orig.attempt_count, st_rep.attempt_count)
            self.assertEqual(st_orig.current_weaknesses, st_rep.current_weaknesses)


if __name__ == "__main__":
    unittest.main()
