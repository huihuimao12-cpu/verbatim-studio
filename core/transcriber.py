"""Faster-Whisper 长音频流式转写核心调度引擎与 Qt 异步工作线程。

工程特性：
1. 自动启用 CUDA GPU（float16）或回退 CPU（int8 量化），支持模型缓存复用。
2. 强制开启 Silero VAD（vad_filter=True）跳过长静音，配合 condition_on_previous_text=False
   与 repetition_penalty 彻底根治长音频复读幻觉。
3. 以约 5 分钟（300s + 静音边界对齐）为单位流式解码与增量落盘 .part.txt，
   窗口内部逐句实时流式回调 UI，兼顾毫秒级交互反馈与数小时稳定防崩。
"""

from __future__ import annotations

import os
import threading
import time
from dataclasses import dataclass
from typing import Callable

from core.checkpoint import CheckpointManager
from core.cuda_env import MODELS_HUB_DIR, detect_compute_backend, setup_cuda_dlls
from core.ffmpeg_stream import (
    SAMPLE_RATE,
    decode_audio_window,
    find_optimal_silence_cut,
    format_hms,
    probe_media_info,
    resolve_ffmpeg_binary,
)
from core.paragrapher import ParagraphAssembler

DEFAULT_ZH_PROMPT = "以下是普通话录音的完整转写，请使用规范的简体中文与准确的标点符号。"

MODEL_CHOICES: list[tuple[str, str]] = [
    ("large-v3-turbo", "large-v3-turbo · 旗舰高精高速（推荐 6GB+ 独显）"),
    ("medium", "medium · 均衡精准（适合会议/访谈）"),
    ("small", "small · 轻量极速（适合日常录音/CPU/低显存）"),
]

_MODEL_SIZE_HINTS: dict[str, str] = {
    "small": "约 480 MB",
    "medium": "约 1.5 GB",
    "large-v3-turbo": "约 1.6 GB",
}

LANGUAGE_CHOICES: list[tuple[str, str]] = [
    ("zh", "简体中文 (普通话)"),
    ("auto", "自动检测语言"),
    ("en", "English (英语)"),
    ("yue", "粤语 (Cantonese)"),
    ("ja", "日本語 (日语)"),
]


@dataclass
class TranscribeConfig:
    audio_path: str
    model_size: str = "small"
    language: str = "zh"
    silence_break_sec: float = 2.0
    max_para_chars: int = 320
    indent_two_chars: bool = False
    custom_hotwords: str = ""
    resume_from_checkpoint: bool = True
    window_target_sec: float = 300.0  # 默认每 5 分钟一个流式检查点窗口
    use_hf_mirror: bool = True
    auto_save_txt: bool = True
    output_format: str = "txt"  # 支持 txt / docx / pdf / md
    font_family: str = "Microsoft YaHei UI"
    defer_final_export_to_gui: bool = False


@dataclass
class ProgressSnapshot:
    current_sec: float
    total_sec: float
    percent: float
    speed_x: float
    eta_sec: float | None
    checkpoint_sec: float
    part_txt_path: str


class ModelRegistry:
    """缓存已加载的 WhisperModel 实例，避免连续转写多个文件时重复加载显存。"""

    _key: tuple[str, str, str] | None = None
    _model = None
    _backend_info: dict | None = None

    @classmethod
    def _load_with_endpoint_fallback(
        cls,
        model_size: str,
        device: str,
        compute_type: str,
        cpu_threads: int,
        download_dir: str,
        use_hf_mirror: bool,
        status_cb: Callable[[str], None] | None,
    ):
        from faster_whisper import WhisperModel

        endpoints = (
            ["https://hf-mirror.com", None]
            if use_hf_mirror
            else [None, "https://hf-mirror.com"]
        )
        size_hint = _MODEL_SIZE_HINTS.get(model_size, "约 0.5~1.6 GB")

        last_exc: Exception | None = None
        for idx, ep in enumerate(endpoints):
            if ep:
                os.environ["HF_ENDPOINT"] = ep
                src_label = "国内镜像 hf-mirror.com"
            else:
                os.environ.pop("HF_ENDPOINT", None)
                src_label = "HuggingFace 官方源"

            if status_cb:
                if idx == 0:
                    status_cb(
                        f"正在加载模型 {model_size}（首次需从 {src_label} 下载 {size_hint}，请耐心等待）…"
                    )
                else:
                    status_cb(f"主下载源连接受阻，正在自动切换至 {src_label} 重试加载 {model_size}…")

            try:
                return WhisperModel(
                    model_size,
                    device=device,
                    compute_type=compute_type,
                    cpu_threads=cpu_threads if device == "cpu" else 4,
                    download_root=download_dir,
                )
            except Exception as exc:
                last_exc = exc
                err_low = str(exc).lower()
                is_net_err = any(
                    k in err_low
                    for k in (
                        "connection",
                        "timeout",
                        "timed out",
                        "network",
                        "ssl",
                        "proxy",
                        "resolve",
                        "403",
                        "429",
                        "502",
                        "503",
                        "504",
                        "huggingface",
                        "localentrynotfounderror",
                    )
                )
                if not is_net_err:
                    raise

        assert last_exc is not None
        raise last_exc

    @classmethod
    def get_model(
        cls,
        model_size: str,
        use_hf_mirror: bool = True,
        force_cpu: bool = False,
        status_cb: Callable[[str], None] | None = None,
    ):
        setup_cuda_dlls()
        os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

        if force_cpu:
            backend = {
                "device": "cpu",
                "compute_type": "int8",
                "is_gpu": False,
                "gpu_name": None,
                "vram_mb": None,
                "label": "CPU 模式 · INT8 量化加速",
            }
        else:
            backend = detect_compute_backend()

        device = backend["device"]
        compute_type = backend["compute_type"]
        req_key = (model_size, device, compute_type)

        if cls._model is not None and cls._key == req_key:
            return cls._model, cls._backend_info or backend

        cpu_threads = max(4, (os.cpu_count() or 8) // 2)
        download_dir = str(MODELS_HUB_DIR)
        try:
            model = cls._load_with_endpoint_fallback(
                model_size=model_size,
                device=device,
                compute_type=compute_type,
                cpu_threads=cpu_threads,
                download_dir=download_dir,
                use_hf_mirror=use_hf_mirror,
                status_cb=status_cb,
            )
        except Exception as exc:
            if device == "cuda":
                if status_cb:
                    status_cb(f"CUDA 初始化受限（{exc}），已自动切换至 CPU INT8 量化模式…")
                device = "cpu"
                compute_type = "int8"
                backend = {
                    "device": "cpu",
                    "compute_type": "int8",
                    "is_gpu": False,
                    "gpu_name": None,
                    "vram_mb": None,
                    "label": "CPU 模式 · INT8 量化加速",
                }
                req_key = (model_size, device, compute_type)
                model = cls._load_with_endpoint_fallback(
                    model_size=model_size,
                    device="cpu",
                    compute_type="int8",
                    cpu_threads=cpu_threads,
                    download_dir=download_dir,
                    use_hf_mirror=use_hf_mirror,
                    status_cb=status_cb,
                )
            else:
                raise

        cls._key = req_key
        cls._model = model
        cls._backend_info = backend
        return model, backend


def build_initial_prompt(language: str, custom_hotwords: str) -> str | None:
    """构建引导简体中文规范标点及领域热词的 initial_prompt。"""
    parts: list[str] = []
    if language in ("zh", "auto"):
        parts.append(DEFAULT_ZH_PROMPT)
    elif language == "yue":
        parts.append("以下是粤语录音转写，请输出带规范标点符号的中文。")

    hot = custom_hotwords.strip()
    if hot:
        parts.append(f"相关词汇：{hot}。")

    return " ".join(parts) if parts else None


class TranscriptionEngine:
    """纯 Python 长音频流式转写执行器（既可供 GUI 线程调用，也可直接用于自动化测试）。"""

    def __init__(
        self,
        config: TranscribeConfig,
        on_status: Callable[[str], None] | None = None,
        on_backend_ready: Callable[[dict], None] | None = None,
        on_initial_text: Callable[[str, float], None] | None = None,
        on_paragraphs_committed: Callable[[list[str]], None] | None = None,
        on_active_preview: Callable[[str], None] | None = None,
        on_progress: Callable[[ProgressSnapshot], None] | None = None,
        on_checkpoint_saved: Callable[[str, float], None] | None = None,
    ) -> None:
        self.config = config
        self.on_status = on_status
        self.on_backend_ready = on_backend_ready
        self.on_initial_text = on_initial_text
        self.on_paragraphs_committed = on_paragraphs_committed
        self.on_active_preview = on_active_preview
        self.on_progress = on_progress
        self.on_checkpoint_saved = on_checkpoint_saved

        self._stop_event = threading.Event()

    def request_stop(self) -> None:
        """请求安全暂停并立即保存当前已识别的断点。"""
        self._stop_event.set()

    @property
    def is_stopped(self) -> bool:
        return self._stop_event.is_set()

    def run(self) -> dict:
        """执行完整或断点续传转写流程，返回结果摘要字典。"""
        cfg = self.config
        ffmpeg_bin, _ = resolve_ffmpeg_binary()
        media = probe_media_info(cfg.audio_path)
        total_sec = media.duration_sec

        ckpt = CheckpointManager(
            audio_path=cfg.audio_path,
            total_duration_sec=total_sec,
            model_size=cfg.model_size,
            language=cfg.language,
            resume=cfg.resume_from_checkpoint,
        )

        cursor_sec = ckpt.start_offset_sec
        checkpoint_sec = cursor_sec
        if ckpt.initial_text and self.on_initial_text:
            self.on_initial_text(ckpt.initial_text, cursor_sec)

        model, backend = ModelRegistry.get_model(
            cfg.model_size,
            use_hf_mirror=cfg.use_hf_mirror,
            status_cb=self.on_status,
        )
        if self.on_backend_ready:
            self.on_backend_ready(backend)

        prompt_str = build_initial_prompt(cfg.language, cfg.custom_hotwords)
        assembler = ParagraphAssembler(
            silence_break_sec=cfg.silence_break_sec,
            max_para_chars=cfg.max_para_chars,
            indent_two_chars=cfg.indent_two_chars,
        )

        session_start_wall = time.perf_counter()
        session_start_audio_sec = cursor_sec

        target_win = max(8.0, float(cfg.window_target_sec))
        min_win = max(5.0, target_win * 0.85)
        lookahead_sec = min(20.0, target_win * 0.15)

        def emit_progress(curr_audio_sec: float) -> None:
            if not self.on_progress:
                return
            curr_audio_sec = min(total_sec, max(0.0, curr_audio_sec))
            pct = (curr_audio_sec / total_sec * 100.0) if total_sec > 0 else 0.0
            elapsed_wall = max(0.05, time.perf_counter() - session_start_wall)
            processed_delta = max(0.0, curr_audio_sec - session_start_audio_sec)
            speed_x = processed_delta / elapsed_wall if processed_delta > 0.5 else 0.0
            eta: float | None = None
            if speed_x > 0.05 and curr_audio_sec < total_sec:
                eta = max(0.0, (total_sec - curr_audio_sec) / speed_x)
            self.on_progress(
                ProgressSnapshot(
                    current_sec=curr_audio_sec,
                    total_sec=total_sec,
                    percent=min(100.0, pct),
                    speed_x=speed_x,
                    eta_sec=eta,
                    checkpoint_sec=checkpoint_sec,
                    part_txt_path=str(ckpt.part_txt_path),
                )
            )

        emit_progress(cursor_sec)

        while cursor_sec < total_sec - 0.15 and not self._stop_event.is_set():
            remaining = total_sec - cursor_sec
            is_last_window = remaining <= (target_win + lookahead_sec * 0.5)
            fetch_dur = remaining + 1.0 if is_last_window else (target_win + lookahead_sec)

            if self.on_status:
                self.on_status(
                    f"正在流式解码音频区间 {format_hms(cursor_sec)} — "
                    f"{format_hms(min(total_sec, cursor_sec + target_win))}…"
                )

            raw_audio = decode_audio_window(
                file_path=cfg.audio_path,
                start_sec=cursor_sec,
                duration_sec=fetch_dur,
                ffmpeg_bin=ffmpeg_bin,
            )

            if len(raw_audio) == 0:
                cursor_sec = total_sec
                break

            if not is_last_window and len(raw_audio) > int(target_win * SAMPLE_RATE):
                cut_samples = find_optimal_silence_cut(
                    raw_audio,
                    min_window_sec=min_win,
                    target_window_sec=target_win,
                )
                window_audio = raw_audio[:cut_samples]
            else:
                window_audio = raw_audio

            actual_win_sec = len(window_audio) / float(SAMPLE_RATE)
            if actual_win_sec <= 0.05:
                cursor_sec = total_sec
                break

            if self.on_status:
                self.on_status(
                    f"正在识别 {format_hms(cursor_sec)} / {format_hms(total_sec)} "
                    f"（已开启 Silero VAD 静音过滤）…"
                )

            def _transcribe_once(active_model):
                segs, _ = active_model.transcribe(
                    window_audio,
                    language=None if cfg.language == "auto" else cfg.language,
                    task="transcribe",
                    beam_size=5,
                    best_of=5,
                    patience=1.0,
                    repetition_penalty=1.1,
                    temperature=[0.0, 0.2, 0.4, 0.6, 0.8, 1.0],
                    compression_ratio_threshold=2.4,
                    log_prob_threshold=-1.0,
                    no_speech_threshold=0.6,
                    condition_on_previous_text=False,
                    initial_prompt=prompt_str,
                    vad_filter=True,
                    vad_parameters={
                        "threshold": 0.5,
                        "min_speech_duration_ms": 250,
                        "max_speech_duration_s": 28,
                        "min_silence_duration_ms": 500,
                        "speech_pad_ms": 250,
                    },
                )
                return segs

            window_committed_paras: list[str] = []
            last_seg_global_end = cursor_sec

            for _attempt in range(2):
                try:
                    segments = _transcribe_once(model)
                    for seg in segments:
                        if self._stop_event.is_set():
                            break

                        seg_global_start = cursor_sec + float(seg.start)
                        seg_global_end = cursor_sec + float(seg.end)
                        last_seg_global_end = max(last_seg_global_end, seg_global_end)

                        no_speech_p = float(getattr(seg, "no_speech_prob", 0.0) or 0.0)
                        ready_paras = assembler.push_segment(
                            global_start_sec=seg_global_start,
                            global_end_sec=seg_global_end,
                            raw_text=seg.text,
                            no_speech_prob=no_speech_p,
                        )
                        if ready_paras:
                            window_committed_paras.extend(ready_paras)
                            if self.on_paragraphs_committed:
                                self.on_paragraphs_committed(ready_paras)

                        if self.on_active_preview:
                            self.on_active_preview(assembler.get_active_paragraph())

                        emit_progress(seg_global_end)
                    break
                except Exception as exc:
                    err_low = str(exc).lower()
                    is_cuda_runtime_err = backend.get("is_gpu") and any(
                        k in err_low
                        for k in ("cuda", "cudnn", "cublas", "out of memory", "oom", "device-side")
                    )
                    if is_cuda_runtime_err and _attempt == 0:
                        if self.on_status:
                            self.on_status("检测到显卡显存或驱动受限，已自动平滑降级至 CPU INT8 继续转写…")
                        model, backend = ModelRegistry.get_model(
                            cfg.model_size,
                            use_hf_mirror=cfg.use_hf_mirror,
                            force_cpu=True,
                            status_cb=self.on_status,
                        )
                        if self.on_backend_ready:
                            self.on_backend_ready(backend)
                        # 重置当前窗口未落盘缓冲，避免重复拼接
                        window_committed_paras.clear()
                        assembler = ParagraphAssembler(
                            silence_break_sec=cfg.silence_break_sec,
                            max_para_chars=cfg.max_para_chars,
                            indent_two_chars=cfg.indent_two_chars,
                        )
                        continue
                    raise

            # 若用户中途点击了“暂停并保存断点”，精确落盘至已识别的最后一句末尾
            if self._stop_event.is_set():
                tail_paras = assembler.flush()
                if tail_paras:
                    window_committed_paras.extend(tail_paras)
                    if self.on_paragraphs_committed:
                        self.on_paragraphs_committed(tail_paras)
                if self.on_active_preview:
                    self.on_active_preview("")

                saved_sec = max(cursor_sec, last_seg_global_end)
                part_path = ckpt.append_paragraphs(window_committed_paras, saved_sec)
                checkpoint_sec = saved_sec
                if self.on_checkpoint_saved:
                    self.on_checkpoint_saved(part_path, checkpoint_sec)
                emit_progress(saved_sec)
                return {
                    "status": "paused",
                    "processed_sec": saved_sec,
                    "total_sec": total_sec,
                    "part_txt_path": part_path,
                    "output_txt_path": None,
                }

            # 正常跑完当前约 5 分钟流式窗口：闭合尾部自然段并立即增量落盘 .part.txt
            tail_paras = assembler.flush()
            if tail_paras:
                window_committed_paras.extend(tail_paras)
                if self.on_paragraphs_committed:
                    self.on_paragraphs_committed(tail_paras)
            if self.on_active_preview:
                self.on_active_preview("")

            cursor_sec = min(total_sec, cursor_sec + actual_win_sec)
            part_path = ckpt.append_paragraphs(window_committed_paras, cursor_sec)
            checkpoint_sec = cursor_sec
            if self.on_checkpoint_saved:
                self.on_checkpoint_saved(part_path, checkpoint_sec)
            emit_progress(cursor_sec)

        # 若在窗口刚结束的瞬间收到暂停指令且音频尚未处理完，保留断点并安全退出
        if self._stop_event.is_set() and cursor_sec < total_sec - 0.15:
            return {
                "status": "paused",
                "processed_sec": cursor_sec,
                "total_sec": total_sec,
                "part_txt_path": str(ckpt.part_txt_path),
                "output_txt_path": None,
            }

        # 全文 100% 识别完成
        emit_progress(total_sec)
        final_txt_path: str | None = None
        if cfg.auto_save_txt:
            final_txt_path = ckpt.finalize(
                output_format=cfg.output_format,
                font_family=cfg.font_family,
                indent_two_chars=cfg.indent_two_chars,
                export_now=not cfg.defer_final_export_to_gui,
            )
        else:
            # 保留内存中文本并清理临时缓存文件
            ckpt.clear()

        if self.on_status:
            self.on_status(f"转写全部完成！已准备好 .{cfg.output_format.lstrip('.')} 文档。")

        return {
            "status": "completed",
            "processed_sec": total_sec,
            "total_sec": total_sec,
            "part_txt_path": str(ckpt.part_txt_path),
            "output_txt_path": final_txt_path,
            "output_format": cfg.output_format,
        }
