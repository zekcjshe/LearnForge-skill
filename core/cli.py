#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
LearnForge CLI 交互入口

支持：
  learnforge context <topic>       # 提取 Agent 最小学习者上下文
  learnforge record <file_or_json> # 记录一次作答并触发 StateEngine 更新
  learnforge state [topic]         # 查看当前知识掌握度快照
  learnforge replay                # 从 attempts.jsonl 重放重建 state.json 与 runtime.db
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Optional

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

from core.entities import Attempt
from core.runtime import Runtime


def cmd_context(args: argparse.Namespace, runtime: Runtime) -> int:
    ctx = runtime.get_topic_context(args.topic)
    print(json.dumps(ctx, ensure_ascii=False, indent=2))
    return 0


def cmd_record(args: argparse.Namespace, runtime: Runtime) -> int:
    input_str = args.attempt_data
    if Path(input_str).exists():
        raw_text = Path(input_str).read_text(encoding="utf-8")
    else:
        raw_text = input_str

    try:
        data = json.loads(raw_text)
        attempt = Attempt.from_dict(data)
    except Exception as e:
        print(f"[ERROR] 解析 Attempt 数据失败: {e}", file=sys.stderr)
        return 1

    new_state, delta = runtime.record_attempt(attempt)
    print(json.dumps({
        "status": "success",
        "attempt_id": attempt.attempt_id,
        "knowledge_id": attempt.knowledge_id,
        "delta": delta,
    }, ensure_ascii=False, indent=2))
    return 0


def cmd_state(args: argparse.Namespace, runtime: Runtime) -> int:
    all_states = runtime.load_all_states()
    reg = runtime.load_registry()

    target_topic = args.topic
    if target_topic:
        all_kitems = reg.get("knowledge_items", {})
        topic_kids = {
            kid for kid, item in all_kitems.items()
            if item.get("topic_id") == target_topic
        }
        filtered_states = {k: v for k, v in all_states.items() if k in topic_kids}
    else:
        filtered_states = all_states

    if args.json:
        print(json.dumps({k: v.to_dict() for k, v in filtered_states.items()}, ensure_ascii=False, indent=2))
        return 0

    print(f"\n{'='*75}")
    print(f" LearnForge Learner State Snapshot ({len(filtered_states)} items)")
    print(f"{'='*75}")
    header = f"{'Knowledge ID':<35} | {'Recog':<6} | {'Recall':<6} | {'Trsf':<6} | {'Status':<9} | {'Att'}"
    print(header)
    print("-" * 75)
    for kid, st in sorted(filtered_states.items()):
        print(f"{kid:<35} | {st.recognition:<6.2f} | {st.recall:<6.2f} | {st.transfer:<6.2f} | {st.status:<9} | {st.attempt_count}")
    print("-" * 75 + "\n")
    return 0


def cmd_replay(args: argparse.Namespace, runtime: Runtime) -> int:
    rebuilt = runtime.replay_all()
    print(f"[OK] 成功从 attempts.jsonl 重建 {len(rebuilt)} 项知识掌握度状态与 runtime.db 索引。")
    return 0


def cmd_evaluate(args: argparse.Namespace, runtime: Runtime) -> int:
    from core.entities import Question
    from core.evaluator import AssessmentAdapter

    q_input = args.question
    if Path(q_input).exists():
        q_raw = Path(q_input).read_text(encoding="utf-8")
    else:
        q_raw = q_input

    try:
        q_dict = json.loads(q_raw)
        question = Question.from_dict(q_dict)
    except Exception as e:
        print(f"[ERROR] 解析 Question 失败: {e}", file=sys.stderr)
        return 1

    assess = AssessmentAdapter.evaluate(question, args.answer)
    print(json.dumps(assess.to_dict(), ensure_ascii=False, indent=2))
    return 0


def cmd_session_start(args: argparse.Namespace, runtime: Runtime) -> int:
    session_info = runtime.start_session(args.topic)
    print(json.dumps(session_info, ensure_ascii=False, indent=2))
    return 0


def cmd_session_submit(args: argparse.Namespace, runtime: Runtime) -> int:
    from core.entities import Question
    from core.evaluator import AssessmentAdapter

    q_input = args.question
    if Path(q_input).exists():
        q_raw = Path(q_input).read_text(encoding="utf-8")
    else:
        q_raw = q_input

    try:
        q_dict = json.loads(q_raw)
        question = Question.from_dict(q_dict)
    except Exception as e:
        print(f"[ERROR] 解析 Question 失败: {e}", file=sys.stderr)
        return 1

    assess_input = getattr(args, "assessment", None)
    if assess_input:
        if Path(assess_input).exists():
            assess_raw = Path(assess_input).read_text(encoding="utf-8")
        else:
            assess_raw = assess_input
    else:
        assess_raw = None

    try:
        result = runtime.submit_assessment(
            session_id=args.session,
            question=question,
            user_answer=args.answer,
            assessment=assess_raw if assess_raw else AssessmentAdapter.offline_heuristic_evaluate(question, args.answer),
        )
    except Exception as e:
        print(f"[ERROR] 提交 Assessment 失败: {e}", file=sys.stderr)
        return 1

    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="learnforge",
        description="LearnForge Learning Runtime CLI",
    )
    parser.add_argument("--vault", default=None, help="Obsidian Vault 路径 (可选，优先于默认配置)")

    subparsers = parser.add_subparsers(dest="command", required=True)

    # context
    p_context = subparsers.add_parser("context", help="提取针对指定 topic 的 Agent 最小注水上下文")
    p_context.add_argument("topic", help="目标主题 ID (如: algo.dp.knapsack_01)")
    p_context.set_defaults(func=cmd_context)

    # record
    p_record = subparsers.add_parser("record", help="记录一次不可变作答事件并更新状态快照")
    p_record.add_argument("attempt_data", help="JSON 字符串或包含 Attempt 的文件路径")
    p_record.set_defaults(func=cmd_record)

    # state
    p_state = subparsers.add_parser("state", help="查询当前知识掌握度快照")
    p_state.add_argument("topic", nargs="?", default=None, help="可选主题 ID 过滤")
    p_state.add_argument("--json", action="store_true", help="输出完整 JSON")
    p_state.set_defaults(func=cmd_state)

    # replay
    p_replay = subparsers.add_parser("replay", help="从 attempts.jsonl 全量重放重建状态快照")
    p_replay.set_defaults(func=cmd_replay)

    # evaluate
    p_eval = subparsers.add_parser("evaluate", help="对用户自然语言回答执行离线启发式判卷并输出校验后的 Assessment")
    p_eval.add_argument("--question", required=True, help="试题 JSON 或试题定义文件")
    p_eval.add_argument("--answer", required=True, help="用户自然语言回答文本")
    p_eval.set_defaults(func=cmd_evaluate)

    # session (Phase 1.3/1.4 原子闭环: Agent 评估 -> Runtime 校验与状态更新)
    p_sess = subparsers.add_parser("session", help="原子学习会话管理 (start / submit / record)")
    sess_subs = p_sess.add_subparsers(dest="subcommand", required=True)

    p_s_start = sess_subs.add_parser("start", help="启动学习 Session 并获取初始上下文与行动指引")
    p_s_start.add_argument("topic", help="目标主题 ID")
    p_s_start.set_defaults(func=cmd_session_start)

    p_s_submit = sess_subs.add_parser("submit", help="原子提交 Agent 评估结果并自动完成 校验->落盘->状态更新")
    p_s_submit.add_argument("--session", required=True, help="会话 ID (从 session start 获取)")
    p_s_submit.add_argument("--question", required=True, help="试题 JSON 或文件路径")
    p_s_submit.add_argument("--answer", required=True, help="用户自然语言回答")
    p_s_submit.add_argument("--assessment", required=False, default=None, help="Agent 评估结果 JSON 或文件路径")
    p_s_submit.set_defaults(func=cmd_session_submit)

    p_s_answer = sess_subs.add_parser("answer", help="submit 别名")
    p_s_answer.add_argument("--session", required=True, help="会话 ID (从 session start 获取)")
    p_s_answer.add_argument("--question", required=True, help="试题 JSON 或文件路径")
    p_s_answer.add_argument("--answer", required=True, help="用户自然语言回答")
    p_s_answer.add_argument("--assessment", required=False, default=None, help="Agent 评估结果 JSON 或文件路径")
    p_s_answer.set_defaults(func=cmd_session_submit)

    parsed = parser.parse_args(argv)
    runtime = Runtime(vault_path=parsed.vault)
    return parsed.func(parsed, runtime)


if __name__ == "__main__":
    sys.exit(main())
