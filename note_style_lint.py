#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""note_style_lint.py — 学习笔记文风门禁。

扫描模板化花名、装饰性英文与元话语。命中即退出码 1。
frontmatter、代码块、公式与 wikilink 目标不参与扫描。

用法:
    python note_style_lint.py <笔记.md> [更多笔记.md ...]
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

BANNED_TERMS = [
    "双轨", "两轨", "心法", "哲学", "大一统", "全景", "通关",
    "基石", "支柱", "母题", "神技", "秒杀", "破局", "天平",
    "题眼", "防晕", "眩晕", "闭环", "铁律",
    "齿轮咬合", "黄金通道", "黄金事实源", "完美解耦", "彻底解耦",
    "毁灭性", "阅卷老师", "拿满分", "10秒", "速记口诀",
    "很多考生", "初学者最容易", "考研命题", "命题人", "这道题就是考",
]

BANNED_ENGLISH = [
    "Bessel", "Fisher", "Pivot", "MoM", "MLE", "Population", "Sample",
    "Statistic", "Heavy-Tailed", "i.i.d", "Degrees of Freedom",
    "Method of Moments", "Maximum Likelihood", "Learning Launchpad",
    "Pre-test", "Post-test",
]

WIKILINK_RE = re.compile(r"\[\[[^\]]*\]\]")
INLINE_CODE_RE = re.compile(r"`[^`]*`")
INLINE_MATH_RE = re.compile(r"\$[^$]*\$")


def strip_non_prose(text: str) -> list[str]:
    """去掉 frontmatter、代码块、公式与 wikilink 目标，保留行号。"""
    text = text.replace("\r\n", "\n")
    # 块级公式替换为同等数量的空行，保持行号不变
    text = re.sub(r"\$\$[\s\S]*?\$\$", lambda m: "\n" * m.group(0).count("\n"), text)
    lines = text.split("\n")

    start = 0
    if lines and lines[0].strip() == "---":
        for i in range(1, len(lines)):
            if lines[i].strip() == "---":
                start = i + 1
                break

    out: list[str] = []
    in_code = False
    for i, line in enumerate(lines):
        if i < start:
            out.append("")
            continue
        fence = re.sub(r"^(?:\s*>\s*)+", "", line).strip()
        if fence.startswith("```"):
            in_code = not in_code
            out.append("")
            continue
        if in_code:
            out.append("")
            continue
        line = WIKILINK_RE.sub("", line)
        line = INLINE_CODE_RE.sub("", line)
        line = INLINE_MATH_RE.sub("", line)
        out.append(line)
    return out


def scan(path: Path) -> list[tuple[int, str]]:
    text = path.read_text(encoding="utf-8", errors="ignore")
    hits: list[tuple[int, str]] = []
    for lineno, line in enumerate(strip_non_prose(text), 1):
        for term in BANNED_TERMS:
            if term in line:
                hits.append((lineno, term))
        for term in BANNED_ENGLISH:
            if term in line:
                hits.append((lineno, term))
    # 同一行同一词只报一次
    seen: set[tuple[int, str]] = set()
    unique: list[tuple[int, str]] = []
    for item in hits:
        if item not in seen:
            seen.add(item)
            unique.append(item)
    return unique


def main() -> int:
    if len(sys.argv) < 2:
        print("用法: python note_style_lint.py <笔记.md> [...]", file=sys.stderr)
        return 2
    total = 0
    for arg in sys.argv[1:]:
        path = Path(arg)
        if not path.is_file():
            print(f"[style] 文件不存在: {path}", file=sys.stderr)
            total += 1
            continue
        hits = scan(path)
        if hits:
            print(f"[style] {path.name}: FAILED ({len(hits)} 项)")
            for lineno, term in hits:
                print(f"  line {lineno}: {term}")
            total += len(hits)
        else:
            print(f"[style] {path.name}: PASSED")
    if total:
        print(f"[style] 共 {total} 处命中，按 note-style 规则改到零命中再交付。", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())