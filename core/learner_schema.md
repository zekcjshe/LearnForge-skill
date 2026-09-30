# LearnForge 学习者状态与运行时数据规范 (learner_schema.md)

本文档规范 LearnForge V1 的数据模型、持久化目录结构与状态更新算法边界。

---

## 一、核心架构边界：客观知识世界 vs 主观学习者状态

系统严格区分两个平行世界：

```text
┌──────────────────────────────────────────────┐
│       Knowledge Universe (客观知识世界)       │
│  - Markdown Note (人类可读知识载体)          │
│  - KnowledgeItem (原子知识点元数据)          │
│  - Source / Transcript / Evidence (信源与证据)│
│  - Question (客观测试题库)                   │
│  * 描述“世界中有什么知识”，与任何人学不学无关 *│
└──────────────────────────────────────────────┘
                       │
                       ▼ 评估交互产生 Attempt 事件流
┌──────────────────────────────────────────────┐
│         Learner State (主观学习者状态)        │
│  - Attempt (不可变答题交互事件流)             │
│  - Assessment (LLM 结构化诊断结果)           │
│  - LearnerState (BKT-lite 三维掌握度快照)    │
│  - Active Weakness / Misconceptions (盲区清单)│
│  * 描述“当前学习者掌握到了什么程度”          *│
└──────────────────────────────────────────────┘
```

---

## 二、持久化目录结构 (`_LearnForge/`)

在 Obsidian Vault 根目录下建立专用运行时目录：

```text
_LearnForge/
├── registry.json             # 客观世界：知识库、题目、证据清单
├── state.json                # 派生缓存：计算得到的最新掌握度快照 (Cache)
├── evidence/                 # 结构化证据切片
├── transcripts/              # 原始全量转录文本
├── runtime.db                # SQLite 运行时快速查询索引（可完全重建）
└── learner/
    └── attempts.jsonl        # 真实事实源：不可变交互事件流 (Append-only)
```

### 数据真实性原则 (Single Source of Truth)
- **唯一事实源**：`attempts.jsonl`（交互历史）与 `registry.json`（知识定义）。
- **派生缓存**：`state.json` 与 `runtime.db` 是投影快照。若损坏或丢失，系统支持通过 `learnforge replay` 从 `attempts.jsonl` **100% 确定性、幂等重放恢复**。

---

## 三、V1 核心实体 Schema

### 1. `KnowledgeItem` (客观知识点)
```json
{
  "knowledge_id": "lf.algo.dp.knapsack_01.space_optimization",
  "topic_id": "algo.dp.knapsack_01",
  "name": "0-1背包一维空间压缩倒序循环",
  "description": "说明为什么二维状态压缩到一维时，容量 j 必须从 V 倒序递减遍历至 w[i]",
  "required_dimensions": ["recognition", "recall", "transfer"],
  "prerequisites": ["lf.algo.dp.knapsack_01.transition_equation"],
  "evidence_refs": []
}
```

### 2. `Question` (测试题)
```json
{
  "question_id": "knapsack.q02",
  "knowledge_id": "lf.algo.dp.knapsack_01.space_optimization",
  "dimension": "transfer",
  "question_type": "scenario",
  "prompt": "如果将 0-1 背包内层容量循环改为正序 for j = w[i] to V，代码会发生什么逻辑蜕变？为什么？",
  "rubric": "必须指出正序更新会导致 dp[j-w[i]] 使用本轮已更新的值，即同一件物品被多次放入，蜕变成完全背包。",
  "expected_points": ["完全背包", "同一物品被重复放入", "使用本轮新值"]
}
```

### 3. `Assessment` (评估诊断 —— 禁止 LLM 直接修改 mastery)
```json
{
  "result": "partial",
  "score": 0.55,
  "dimension": "transfer",
  "missing": ["unbounded_knapsack_equivalence"],
  "diagnosis": "理解了会使用新值导致重复放入，但未指出这恰恰是完全背包的转移形式",
  "misconceptions": []
}
```

### 4. `Attempt` (不可变答题事件，Append-only)
```json
{
  "attempt_id": "att_20260930_001",
  "session_id": "sess_knapsack_01",
  "timestamp": "2026-09-30T11:30:00Z",
  "knowledge_id": "lf.algo.dp.knapsack_01.space_optimization",
  "question_id": "knapsack.q02",
  "question_type": "scenario",
  "user_answer": "正序的话前面算出来的新值会污染后面，导致物品放了不止一次。",
  "assessment": {
    "result": "partial",
    "score": 0.55,
    "dimension": "transfer",
    "missing": ["unbounded_knapsack_equivalence"],
    "diagnosis": "理解了重复放入，但未指出蜕变成完全背包",
    "misconceptions": []
  },
  "evaluator": {
    "type": "llm",
    "model": "gemini-2.5-pro",
    "rubric_version": "v1.0"
  },
  "evidence_refs": []
}
```

### 5. `LearnerState` (单点掌握度快照)
```json
{
  "knowledge_id": "lf.algo.dp.knapsack_01.space_optimization",
  "recognition": 0.88,
  "recall": 0.72,
  "transfer": 0.52,
  "attempt_count": 2,
  "correct_count": 1,
  "status": "LEARNING",
  "last_attempt_at": "2026-09-30T11:30:00Z",
  "current_weaknesses": ["unbounded_knapsack_equivalence"],
  "passed_question_types": ["concept"]
}
```

---

## 四、StateEngine 计算公式：BKT-lite + 时间衰减

### 1. 三维掌握度定义
- **`recognition` (再认)**：看到概念、术语、公式时能否辨识对错。
- **`recall` (主动回忆与推导)**：脱水默写状态转移方程、时序或定理证明。
- **`transfer` (迁移应用与变式)**：面对新变式场景、边界 Bug、反向逆推时的解决能力。

### 2. 时间半衰期衰减 (Ebbinghaus Decay)
对于距上次练习间隔 $\Delta t$（秒）：
$$R(t) = \max\left(P_{\min}, R_0 \cdot 2^{-\Delta t / H}\right)$$
- $H_{\text{recognition}} = 14 \text{ 天}$
- $H_{\text{recall}} = 7 \text{ 天}$
- $H_{\text{transfer}} = 5 \text{ 天}$

### 3. BKT 后验概率更新
给定做题得分 $s \in [0.0, 1.0]$，先验掌握概率 $P(L_t)$：
- 正确后验：
  $$P(L | \text{correct}) = \frac{P(L_t)(1 - P_s)}{P(L_t)(1 - P_s) + (1 - P(L_t))P_g}$$
- 错误后验：
  $$P(L | \text{wrong}) = \frac{P(L_t)P_s}{P(L_t)P_s + (1 - P(L_t))(1 - P_g)}$$
- 分数插值与跃迁：
  $$P_{\text{obs}} = s \cdot P(L | \text{correct}) + (1 - s) \cdot P(L | \text{wrong})$$
  $$P(L_{t+1}) = P_{\text{obs}} + (1 - P_{\text{obs}}) \cdot P_T \cdot \max(s, 0.20)$$

默认参数：$P_s = 0.10, P_g = 0.20, P_T = 0.20, P_{\min} = 0.05, P_{\max} = 0.99$。

### 4. 状态判定规则 (Status Rules)
- `attempt_count == 0` $\to$ **`UNSEEN`**
- 若满足以下三项全部条件，则判定为 **`STABLE`**：
  1. $\text{recall} \ge 0.75$
  2. $\text{transfer} \ge 0.60$
  3. 通过至少 2 种不同题型 ($\text{len}(\text{passed\_question\_types}) \ge 2$)
- 其余情况判定为 **`LEARNING`**。
