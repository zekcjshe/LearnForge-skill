#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
LearnForge 评估器适配器与校验器 (Assessment Adapter & Validator)

职责边界：
  1. AssessmentValidator: 刚性校验 LLM 评估输出，杜绝越界分值 (如 1.37) 或非法维度
  2. AssessmentAdapter: 将客观试题 (Question) 与用户自然语言回答 (User Answer) 组装为 LLM 提示词，
     解析返回的 JSON，校验后转换为标准的 Assessment 对象。
"""

from __future__ import annotations

import json
import math
import re
from typing import Any, Callable, Dict, List, Optional

from core.entities import Assessment, Question


class AssessmentValidationError(ValueError):
    """评估输出不合规异常。"""
    pass


class AssessmentValidator:
    """对 LLM 产出的 Assessment 执行严格 Schema 与业务逻辑校验。"""

    ALLOWED_RESULTS = {"correct", "partial", "wrong"}
    ALLOWED_DIMENSIONS = {"recognition", "recall", "transfer"}

    @classmethod
    def validate_dict(cls, data: Dict[str, Any], expected_dimension: Optional[str] = None) -> Dict[str, Any]:
        if not isinstance(data, dict):
            raise AssessmentValidationError(f"Assessment 必须是 JSON 对象，实际收到: {type(data)}")

        # 1. 结果判定
        result = str(data.get("result", "")).lower()
        if result not in cls.ALLOWED_RESULTS:
            raise AssessmentValidationError(f"非法 result: '{result}'，必须为 {cls.ALLOWED_RESULTS}")

        # 2. 得分范围检查 (必须是有限数值 0.0 ~ 1.0，严禁 NaN / Infinity)
        try:
            score = float(data.get("score"))
        except (TypeError, ValueError):
            raise AssessmentValidationError(f"score 必须为有效浮点数，实际收到: {data.get('score')}")

        if not math.isfinite(score):
            raise AssessmentValidationError(f"score 必须为有限数值，严禁 NaN 或 Infinity，实际收到: {score}")

        if score < 0.0 or score > 1.0:
            raise AssessmentValidationError(f"score 必须在 [0.0, 1.0] 区间内，实际收到: {score}")

        # 3. 维度检查与继承（考什么维度属于客观试题属性，若指定则强制继承）
        if expected_dimension:
            dimension = expected_dimension.lower()
        else:
            dimension = str(data.get("dimension", "")).lower()

        if dimension not in cls.ALLOWED_DIMENSIONS:
            raise AssessmentValidationError(f"非法 dimension: '{dimension}'，必须为 {cls.ALLOWED_DIMENSIONS}")

        # 4. missing 与 misconceptions
        missing = data.get("missing", [])
        if not isinstance(missing, list):
            raise AssessmentValidationError(f"missing 必须为列表，实际收到: {type(missing)}")

        misconceptions = data.get("misconceptions", [])
        if not isinstance(misconceptions, list):
            raise AssessmentValidationError(f"misconceptions 必须为列表，实际收到: {type(misconceptions)}")

        # 5. diagnosis
        diagnosis = str(data.get("diagnosis", "")).strip()
        if not diagnosis:
            raise AssessmentValidationError("diagnosis 诊断说明不能为空")

        # 6. 一致性检查：高分不能判定为 wrong，极低分不能判定为 correct
        if score >= 0.85 and result == "wrong":
            raise AssessmentValidationError(f"得分 {score} 与结果 'wrong' 存在严重语义冲突")
        if score <= 0.15 and result == "correct":
            raise AssessmentValidationError(f"得分 {score} 与结果 'correct' 存在严重语义冲突")

        return {
            "result": result,
            "score": round(score, 4),
            "dimension": dimension,
            "missing": [str(m) for m in missing],
            "diagnosis": diagnosis,
            "misconceptions": [str(m) for m in misconceptions],
        }

    @classmethod
    def validate(cls, assessment: Assessment) -> Assessment:
        validated_dict = cls.validate_dict(assessment.to_dict())
        return Assessment.from_dict(validated_dict)


class AssessmentAdapter:
    """将自然语言交互转换为结构化 Assessment。"""

    SYSTEM_PROMPT = """你是一个严谨、客观的计算机与技术学习评估器。
你的职责是对比【题目要求】与【学习者回答】，评估掌握程度。
严禁给出模糊评语，必须输出且仅输出一个符合以下 JSON Schema 的纯 JSON 对象：
{
  "result": "correct" | "partial" | "wrong",
  "score": 0.0 到 1.0 之间的浮点数,
  "dimension": "recognition" | "recall" | "transfer",
  "missing": ["缺失的关键考点1", "缺失的关键考点2"],
  "diagnosis": "对回答中的理解缺陷或正确点的扼要诊断",
  "misconceptions": ["学习者暴露出的误区标签"]
}"""

    @classmethod
    def build_prompt(cls, question: Question, user_answer: str) -> str:
        expected = "\n".join(f"- {p}" for p in question.expected_points) if question.expected_points else "无特定列表，依据通用标准"
        return f"""{cls.SYSTEM_PROMPT}

【评估题目】
- 知识点ID: {question.knowledge_id}
- 考察维度: {question.dimension}
- 题型: {question.question_type}
- 题目描述: {question.prompt}
- 评分准则 (Rubric): {question.rubric or '准确覆盖核心机制并无逻辑漏洞'}
- 期望采分点:
{expected}

【学习者回答】
\"\"\"{user_answer}\"\"\"

请立即输出符合规范的评估 JSON："""

    @classmethod
    def parse_llm_json(cls, raw_output: str) -> Dict[str, Any]:
        """从 LLM 输出的文本中提取并解析 JSON。"""
        raw_output = raw_output.strip()
        # 尝试剥离 ```json ... ``` 代码块
        m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", raw_output, re.DOTALL)
        if m:
            json_str = m.group(1)
        else:
            m2 = re.search(r"(\{.*\})", raw_output, re.DOTALL)
            json_str = m2.group(1) if m2 else raw_output

        try:
            return json.loads(json_str)
        except Exception as e:
            raise AssessmentValidationError(f"无法解析 LLM 返回的 JSON: {e}\n原文: {raw_output[:200]}")

    @classmethod
    def evaluate(
        cls,
        question: Question,
        user_answer: str,
        llm_caller: Optional[Callable[[str], str]] = None,
    ) -> Assessment:
        """
        评估完整流水线：
          User Answer -> Build Prompt -> LLM Caller -> Parse JSON -> AssessmentValidator -> Assessment
        """
        if llm_caller is not None:
            prompt = cls.build_prompt(question, user_answer)
            raw_response = llm_caller(prompt)
            data = cls.parse_llm_json(raw_response)
        else:
            # 内置轻量启发式规则判卷（用于离线/单元测试模式）
            data = cls._heuristic_evaluate(question, user_answer)

        # 核心铁律：题目考察什么维度是客观事实，强制继承 Question.dimension，杜绝模型重新定义
        data["dimension"] = question.dimension
        validated_data = AssessmentValidator.validate_dict(data, expected_dimension=question.dimension)
        return Assessment.from_dict(validated_data)

    @classmethod
    def _heuristic_evaluate(cls, question: Question, user_answer: str) -> Dict[str, Any]:
        """离线备用启发式判卷。"""
        ua_lower = user_answer.lower()
        if not user_answer.strip():
            return {
                "result": "wrong",
                "score": 0.0,
                "dimension": question.dimension,
                "missing": question.expected_points,
                "diagnosis": "用户未提供实质回答",
                "misconceptions": [],
            }

        matched_points = [p for p in question.expected_points if p.lower() in ua_lower]
        missing_points = [p for p in question.expected_points if p.lower() not in ua_lower]

        if not question.expected_points:
            score = 1.0 if len(user_answer) > 10 else 0.5
        else:
            score = len(matched_points) / len(question.expected_points)

        if score >= 0.8:
            result = "correct"
        elif score >= 0.4:
            result = "partial"
        else:
            result = "wrong"

        return {
            "result": result,
            "score": round(score, 4),
            "dimension": question.dimension,
            "missing": missing_points,
            "diagnosis": f"覆盖了 {len(matched_points)}/{len(question.expected_points)} 个期望采分点",
            "misconceptions": [],
        }
