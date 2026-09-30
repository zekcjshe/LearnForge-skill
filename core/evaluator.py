#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
LearnForge 评估器数据契约与校验器 (Assessment Contract & Validator)

架构定位 (Phase 1.4: Agent <-> Runtime Assessment Contract)：
  - 当前宿主 Agent / 大模型本身就是认知引擎 (Tutor / Reasoner / Evaluator)
  - LearnForge Runtime 不负责也不需要通过 SDK/API 调用外部大模型
  - 本模块负责定义 Assessment 数据契约、解析 Agent 输出并执行严格刚性校验：
    1. Schema 校验 (必须包含 result, score, missing, diagnosis, misconceptions)
    2. 数值有限性保护 (math.isfinite，刚性拦截 NaN, +Inf, -Inf, 越界值)
    3. 维度客观继承 (强制 Assessment.dimension 继承 Question.dimension)
    4. 语义逻辑一致性 (拦截高分标 wrong 或零分标 correct)
"""

from __future__ import annotations

import json
import math
import re
from typing import Any, Callable, Dict, List, Optional, Union

from core.entities import Assessment, Question


class AssessmentValidationError(ValueError):
    """评估契约校验不合规异常。"""
    pass


class AssessmentValidator:
    """对 Agent 产出的 Assessment 执行严格 Schema 与业务逻辑校验。"""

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

        # 3. 维度检查与继承（考什么维度属于客观试题属性，强制继承 Question.dimension）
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
    def validate(cls, assessment: Assessment, expected_dimension: Optional[str] = None) -> Assessment:
        validated_dict = cls.validate_dict(assessment.to_dict(), expected_dimension=expected_dimension)
        return Assessment.from_dict(validated_dict)


class AssessmentAdapter:
    """Agent 与 Runtime 之间的评估协议适配器。"""

    # 供 Agent 执行认知诊断时的标准提示词模板
    EVALUATION_RUBRIC_GUIDELINES = """你作为当前认知评估器，请对比试题要求与学习者回答，评估其掌握情况。
输出必须是且仅是一个合规的纯 JSON 对象：
{
  "result": "correct" | "partial" | "wrong",
  "score": 0.0 到 1.0 之间的有限浮点数,
  "missing": ["未掌握的考点标签ID"],
  "misconceptions": ["暴露的误区标签ID"],
  "diagnosis": "对回答的扼要自然语言诊断说明"
}"""

    @classmethod
    def parse_llm_json(cls, raw_output: str) -> Dict[str, Any]:
        """向后兼容别名：解析可能带 markdown 代码块的 JSON 文本。"""
        return cls.parse_assessment_input(raw_output)

    @classmethod
    def build_prompt(cls, question: Question, user_answer: str) -> str:
        """向后兼容辅助方法：组装标准评估提示词。"""
        expected = "\n".join(f"- {p}" for p in question.expected_points) if question.expected_points else "无特定列表，依据通用标准"
        return f"""{cls.EVALUATION_RUBRIC_GUIDELINES}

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
    def evaluate(
        cls,
        question: Question,
        user_answer: str,
        llm_caller: Optional[Callable[[str], str]] = None,
    ) -> Assessment:
        """向后兼容的评估入口：支持传入 mock/callable 或离线启发式执行。"""
        if llm_caller is not None:
            prompt = cls.build_prompt(question, user_answer)
            raw_response = llm_caller(prompt)
            data = cls.parse_assessment_input(raw_response)
            data["dimension"] = question.dimension
            validated_data = AssessmentValidator.validate_dict(data, expected_dimension=question.dimension)
            return Assessment.from_dict(validated_data)
        return cls.offline_heuristic_evaluate(question, user_answer)

    @classmethod
    def parse_assessment_input(cls, raw_input: Union[str, Dict[str, Any], Assessment]) -> Dict[str, Any]:
        """将 Agent 传入的字符串、字典或对象解析为标准字典。"""
        if isinstance(raw_input, Assessment):
            return raw_input.to_dict()
        if isinstance(raw_input, dict):
            return dict(raw_input)
        if isinstance(raw_input, str):
            text = raw_input.strip()
            # 剥离可能存在的 markdown ```json 围栏
            m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
            if m:
                json_str = m.group(1)
            else:
                m2 = re.search(r"(\{.*\})", text, re.DOTALL)
                json_str = m2.group(1) if m2 else text

            try:
                return json.loads(json_str)
            except Exception as e:
                raise AssessmentValidationError(f"无法解析 Agent 传入的 Assessment JSON: {e}\n原文: {text[:200]}")
        raise AssessmentValidationError(f"不受支持的 Assessment 输入类型: {type(raw_input)}")

    @classmethod
    def process_agent_assessment(
        cls,
        question: Question,
        raw_assessment: Union[str, Dict[str, Any], Assessment],
    ) -> Assessment:
        """
        核心契约处理：
          Agent Assessment -> Parse -> Force question.dimension -> AssessmentValidator -> Assessment Object
        """
        data = cls.parse_assessment_input(raw_assessment)
        # 核心铁律：客观维度强制绑定 Question.dimension
        data["dimension"] = question.dimension
        validated_data = AssessmentValidator.validate_dict(data, expected_dimension=question.dimension)
        return Assessment.from_dict(validated_data)

    @classmethod
    def offline_heuristic_evaluate(cls, question: Question, user_answer: str) -> Assessment:
        """用于离线环境或测试基准的规则启发式判卷。"""
        ua_lower = user_answer.lower()
        if not user_answer.strip():
            data = {
                "result": "wrong",
                "score": 0.0,
                "dimension": question.dimension,
                "missing": question.expected_points,
                "diagnosis": "用户未提供实质回答",
                "misconceptions": [],
            }
        else:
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

            data = {
                "result": result,
                "score": round(score, 4),
                "dimension": question.dimension,
                "missing": missing_points,
                "diagnosis": f"覆盖了 {len(matched_points)}/{len(question.expected_points)} 个期望采分点",
                "misconceptions": [],
            }

        validated = AssessmentValidator.validate_dict(data, expected_dimension=question.dimension)
        return Assessment.from_dict(validated)
