"""大文件音频元数据探测与 FFmpeg 流式分窗解码模块。

核心原则：
1. 严禁一次性将数百 MB / 数 GB 的长音视频完整解码进内存导致 OOM。
2. 通过 FFmpeg 子进程管道（-ss / -t / -ac 1 / -ar 16000 / -f s16le pipe:1）按时间窗口流式读取，
   单次窗口（约 5 分钟）仅占用约 10~20 MB 内存，即使处理 10 小时视频也恒定低内存。
3. 在窗口尾部动态寻找静音能量低谷切割，杜绝硬切截断句子。
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

SUPPORTED_EXTENSIONS = {
    ".mp3",
    ".m4a",
    ".wav",
    ".aac",
    ".flac",
    ".mp4",
    ".mkv",
    ".ogg",
    ".opus",
    ".webm",
    ".wma",
}

SAMPLE_RATE = 16000


@dataclass
class MediaInfo:
    path: str
    filename: str
    size_bytes: int
    duration_sec: float
    format_name: str
    codec_name: str
    sample_rate: int
    channels: int
    ffmpeg_source: str

    @property
    def size_human(self) -> str:
        val = float(self.size_bytes)
        for unit in ("B", "KB", "MB", "GB", "TB"):
            if val < 1024.0 or unit == "TB":
                return f"{val:.1f} {unit}" if unit != "B" else f"{int(val)} B"
            val /= 1024.0
        return f"{val:.1f} TB"


def format_hms(seconds: float) -> str:
    """将秒数格式化为 HH:MM:SS。"""
    seconds = max(0.0, float(seconds))
    total_sec = int(round(seconds))
    h = total_sec // 3600
    m = (total_sec % 3600) // 60
    s = total_sec % 60
    return f"{h:02d}:{m:02d}:{s:02d}"


def resolve_ffmpeg_binary() -> tuple[str, str]:
    """解析可用的 FFmpeg 可执行文件路径（优先系统 PATH，其次常见安装路径，最后内置引擎）。"""
    sys_ffmpeg = shutil.which("ffmpeg")
    if sys_ffmpeg:
        return sys_ffmpeg, "系统 FFmpeg"

    if sys.platform == "win32":
        local_app = os.environ.get("LOCALAPPDATA", "")
        user_profile = os.environ.get("USERPROFILE", "")
        candidates: list[Path] = [
            Path("C:/ffmpeg/bin/ffmpeg.exe"),
            Path("C:/Program Files/ffmpeg/bin/ffmpeg.exe"),
            Path(user_profile) / "scoop" / "shims" / "ffmpeg.exe",
        ]
        winget_pkgs = Path(local_app) / "Microsoft" / "WinGet" / "Packages"
        if winget_pkgs.is_dir():
            for exe in winget_pkgs.glob("*FFmpeg*/**/ffmpeg.exe"):
                candidates.insert(0, exe)

        for cand in candidates:
            if cand.is_file():
                return str(cand), "本地 FFmpeg"

    try:
        import imageio_ffmpeg

        bundled = imageio_ffmpeg.get_ffmpeg_exe()
        if bundled and Path(bundled).is_file():
            return bundled, "内置 FFmpeg 引擎"
    except Exception:
        pass

    raise RuntimeError(
        "未检测到 FFmpeg 解码组件。请执行 `winget install Gyan.FFmpeg` 安装系统 FFmpeg，"
        "或运行 `pip install imageio-ffmpeg` 启用内置解码器。"
    )


def _subprocess_flags() -> dict[str, Any]:
    if sys.platform == "win32":
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {}


def probe_media_info(file_path: str) -> MediaInfo:
    """仅读取容器头部元数据，毫秒级探测数 GB 音视频的时长与编码格式（零全量解码）。"""
    p = Path(file_path)
    if not p.is_file():
        raise FileNotFoundError(f"找不到指定的音视频文件：{file_path}")

    ffmpeg_bin, ffmpeg_src = resolve_ffmpeg_binary()
    size_bytes = p.stat().st_size

    duration_sec = 0.0
    format_name = p.suffix.lstrip(".").upper() or "AUDIO"
    codec_name = "unknown"
    sr = 0
    channels = 0

    # 优先使用 PyAV 读取头部流信息（极其轻量且精准）
    try:
        import av

        with av.open(str(p), metadata_errors="ignore") as container:
            if container.format and container.format.name:
                format_name = container.format.name.split(",")[0].upper()
            if container.duration is not None:
                duration_sec = float(container.duration) / float(av.time_base)

            audio_streams = [s for s in container.streams if s.type == "audio"]
            if not audio_streams:
                raise ValueError("该文件中未检测到音轨，请确认文件包含有效音频流。")

            a_stream = audio_streams[0]
            codec_name = a_stream.codec_context.name or "audio"
            sr = int(a_stream.codec_context.sample_rate or 0)
            channels = int(a_stream.codec_context.channels or 0)
            if duration_sec <= 0 and a_stream.duration and a_stream.time_base:
                duration_sec = float(a_stream.duration * a_stream.time_base)
    except ValueError:
        raise
    except Exception:
        pass

    # 若容器未标明时长，回退使用 ffmpeg -i 解析头部 Duration
    if duration_sec <= 0:
        proc = subprocess.run(
            [ffmpeg_bin, "-nostdin", "-hide_banner", "-i", str(p)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            **_subprocess_flags(),
        )
        info_text = proc.stderr or ""
        m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", info_text)
        if m:
            h, mins, secs = int(m.group(1)), int(m.group(2)), float(m.group(3))
            duration_sec = h * 3600 + mins * 60 + secs
        m_audio = re.search(r"Audio:\s*([a-zA-Z0-9_]+).*?(\d+)\s*Hz", info_text)
        if m_audio:
            codec_name = m_audio.group(1)
            sr = int(m_audio.group(2))

    if duration_sec <= 0:
        raise ValueError("无法解析音频时长，文件可能已损坏或不包含有效音频流。")

    return MediaInfo(
        path=str(p.resolve()),
        filename=p.name,
        size_bytes=size_bytes,
        duration_sec=duration_sec,
        format_name=format_name,
        codec_name=codec_name,
        sample_rate=sr,
        channels=channels,
        ffmpeg_source=ffmpeg_src,
    )


def decode_audio_window(
    file_path: str,
    start_sec: float,
    duration_sec: float,
    ffmpeg_bin: str | None = None,
) -> np.ndarray:
    """使用 FFmpeg 流式解码指定时间区间 [start_sec, start_sec + duration_sec] 为 16kHz 单声道 float32。

    无论原文件是 500MB MP3 还是 8GB MKV 视频，仅解码当前窗口，内存峰值约 10~20 MB。
    """
    if ffmpeg_bin is None:
        ffmpeg_bin, _ = resolve_ffmpeg_binary()

    cmd = [
        ffmpeg_bin,
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "error",
        "-ss",
        f"{max(0.0, start_sec):.3f}",
        "-t",
        f"{max(0.1, duration_sec):.3f}",
        "-i",
        str(file_path),
        "-vn",
        "-sn",
        "-dn",
        "-ac",
        "1",
        "-ar",
        str(SAMPLE_RATE),
        "-f",
        "s16le",
        "pipe:1",
    ]

    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        **_subprocess_flags(),
    )
    raw_bytes, err_bytes = proc.communicate()

    if proc.returncode != 0 and not raw_bytes:
        err_msg = err_bytes.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"FFmpeg 流式解码失败（偏移 {format_hms(start_sec)}）：{err_msg}")

    if not raw_bytes:
        return np.zeros(0, dtype=np.float32)

    # 确保字节数为 2 的整数倍（int16）
    valid_len = (len(raw_bytes) // 2) * 2
    pcm_i16 = np.frombuffer(raw_bytes[:valid_len], dtype=np.int16)
    return pcm_i16.astype(np.float32) / 32768.0


def find_optimal_silence_cut(
    audio_16k: np.ndarray,
    min_window_sec: float = 270.0,
    target_window_sec: float = 300.0,
) -> int:
    """在长窗口末尾 [min_window_sec, end - 0.5s] 搜索最安静的呼吸停顿处返回采样点索引。

    这样每个约 5 分钟的分窗都会精准切在说话停顿谷底，绝不会把正在说的字词拦腰切断。
    """
    total_samples = len(audio_16k)
    min_sample = int(min_window_sec * SAMPLE_RATE)
    target_sample = int(target_window_sec * SAMPLE_RATE)

    if total_samples <= target_sample:
        return total_samples

    search_start = max(0, min(min_sample, total_samples - SAMPLE_RATE * 5))
    search_end = max(search_start + SAMPLE_RATE, total_samples - int(0.4 * SAMPLE_RATE))

    tail = audio_16k[search_start:search_end]
    frame_len = int(0.05 * SAMPLE_RATE)  # 50ms 一帧 = 800 samples
    num_frames = len(tail) // frame_len
    if num_frames < 8:
        return min(target_sample, total_samples)

    frames = tail[: num_frames * frame_len].reshape(num_frames, frame_len)
    rms = np.sqrt(np.mean(frames * frames, axis=1) + 1e-12)

    # 350ms（7 帧）滑动均值，定位真实语句停顿而非瞬时过零点
    kernel = np.ones(7, dtype=np.float32) / 7.0
    smooth_rms = np.convolve(rms, kernel, mode="valid")

    # 轻微偏向靠近 target_window_sec 的安静区
    valid_indices = np.arange(len(smooth_rms))
    center_samples = search_start + (valid_indices + 3) * frame_len
    dist_penalty = np.abs(center_samples - target_sample) / (SAMPLE_RATE * 60.0) * 0.0015

    best_idx = int(np.argmin(smooth_rms + dist_penalty))
    cut_sample = int(search_start + (best_idx + 3) * frame_len)
    return max(min_sample, min(cut_sample, total_samples))
