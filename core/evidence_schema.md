# 证据中间表示规范 (evidence_schema.md)

定义 LearnForge 客观证据库中的结构化切片格式 (Evidence IR)。

---

## 证据切片数据模型 (Evidence IR)

存储于 `_LearnForge/evidence/<topic_or_video_id>.json`：

```json
{
  "topic_id": "algo.dp.knapsack_01",
  "source_id": "bili.BV1cg411g7rc",
  "source_title": "动态规划之0-1背包问题精讲",
  "generated_at": "2026-09-30T11:00:00Z",
  "evidence_slices": [
    {
      "slice_id": "ev_01_space_reverse",
      "knowledge_id": "lf.algo.dp.knapsack_01.space_optimization",
      "timestamp_start": "12:15",
      "timestamp_end": "14:40",
      "content_type": "deduction_and_trap",
      "core_verbatim": "如果从前往后算，dp[j-w]已经是放过当前物品的值了，你再加一次就等于放了两次，所以必须倒着遍历！",
      "technical_points": [
        "一维状态压缩",
        "无后效性维护",
        "倒序循环避免重复选取"
      ],
      "speaker": "代码随想录"
    }
  ]
}
```

每个切片可直接被 `KnowledgeItem.evidence_refs` 与 `Attempt.evidence_refs` 链接引用，作为 AI 批改、追问和回溯的客观锚点。
