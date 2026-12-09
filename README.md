<div align="center">

# ⚒️ LearnForge

### **Turn Evidence into Real Learning.**

**Evidence-grounded Learning Skill：把学习来源中的证据，重构成可理解、可回忆、可验证、可行动的学习载体。**  
告别浅层快餐总结，帮你把 B 站长视频、公开课与录播证据，沉淀为真正能学懂、能做题、能沉淀的自包含体系笔记。

<br>

[![Obsidian Native](https://img.shields.io/badge/Obsidian-Native%20Markdown-purple.svg)](https://obsidian.md/)
[![Universal Markdown](https://img.shields.io/badge/Markdown-Universal%20Self--Contained-blue.svg)](#-安装与使用)
[![Python 3.10+](https://img.shields.io/badge/python-3.10+-blue.svg)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

</div>

---

## 🎯 一、为什么需要它？

这个工具主要面向 **计算机考研（408）、大学专业课、算法刷题以及硬核技术学习者**。在以下两种关键时刻，它能解决传统学习与快餐总结的痛点：

1. **当你面对一个复杂知识点，脑子里完全没有清晰框架时**：
   - 比如你想学“分布式共识”或“密码学”，打开 B 站搜出一堆视频，却不知道各概念之间的因果流转与前置依赖；
   - LearnForge 替你先搭建起从 0 到 1 的**学习路径（具体例子 → 定义 → 推导 → 常见错误）**，让你看清整个知识框架。

2. **当你想要真正系统化掌握，而不是浅尝辄止时**：
   - 普通视频总结只会压缩出几百字流水账，合上电脑脑子里依然是一团乱麻；
   - LearnForge 深入音视频，**从视频字幕与语音证据中提取推导、机制、陷阱与关键解释**，沉淀为一套可自测、能做题的体系化笔记。

---

## 💡 二、它到底做什么？

你只需在对话中自然表达学习目标或提供视频链接，底层工具链自动完成证据提取、脱水重构与质量审计：

### 场景一：横向构建体系 ——「我想学 XXX」
> **“我想彻底搞懂 Raft 分布式一致性算法，帮我在 B 站找优质视频整理进 Obsidian。”**

- **系统自动做**：去 B 站全网检索高赞互补教程，依据 `Learning Plan` 规划必掌握考点清单，靶向提取各视频核心章节，跨视频重构为一份结构完整的全局知识笔记。

### 场景二：长视频吃透 ——「帮我深入解析这个视频」
> **“帮我深度精读这个 2 小时的公开课：https://www.bilibili.com/video/BVxxxxxx”**

- **系统自动做**：快速切片分析长视频，剔除客套废话与口水词，提取核心推导逻辑、算法时序与避坑指南，生成自包含的单篇复习文档。

---

## ✨ 三、它为什么和普通 AI 总结不同？

```text
┌─────────────────────────────────────────────────────────────┐
│  普通 AI 视频总结：                                         │
│  Video ───────► [粗暴压缩] ───────► 浅层几百字流水账 (合上就忘) │
│                                                             │
│  LearnForge 认知重构：                                       │
│  Learning Goal / Video                                      │
│        ↓                                                    │
│     Evidence (字幕与语音证据)                                │
│        ↓                                                    │
│  Learning Plan (认知阶梯与考点规划)                          │
│        ↓                                                    │
│  Teaching + Anchor + Trap (直觉双锚定 + 避坑实验室)          │
│        ↓                                                    │
│  Active Recall + Action (自测 + 动手验证)                    │
│        ↓                                                    │
│  Deterministic Quality Gate (对引用/来源/链接执行确定性校验)  │
└─────────────────────────────────────────────────────────────┘
```

生成的每一篇笔记，均严格遵循**通用教学五项基本原则**，是一套完整的“自包含教学复习笔记”：

1. **本篇目标**：学完本篇要能亲手解出的问题或推导出的状态机；
2. **概念与定义**：先用具体数值例子说明，再给定义；
3. **讲师原声锚点**：全篇严选 ≤6 条讲师最具辨识度的原话要点、警示或关键洞察（单条 ≤100 字），附精确到秒的时间戳直达原片；
4. **常见错误与反例**：容易错的知识点、常见误区与反例推演；
5. **自测**：带折叠解析的自测题（概念辨析/迁移计算/易错辨识）；
6. **动手验证**：配套可运行代码或命令。

---

## 🚀 四、安装与使用

作为 **AI Agent 技能** 挂载使用（广泛兼容 **Claude Code**、**Antigravity**、**Cline / Roo Code**、**Cursor**、**Windsurf**、**Codex** 等各类支持命令执行或技能扩展的 AI 智能体）。

> 💡 **没有 Obsidian 能用吗？**  
> **完全可以！** 最终生成的是 **100% 标准自包含 Markdown**。在 Typora、Notion、VS Code 或任意编辑器中均可完美阅读（折叠自测题原生兼容）。如果你使用 Obsidian，则能额外享受双链与知识图谱的联动。

### 方式 1：直接把这段提示词发给你的智能体（最推荐，免开终端）

如果你正在使用任意 AI Agent，**直接复制以下内容发送给它**，智能体会自动拉取并配置就绪：

```text
请帮我安装这个 Agent Skill。

- 源地址：https://github.com/zekcjshe/LearnForge-skill.git
- Skill 名称：learnforge

请先阅读 SKILL.md 以及所有配套文件。
如果当前环境可以执行命令，请将包含 SKILL.md 的完整 skill 目录克隆或安装到当前智能体的 skills / 扩展技能目录（如 `$HOME/.claude/skills/learnforge`，或当前项目适用的技能扩展路径），保留 core/、profiles/ 等完整相对目录结构，并在对应目录下执行 `pip install -r requirements.txt` 安装必要依赖。安装完成后，请确认目标 skills 目录包含 SKILL.md 和全部配套文件。
```

### 方式 2：手动终端命令行安装
如果你习惯自己在终端操作：

```bash
# 1. 克隆至技能目录（以 Claude Code / Antigravity 为例，其他 Agent 请放入对应的技能/扩展路径）
git clone https://github.com/zekcjshe/LearnForge-skill.git "$HOME/.claude/skills/learnforge"

# 2. 安装底层音频提取与脱水依赖
cd "$HOME/.claude/skills/learnforge"
pip install -r requirements.txt
```

> [!TIP]
> - **优先复用字幕**：B 站带字幕的视频无需跑语音模型，数秒即可提取完毕。
> - **普通 CPU 即可跑**：内置 Faster-Whisper 基于 CTranslate2，轻薄本 CPU 也能流畅离线转录，完全无需独立显卡。
> - **全网检索与原生 B 站 MCP 协同**：内置对 `@xzxzzx/bilibili-mcp` 的一等公民支持。只需在智能体 MCP 配置中添加 `"bilibili-search": { "command": "npx", "args": ["-y", "@xzxzzx/bilibili-mcp@latest"] }`，即可实现 B 站全网精准搜索、UP 主定位、分集元数据及秒级原生字幕直达；通过 Bilibili MCP 获取搜索、元数据与字幕，减少直接调用 B 站接口带来的兼容性问题，亦支持无缝降级。

---

### 💬 开始使用：对 Agent 说一句话即可

挂载完成后，直接在 Agent 聊天框中发送你的需求，Agent 会在后台自动跑完长视频检索、音频切片脱水、时间戳审计与笔记写入全流程：

- 🎯 **主题学习**：“我想彻底搞懂 Raft 分布式一致性算法，帮我在 B 站找优质视频整理进 Obsidian。”
- 🎥 **长视频精读**：“帮我深度精读这个公开课：https://www.bilibili.com/video/BVxxxxxx”

---

## 🛠️ 五、工程架构与设计细节

<details>
<summary><b>展开查看核心架构与质量门禁设计</b></summary>

### 1. 分层 Token Funnel 架构
针对长视频，采用五级漏斗按需取证，削减 80%+ 上下文开销：
- **L0 导航级（Navigation）**：毫秒级解析视频章节元数据与字幕快车道；
- **L0.5 粗侦察（Acoustic Scout）**：面对无字幕长视频，各切片仅抽样 20s 快速声学指纹，探测技术密度；
- **L1 靶向提取（Target Chunks）**：仅对命中考点的分块拉取音频并执行 Whisper 转录；
- **L1.5 证据脱水（Evidence Dehydration）**：清洗口水词，仅保留定理、状态转移方程、核心代码与陷阱反例；
- **L2 教学综合（Synthesis）**：以最小必要证据集驱动大模型生成，避免长文本的遗忘与上下文溢出。

### 2. 认知范型引擎（Exemplars）
抽象出 4 大人类认知思维范式，自适应生成学习规划（Learning Plan）：
- **`mechanism`（机制时序型）**：状态机流转、网络协议握手、操作系统调度；
- **`problem_solving`（算法优化型）**：动态规划递推、空间压缩、回溯剪枝；
- **`formal_security`（形式安全型）**：密码学证明、RSA、零知识证明；
- **`system_architecture`（系统权衡型）**：分布式共识、存储引擎、方案 Trade-off。

### 3. 质量门禁（结构与来源校验）
- **三问严选（不可替换 / 不可推导 / 一周可记忆）**：全篇硬上限 ≤6 条（单条 ≤100 字），杜绝断头碎句，必须具备完整主谓宾或因果对比；
- **两种真实性校验**：通过独立的 `validate_note.py` 执行：
  1. **字面匹配**：通顺原话直接与原始转录字幕匹配；
  2. **时间窗口语义匹配**：经精炼的引文，在原片 `[mm:ss - mm:ss]`（±25s 窗口）内计算 2-gram 字符骨架召回率（≥55%）。
  既避免凭空捏造，又保留引文的可读性。

### 4. 画面证据提取与视觉路由（`frames.py`）
针对板书、PPT 与代码演示视频，采用 **Visual Routing（A/B 路线）** 与局部裁剪，避免整屏冗余截图污染笔记库：
- **换页抽帧 + OCR 时间线对齐**：`frames.py extract` 抽取换页关键帧并执行 RapidOCR，按时间戳对齐语音转写生成 `timeline.json`；
- **自动路由信号（`route_hint`）**：结合口播画面指代词（`visual_cue`）、OCR 字数、代码/数学符号特征与低置信度文本框比例（`ocr_low_conf_ratio`），区分纯文本转写帧（路线 A）与需多模态复核帧（路线 B）；
- **按区域局部裁剪（`frames.py crop`）**：支持 `--query`（OCR 定位并向上下扩行）或 `--box`（归一化坐标），只裁出目标题目/公式区域再归档。

### 5. 幂等区间保护与知识网络
- **逆向 Vault 索引**：仅对本地已有的真实笔记建立 `[[双链]]`，支持同名消歧；
- **区间保护并集算法**：保护代码块、LaTeX 公式与已有链接，多次运行严格保持幂等；
- **文风门禁**：集成 `note_style_lint.py` 检查装饰性英文括号与花名模板词，保持正文简洁平实。
</details>

---

## 📄 开源协议

本项目采用 [MIT 许可证](LICENSE) 开源。欢迎 Star、提交 Issue 与 PR，一起打造更懂学习者的知识锻造工具！
