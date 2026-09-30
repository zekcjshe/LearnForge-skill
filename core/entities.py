#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
LearnForge 核心实体模型 (Core Entities)

严格区分：
1. Knowledge Universe（客观世界）：KnowledgeItem, Question, TopicRegistry
2. Learner State（主观世界）：Assessment, Attempt, LearnerState, LearningSession
"""

from __future__ import annotations

import datetime
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional


# =====================================================================
# 1. Knowledge Universe (客观知识实体)
# =====================================================================

@dataclass
class KnowledgeItem:
    """描述世界中有什么知识（与具体学习者无关）。"""
    knowledge_id: str
    topic_id: str
    name: str
    description: str = ""
    required_dimensions: List[str] = field(default_factory=lambda: ["recognition", "recall", "transfer"])
    prerequisites: List[str] = field(default_factory=list)
    evidence_refs: List[Dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "KnowledgeItem":
        return cls(
            knowledge_id=data["knowledge_id"],
            topic_id=data["topic_id"],
            name=data.get("name", data["knowledge_id"]),
            description=data.get("description", ""),
            required_dimensions=list(data.get("required_dimensions", ["recognition", "recall", "transfer"])),
            prerequisites=list(data.get("prerequisites", [])),
            evidence_refs=list(data.get("evidence_refs", [])),
        )


@dataclass
class Question:
    """评估试题定义（客观评估载体）。"""
    question_id: str
    knowledge_id: str
    dimension: str  # recognition | recall | transfer
    question_type: str  # concept | scenario | calculation | code_bug | derivation
    prompt: str
    rubric: str = ""
    expected_points: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Question":
        return cls(
            question_id=data["question_id"],
            knowledge_id=data["knowledge_id"],
            dimension=data.get("dimension", "recall"),
            question_type=data.get("question_type", "concept"),
            prompt=data["prompt"],
            rubric=data.get("rubric", ""),
            expected_points=list(data.get("expected_points", [])),
        )


# =====================================================================
# 2. Learner State & Interactions (学习者主观状态与答题记录)
# =====================================================================

@dataclass
class Assessment:
    """LLM / 判卷器输出的结构化评估结果（禁止直接修改 mastery 浮点数）。"""
    result: str  # correct | partial | wrong
    score: float  # 0.0 ~ 1.0
    dimension: str  # recognition | recall | transfer
    missing: List[str] = field(default_factory=list)
    diagnosis: str = ""
    misconceptions: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Assessment":
        return cls(
            result=str(data.get("result", "wrong")),
            score=float(data.get("score", 0.0)),
            dimension=str(data.get("dimension", "recall")),
            missing=list(data.get("missing", [])),
            diagnosis=str(data.get("diagnosis", "")),
            misconceptions=list(data.get("misconceptions", [])),
        )


@dataclass
class Attempt:
    """学习者对某题的一次具体作答事件（不可变，Append-only）。"""
    attempt_id: str
    session_id: str
    timestamp: str  # ISO 8601 UTC
    knowledge_id: str
    question_id: str
    question_type: str
    user_answer: str
    assessment: Assessment
    evaluator: Dict[str, Any] = field(default_factory=lambda: {"type": "llm", "model": "unknown", "rubric_version": "v1"})
    evidence_refs: List[Dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        res = asdict(self)
        res["assessment"] = self.assessment.to_dict()
        return res

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Attempt":
        raw_assess = data.get("assessment", {})
        if isinstance(raw_assess, dict):
            assess_obj = Assessment.from_dict(raw_assess)
        else:
            assess_obj = raw_assess
        return cls(
            attempt_id=data["attempt_id"],
            session_id=data.get("session_id", "sess_default"),
            timestamp=data.get("timestamp", datetime.datetime.now(datetime.timezone.utc).isoformat()),
            knowledge_id=data["knowledge_id"],
            question_id=data.get("question_id", "q_unknown"),
            question_type=data.get("question_type", "concept"),
            user_answer=data.get("user_answer", ""),
            assessment=assess_obj,
            evaluator=dict(data.get("evaluator", {"type": "llm", "model": "unknown", "rubric_version": "v1"})),
            evidence_refs=list(data.get("evidence_refs", [])),
        )


@dataclass
class LearnerState:
    """针对单个 KnowledgeItem 计算得到的当前掌握度快照。"""
    knowledge_id: str
    recognition: float = 0.10
    recall: float = 0.10
    transfer: float = 0.10
    attempt_count: int = 0
    correct_count: int = 0
    status: str = "UNSEEN"  # UNSEEN | LEARNING | STABLE
    last_attempt_at: Optional[str] = None
    current_weaknesses: List[str] = field(default_factory=list)
    passed_question_types: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "LearnerState":
        return cls(
            knowledge_id=data["knowledge_id"],
            recognition=float(data.get("recognition", 0.10)),
            recall=float(data.get("recall", 0.10)),
            transfer=float(data.get("transfer", 0.10)),
            attempt_count=int(data.get("attempt_count", 0)),
            correct_count=int(data.get("correct_count", 0)),
            status=str(data.get("status", "UNSEEN")),
            last_attempt_at=data.get("last_attempt_at"),
            current_weaknesses=list(data.get("current_weaknesses", [])),
            passed_question_types=list(data.get("passed_question_types", [])),
        )


@dataclass
class LearningSession:
    """学习会话聚合。"""
    session_id: str
    topic_id: str
    started_at: str
    ended_at: Optional[str] = None
    attempts: List[str] = field(default_factory=list)  # list of attempt_ids

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "LearningSession":
        return cls(
            session_id=data["session_id"],
            topic_id=data["topic_id"],
            started_at=data.get("started_at", datetime.datetime.now(datetime.timezone.utc).isoformat()),
            ended_at=data.get("ended_at"),
            attempts=list(data.get("attempts", [])),
        )
