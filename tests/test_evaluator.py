#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Phase 1.2: Assessment Adapter & Validator 单元测试

验证：
  1. AssessmentValidator 刚性边界（拦截 1.37、负数、非法维度、评语矛盾）
  2. AssessmentAdapter 提示词装配
  3. LLM JSON 剥离解析（支持带有 markdown code fence 的输出）
  4. 真实/Mock LLM 评估闭环：用户自然语言回答 -> Mock LLM -> Validator -> Assessment
"""

import json
import unittest

from core.entities import Question
from core.evaluator import AssessmentAdapter, AssessmentValidationError, AssessmentValidator


class TestEvaluator(unittest.TestCase):
    def setUp(self):
        self.question = Question(
            question_id="knapsack.q02",
            knowledge_id="lf.algo.dp.knapsack_01.space_optimization",
            dimension="transfer",
            question_type="scenario",
            prompt="一维空间优化中内层循环为什么必须倒序遍历？如果正序会发生什么？",
            rubric="必须指出正序更新会导致同一物品被重复放入，退化为完全背包。",
            expected_points=["完全背包", "同一物品被重复放入", "使用本轮新值"],
        )

    def test_validator_valid_assessment(self):
        valid_dict = {
            "result": "partial",
            "score": 0.55,
            "dimension": "transfer",
            "missing": ["完全背包"],
            "diagnosis": "答出了重复放入，但未指出这等价于完全背包",
            "misconceptions": [],
        }
        validated = AssessmentValidator.validate_dict(valid_dict)
        self.assertEqual(validated["score"], 0.55)
        self.assertEqual(validated["result"], "partial")

    def test_validator_reject_score_out_of_bounds(self):
        # 拦截 1.37
        with self.assertRaises(AssessmentValidationError) as ctx:
            AssessmentValidator.validate_dict({
                "result": "correct",
                "score": 1.37,
                "dimension": "recall",
                "diagnosis": "too good",
            })
        self.assertIn("score 必须在 [0.0, 1.0] 区间内", str(ctx.exception))

        # 拦截负数
        with self.assertRaises(AssessmentValidationError) as ctx:
            AssessmentValidator.validate_dict({
                "result": "wrong",
                "score": -0.2,
                "dimension": "recall",
                "diagnosis": "negative",
            })
        self.assertIn("score 必须在 [0.0, 1.0] 区间内", str(ctx.exception))

    def test_validator_reject_invalid_dimension(self):
        with self.assertRaises(AssessmentValidationError) as ctx:
            AssessmentValidator.validate_dict({
                "result": "correct",
                "score": 1.0,
                "dimension": "whatever_dimension",
                "diagnosis": "invalid dim",
            })
        self.assertIn("非法 dimension", str(ctx.exception))

    def test_validator_reject_conflicting_result_and_score(self):
        # 得分 0.95 却判定为 wrong
        with self.assertRaises(AssessmentValidationError) as ctx:
            AssessmentValidator.validate_dict({
                "result": "wrong",
                "score": 0.95,
                "dimension": "transfer",
                "diagnosis": "contradiction",
            })
        self.assertIn("严重语义冲突", str(ctx.exception))

    def test_adapter_json_parsing_with_markdown_fences(self):
        raw_llm_markdown = """这里是模型的思考链……
```json
{
  "result": "correct",
  "score": 0.95,
  "dimension": "transfer",
  "missing": [],
  "diagnosis": "回答非常清晰透彻",
  "misconceptions": []
}
```
以上是我的评分。"""
        parsed = AssessmentAdapter.parse_llm_json(raw_llm_markdown)
        self.assertEqual(parsed["score"], 0.95)
        self.assertEqual(parsed["result"], "correct")

    def test_adapter_end_to_end_with_mock_llm(self):
        """模拟真实的 LLM 评判链路：用户自然语言 -> LLM -> Validator -> Assessment。"""
        user_answer = "正序的话前面刚算出来的新值会污染后面的计算，导致一个物品被放了多次，就变成完全背包了。"

        def mock_llm_service(prompt: str) -> str:
            # 模拟 LLM 依据 Prompt 中的用户回答和期望采分点进行诊断
            self.assertIn("一维空间优化", prompt)
            self.assertIn(user_answer, prompt)
            return json.dumps({
                "result": "correct",
                "score": 1.0,
                "dimension": "transfer",
                "missing": [],
                "diagnosis": "准确识别了状态污染、多次放入以及向完全背包的退化机制",
                "misconceptions": [],
            })

        assess = AssessmentAdapter.evaluate(
            question=self.question,
            user_answer=user_answer,
            llm_caller=mock_llm_service,
        )

        self.assertEqual(assess.result, "correct")
        self.assertEqual(assess.score, 1.0)
        self.assertEqual(assess.dimension, "transfer")
        self.assertIn("退化机制", assess.diagnosis)

    def test_adapter_offline_heuristic_fallback(self):
        """测试离线/无网络时的启发式采分点匹配 fallback。"""
        user_answer = "如果正序，会导致同一物品被重复放入，变成完全背包。"
        assess = AssessmentAdapter.evaluate(
            question=self.question,
            user_answer=user_answer,
            llm_caller=None,  # 离线模式
        )
        self.assertGreaterEqual(assess.score, 0.6)
        self.assertEqual(assess.dimension, "transfer")

    def test_validator_reject_nan_score(self):
        with self.assertRaises(AssessmentValidationError) as ctx:
            AssessmentValidator.validate_dict({
                "result": "correct",
                "score": float("nan"),
                "dimension": "recall",
                "diagnosis": "nan test",
            })
        self.assertIn("有限数值", str(ctx.exception))

    def test_validator_reject_inf_score(self):
        with self.assertRaises(AssessmentValidationError) as ctx:
            AssessmentValidator.validate_dict({
                "result": "correct",
                "score": float("inf"),
                "dimension": "recall",
                "diagnosis": "inf test",
            })
        self.assertIn("有限数值", str(ctx.exception))

    def test_adapter_enforces_question_dimension(self):
        """核心断言：即使 LLM 输出错误的 dimension，Assessment 必须强制继承 Question.dimension。"""
        # question.dimension == "transfer"
        def mock_confused_llm(prompt: str) -> str:
            return json.dumps({
                "result": "correct",
                "score": 1.0,
                "dimension": "recall",  # 模型混淆，返回了 recall
                "missing": [],
                "diagnosis": "ok",
                "misconceptions": [],
            })

        assess = AssessmentAdapter.evaluate(
            question=self.question,
            user_answer="any answer",
            llm_caller=mock_confused_llm,
        )
        # 必须被强制覆盖为 question.dimension ("transfer")
        self.assertEqual(assess.dimension, "transfer")


if __name__ == "__main__":
    unittest.main()
