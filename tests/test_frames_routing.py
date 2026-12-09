import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import frames
import validate_note


def test_detect_visual_cues():
    cues = frames.detect_visual_cues("大家看这个流程图，注意这里的时序箭头")
    assert "流程图" in cues
    assert "时序" in cues
    assert "箭头" in cues
    assert frames.detect_visual_cues("今天我们复习操作系统进程调度的基本概念") == []


def test_route_hint_text_for_plain_slide():
    long_plain = "操作系统中进程与线程的核心区别在于资源分配与调度的独立性。" * 4
    assert frames.route_hint(long_plain, []) == "text"


def test_route_hint_inspect_on_cues_short_code_math_and_low_conf():
    long_plain = "操作系统中进程与线程的核心区别在于资源分配与调度的独立性。" * 4
    assert frames.route_hint(long_plain, ["看图"]) == "inspect"
    assert frames.route_hint("短文本", []) == "inspect"
    assert frames.route_hint(long_plain + " int main() { return 0; }", []) == "inspect"
    assert frames.route_hint(long_plain + " T(n) = ∑ i=1..n", []) == "inspect"
    assert frames.route_hint(
        long_plain,
        [],
        ocr_meta={"total_boxes": 8, "low_conf_count": 3, "low_conf_ratio": 0.375},
    ) == "inspect"


def test_overview_note_skips_quiz_warning():
    overview_md = (
        "---\n"
        "title: 信息流概览测试\n"
        "note_type: overview\n"
        "---\n\n"
        "**本篇目标**：快速梳理视频信息要点。\n\n"
        "> 🎥 来源原片：[01:10]\n\n"
        "## 一、核心观点\n"
        "要点整理。\n"
    )
    res = validate_note.validate_note(overview_md)
    assert not any("自测" in w for w in res["warnings"])
    assert res["scores"]["teaching_completeness"] == 1.0

    hardcore_md = overview_md.replace("note_type: overview\n", "")
    res_hardcore = validate_note.validate_note(hardcore_md)
    assert any("自测" in w for w in res_hardcore["warnings"])
    assert res_hardcore["scores"]["teaching_completeness"] < 1.0

