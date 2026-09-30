#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Golden Demo 端到端全流程验证：0-1 背包问题 (0-1 Knapsack)

严格闭环验证 Phase 1.4 Agent <-> Runtime Assessment Contract:
  1. 当前宿主 Agent 执行 session start 获取 Learner Context
  2. Agent 依据 Context 生成 Question
  3. 用户提交自然语言答案
  4. Agent 进行认知诊断，输出符合 Contract 的 Assessment JSON
  5. Runtime.submit_assessment 原子单步完成校验、维度继承、写入 Attempt 与 BKT 状态推进
  6. 验证 current_weaknesses 严格只收纳标签 ID，绝无自然语言 diagnosis 污染
  7. 第二天开启新 Session 验证上下文继承与弱点靶向
  8. 补缺成功后弱点标签消除，全量 replay 保证 100% 确定性幂等
"""

import json
import tempfile
import unittest
from pathlib import Path

from core.entities import Attempt, KnowledgeItem, Question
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
        # Phase A: Session 1 启动与初始上下文检查 (session start)
        # -------------------------------------------------------------
        sess_1 = self.runtime.start_session(self.topic_id)
        session_id_1 = sess_1["session_id"]
        ctx_session_1 = sess_1["context"]

        self.assertEqual(ctx_session_1["target_topic"], self.topic_id)
        self.assertEqual(ctx_session_1["overall_status"], "UNSEEN")
        self.assertEqual(len(ctx_session_1["unseen"]), 3)
        self.assertEqual(ctx_session_1["known"], [])
        self.assertEqual(ctx_session_1["gaps"], [])
        self.assertIn("next_action", sess_1)

        # -------------------------------------------------------------
        # Phase B: 用户回答第一题 (状态定义) -> Agent 评估 -> submit_assessment
        # -------------------------------------------------------------
        q1 = Question(
            question_id="knapsack.q01",
            knowledge_id=self.k_state_def,
            dimension="recall",
            question_type="concept",
            prompt="请写出 0-1 背包 dp[i][j] 的状态定义与物理意义。",
            expected_points=["前 i 个物品", "容量为 j", "最大价值"],
        )
        user_answer_1 = "dp[i][j] 表示只考虑前 i 个物品，背包容量为 j 时的最大总价值。"

        # 当前 Agent 执行认知诊断，产出 Assessment 契约数据
        agent_assessment_1 = {
            "result": "correct",
            "score": 1.0,
            "dimension": "recall",
            "missing": [],
            "diagnosis": "精准给出状态定义与容量约束限制",
            "misconceptions": [],
        }

        # Agent 调用 Runtime 原子接口
        res_1 = self.runtime.submit_assessment(
            session_id=session_id_1,
            question=q1,
            user_answer=user_answer_1,
            assessment=agent_assessment_1,
        )

        st1 = res_1["effective_state"]
        delta1 = res_1["delta"]
        self.assertEqual(st1["attempt_count"], 1)
        self.assertGreater(st1["recall"], 0.40)
        self.assertEqual(delta1["status_after"], "LEARNING")

        # -------------------------------------------------------------
        # Phase C: 用户回答第二题 (一维空间压缩陷阱) -> 答错 / 暴露盲区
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

        # Agent 进行诊断：即便 Agent 笔误返回了其他维度，Runtime 必须强制继承 q2.dimension ("transfer")
        agent_assessment_2 = {
            "result": "wrong",
            "score": 0.0,
            "dimension": "recall",  # Agent 笔误，Runtime 会强制矫正为 transfer
            "missing": ["reverse_iteration_order", "unbounded_knapsack_hazard"],
            "diagnosis": "误以为正序可行，未意识到同一物品会被多次计算从而退化为完全背包",
            "misconceptions": ["正序与二维等价错觉"],
        }

        res_2 = self.runtime.submit_assessment(
            session_id=session_id_1,
            question=q2,
            user_answer=user_answer_2,
            assessment=agent_assessment_2,
        )

        st2 = res_2["effective_state"]
        self.assertEqual(st2["attempt_count"], 1)
        self.assertEqual(st2["correct_count"], 0)
        self.assertEqual(res_2["dimension"], "transfer")  # 验证强制继承成功

        # 核心防污染断言：current_weaknesses 严格只收纳标签 ID，绝无 diagnosis 句子
        self.assertIn("reverse_iteration_order", st2["current_weaknesses"])
        self.assertIn("unbounded_knapsack_hazard", st2["current_weaknesses"])
        self.assertIn("正序与二维等价错觉", st2["current_weaknesses"])
        self.assertNotIn("误以为正序可行，未意识到同一物品会被多次计算从而退化为完全背包", st2["current_weaknesses"])

        # -------------------------------------------------------------
        # Phase D: 第二天开启新 Session (Session 2) —— 状态注水与靶向验证
        # -------------------------------------------------------------
        sess_2 = self.runtime.start_session(self.topic_id)
        ctx_session_2 = sess_2["context"]

        self.assertEqual(ctx_session_2["overall_status"], "LEARNING")
        self.assertIn("reverse_iteration_order", ctx_session_2["current_weaknesses"])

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
        # 验证 Session 自动给出了靶向重点
        self.assertEqual(sess_2["recommended_focus"], self.k_space_opt)

        # -------------------------------------------------------------
        # Phase E: 靶向提问与补缺 —— 用户针对弱点再次作答 -> 攻克并清除标签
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

        agent_assessment_3 = {
            "result": "correct",
            "score": 1.0,
            "missing": ["reverse_iteration_order", "unbounded_knapsack_hazard"],
            "diagnosis": "完全透彻理解一维数组旧值保护与完全背包退化机理",
            "misconceptions": ["正序与二维等价错觉"],
        }

        res_3 = self.runtime.submit_assessment(
            session_id=sess_2["session_id"],
            question=q3,
            user_answer=user_answer_3,
            assessment=agent_assessment_3,
        )

        st3 = res_3["effective_state"]
        delta3 = res_3["delta"]

        # 弱点标签被彻底、干净地消除
        self.assertNotIn("reverse_iteration_order", st3["current_weaknesses"])
        self.assertNotIn("unbounded_knapsack_hazard", st3["current_weaknesses"])
        self.assertNotIn("正序与二维等价错觉", st3["current_weaknesses"])
        self.assertEqual(st3["correct_count"], 1)
        self.assertGreater(st3["transfer"], 0.30)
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
