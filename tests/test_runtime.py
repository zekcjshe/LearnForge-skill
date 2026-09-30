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

        # CLI: replay
        ret = cli_main(["--vault", str(self.vault_path), "replay"])
        self.assertEqual(ret, 0)


if __name__ == "__main__":
    unittest.main()
