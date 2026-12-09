#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
frames.py — 视频画面证据提取器（SSIM 三状态机 + 证据时间线）

【核心问题】
语音转写只记录"说了什么"。网课里大量信息只存在于画面：PPT 公式、时序图、
代码运行结果、板书推导。语音不说，转写文本就没有；下游让模型"清洗/补全"，
模型只能猜。

【核心思路】
把画面当成独立证据源，做一条与语音并列的管线：
  1. 扫描：ffmpeg 把视频抽成 640px 灰度小帧流（1 帧/秒），Python 端算 SSIM
  2. 判定：三状态机（已发射 / 候选 / 发射）识别"换页"，而不是逐帧差分
  3. 取图：在画面稳定后的时间点取全分辨率单帧
  4. 索引：产出 timeline.json，每张图带 onset（对齐用）、capture（取图用）、
     OCR 文本、对应时间段的讲解文字
  5. 清理：视频流只是中间产物，取完帧即删，只留下关键帧图片

【为什么用 SSIM 而不是 ffmpeg scene 分数】
ffmpeg 的 scene 分数不是"画面变化比例"。实测浅色 PPT 整页切换只打 0.019-0.028，
网上流传的 gt(scene,0.4) 在幻灯片场景一张都检不出来（video-to-skill 实测）。
SSIM 直接比结构相似度，配合"候选必须稳定 N 秒"的状态机，能跳过 PPT 动画的
中间帧，也能处理手写板书逐渐累积的画面。

【为什么 onset 和 capture 要分开】
onset 是这页第一次出现的时间，字幕要按它归属；
capture 是画面稳定后的时间，取图要按它取，否则会截到翻页动画的半成品。
course2md / slide-detect 的关键设计，直接沿用。

用法：
  python frames.py extract <URL|本地文件> --out <目录> [--transcript <extract run 目录>]
  python frames.py frame-at <URL|本地文件> --out <目录> 05:32 12:10
  python frames.py index <目录>

依赖：numpy（必需）、Pillow（定时采样去重用）、rapidocr-onnxruntime（可选 OCR）、
yt-dlp（URL 下载）、ffmpeg（优先系统 PATH，回退 imageio_ffmpeg）。
"""

from __future__ import annotations

import argparse
import bisect
import difflib
import json
import math
import re
import subprocess
import sys
import threading
from pathlib import Path
from typing import Optional

import numpy as np

# 同目录复用 extract.py 的缓存目录、ffmpeg 定位与时间格式，避免两套实现漂移
sys.path.insert(0, str(Path(__file__).resolve().parent))
from extract import (  # noqa: E402
    CACHE_ROOT,
    RUNS_DIR,
    atomic_write_json,
    fmt_ts,
    get_ffmpeg_exe,
    parse_ts,
    resolve_video_id,
)

try:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass

APP = "video2obsidian"
VIDEO_DIR = CACHE_ROOT / "video"
TIMELINE_VERSION = 1

# 默认参数。similarity=0.85 来自 course2md（slide-detect）在 640px 灰度、
# 8×8 窗口 MSSIM 下的默认值；本项目同样是 640px + 8×8 分块，量纲一致。
DEFAULT_INTERVAL = 1.0          # 采样间隔（秒）
DEFAULT_SIMILARITY = 0.85       # 单图块 SSIM 低于此值算"该块变了"
DEFAULT_CHANGE_RATIO = 0.02     # 变化图块占比超过此值算"换页"（实测换页 0.18-0.23，同页 0）
DEFAULT_COOLDOWN = 10.0         # 两张截图的最小间隔（秒）
DEFAULT_STABLE = 0.8            # 画面需稳定多久才算一页（跳过动画中间帧）
DEFAULT_MAX_HEIGHT = 720        # 下载视频的高度上限
SCAN_WIDTH = 640                # 扫描宽度，与 course2md 一致
MAX_UNOBSERVED_S = 120.0        # 超过这个时长的盲区要补帧
FRAME_CAP = 400                 # 单视频截图上限，防止纯画面视频爆量
JPEG_QUALITY = 2                # ffmpeg -q:v，2 接近视觉无损（幻灯片文字清晰）
OCR_MIN_SCORE = 0.5
OCR_MIN_CHARS = 2

# 讲解里出现这些词，说明讲师正在用画面作为信息载体（"你看这个图""这条线""运行结果"）。
# 它们是视觉路由的高信号：这类帧即便 OCR 有字，也要打开图由多模态判断走
# "识图转文字"还是"贴图+文字配合"，不能只靠 OCR 文本猜。
VISUAL_CUES = (
    "看图", "这个图", "这张图", "如图", "图里", "这条线", "屏幕上", "屏幕",
    "代码", "运行结果", "输出", "报错", "公式", "箭头", "表格", "坐标系",
    "画一下", "画个", "标出", "圈出", "框出", "推导",
    "演示", "动画", "流程图", "示意图", "时序", "波形", "手写", "板书", "截图",
)


def detect_visual_cues(text: str) -> list[str]:
    return sorted({c for c in VISUAL_CUES if c in text})


_CODE_MARKERS = ("{", "}", ";", "#include", "def ", "class ", "function ", "=>",
                 "printf(", "print(", "console.", "$ ", "npm ", "pip ")

_MATH_MARKERS = (
    "∑", "∫", "∏", "√", "∈", "∉", "⊆", "∪", "∩", "∀", "∃",
    "→", "⇒", "⇔", "≤", "≥", "≠", "≈", "≡", "⊕", "⊗", "∂", "∇",
    "λ", "σ", "θ", "π", "α", "β", "Δ", "Ω", "Θ", "O(n", "O(1", "O(log",
)


def route_hint(ocr_text: str, cues: list[str], ocr_meta: Optional[dict] = None) -> str:
    """给写笔记的 agent 一个默认路由，减少每帧都开图判断的成本。

    - "inspect"：讲师在指画面（visual_cue），或 OCR 信息不足，或疑似代码/公式，
      或低置信度文本框比例较高，必须打开图片由多模态判断走"识图转文字"还是"贴图配合"；
    - "text"：无指代且 OCR 文本量足够、无代码/公式/低置信度异常，默认按"识图转文字"处理。

    注意这只是默认值。最终仍按"读者只看文字会不会学错/学漏"判定。
    """
    text = ocr_text or ""
    if cues:
        return "inspect"
    if len(text) < 80:
        return "inspect"
    if any(m in text for m in _CODE_MARKERS) or any(m in text for m in _MATH_MARKERS):
        return "inspect"
    if ocr_meta and ocr_meta.get("low_conf_count", 0) >= 2 and ocr_meta.get("low_conf_ratio", 0.0) >= 0.25:
        return "inspect"
    return "text"


def log(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


# --------------------------------------------------------------------------- #
# ffmpeg 探针与子进程
# --------------------------------------------------------------------------- #
def run(cmd: list[str], check: bool = True, timeout: Optional[float] = None) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, check=check, timeout=timeout)


def probe_video(path: Path) -> tuple[int, int, float]:
    """用 ffmpeg -i 的 stderr 读宽高与时长。

    为什么不依赖 ffprobe：本机 PATH 里没有 ffprobe，但 extract.py 已能定位
    ffmpeg（含 imageio_ffmpeg 回退）。ffmpeg -i 不给输出文件时必然以非零
    退出，但 stderr 里已有全部元数据，所以 check=False。
    """
    ffmpeg = get_ffmpeg_exe()
    p = run([ffmpeg, "-hide_banner", "-i", str(path)], check=False)
    text = (p.stderr or b"").decode("utf-8", "replace")
    dur = 0.0
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", text)
    if m:
        dur = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    width = height = 0
    m = re.search(r"Video:.*?(\d{2,5})x(\d{2,5})", text)
    if m:
        width, height = int(m.group(1)), int(m.group(2))
    if not width or not height or not dur:
        # 少数容器 ffmpeg 解析不出，退回 cv2 元数据
        try:
            import cv2  # 本机已装；只是兜底，不作为主路径
            cap = cv2.VideoCapture(str(path))
            width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)) or width
            height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)) or height
            fps = cap.get(cv2.CAP_PROP_FPS) or 0
            frames = cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0
            if not dur and fps:
                dur = frames / fps
            cap.release()
        except Exception:
            pass
    if not width or not height or not dur:
        raise RuntimeError(f"无法读取视频元数据：{path}")
    return width, height, dur


def scaled_height(width: int, height: int, target: int) -> int:
    """等比例缩放的偶数高度。rawvideo 每帧长度必须固定。"""
    h = round(height * target / max(1, width))
    return max(2, h & ~1)


def read_exact(stream, n: int) -> Optional[bytes]:
    buf = bytearray(n)
    view = memoryview(buf)
    pos = 0
    while pos < n:
        got = stream.readinto(view[pos:])
        if not got:
            return None
        pos += got
    return bytes(buf)


def iter_scan_frames(video: Path, width: int, height: int, interval: float):
    """一次解码，按 interval 产出一帧 640px 灰度图。

    fps 滤镜用 start_time=0 对齐采样网格：第 n 帧的时间恒为 n*interval，
    不受视频首帧时间戳影响。取图时按同一个时间点 -ss，保证"扫到哪帧就取哪帧"。
    """
    ffmpeg = get_ffmpeg_exe()
    rate = 1.0 / interval
    vf = f"fps=fps={rate:.6f}:start_time=0,scale={width}:{height},format=gray"
    cmd = [
        ffmpeg, "-hide_banner", "-loglevel", "error",
        "-i", str(video),
        "-vf", vf, "-f", "rawvideo", "-pix_fmt", "gray", "pipe:1",
    ]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=width * height * 2)
    stderr_holder: list[bytes] = []

    def drain() -> None:
        try:
            stderr_holder.append(proc.stderr.read() or b"")
        except Exception:
            pass

    threading.Thread(target=drain, daemon=True).start()
    frame_len = width * height
    n = 0
    try:
        while True:
            raw = read_exact(proc.stdout, frame_len)
            if raw is None:
                break
            yield n * interval, np.frombuffer(raw, dtype=np.uint8).reshape(height, width)
            n += 1
    finally:
        try:
            proc.stdout.close()
        except Exception:
            pass
        proc.wait()
    if proc.returncode != 0:
        tail = b"".join(stderr_holder).decode("utf-8", "replace").strip().splitlines()[-5:]
        raise RuntimeError("ffmpeg 扫描失败：" + " / ".join(tail))


def extract_frame(video: Path, t: float, dest: Path) -> bool:
    """按时间点取一张全分辨率帧。失败返回 False，不抛异常。"""
    ffmpeg = get_ffmpeg_exe()
    dest.parent.mkdir(parents=True, exist_ok=True)
    p = run([
        ffmpeg, "-hide_banner", "-loglevel", "error",
        "-ss", f"{max(0.0, t):.3f}", "-i", str(video),
        "-frames:v", "1", "-q:v", str(JPEG_QUALITY), "-y", str(dest),
    ], check=False)
    return p.returncode == 0 and dest.exists() and dest.stat().st_size > 0


# --------------------------------------------------------------------------- #
# SSIM 判定
# --------------------------------------------------------------------------- #
_C1 = (0.01 * 255) ** 2
_C2 = (0.03 * 255) ** 2


def _to_blocks(x: np.ndarray, blocks: int = 8) -> np.ndarray:
    h, w = x.shape
    # 高度不一定能被 8 整除（如 480x640 竖屏缩放到 640x852），先裁掉边缘零头
    h = (h // blocks) * blocks
    w = (w // blocks) * blocks
    x = x[:h, :w]
    return x.reshape(h // blocks, blocks, w // blocks, blocks) \
            .transpose(0, 2, 1, 3).reshape(-1, blocks * blocks)


def picture_diff(a: np.ndarray, b: np.ndarray, block_threshold: float = 0.85) -> float:
    """返回"发生实质变化的图块占比"（0~1）。

    【为什么不用 MSSIM 均值】白底 PPT 上只有一行公式，整帧均值 SSIM 仍高达
    0.97 —— 3600 个图块里大部分是空白，把少数变化块平均掉了。实测同一份
    幻灯片换页，均值 0.97 而"变化块占比" 0.22，两者相差一个量级。
    所以先按 8×8 图块算 SSIM，再统计低于阈值的图块比例。

    只统计"有内容"的图块（方差高于噪声底）：空白纸面不应参与分母，
    否则页面留白越多，同样的改动越难被检出。
    """
    h, w = a.shape
    blocks = 8
    if h // blocks < 1 or w // blocks < 1:
        return 0.0
    aa = _to_blocks(a, blocks)
    bb = _to_blocks(b, blocks)
    ma = aa.mean(axis=1)
    mb = bb.mean(axis=1)
    va = aa.var(axis=1)
    vb = bb.var(axis=1)
    cov = ((aa - ma[:, None]) * (bb - mb[:, None])).mean(axis=1)
    num = (2 * ma * mb + _C1) * (2 * cov + _C2)
    den = (ma * ma + mb * mb + _C1) * (va + vb + _C2)
    scores = num / den
    structured = (va > 25) | (vb > 25)
    if not structured.any():
        structured = np.ones_like(scores, dtype=bool)
    return float(((scores < block_threshold) & structured).sum() / structured.sum())


def crop_roi(frame: np.ndarray, roi: Optional[tuple[float, float, float, float]]) -> np.ndarray:
    """只比较指定区域（归一化坐标）。讲师头像/弹幕在 ROI 外怎么动都不算换页。"""
    if not roi:
        return frame
    h, w = frame.shape
    x1, y1, x2, y2 = roi
    px1, px2 = int(round(x1 * w)), int(round(x2 * w))
    py1, py2 = int(round(y1 * h)), int(round(y2 * h))
    px1, px2 = min(px1, w - 1), max(min(px2, w), min(px1, w - 1) + 1)
    py1, py2 = min(py1, h - 1), max(min(py2, h), min(py1, h - 1) + 1)
    return frame[py1:py2, px1:px2]


class Detector:
    """换页判定三状态机（移植自 course2md 的 slide-detect/detector.rs）。

    状态：last_emitted（上一页）、candidate（候选画面）、candidate_first/last。
    规则：
      · 画面回到上一页 → 候选是过渡态，丢弃（翻页翻到一半又翻回去）
      · 候选自己又变了 → 重新计时（PPT 动画/逐行出现的板书）
      · 稳定满 stable_secs 且距上次发射满 cooldown → 发射，onset 保留首次出现时间
      · 视频结束时强制收尾，最后一页不丢
    cooldown 只限制发射频率，不限制检测：冷却期内换页，onset 仍记真实出现时间。
    """

    def __init__(self, similarity: float, change_ratio: float, cooldown: float, stable: float,
                 roi: Optional[tuple[float, float, float, float]]):
        self.similarity = similarity
        self.change_ratio = change_ratio
        self.cooldown = cooldown
        self.stable = stable
        self.roi = roi
        self.last_emitted: Optional[np.ndarray] = None
        self.candidate: Optional[np.ndarray] = None
        self.candidate_first: Optional[float] = None
        self.candidate_last: Optional[float] = None
        self.last_emit = -math.inf
        self.compares = 0
        # 补发保护：候选被替换时，若它已经稳定但被 cooldown 挡住，可以补发；
        # 但两次发射仍至少间隔 cooldown/2（不低于 2s），避免快速滚动画面刷屏。
        self.soft_gap = max(2.0, cooldown * 0.5)

    def _differs(self, image: np.ndarray, compared: np.ndarray) -> bool:
        self.compares += 1
        if image.shape != compared.shape:
            return True
        return picture_diff(image, compared, self.similarity) > self.change_ratio

    def _settled(self) -> bool:
        return (self.candidate is not None
                and self.candidate_first is not None
                and self.candidate_last is not None
                and self.candidate_last - self.candidate_first >= self.stable - 1e-9)

    def _emit(self) -> tuple[float, float]:
        onset, capture = self.candidate_first, self.candidate_last
        self.last_emitted = self.candidate
        self.candidate = None
        self.candidate_first = None
        self.candidate_last = None
        self.last_emit = capture
        return onset, capture

    def push(self, t: float, frame: np.ndarray) -> list[tuple[float, float]]:
        """喂一帧；返回本次要发射的页面（通常 0 或 1 个，补发时可能 1 个）。"""
        events: list[tuple[float, float]] = []
        compared = crop_roi(frame, self.roi)
        if self.last_emitted is not None and not self._differs(self.last_emitted, compared):
            # 画面回到上一页：候选只是过渡态
            self.candidate = None
            self.candidate_first = None
            self.candidate_last = None
            return events
        if self.candidate is None or self._differs(self.candidate, compared):
            # 候选即将被替换。若旧候选已经稳定、只是被 cooldown 压住，先补发，
            # 否则短于 cooldown 的页面会被整页吞掉（6 秒一页的快速例题很常见）。
            if self._settled() and (self.candidate_last - self.last_emit) >= self.soft_gap - 1e-9:
                events.append(self._emit())
            self.candidate = compared.copy()
            self.candidate_first = t
        self.candidate_last = t
        if self._settled() and (t - self.last_emit >= self.cooldown - 1e-9):
            events.append(self._emit())
        return events

    def finish(self) -> Optional[tuple[float, float]]:
        if not self._settled():
            return None
        return self.candidate_first, self.candidate_last


# --------------------------------------------------------------------------- #
# 视频获取（视频流只是中间产物，默认取完即删）
# --------------------------------------------------------------------------- #
def _looks_like_url(s: str) -> bool:
    return s.startswith("http://") or s.startswith("https://")


def platform_url(source: str, platform: str) -> str:
    if _looks_like_url(source):
        return source
    if platform == "bilibili":
        m = re.match(r"^(BV[a-zA-Z0-9]+)[_?&](?:p|P)?(\d+)$", source)
        if m:
            return f"https://www.bilibili.com/video/{m.group(1)}?p={m.group(2)}"
        return f"https://www.bilibili.com/video/{source}"
    return source


def ensure_video(source: str, platform: str, video_id: str, max_height: int) -> tuple[Path, bool]:
    """返回 (视频路径, 是否为本次下载)。本地文件直接返回，永不删除。"""
    local = Path(source)
    if local.exists() and local.is_file():
        return local.resolve(), False
    import yt_dlp

    VIDEO_DIR.mkdir(parents=True, exist_ok=True)
    dest = VIDEO_DIR / f"{platform}_{video_id}.mp4"
    if dest.exists() and dest.stat().st_size > 1024 * 1024:
        return dest, False

    for stale in VIDEO_DIR.glob(f"{platform}_{video_id}.*"):
        stale.unlink(missing_ok=True)
    opts = {
        "format": f"bv*[height<={max_height}]/bv*[height<={max_height}]/b[height<={max_height}]/b",
        "outtmpl": str(VIDEO_DIR / f"{platform}_{video_id}.%(ext)s"),
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "socket_timeout": 30,
        "retries": 3,
        "noplaylist": True,
    }
    if platform == "bilibili":
        opts["proxy"] = ""  # 与 extract.py 一致：B站直连，不走系统代理
    url = platform_url(source, platform)
    log(f"[video] 下载视频流（≤{max_height}p）：{url}")
    with yt_dlp.YoutubeDL(opts) as ydl:
        ydl.extract_info(url, download=True)
    candidates = [p for p in VIDEO_DIR.glob(f"{platform}_{video_id}.*") if p.suffix != ".part"]
    if not candidates:
        raise RuntimeError("视频下载失败：未找到输出文件")
    got = max(candidates, key=lambda p: p.stat().st_size)
    if got.stat().st_size < 1024 * 1024:
        raise RuntimeError(f"视频下载结果异常：{got.name} 仅 {got.stat().st_size} 字节")
    if got != dest:
        got.replace(dest)
    return dest, True


# --------------------------------------------------------------------------- #
# 定时采样兜底与去重
# --------------------------------------------------------------------------- #
def frame_budget(duration: float, cap: int = FRAME_CAP) -> int:
    """按片长给定时采样的目标帧数。纯画面/无换页视频用。"""
    if duration <= 30:
        target = max(12, round(duration))
    elif duration <= 60:
        target = 40
    elif duration <= 180:
        target = 60
    elif duration <= 600:
        target = 80
    else:
        target = 100
    return min(target, cap)


def dhash(path: Path) -> int:
    """64 位差值哈希。只做区域采样后的近重复过滤，不承担"换页"判定。"""
    from PIL import Image
    with Image.open(path) as img:
        g = img.convert("L").resize((9, 8))
        # Pillow 12 起 getdata 弃用；旧版本没有新接口，按可用性回退
        getter = getattr(g, "get_flattened_data", None)
        px = list(getter() if getter else g.getdata())
    bits = 0
    for row in range(8):
        for col in range(8):
            left = px[row * 9 + col]
            right = px[row * 9 + col + 1]
            bits = (bits << 1) | (1 if left > right else 0)
    return bits


def hamming(a: int, b: int) -> int:
    return bin(a ^ b).count("1")


def dedupe_frames(frames: list[dict], pinned_every: int = 0) -> list[dict]:
    """按 dHash 去掉近重复帧。pinned_every>0 时每隔 N 帧强制保留一张。

    为什么保留 pinned：dHash 只感知亮度，按钮变红、结果变绿可能哈希全同，
    操作流会塌成一帧。等间距钉住几张，中间态不会全丢。
    """
    kept: list[dict] = []
    hashes: list[int] = []
    for i, fr in enumerate(frames):
        h = dhash(Path(fr["_path"]))
        pinned = pinned_every > 0 and i % pinned_every == 0
        if pinned or not hashes or all(hamming(h, k) > 6 for k in hashes):
            kept.append(fr)
            hashes.append(h)
    return kept


# --------------------------------------------------------------------------- #
# OCR
# --------------------------------------------------------------------------- #
def ocr_images(paths: list[Path], stats_out: Optional[dict[str, dict]] = None) -> dict[str, str]:
    """批量 OCR。缺依赖或单张失败都只降级，不阻断整条管线。

    为什么用 rapidocr 而不是 tesseract：本机没有 tesseract，rapidocr_onnxruntime
    已装且中文效果更好；OCR 结果只作为检索索引与术语校对源，不当作画面的
    权威转写——command flag、l/1/I、O/0 都可能识别错，关键内容仍需看图。
    """
    try:
        from rapidocr_onnxruntime import RapidOCR
    except Exception:
        log("[ocr] 未安装 rapidocr-onnxruntime，跳过 OCR（截图仍会生成）")
        return {}
    engine = RapidOCR()
    out: dict[str, str] = {}
    for i, p in enumerate(paths, 1):
        try:
            result, _ = engine(str(p))
            lines = []
            total_boxes = 0
            low_conf_count = 0
            for item in result or []:
                if len(item) < 3:
                    continue
                total_boxes += 1
                text, score = str(item[1]).strip(), float(item[2])
                if score < OCR_MIN_SCORE:
                    low_conf_count += 1
                elif len(text) >= OCR_MIN_CHARS:
                    lines.append(text)
            out[p.name] = "\n".join(lines)
            if stats_out is not None:
                stats_out[p.name] = {
                    "total_boxes": total_boxes,
                    "low_conf_count": low_conf_count,
                    "low_conf_ratio": round(low_conf_count / total_boxes, 3) if total_boxes else 0.0,
                }
        except Exception as exc:
            log(f"[ocr] {p.name} 失败：{exc}")
            out[p.name] = ""
            if stats_out is not None:
                stats_out[p.name] = {"total_boxes": 0, "low_conf_count": 0, "low_conf_ratio": 0.0}
        if i % 20 == 0:
            log(f"[ocr] {i}/{len(paths)}")
    return out


# --------------------------------------------------------------------------- #
# 字幕对齐（移植 course2md 的 timeline merge 规则）
# --------------------------------------------------------------------------- #
_BREAKS = "。！？；：，、,.!?;: "
_BREAK_WINDOW = 6
_PARAGRAPH_GAP = 2.0
_PARAGRAPH_MAX = 220
_FILLERS = {"嗯", "呃", "额", "啊", "哦", "唔", "唉", "诶", "噢"}


def _snap_to_natural_break(chars: list[str], ideal: int, lo: int, hi: int) -> Optional[int]:
    for offset in range(_BREAK_WINDOW + 1):
        for cand in (ideal - offset, ideal + offset):
            if cand < lo or cand > hi:
                continue
            if 1 <= cand <= len(chars) and chars[cand - 1] in _BREAKS:
                return cand
    return None


def split_at_natural_boundaries(seg: dict, boundaries: list[float]) -> list[dict]:
    """字幕片段跨越截图边界时，只在标点/空格处拆；找不到就整段保留。

    为什么宁可不拆：从词中间截断会让两个 section 各拿半句话，读者和模型
    都读不通；边界少一点比语义碎掉更可接受。
    """
    inner = [b for b in boundaries if seg["start"] + 0.3 < b < seg["end"] - 0.3]
    if not inner:
        return [seg]
    points = [seg["start"], *inner, seg["end"]]
    chars = list(seg["text"])
    total = max(1e-6, seg["end"] - seg["start"])
    cuts: list[int] = []
    char_pos = 0
    for idx, window in enumerate(zip(points, points[1:])):
        if idx + 2 == len(points):
            end_char = len(chars)
        else:
            ideal = round(len(chars) * ((window[1] - seg["start"]) / total))
            pos = _snap_to_natural_break(chars, ideal, char_pos + 1, len(chars))
            if pos is None:
                return [seg]
            end_char = pos
        cuts.append(end_char)
        char_pos = end_char
    pieces = []
    start_char = 0
    for (t0, t1), end_char in zip(zip(points, points[1:]), cuts):
        pieces.append({"start": t0, "end": t1, "text": "".join(chars[start_char:end_char])})
        start_char = end_char
    return pieces


def _append_text(paragraph: str, nxt: str) -> str:
    """拉丁文之间补空格；CJK 直接相连。"""
    if not paragraph:
        return nxt
    prev = paragraph.rstrip(".,!?:;)]}\"'")
    if prev and nxt and prev[-1].isalnum() and ord(prev[-1]) < 0x2E80 and nxt[0].isalnum() and ord(nxt[0]) < 0x2E80:
        return paragraph + " " + nxt
    return paragraph + nxt


def _is_filler(text: str) -> bool:
    return text.strip(" ，。！？、,.!?：:；;\"'“”‘’（）()【】[]") in _FILLERS


def coalesce(pieces: list[dict]) -> str:
    """把同一张截图下的零碎字幕并成自然段，丢掉单独成条的纯语气词。"""
    paragraphs: list[str] = []
    cur: Optional[dict] = None
    for piece in pieces:
        text = piece["text"].strip()
        if not text or _is_filler(text):
            continue
        if cur and (piece["start"] - cur["end"] > _PARAGRAPH_GAP
                    or len(cur["text"]) + len(text) > _PARAGRAPH_MAX):
            paragraphs.append(cur["text"])
            cur = None
        if cur:
            cur["text"] = _append_text(cur["text"], text)
            cur["end"] = piece["end"]
        else:
            cur = {"start": piece["start"], "end": piece["end"], "text": text}
    if cur:
        paragraphs.append(cur["text"])
    return "\n".join(paragraphs)


def find_run_dir(video_id: str) -> Optional[Path]:
    """在 extract.py 的 RUNS_DIR 里找该视频最近一次转写目录。"""
    best: Optional[tuple[float, Path]] = None
    if not RUNS_DIR.exists():
        return None
    for d in RUNS_DIR.iterdir():
        manifest = d / "manifest.json"
        if not manifest.is_file():
            continue
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
        except Exception:
            continue
        if data.get("video_id") != video_id:
            continue
        if not list(d.glob("chunk_*.json")):
            continue
        mtime = manifest.stat().st_mtime
        if best is None or mtime > best[0]:
            best = (mtime, d)
    return best[1] if best else None


def load_segments(transcript: Optional[str], video_id: str) -> list[dict]:
    """读取转写片段。支持 extract run 目录、单个 chunk JSON、{"segments": []}。"""
    if transcript and transcript != "auto":
        p = Path(transcript)
        if p.is_dir():
            run_dir: Optional[Path] = p
        elif p.is_file():
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                return []
            segs = data.get("segments", []) if isinstance(data, dict) else data
            return sorted(({"start": float(s["start"]), "end": float(s["end"]), "text": str(s["text"]).strip()}
                           for s in segs if s.get("text")), key=lambda s: s["start"])
        else:
            run_dir = None
    else:
        run_dir = find_run_dir(video_id)
    if not run_dir:
        return []
    segs: list[dict] = []
    for cf in sorted(run_dir.glob("chunk_*.json")):
        try:
            data = json.loads(cf.read_text(encoding="utf-8"))
        except Exception:
            continue
        for s in data.get("segments", []):
            text = str(s.get("text", "")).strip()
            if text:
                segs.append({"start": float(s["start"]), "end": float(s["end"]), "text": text})
    segs.sort(key=lambda s: s["start"])
    # 分块边界可能产生重复片段（相邻块各留一句），按 (start,end,text) 去重
    deduped: list[dict] = []
    seen = set()
    for s in segs:
        key = (round(s["start"], 2), round(s["end"], 2), s["text"])
        if key not in seen:
            seen.add(key)
            deduped.append(s)
    return deduped


def assign_speech(slides: list[dict], segments: list[dict]) -> None:
    """按时间中点把字幕片段归属到截图，跨越边界时在标点处拆。"""
    if not slides or not segments:
        return
    boundaries = [s["onset"] for s in slides]
    buckets: list[list[dict]] = [[] for _ in slides]
    for seg in segments:
        for piece in split_at_natural_boundaries(seg, boundaries):
            mid = (piece["start"] + piece["end"]) / 2.0
            idx = bisect.bisect_right(boundaries, mid) - 1
            idx = max(0, min(idx, len(slides) - 1))
            buckets[idx].append(piece)
    for slide, pieces in zip(slides, buckets):
        slide["speech"] = coalesce(pieces)


# --------------------------------------------------------------------------- #
# 主流程
# --------------------------------------------------------------------------- #
def scan_slides(video: Path, duration: float, interval: float, similarity: float,
                change_ratio: float, cooldown: float, stable: float,
                roi: Optional[tuple[float, float, float, float]]
                ) -> list[tuple[float, float]]:
    width, height, _ = probe_video(video)
    sw = SCAN_WIDTH
    sh = scaled_height(width, height, sw)
    detector = Detector(similarity, change_ratio, cooldown, stable, roi)
    found: list[tuple[float, float]] = []
    sampled = 0
    expected = max(1, int(duration / interval))
    for t, frame in iter_scan_frames(video, sw, sh, interval):
        sampled += 1
        for onset, capture in detector.push(t, frame):
            found.append((onset, capture))
            log(f"[scan] 检出第 {len(found)} 页 @ {fmt_ts(onset)}（取图 {fmt_ts(capture)}）")
        if sampled % 120 == 0:
            log(f"[scan] {sampled}/{expected} 帧，已检出 {len(found)} 页")
    tail = detector.finish()
    if tail:
        found.append(tail)
        log(f"[scan] 收尾补第 {len(found)} 页 @ {fmt_ts(tail[0])}")
    log(f"[scan] 完成：{sampled} 帧，{len(found)} 页，SSIM 比较 {detector.compares} 次")
    return found


def build_slides(video: Path, times: list[tuple[float, float]], frames_dir: Path) -> list[dict]:
    slides = []
    for i, (onset, capture) in enumerate(times, 1):
        dest = frames_dir / f"slide_{i:04d}.jpg"
        if not extract_frame(video, capture, dest):
            log(f"[frame] 取图失败 @ {fmt_ts(capture)}，跳过")
            continue
        slides.append({
            "index": len(slides) + 1,
            "onset": round(onset, 3),
            "capture": round(capture, 3),
            "onset_str": fmt_ts(onset),
            "image": f"frames/{dest.name}",
            "_path": str(dest),
        })
    return slides


def fill_gaps(video: Path, slides: list[dict], duration: float, frames_dir: Path,
              max_frames: int) -> list[dict]:
    """补充盲区。覆盖率不看帧数，看"有没有超过 120 秒没人看过"。

    去重和静默期都可能让一段画面整段消失（比如连续几页外观相似），
    这里在超过阈值的空档里按等分补帧，保证时间线不出现大段空白。
    """
    if not slides:
        return slides
    room = max_frames - len(slides)
    if room <= 0:
        return slides
    marks = [0.0] + [s["onset"] for s in slides] + [duration]
    wanted: list[float] = []
    for a, b in zip(marks, marks[1:]):
        span = b - a
        if span <= MAX_UNOBSERVED_S:
            continue
        n = int(span // MAX_UNOBSERVED_S)
        step = span / (n + 1)
        wanted.extend(a + step * (i + 1) for i in range(n))
    added = []
    for t in wanted[:room]:
        dest = frames_dir / f"gap_{int(t * 1000):08d}.jpg"
        if not extract_frame(video, t, dest):
            continue
        added.append({
            "index": 0, "onset": round(t, 3), "capture": round(t, 3),
            "onset_str": fmt_ts(t), "image": f"frames/{dest.name}",
            "_path": str(dest), "_gap": True,
        })
    if added:
        log(f"[coverage] 补充 {len(added)} 张盲区采样帧")
    return sorted(slides + added, key=lambda s: s["onset"])


def interval_fallback(video: Path, duration: float, frames_dir: Path, target: int) -> list[dict]:
    """无换页视频（纯动画面/摄像头）的兜底：定时采样 + dHash 去重。"""
    step = max(1.0, duration / max(1, target))
    raw: list[dict] = []
    t = 0.0
    idx = 0
    while t < duration and idx < target:
        dest = frames_dir / f"iv_{idx:04d}.jpg"
        if extract_frame(video, t, dest):
            raw.append({"index": 0, "onset": round(t, 3), "capture": round(t, 3),
                        "onset_str": fmt_ts(t), "image": f"frames/{dest.name}",
                        "_path": str(dest)})
        t += step
        idx += 1
    if len(raw) > 8:
        pinned = max(2, len(raw) // 8)
        raw = dedupe_frames(raw, pinned_every=pinned)
    for i, s in enumerate(raw, 1):
        s["index"] = i
    return raw


def merge_by_ocr(slides: list[dict], ocr_map: dict[str, str], threshold: float) -> list[dict]:
    """把"屏幕文字几乎没变"的连续截图合并成一页，只留最后一张。

    【为什么需要】真实录屏里，讲师手写批注、鼠标移动、烧录字幕都会让画面
    持续变化，换页检测会产出上百张几乎同一份试卷的截图（实测 15 分钟视频
    143 张，其中绝大多数 OCR 文本完全相同）。按 OCR 文本相似度合并，15 分钟
    可以收敛到 20~30 个真实内容状态。

    【为什么留最后一张】同一状态里，后面的帧包含更完整的批注/滚动内容。
    合并后的 onset 取组内第一张（用于对齐字幕），capture 与 image 取最后一张。

    OCR 为空的一律不合并：没有文本证据时不能假设"画面没变"。
    """
    if threshold <= 0 or len(slides) < 2:
        return slides

    def norm(text: str) -> str:
        return "".join(text.split())

    groups: list[list[dict]] = []
    for s in slides:
        s_text = norm(ocr_map.get(Path(s["_path"]).name, ""))
        if not groups:
            groups.append([s])
            continue
        prev = groups[-1][-1]
        prev_text = norm(ocr_map.get(Path(prev["_path"]).name, ""))
        if s_text and prev_text and difflib.SequenceMatcher(None, prev_text, s_text).ratio() >= threshold:
            groups[-1].append(s)
        else:
            groups.append([s])

    merged: list[dict] = []
    dropped_paths: list[Path] = []
    for group in groups:
        first, last = group[0], group[-1]
        item = dict(last)
        item["onset"] = first["onset"]
        item["onset_str"] = first["onset_str"]
        item["merged_frames"] = len(group)
        merged.append(item)
        dropped_paths.extend(Path(x["_path"]) for x in group[:-1])
    for p in dropped_paths:
        p.unlink(missing_ok=True)
    if dropped_paths:
        log(f"[merge] OCR 文本相同的连续帧合并，去掉 {len(dropped_paths)} 张重复截图")
    return merged


def params_match(old: dict, new: dict) -> bool:
    keys = ("video_id", "interval", "similarity", "change_ratio", "cooldown", "stable", "strategy", "roi", "merge_ocr")
    return all(old.get("params", {}).get(k) == new.get(k) for k in keys if k != "video_id") \
        and old.get("video_id") == new.get("video_id")


def cmd_extract(args) -> int:
    source = args.source
    video_id = resolve_video_id(source, args.video_id)
    out = Path(args.out).expanduser().resolve()
    frames_dir = out / "frames"
    timeline_path = out / "timeline.json"
    out.mkdir(parents=True, exist_ok=True)

    params = {
        "interval": args.interval,
        "similarity": args.similarity,
        "change_ratio": args.change_ratio,
        "cooldown": args.cooldown,
        "stable": args.stable,
        "strategy": args.strategy,
        "roi": list(args.roi) if args.roi else None,
        "max_height": args.max_height,
        "merge_ocr": args.merge_ocr,
    }
    if timeline_path.exists() and not args.force:
        try:
            old = json.loads(timeline_path.read_text(encoding="utf-8"))
            if params_match(old, {"video_id": video_id, **params}) and any(frames_dir.glob("*.jpg")):
                log(f"[skip] 已存在时间线（{len(old.get('slides', []))} 张），用 --force 重建：{timeline_path}")
                return 0
        except Exception:
            pass

    video, downloaded = ensure_video(source, args.platform, video_id, args.max_height)
    try:
        width, height, duration = probe_video(video)
        log(f"[probe] {width}x{height}，时长 {fmt_ts(duration)}")

        strategy = args.strategy
        slides: list[dict] = []
        if strategy in ("slide", "auto"):
            times = scan_slides(video, duration, args.interval, args.similarity,
                                args.change_ratio, args.cooldown, args.stable, args.roi)
            slides = build_slides(video, times, frames_dir)
            if not slides:
                log("[fallback] 未检出换页画面，切换定时采样")
                strategy = "interval"
        if strategy == "interval":
            slides = interval_fallback(video, duration, frames_dir, args.max_frames)
        else:
            before = len(slides)
            slides = fill_gaps(video, slides, duration, frames_dir, args.max_frames)
            if len(slides) != before:
                strategy = "mixed"

        if not slides:
            log("[error] 没有取到任何画面帧")
            return 1

        # 重新编号，保证 image 文件名与 index 一致（gap 帧按时间插入）
        slides.sort(key=lambda s: s["onset"])
        for i, s in enumerate(slides, 1):
            s["index"] = i

        ocr_stats: dict[str, dict] = {}
        ocr_map = ocr_images([Path(s["_path"]) for s in slides], stats_out=ocr_stats) if args.ocr != "off" else {}
        slides = merge_by_ocr(slides, ocr_map, args.merge_ocr)
        for i, s in enumerate(slides, 1):
            s["index"] = i
        segments = load_segments(args.transcript, video_id)
        if segments:
            log(f"[align] 读取 {len(segments)} 条转写片段")
        else:
            log("[align] 未找到转写片段，speech 字段留空（只产出画面证据）")
        assign_speech(slides, segments)

        payload_slides = []
        for s in slides:
            item = {k: v for k, v in s.items() if not k.startswith("_")}
            fname = Path(s["_path"]).name
            item["ocr"] = ocr_map.get(fname, "")
            item["ocr_chars"] = len(item["ocr"])
            item["speech"] = s.get("speech", "")
            cues = detect_visual_cues(item["speech"])
            item["visual_cue"] = bool(cues)
            item["cue_terms"] = cues
            ocr_meta = ocr_stats.get(fname)
            if ocr_meta:
                item["ocr_low_conf_ratio"] = ocr_meta["low_conf_ratio"]
            item["route_hint"] = route_hint(item["ocr"], cues, ocr_meta=ocr_meta)
            payload_slides.append(item)

        payload = {
            "version": TIMELINE_VERSION,
            "video_id": video_id,
            "source": source,
            "duration": round(duration, 3),
            "duration_str": fmt_ts(duration),
            "strategy": strategy,
            "params": params,
            "frames_kept": len(payload_slides),
            "speech_segments": len(segments),
            "slides": payload_slides,
        }
        atomic_write_json(timeline_path, payload)
        log(f"[done] {len(payload_slides)} 张截图 + timeline.json → {out}")
        print(str(timeline_path))
        return 0
    finally:
        if downloaded and not args.keep_video:
            video.unlink(missing_ok=True)
            log("[cleanup] 已删除中间视频，仅保留截图")


def cmd_align(args) -> int:
    """给已存在的 timeline.json 补/更新 speech 字段，不重新下载和扫描。

    转写与取帧是两条独立管线，谁先跑完都不该逼另一条重跑：视频流取完就删，
    重扫一次要重新下载。所以对齐允许事后补做。
    """
    out = Path(args.dir).expanduser().resolve()
    timeline_path = out / "timeline.json"
    if not timeline_path.exists():
        log(f"[error] 不存在：{timeline_path}")
        return 1
    data = json.loads(timeline_path.read_text(encoding="utf-8"))
    segments = load_segments(args.transcript, data.get("video_id", ""))
    if not segments:
        log("[error] 未找到转写片段；请确认 extract.py 已完成，或显式传 --transcript")
        return 1
    assign_speech(data.get("slides", []), segments)
    data["speech_segments"] = len(segments)
    atomic_write_json(timeline_path, data)
    log(f"[align] {len(data.get('slides', []))} 张截图已对齐 {len(segments)} 条转写片段")
    return 0


def cmd_frame_at(args) -> int:
    source = args.source
    video_id = resolve_video_id(source, args.video_id)
    out = Path(args.out).expanduser().resolve()
    frames_dir = out / "frames"
    frames_dir.mkdir(parents=True, exist_ok=True)
    video, downloaded = ensure_video(source, args.platform, video_id, args.max_height)
    try:
        produced = []
        for i, ts in enumerate(args.times, 1):
            t = parse_ts(ts)
            dest = frames_dir / f"at_{int(t * 1000):08d}.jpg"
            if extract_frame(video, t, dest):
                produced.append({"time": t, "path": str(dest)})
                print(f"{fmt_ts(t)}\t{dest}")
            else:
                log(f"[warn] 取图失败：{ts}")
        if not produced:
            return 1
        timeline_path = out / "timeline.json"
        if timeline_path.exists() and args.append:
            payload = json.loads(timeline_path.read_text(encoding="utf-8"))
            for p in produced:
                payload["slides"].append({
                    "index": len(payload["slides"]) + 1,
                    "onset": round(p["time"], 3), "capture": round(p["time"], 3),
                    "onset_str": fmt_ts(p["time"]),
                    "image": f"frames/{Path(p['path']).name}",
                    "ocr": "", "speech": "", "manual": True,
                })
            payload["slides"].sort(key=lambda s: s["onset"])
            atomic_write_json(timeline_path, payload)
            log(f"[timeline] 已追加 {len(produced)} 张定向截图")
        return 0
    finally:
        if downloaded and not args.keep_video:
            video.unlink(missing_ok=True)


def cmd_index(args) -> int:
    timeline_path = Path(args.dir).expanduser().resolve() / "timeline.json"
    if not timeline_path.exists():
        log(f"[error] 不存在：{timeline_path}")
        return 1
    data = json.loads(timeline_path.read_text(encoding="utf-8"))
    print(f"{data.get('duration_str')}  strategy={data.get('strategy')}  "
          f"frames={data.get('frames_kept')}  speech_segments={data.get('speech_segments')}")
    for s in data.get("slides", []):
        ocr = (s.get("ocr") or "").replace("\n", " / ")
        if len(ocr) > 70:
            ocr = ocr[:70] + "…"
        speech = (s.get("speech") or "").replace("\n", " ")
        if len(speech) > 50:
            speech = speech[:50] + "…"
        print(f"{s['index']:>3}  {s.get('onset_str', fmt_ts(s['onset']))}  {s['image']}")
        if ocr:
            print(f"     OCR: {ocr}")
        if speech:
            print(f"     讲: {speech}")
    return 0


def cmd_crop(args) -> int:
    """从整帧里裁出与某段文字对应的区域。

    【为什么需要】整帧截图把 WPS 工具栏、页码、无关题目一起带进笔记，图里的
    有效信息占比很低。图片的唯一职责是服务笔记质量，所以默认应该裁到"这句话
    /这个公式所在的区域"，而不是整屏。

    两种定位方式：
      --query 关键词：跑 OCR 找到包含该文字的文本框，取并集后加 padding；
      --box x1,y1,x2,y2：归一化坐标，人工指定。
    """
    image = Path(args.image).expanduser().resolve()
    if not image.is_file():
        log(f"[error] 图片不存在：{image}")
        return 1
    from PIL import Image
    im = Image.open(image).convert("RGB")
    width, height = im.size

    if args.box:
        try:
            x1, y1, x2, y2 = (float(v) for v in args.box.split(","))
        except Exception:
            log("[error] --box 需要 4 个归一化数字：x1,y1,x2,y2")
            return 2
        left, top = int(x1 * width), int(y1 * height)
        right, bottom = int(x2 * width), int(y2 * height)
    else:
        if not args.query:
            log("[error] 需要 --query 关键词或 --box 坐标")
            return 2
        try:
            from rapidocr_onnxruntime import RapidOCR
        except Exception:
            log("[error] 未安装 rapidocr-onnxruntime，无法按文字定位；请改用 --box")
            return 2
        result, _ = RapidOCR()(str(image))
        hits = []
        hit_idx = []
        for idx, item in enumerate(result or []):
            if len(item) < 3:
                continue
            box, text, score = item[0], str(item[1]), float(item[2])
            if score >= OCR_MIN_SCORE and args.query in text:
                hits.append((min(p[0] for p in box), min(p[1] for p in box),
                             max(p[0] for p in box), max(p[1] for p in box)))
                hit_idx.append(idx)
        if not hits:
            log(f"[error] 图里没有找到「{args.query}」")
            return 1
        # 单行匹配往往只是题干的一句话。默认向下/向上各扩若干行，把整道题
        # （题干 + 四个选项）一起裁进来，否则会裁出半道题。
        if args.lines and hit_idx:
            lo = max(0, min(hit_idx) - args.lines)
            hi = min(len(result) - 1, max(hit_idx) + args.lines)
            hits = []
            for item in result[lo:hi + 1]:
                if len(item) < 3 or float(item[2]) < OCR_MIN_SCORE:
                    continue
                box = item[0]
                hits.append((min(p[0] for p in box), min(p[1] for p in box),
                             max(p[0] for p in box), max(p[1] for p in box)))
        left = int(min(h[0] for h in hits))
        top = int(min(h[1] for h in hits))
        right = int(max(h[2] for h in hits))
        bottom = int(max(h[3] for h in hits))
        span = max(right - left, bottom - top)
        pad = int(span * max(0.0, args.pad))
        left, top = left - pad, top - pad
        right, bottom = right + pad, bottom + pad

    left, top = max(0, min(left, width - 1)), max(0, min(top, height - 1))
    right, bottom = max(left + 1, min(right, width)), max(top + 1, min(bottom, height))
    if right - left < 16 or bottom - top < 16:
        log("[error] 裁剪区域过小，检查 --query/--box")
        return 1
    out = Path(args.out).expanduser() if args.out else image.with_name(f"{image.stem}_crop.jpg")
    im.crop((left, top, right, bottom)).save(out, quality=95)
    print(str(out))
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="video2obsidian 画面证据提取器")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p: argparse.ArgumentParser) -> None:
        p.add_argument("source", help="视频 URL 或本地文件")
        p.add_argument("--out", required=True, help="工作目录（timeline.json 与 frames/ 的输出位置）")
        p.add_argument("--platform", default="bilibili")
        p.add_argument("--video-id", default=None)
        p.add_argument("--max-height", type=int, default=DEFAULT_MAX_HEIGHT)
        p.add_argument("--keep-video", action="store_true", help="保留中间视频（默认取完帧即删）")

    ex = sub.add_parser("extract", help="扫描换页、取帧、OCR、对齐字幕，产出 timeline.json")
    common(ex)
    ex.add_argument("--transcript", default="auto",
                    help="extract.py 的 run 目录、chunk JSON 或 single segments JSON；auto=自动查找")
    ex.add_argument("--strategy", choices=["auto", "slide", "interval"], default="auto")
    ex.add_argument("--interval", type=float, default=DEFAULT_INTERVAL)
    ex.add_argument("--similarity", type=float, default=DEFAULT_SIMILARITY,
                    help="单图块 SSIM 阈值：低于此值算该图块变化")
    ex.add_argument("--change-ratio", type=float, default=DEFAULT_CHANGE_RATIO,
                    help="变化图块占比超过此值算换页（默认 0.02；实测换页约 0.2）")
    ex.add_argument("--cooldown", type=float, default=DEFAULT_COOLDOWN)
    ex.add_argument("--stable", type=float, default=DEFAULT_STABLE)
    ex.add_argument("--roi", default=None, help="只比较该区域，格式 x1,y1,x2,y2（归一化 0-1）")
    ex.add_argument("--max-frames", type=int, default=FRAME_CAP)
    ex.add_argument("--ocr", choices=["auto", "off"], default="auto")
    ex.add_argument("--merge-ocr", type=float, default=0.85,
                    help="连续截图 OCR 文本相似度≥此值时合并（0=关闭；默认 0.85）")
    ex.add_argument("--force", action="store_true")

    fa = sub.add_parser("frame-at", help="按指定时间点定向取帧")
    common(fa)
    fa.add_argument("times", nargs="+", help="时间点，如 05:32 12:10 或 332")
    fa.add_argument("--append", action="store_true", help="把定向帧追加进已有 timeline.json")

    ix = sub.add_parser("index", help="打印 timeline.json 摘要")
    ix.add_argument("dir")

    al = sub.add_parser("align", help="给已有 timeline.json 补对齐字幕（不重扫视频）")
    al.add_argument("dir")
    al.add_argument("--transcript", default="auto",
                    help="extract.py 的 run 目录、chunk JSON 或 single segments JSON；auto=自动查找")

    cr = sub.add_parser("crop", help="按关键词或坐标从整帧中裁出对应信息区域")
    cr.add_argument("image")
    cr.add_argument("--query", default=None, help="要定位的文字（OCR 子串匹配）")
    cr.add_argument("--box", default=None, help="归一化坐标 x1,y1,x2,y2")
    cr.add_argument("--pad", type=float, default=0.15, help="匹配框外的留白比例（默认 0.15）")
    cr.add_argument("--lines", type=int, default=0,
                    help="以匹配行为中心，向上/向下各扩 N 行（整道题建议 3~5）")
    cr.add_argument("--out", default=None)
    return ap


def main() -> int:
    ap = build_parser()
    args = ap.parse_args()
    if args.cmd == "extract":
        if args.roi:
            try:
                roi = tuple(float(x) for x in args.roi.split(","))
                if len(roi) != 4:
                    raise ValueError
                args.roi = roi
            except Exception:
                ap.error("--roi 需要 4 个归一化数字：x1,y1,x2,y2")
        return cmd_extract(args)
    if args.cmd == "frame-at":
        return cmd_frame_at(args)
    if args.cmd == "align":
        return cmd_align(args)
    if args.cmd == "crop":
        return cmd_crop(args)
    return cmd_index(args)


if __name__ == "__main__":
    sys.exit(main())