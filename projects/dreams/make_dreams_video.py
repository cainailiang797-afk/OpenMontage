"""零 key 科普视频一条龙：渲染 9:16 竖屏 + Piper 离线 TTS + 卡点字幕烧录。

用法（在 OpenMontage 项目根目录）：
    python projects/dreams/make_dreams_video.py

前置：
    make setup    # 已建 .venv/ 并装好 piper-tts / Remotion 等

如果需要换选题/卡点/字幕，直接改 dreams-explainer.json 即可。
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
VOICES_DIR = ROOT / ".voices"
PROJ_DIR = ROOT / "projects" / "dreams"
PROPS_PATH = PROJ_DIR / "dreams-explainer.json"
COMPOSER_DIR = ROOT / "remotion-composer"
RENDER_SCRIPT = COMPOSER_DIR / "render_direct.mjs"
PIPER_BIN = ROOT / ".venv" / "bin" / "piper"
NODE_BIN = shutil.which("node") or "node"
FFMPEG_BIN = shutil.which("ffmpeg") or "ffmpeg"

# Piper 中文模型
# 主源：HuggingFace (rhasspy/piper-voices)
# 备用源：ModelScope 魔搭 (zhj314/vits-piper-zh_CN-huayan-medium)
PIPER_MODEL_NAME = "zh_CN-huayan-medium"
PIPER_SOURCES = [
    {
        "name": "HuggingFace",
        "onnx": f"https://huggingface.co/rhasspy/piper-voices/resolve/main/zh/zh_CN/huayan/medium/{PIPER_MODEL_NAME}.onnx",
        "json": f"https://huggingface.co/rhasspy/piper-voices/resolve/main/zh/zh_CN/huayan/medium/{PIPER_MODEL_NAME}.onnx.json",
    },
    {
        "name": "ModelScope",
        "onnx": f"https://www.modelscope.cn/models/zhj314/vits-piper-zh_CN-huayan-medium/resolve/master/{PIPER_MODEL_NAME}.onnx",
        "json": f"https://www.modelscope.cn/models/zhj314/vits-piper-zh_CN-huayan-medium/resolve/master/{PIPER_MODEL_NAME}.onnx.json",
    },
]


def log(msg: str) -> None:
    print(f"\n==> {msg}")


def run(cmd: list[str], cwd: Path | None = None) -> None:
    log(" ".join(cmd))
    subprocess.run(cmd, cwd=cwd, check=True)


# ---------------------------------------------------------------------------
# Step 1: 下载 Piper 中文模型
# ---------------------------------------------------------------------------

def step1_download_piper() -> tuple[Path, Path]:
    VOICES_DIR.mkdir(exist_ok=True)
    onnx = VOICES_DIR / f"{PIPER_MODEL_NAME}.onnx"
    cfg = VOICES_DIR / f"{PIPER_MODEL_NAME}.onnx.json"
    if onnx.exists() and cfg.exists() and onnx.stat().st_size > 50_000_000:
        log(f"Piper 模型已存在: {onnx.name} ({onnx.stat().st_size/1024/1024:.1f} MB)")
        return onnx, cfg

    last_err: Exception | None = None
    for src in PIPER_SOURCES:
        log(f"尝试从 {src['name']} 下载 Piper 模型...")
        try:
            for url, dest in [(src["onnx"], onnx), (src["json"], cfg)]:
                if dest.exists() and dest.stat().st_size > 50_000_000:
                    continue
                log(f"  下载 {dest.name} ...")
                urllib.request.urlretrieve(url, dest)
            if onnx.stat().st_size > 50_000_000:
                log(f"  下载完成：{onnx.stat().st_size/1024/1024:.1f} MB")
                return onnx, cfg
        except Exception as e:
            last_err = e
            log(f"  {src['name']} 失败：{e}")
            continue

    raise SystemExit(
        f"所有 Piper 模型源都失败：{last_err}\n"
        f"请手动从以下任一地址下载并放到 {onnx} 和 {cfg}：\n"
        + "\n".join(f"  {s['onnx']}" for s in PIPER_SOURCES)
    )


# ---------------------------------------------------------------------------
# Step 2: 渲染 9:16 竖屏无声视频
# ---------------------------------------------------------------------------

def step2_render_silent(vertical: bool = True) -> Path:
    out = PROJ_DIR / ("dreams_silent_9x16.mp4" if vertical else "dreams_silent_16x9.mp4")
    comp = "ExplainerVertical" if vertical else "Explainer"
    if out.exists() and out.stat().st_size > 0:
        log(f"无声视频已存在: {out.name} ({out.stat().st_size/1024/1024:.1f} MB)")
        return out

    cmd = [NODE_BIN, str(RENDER_SCRIPT), str(PROPS_PATH), str(out), comp]
    run(cmd, cwd=COMPOSER_DIR)
    log(f"无声视频已生成：{out}")
    return out


# ---------------------------------------------------------------------------
# Step 3: Piper 离线 TTS — 给每条 cut 合成配音
# ---------------------------------------------------------------------------

def step3_tts(model_onnx: Path, model_cfg: Path) -> Path:
    out_dir = PROJ_DIR / "tts"
    out_dir.mkdir(exist_ok=True)
    cuts = json.loads(PROPS_PATH.read_text(encoding="utf-8"))["cuts"]

    expected = []
    for cut in cuts:
        text = cut.get("text", "").strip()
        if not text or cut["type"] in ("stat_card", "bar_chart", "kpi_grid"):
            # 图表类 cut 用 caption 当配音
            text = cut.get("subtitle") or text
        if not text:
            continue
        wav = out_dir / f"{cut['id']}.wav"
        expected.append((cut["id"], wav, cut.get("in_seconds", 0)))
        if wav.exists() and wav.stat().st_size > 0:
            continue
        log(f"  TTS: {cut['id']} — {text[:30]}...")
        with wav.open("wb") as f:
            subprocess.run(
                [str(PIPER_BIN), "-m", str(model_onnx), "-c", str(model_cfg),
                 "-f", str(wav)],
                input=text.encode("utf-8"),
                check=True,
            )
    log(f"TTS 合成完成：{len(expected)} 段 → {out_dir}")
    return out_dir


# ---------------------------------------------------------------------------
# Step 4: 把每段 wav 按卡点拼接，并静音补齐空隙
# ---------------------------------------------------------------------------

def step4_concat_with_pacing(tts_dir: Path) -> Path:
    cuts = json.loads(PROPS_PATH.read_text(encoding="utf-8"))["cuts"]
    # 收集有配音的 cut
    segments = []
    for cut in cuts:
        wav = tts_dir / f"{cut['id']}.wav"
        if not wav.exists():
            continue
        in_s = cut["in_seconds"]
        out_s = cut["out_seconds"]
        segments.append((in_s, out_s, wav))

    if not segments:
        raise SystemExit("没有可拼接的 TTS 段")

    # 拼一段 ffmpeg filter：用 adelay + atrim 把每段 wav 按卡点放置
    parts = []
    inputs = []
    for i, (in_s, out_s, wav) in enumerate(segments):
        delay_ms = int(in_s * 1000)
        parts.append(f"[{i}:a]adelay={delay_ms}|{delay_ms}[a{i}]")
        inputs.extend(["-i", str(wav)])
    # mix
    mix_inputs = "".join(f"[a{i}]" for i in range(len(segments)))
    parts.append(f"{mix_inputs}amix=inputs={len(segments)}:dropout_transition=0[out]")

    # 总时长 = 最后一段 out_seconds + 0.5
    total_s = max(s[1] for s in segments) + 0.5
    out = PROJ_DIR / "voiceover_full.wav"
    if out.exists() and out.stat().st_size > 0:
        log(f"完整配音已存在：{out.name}")
        return out

    cmd = [FFMPEG_BIN, "-y", *inputs,
           "-filter_complex", ";".join(parts),
           "-map", "[out]",
           "-t", f"{total_s:.2f}",
           "-c:a", "pcm_s16le", str(out)]
    run(cmd)
    log(f"完整配音已生成：{out}")
    return out


# ---------------------------------------------------------------------------
# Step 5: 用 ffmpeg drawtext 烧录卡点字幕
# ---------------------------------------------------------------------------

def step5_burn_subtitles(voiceover: Path, video_silent: Path) -> Path:
    """两次渲染：先把字幕烧到原视频，再把配音合进去。"""
    # 兼容两种字段名：subtitles（新）或 captions（旧）
    data = json.loads(PROPS_PATH.read_text(encoding="utf-8"))
    captions = data.get("subtitles") or data.get("captions") or []
    out = PROJ_DIR / "dreams_with_subs.mp4"
    if out.exists() and out.stat().st_size > 0:
        log(f"带字幕视频已存在：{out.name}")
        return out

    # drawtext filter：每个 caption 一段；enable=between(t,start,end)
    fontfile = ""
    if sys.platform == "win32":
        # 用 Windows 自带的微软雅黑
        candidate = Path("C:/Windows/Fonts/msyh.ttc")
        if candidate.exists():
            fontfile = f"fontfile={str(candidate).replace(chr(92), '/')}:"
    elif sys.platform == "darwin":
        candidate = Path("/System/Library/Fonts/PingFang.ttc")
        if candidate.exists():
            fontfile = f"fontfile={candidate}:"
    else:
        # Linux：尝试常见中文字体
        for cand in [
            "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
        ]:
            if Path(cand).exists():
                fontfile = f"fontfile={cand}:"
                break

    filters = []
    for i, cap in enumerate(captions):
        text = cap["text"].replace(":", r"\:").replace("'", r"\'")
        fs = 56 if video_silent.parent.name == "dreams" else 56
        # 9:16 时字幕放在画面下方 80% 位置
        if "9x16" in video_silent.name:
            y_expr = "h*0.78"
            x_expr = "(w-text_w)/2"
        else:
            y_expr = "h*0.85"
            x_expr = "(w-text_w)/2"
        f = (f"drawtext={fontfile}text='{text}':"
             f"fontsize={fs}:fontcolor=white:borderw=4:bordercolor=black@0.7:"
             f"x={x_expr}:y={y_expr}:"
             f"enable=between(t\\,{cap['start']}\\,{cap['end']})")
        filters.append(f)

    cmd = [FFMPEG_BIN, "-y", "-i", str(video_silent),
           "-vf", ",".join(filters),
           "-c:v", "libx264", "-preset", "fast", "-crf", "22",
           str(out)]
    run(cmd)
    log(f"字幕烧录完成：{out}")
    return out


# ---------------------------------------------------------------------------
# Step 6: 合成最终视频（视频 + 配音）
# ---------------------------------------------------------------------------

def step6_finalize(video_with_subs: Path, voiceover: Path) -> Path:
    out = PROJ_DIR / "dreams_final.mp4"
    if out.exists() and out.stat().st_size > 0:
        log(f"最终视频已存在：{out.name}")
        return out

    cmd = [FFMPEG_BIN, "-y",
           "-i", str(video_with_subs),
           "-i", str(voiceover),
           "-c:v", "copy",
           "-c:a", "aac", "-b:a", "192k",
           "-shortest", str(out)]
    run(cmd)
    log(f"最终视频已生成：{out}")
    return out


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------

def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--vertical", action="store_true", default=True,
                        help="9:16 竖屏（默认）")
    parser.add_argument("--horizontal", dest="vertical", action="store_false",
                        help="16:9 横屏")
    parser.add_argument("--skip-tts", action="store_true",
                        help="跳过 TTS（无配音）")
    args = parser.parse_args()

    log(f"项目根目录：{ROOT}")
    log(f"Python venv：{ROOT / '.venv'}")
    log(f"Props JSON：{PROPS_PATH}")

    if not PROPS_PATH.exists():
        log(f"未找到 {PROPS_PATH}")
        return 1
    if not RENDER_SCRIPT.exists():
        log(f"未找到 {RENDER_SCRIPT}")
        return 1

    # 1. 视频骨架
    log("Step 2/6: 渲染无声视频...")
    video_silent = step2_render_silent(vertical=args.vertical)

    if args.skip_tts:
        log("已跳过 TTS 与字幕")
        return 0

    # 2. TTS + 拼接配音
    log("Step 1/6: 下载 Piper 中文模型...")
    model_onnx, model_cfg = step1_download_piper()
    log("Step 3/6: Piper 离线 TTS 合成...")
    tts_dir = step3_tts(model_onnx, model_cfg)
    log("Step 4/6: 按卡点拼接完整配音...")
    voiceover = step4_concat_with_pacing(tts_dir)

    # 3. 字幕 + 最终合成
    log("Step 5/6: 烧录卡点字幕...")
    video_with_subs = step5_burn_subtitles(voiceover, video_silent)
    log("Step 6/6: 合成最终视频...")
    final = step6_finalize(video_with_subs, voiceover)

    log(f"完成！最终视频：{final}")
    log(f"  大小：{final.stat().st_size/1024/1024:.1f} MB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
