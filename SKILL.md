---
name: learnforge
description: 视频知识提炼与主题学习系统。支持单视频脱水、画面证据提取（换页截图/OCR/时间线）与目标驱动的多源学习（学习计划、缺口检索、笔记重构），输出自包含的 Obsidian 教学笔记，支持 Wikilinks 幂等注入、来源审计与质量门禁。
---

# LearnForge: 视频证据提炼与自适应学习系统

根据用户指令意图，自动分流进入 **模式 A (单视频提炼)** 或 **模式 B (横向主题学习)**。
底层遵循 [`core/teaching_base.md`](core/teaching_base.md) 通用教学五项基本原则与 [`core/provenance.md`](core/provenance.md) 来源可溯性规范。

> [!IMPORTANT] 零配置原则
> 复杂性留在系统内部，简单性留给用户。用户只需表达学习目标或提供 URL，所有内部工具链调度（`extract.py`、`bilibili` MCP、`wikify.py`、`validate_note.py`）由 AI 在后台完成，向用户仅呈现阶段结果与最终笔记，不向用户转嫁底层 CLI 参数。

---

## 🎙️ Teaching Anchor 规则（稀缺性与确定性审计）

Teaching Anchor 是保留“原讲师怎么讲这个知识”的短摘录，不是“大段字幕搬运”。它和正文分工：正文负责结构化与推导，Anchor 保留原始表述。

### 1. 三问筛选法（三问全过才能进入候选排序）
- **Q1 不可替换**：把这句话改写成 AI 语言，损失了什么？（损失信息 → 淘汰；损失形象比喻/语气/记忆点 → 通过）
- **Q2 不可推导**：AI 正文已经能严格推导出来吗？（能推出 → 淘汰冗余；推不出 → 通过）
- **Q3 可记忆**：一周后学生还能记住这句话吗？（记不住 → 淘汰；能记住 → 通过）
*强制要求*：每个候选必须在 `anchor_audit.json` 中写出具体文字理由，不允许只填布尔值。

### 2. 全局数量限制
- **全篇硬上限 ≤ 6 条**（允许 0 条，宁缺毋滥；8 模块的常规产出是 2~4 条）；
- **字数 ≤ 100 字**，且单条仍须是**能一口气念完的一句短摘录**，禁止把整段讲稿搬进来；
- **格式统一规范**：
  ```markdown
  > [!quote] 🎙️ 原片教学锚点（UP主名）
  > "<短摘录，≤100 字>"
  > —— [mm:ss - mm:ss]
  ```
- **旁路生成审计资产**：按 `anchor_audit.schema.json` 约束旁路生成 `anchor_audit.json`（可通过 `python validate_note.py <note> --generate-audit <video_id>` 自动导出骨架模板，不进入最终 Markdown，用于工程回归与审计）。

### 3. 锚点真实性与高质量转化（两种溯源方式，杜绝碎句废话）
引文层在万字笔记中占比天然很低（上限 6 条 × 100 字 = 600 字的绝对天花板）。锚点必须兼顾**高教学信息密度（人话、易懂、无流水账）**与**真实可信溯源（杜绝凭空捏造）**。

- **核心规范：杜绝半截碎句，补充上下文，精炼为自包含、独立完整、语义清晰的一句人话**：
  - **严禁半句话/断头句**：禁止截取讲师从句中的半截短语（如缺少主语或谓语的单边小句）；单条引文必须具备**完整的逻辑主谓宾结构**或**完整的因果/对比判断**。
  - **主动补充必要上下文**：若原话散落在多句或上下文暗示中，允许结合该时间窗口（±25s 内）的前后文信息，融合成一句语义自包含的完整话，让读者脱离原片也能一眼看懂底层逻辑。
  - **字数弹性与上限**：在 **≤ 100 字**上限内，充分利用空间表达完整教学思想（常规推荐 30~70 字），切忌为了凑字数刻意切短。
- **坚决拒绝口水话与 ASR 音译乱码**：
  严禁直接把转录产生的碎碎念、结巴倒装或严重音译错字（如*“五二比侧”、“循环左一”、“多多了一个什么多了一个分组”、“把第一轮搞清楚就OK了”*）生搬硬套进笔记。
- **允许且提倡高质量人话精炼**：
  讲师原话口水过多时，必须在**保留原句核心术语、教学逻辑与经典比喻**的前提下，剔除结巴废话，进行专业化人话精炼，让学习者能真正看懂。
- **门禁的二重校验机制与语义子类型**：
  为确保严密真实性，Anchor 在底层审计中区分两种明确子类型，`validate_note.py` 满足对应轨即判定为真锚点：
  1. **`verbatim`（逐字原片引文轨）**：原话本身通畅精辟无废话，直接与原始字幕逐字匹配（忽略标点与常见同音正字）。
  2. **`grounded_rewrite`（时间窗口骨架语义轨）**：原话口水过多经人话精炼后的引文，系统定位其 `[mm:ss - mm:ss]`（±25s 时间窗口）原片字幕，计算 2-gram 字符骨架召回率（Recall ≥ 55%）。
  既杜绝脱离上下文凭空捏造（跨时段或无中生有将被当场拦截），又彻底解放引文表达质量与学术公信力。
- **必须带真实时间戳区间**，且与字幕中该句的实际位置一致。严禁使用 `[00:00 - 30:00]` 这类跨度极大的占位时间戳。
- **署名必须与真实信源一致**：UP 主名须与 frontmatter `sources[].author` 对应。
- **[强制] 质量门禁必须传 `--archive`**：
  ```bash
  python "<skills-dir>/learnforge/validate_note.py" "note.md" --vault "<vault-dir>" --archive "transcripts/<video>_archive.json"
  ```

---

## 🧩 Exemplar 组合规则（辅轴嵌入主轴）

```yaml
primary_exemplar: mechanism
secondary_exemplars:
  - system_architecture
integration_strategy:
  type: embedded
```
- **组合 ≠ 叠加**：严禁出现并列平行的“独立架构权衡/总结”章节；
- **判据**：权衡与考量必须作为插叙/注解，散落嵌入在主机制的每个演进步骤内部；
- **验收方式**：检查最终 Markdown 模块标题清单，出现独立“架构分析/权衡”大标题则判定失败。

---

## 🏗️ 统一学习作业架构 (Unified Learning Job)

无论用户从哪种入口发起，LearnForge 在内部均将其标准化为统一的 `Learning Job`。
**模式 A 与模式 B 仅在上游信源接入层（Source Acquisition）存在差异，下游流水线完全收敛对齐：**

```text
[Source-driven 入口]：用户给定 URL / 视频 ──┐
                                          ├──→ 锁定 Source Set (单源或多源)
[Goal-driven 入口]  ：用户给定 Topic/学习目标 ─┘        ↓
                                            Evidence Extraction (五级 Token 漏斗按需取证)
                                                       ↓
                                            Visual Evidence (按需：换页截图 + OCR + 时间线)
                                                       ↓
                                            Learning Plan Generation (动态考点清单 must_cover)
                                                       ↓
                                            Knowledge Synthesis (自包含教学笔记)
                                                       ↓
                                            Wikify Injection (幂等双链连接)
                                                       ↓
                                            Quality Gate (来源与结构门禁)
```

### 1. 上游信源接入层 (Source Acquisition)
- **模式 A：信源驱动 (Source-driven)**：用户提供 1 个或多个视频 URL。直接锁定目标信源集并抽取章节技术特征。
- **模式 B：目标驱动 (Goal-driven)**：用户提出学习目标（如“彻底搞懂 Raft”）。系统通过 `@xzxzzx/bilibili-mcp` 或内置检索锁定 2 个高赞/互补信源，构成目标 Source Set。

### 2. 统一收敛下游流水线 (Unified Downstream Pipeline)
1. **证据提取 (Evidence Extraction)**：
   - 运行 `extract.py <url> --chunk-index` 建立导航索引；
   - 针对目标章节提取 L1.5 极简证据（`--chunks <ids> --evidence`），剔除口水词，保留公式、代码与易错点。
1.5 **视觉证据提取 (Visual Evidence)** —— 仅当画面承载知识时执行：
   - 幻灯片、板书、代码演示类视频运行 `frames.py`，建立与语音并列的画面时间线：
     ```bash
     python "<skills-dir>/learnforge/frames.py" extract "<url>" \
       --out "<run_dir>/visual" --transcript "<run_dir>"
     ```
   - 产物 `timeline.json` 是独立证据资产：每页含 `onset`（对齐时间）、`capture`（取图时间）、OCR 文本、对应讲解段落；中间视频默认取完帧即删。
   - **消费纪律（写笔记时强制遵守）**：
     a. **先过信息增量闸门，再决定放不放图**：对每张候选截图问一句——"画面里有什么是 OCR 文本与语音转写都没给出的？"（手写推导、图表结构、代码运行结果、软件操作路径、公式排版）。答不出来就不放。**纯文字页面被 OCR 转成文字后，再嵌截图就是复制粘贴，没有增量；此时 0 张图是正确产出。**
     b. **先读 `timeline.json`，不要先看图**：OCR 与 speech 已足够写正文；只有 OCR 读不出、且该信息是当前段落理解所必需时，才打开对应那一张图；
     c. **图注从 speech 提炼**成一句话，说明"读者在看什么、为什么重要"，不额外调用视觉模型描述图片；
     d. 图片按 `onset` 归属到对应知识段落（不是"最近的 chunk 开头"）；公式/代码类截图保持原始分辨率，不压缩；
     e. 纯口述、访谈、播客类视频**不执行本步**——没有画面信息时截图只是装饰。
   - **图片落盘与引用规范**：
     - 统一存放 `F:\文档\Notion_Obsidian\Notion\备考\media\`，禁止在笔记目录下新建 `assets/`；
     - 命名 `v2o_<video_id>_<hhmmss>.jpg`（如 `v2o_BV1xx411c7mD_00-05-32.jpg`），同一视频重跑覆盖；
     - 正文引用 `![[文件名.jpg]]`，图注行末附可回看的时间戳 `[00:05:32 - 00:06:10]`；
     - 每节最多 1~2 张；无增量的截图不要复制进 media 目录，避免污染附件库。
2. **学习规划 (Learning Plan)**：
   - 无论是单视频还是横向主题，统一基于 [`core/learning_plan_schema.md`](core/learning_plan_schema.md) 与 [`profiles/exemplars/`](profiles/exemplars/) 生成必掌握清单 (`must_cover`)，确立主认知范型与嵌入策略，杜绝知识遗漏。
3. **知识重构 (Knowledge Synthesis)**：
   - **【强制前置】全局思维导图（置顶导览）**：每篇笔记正文最开始（紧接 YAML 与标题/导语之后、进入正文章节之前）**必须先放置一张全局思维导图**（使用 Mermaid `flowchart LR` 或 `flowchart TD` 呈现核心脉络与模块层级），让读者 5 秒建立全局框架；
   - 提取 Teaching Anchor 候选并区分 `verbatim` 与 `grounded_rewrite`，执行 Q1/Q2/Q3 淘汰并旁路产出 `anchor_audit.json`；
   - 按普通教学笔记结构编写自包含笔记：**本篇目标**、全局思维导图、概念与定义、推导或流程、例题、常见错误、自测。不强制六段式名称，不写没有内容的模块。
4. **双链注入与质量门禁 (Wikify & Quality Gate)**：
   ```bash
   # 1. 术语提取 + 幂等注入（严格校验 Vault 真实存在性）
   python "<skills-dir>/learnforge/wikify.py" all --vault "<vault-dir>" --terms "terms.json" --input "note.md" --output "note_final.md" --weak-links none
   # 2. 质量审计（自测题、代码与 Mermaid、Wikilink、Anchor 两种溯源与审计资产）
   python "<skills-dir>/learnforge/validate_note.py" "note_final.md" --vault "<vault-dir>" --archive "<archive-path>" --audit "<audit-json-path>"
   # 3. 文风门禁（花名、装饰性英文、无场景设问）
   python "<skills-dir>/learnforge/note_style_lint.py" "note_final.md"
   ```
