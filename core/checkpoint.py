"""长音频增量落盘（.part.txt）与断点续传管理模块。

设计机制：
1. 每完成一个流式时间窗口（默认约 5 分钟音频）或用户主动点击暂停时，
   立即将新生成的纯文本段落以 UTF-8 编码增量追加写入 `<音频名>.part.txt` 并执行 fsync 落盘。
2. 同步原子更新 `<音频名>.part.meta.json`，记录音频快速指纹、已处理秒数与字数统计。
3. 下次打开同一音频文件时，毫秒级校验指纹并提示用户一键从上次时间点继续转写。
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass
class CheckpointState:
    audio_path: str
    fingerprint: str
    processed_sec: float
    total_duration_sec: float
    existing_text: str
    part_txt_path: str
    meta_path: str
    model_size: str
    language: str
    updated_at: float

    @property
    def progress_ratio(self) -> float:
        if self.total_duration_sec <= 0:
            return 0.0
        return min(0.999, max(0.0, self.processed_sec / self.total_duration_sec))

    @property
    def char_count(self) -> int:
        return sum(1 for c in self.existing_text if not c.isspace())


def compute_file_fingerprint(file_path: str) -> str:
    """读取文件大小 + 首尾各 64KB 计算快速指纹（数 GB 文件耗时 < 5ms）。"""
    p = Path(file_path)
    stat = p.stat()
    hasher = hashlib.sha256()
    hasher.update(str(stat.st_size).encode("utf-8"))

    chunk_size = 65536
    with p.open("rb") as f:
        head = f.read(chunk_size)
        hasher.update(head)
        if stat.st_size > chunk_size * 2:
            f.seek(stat.st_size - chunk_size)
            tail = f.read(chunk_size)
            hasher.update(tail)

    return hasher.hexdigest()[:24]


def resolve_checkpoint_paths(audio_path: str, fallback_cache_dir: Path | None = None) -> tuple[Path, Path]:
    """优先在原音频同级目录生成 `<原文件名>.part.txt`，若目录只读则回退至本地缓存目录。"""
    src = Path(audio_path).resolve()
    parent = src.parent
    part_txt = parent / f"{src.stem}.part.txt"
    meta_json = parent / f"{src.stem}.part.meta.json"

    if part_txt.exists() or os.access(parent, os.W_OK):
        return part_txt, meta_json

    cache_dir = fallback_cache_dir or (Path(__file__).resolve().parent.parent / ".checkpoints")
    cache_dir.mkdir(parents=True, exist_ok=True)
    fp = compute_file_fingerprint(str(src))[:10]
    return (
        cache_dir / f"{src.stem}_{fp}.part.txt",
        cache_dir / f"{src.stem}_{fp}.part.meta.json",
    )


def inspect_checkpoint(audio_path: str) -> CheckpointState | None:
    """检查目标音频是否存在有效的未完成断点缓存。"""
    try:
        src = Path(audio_path).resolve()
        if not src.is_file():
            return None

        part_txt, meta_json = resolve_checkpoint_paths(str(src))
        if not part_txt.is_file() or not meta_json.is_file():
            return None

        meta: dict[str, Any] = json.loads(meta_json.read_text(encoding="utf-8"))
        current_fp = compute_file_fingerprint(str(src))
        if meta.get("fingerprint") != current_fp:
            return None

        processed_sec = float(meta.get("processed_sec", 0.0))
        total_duration_sec = float(meta.get("total_duration_sec", 0.0))
        if processed_sec <= 1.0:
            return None

        existing_text = part_txt.read_text(encoding="utf-8").strip()
        return CheckpointState(
            audio_path=str(src),
            fingerprint=current_fp,
            processed_sec=processed_sec,
            total_duration_sec=total_duration_sec,
            existing_text=existing_text,
            part_txt_path=str(part_txt),
            meta_path=str(meta_json),
            model_size=str(meta.get("model_size", "small")),
            language=str(meta.get("language", "zh")),
            updated_at=float(meta.get("updated_at", time.time())),
        )
    except Exception:
        return None


class CheckpointManager:
    """管理单次长音频转写任务的增量写入与完成清理。"""

    def __init__(
        self,
        audio_path: str,
        total_duration_sec: float,
        model_size: str,
        language: str,
        resume: bool = True,
    ) -> None:
        self.audio_path = str(Path(audio_path).resolve())
        self.total_duration_sec = float(total_duration_sec)
        self.model_size = model_size
        self.language = language
        self.fingerprint = compute_file_fingerprint(self.audio_path)
        self.part_txt_path, self.meta_path = resolve_checkpoint_paths(self.audio_path)

        self.start_offset_sec: float = 0.0
        self.initial_text: str = ""

        if resume:
            existing = inspect_checkpoint(self.audio_path)
            if existing is not None:
                self.start_offset_sec = existing.processed_sec
                self.initial_text = existing.existing_text
        else:
            self.clear()

    def append_paragraphs(self, paragraphs: list[str], processed_sec: float) -> str:
        """将新识别出的段落增量追加写入 .part.txt（UTF-8 + fsync），并原子更新断点元数据。"""
        clean_paras = [p.strip() for p in paragraphs if p and p.strip()]
        need_leading_sep = (
            self.part_txt_path.is_file() and self.part_txt_path.stat().st_size > 0
        )

        if clean_paras:
            payload = "\n\n".join(clean_paras)
            with self.part_txt_path.open("a", encoding="utf-8", newline="\n") as f:
                if need_leading_sep:
                    f.write("\n\n")
                f.write(payload)
                f.flush()
                os.fsync(f.fileno())
        elif not self.part_txt_path.exists():
            # 即使本 5 分钟窗口全为纯静音，也创建空的 .part.txt 以便断点进度准确推进
            self.part_txt_path.write_text("", encoding="utf-8")

        meta_payload = {
            "audio_path": self.audio_path,
            "fingerprint": self.fingerprint,
            "processed_sec": round(float(processed_sec), 3),
            "total_duration_sec": round(self.total_duration_sec, 3),
            "model_size": self.model_size,
            "language": self.language,
            "updated_at": time.time(),
        }
        tmp_meta = self.meta_path.with_suffix(".meta.json.tmp")
        tmp_meta.write_text(
            json.dumps(meta_payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        os.replace(tmp_meta, self.meta_path)
        return str(self.part_txt_path)

    def finalize(
        self,
        final_output_path: str | None = None,
        output_format: str = "txt",
        font_family: str = "Microsoft YaHei UI",
        indent_two_chars: bool = False,
        export_now: bool = True,
    ) -> str:
        """转写 100% 完成后，按所选格式（txt/docx/pdf/md）生成最终文档并清理临时断点文件。"""
        from core.exporter import ExportOptions, FORMAT_EXTENSIONS, export_document

        fmt = output_format.lower().lstrip(".")
        if fmt not in FORMAT_EXTENSIONS:
            fmt = "txt"
        ext = FORMAT_EXTENSIONS[fmt]

        src = Path(self.audio_path)
        out_path = (
            Path(final_output_path)
            if final_output_path
            else src.parent / f"{src.stem}_转写文稿{ext}"
        )

        full_text = ""
        if self.part_txt_path.is_file():
            full_text = self.part_txt_path.read_text(encoding="utf-8").strip()

        if export_now:
            export_document(
                plain_text=full_text,
                output_path=out_path,
                fmt=fmt,
                options=ExportOptions(
                    title=src.stem,
                    duration_sec=self.total_duration_sec,
                    font_family=font_family,
                    indent_two_chars=indent_two_chars,
                ),
            )
        self.clear()
        return str(out_path)

    def clear(self) -> None:
        """清理临时 .part.txt 与 .part.meta.json。"""
        for p in (self.part_txt_path, self.meta_path, self.meta_path.with_suffix(".meta.json.tmp")):
            try:
                if p.is_file():
                    p.unlink()
            except OSError:
                pass
