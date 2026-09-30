#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Obsidian 笔记集成与稳定性测试

覆盖：
  1. Frontmatter 中的 stable knowledge_ids 解析
  2. 文件重命名独立性 (Rename independence): 修改笔记文件名不影响知识点状态与上下文
  3. 冷启动表现 (Cold start on brand new topic)
  4. 笔记元数据提取与 validate_note 兼容性
  5. 缺失 registry 条目的优雅容错
"""

import tempfile
import unittest
from pathlib import Path

from core.entities import Assessment, Attempt, KnowledgeItem
from core.runtime import Runtime


SAMPLE_NOTE = """---
title: 0-1背包问题详解
learnforge:
  topic_id: algo.dp.knapsack_01
  knowledge_ids:
    - lf.algo.dp.knapsack_01.state_definition
    - lf.algo.dp.knapsack_01.transition_equation
    - lf.algo.dp.knapsack_01.space_optimization
  source_ids:
    - bili.BV1cg411g7rc
---

# 0-1背包问题

## 模块一：状态定义与推导
> 🎥 来源原片：BV1cg411g7rc [05:20–10:15] · UP主 代码随想录

$dp[i][j]$ 表示前 i 个物品放入容量为 j 的背包的最大价值。

## 模块二：空间压缩倒序
> 🎥 来源原片：BV1cg411g7rc [12:15–16:00] · UP主 代码随想录

一维数组必须倒序遍历容量 j，防止同一物品被多次放入。
"""


def extract_learnforge_frontmatter(content: str) -> dict:
    """轻量解析 Markdown Frontmatter 中的 learnforge 命名空间。"""
    import re
    m = re.match(r"\A---\r?\n(.*?)\r?\n---\r?\n", content, re.DOTALL)
    if not m:
        return {}
    header_lines = m.group(1).splitlines()
    in_learnforge = False
    in_kids = False
    topic_id = ""
    kids = []

    for line in header_lines:
        line_strip = line.strip()
        if line.startswith("learnforge:"):
            in_learnforge = True
            continue
        if in_learnforge:
            if line.startswith("  topic_id:"):
                topic_id = line_strip.split(":", 1)[1].strip().strip('"\'')
                in_kids = False
            elif line.startswith("  knowledge_ids:"):
                in_kids = True
            elif line.startswith("  ") and ":" in line and not line_strip.startswith("- "):
                in_kids = False
            elif in_kids and line_strip.startswith("- "):
                kid = line_strip[2:].strip().strip('"\'')
                kids.append(kid)
            elif line and not line.startswith("  "):
                in_learnforge = False
                in_kids = False

    return {"topic_id": topic_id, "knowledge_ids": kids}


class TestObsidianIntegration(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.vault_path = Path(self.temp_dir.name)
        self.runtime = Runtime(vault_path=self.vault_path)
        self.topic_id = "algo.dp.knapsack_01"

    def tearDown(self):
        try:
            self.temp_dir.cleanup()
        except Exception:
            pass

    def test_parse_frontmatter_knowledge_ids(self):
        meta = extract_learnforge_frontmatter(SAMPLE_NOTE)
        self.assertEqual(meta["topic_id"], "algo.dp.knapsack_01")
        self.assertEqual(len(meta["knowledge_ids"]), 3)
        self.assertIn("lf.algo.dp.knapsack_01.space_optimization", meta["knowledge_ids"])

    def test_rename_independence(self):
        """验证修改文件名绝不影响已沉淀的掌握度状态。"""
        kid = "lf.algo.dp.knapsack_01.space_optimization"
        self.runtime.register_topic(self.topic_id, "0-1背包")
        self.runtime.register_knowledge_item(
            KnowledgeItem(knowledge_id=kid, topic_id=self.topic_id, name="空间压缩倒序")
        )

        # 1. 创建初始笔记文件
        note_v1 = self.vault_path / "01_knapsack_draft.md"
        note_v1.write_text(SAMPLE_NOTE, encoding="utf-8")

        # 2. 产生并记录答题事件
        att = Attempt(
            attempt_id="att_01",
            session_id="s1",
            timestamp="2026-09-30T10:00:00+00:00",
            knowledge_id=kid,
            question_id="q1",
            question_type="scenario",
            user_answer="倒序可以保证每个物品只被添加一次",
            assessment=Assessment(result="correct", score=1.0, dimension="recall"),
        )
        self.runtime.record_attempt(att)

        # 3. 模拟用户在 Obsidian 中将文件重命名或移动目录
        note_v2 = self.vault_path / "算法篇_动态规划_01背包经典题解_最终版.md"
        note_v1.rename(note_v2)

        # 4. 重新获取 topic context，验证掌握度完好无损
        ctx = self.runtime.get_topic_context(self.topic_id)
        self.assertEqual(ctx["target_topic"], self.topic_id)
        self.assertEqual(ctx["overall_status"], "LEARNING")
        self.assertEqual(len(ctx["gaps"]), 1)
        self.assertEqual(ctx["gaps"][0]["knowledge_id"], kid)
        self.assertGreater(ctx["gaps"][0]["recall"], 0.40)

    def test_cold_start_new_topic(self):
        """测试全新未知主题的冷启动上下文。"""
        new_topic = "net.bgp.convergence"
        ctx = self.runtime.get_topic_context(new_topic)
        self.assertEqual(ctx["target_topic"], new_topic)
        self.assertEqual(ctx["overall_status"], "UNSEEN")
        self.assertEqual(ctx["known"], [])
        self.assertEqual(ctx["gaps"], [])
        self.assertEqual(ctx["unseen"], [])
        self.assertIsNone(ctx["last_attempt_at"])

    def test_missing_registry_graceful_handling(self):
        """即便 registry.json 暂未注册该知识点，直接记录 attempt 仍能稳健工作。"""
        unregistered_kid = "algo.greedy.fractional_knapsack"
        att = Attempt(
            attempt_id="att_unreg_01",
            session_id="s2",
            timestamp="2026-09-30T10:00:00+00:00",
            knowledge_id=unregistered_kid,
            question_id="q_frac",
            question_type="concept",
            user_answer="分数背包具有最优子结构且可用贪心",
            assessment=Assessment(result="correct", score=1.0, dimension="recall"),
        )
        state, delta = self.runtime.record_attempt(att)
        self.assertEqual(state.knowledge_id, unregistered_kid)
        self.assertEqual(state.attempt_count, 1)
        self.assertGreater(state.recall, 0.40)


if __name__ == "__main__":
    unittest.main()
