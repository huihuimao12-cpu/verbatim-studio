"""CUDA 运行时环境自动挂载、本地存储隔离与硬件加速探测模块。

工程特性：
1. 存储隔离与只读目录兜底：优先将模型权重与临时缓存存放在程序所在目录（models/、.temp/），
   避免占用系统 C 盘；若程序被安装在只读目录（如 C:\\Program Files），则自动回退至用户数据目录。
2. 免装 CUDA Toolkit 加速：在导入 ctranslate2 / faster-whisper 前自动定位虚拟环境内 pip 安装的
   nvidia-cublas-cu12 与 nvidia-cudnn-cu12 动态库目录并注册到 DLL 搜索路径。
3. 显存容量探测：同步探测 NVIDIA 显卡显存大小，供 UI 为低显存显卡推荐更稳妥的模型规格。
"""

from __future__ import annotations

import os
import site
import subprocess
import sys
from pathlib import Path
from typing import Any

_DLL_HANDLES: list[Any] = []
_INITIALIZED = False

APP_ROOT = Path(__file__).resolve().parent.parent


def _resolve_writable_storage_root() -> Path:
    """优先使用程序所在目录；若该目录无写入权限（如 Program Files），回退到用户数据目录。"""
    probe_dir = APP_ROOT / ".temp"
    try:
        probe_dir.mkdir(parents=True, exist_ok=True)
        probe_file = probe_dir / ".write_probe"
        probe_file.write_text("ok", encoding="utf-8")
        probe_file.unlink(missing_ok=True)
        return APP_ROOT
    except OSError:
        if sys.platform == "win32":
            base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
            fallback = base / "VerbatimStudio"
        else:
            fallback = Path.home() / ".verbatim-studio"
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback


STORAGE_ROOT = _resolve_writable_storage_root()
MODELS_ROOT = STORAGE_ROOT / "models"
MODELS_HUB_DIR = MODELS_ROOT / "hub"
LOCAL_TEMP_DIR = STORAGE_ROOT / ".temp"


def setup_local_storage() -> None:
    """将模型下载缓存与运行期临时目录锁定在可写存储根目录下。"""
    MODELS_HUB_DIR.mkdir(parents=True, exist_ok=True)
    LOCAL_TEMP_DIR.mkdir(parents=True, exist_ok=True)

    os.environ["HF_HOME"] = str(MODELS_ROOT)
    os.environ["HF_HUB_CACHE"] = str(MODELS_HUB_DIR)
    os.environ["HUGGINGFACE_HUB_CACHE"] = str(MODELS_HUB_DIR)
    os.environ["TMP"] = str(LOCAL_TEMP_DIR)
    os.environ["TEMP"] = str(LOCAL_TEMP_DIR)
    os.environ["TMPDIR"] = str(LOCAL_TEMP_DIR)


def setup_cuda_dlls() -> list[str]:
    """查找并挂载 site-packages/nvidia/*/bin 下的 CUDA DLL 目录，同时重定向本地存储路径。"""
    setup_local_storage()
    global _INITIALIZED
    if _INITIALIZED:
        return []

    candidate_roots: list[Path] = []
    try:
        for sp in site.getsitepackages():
            candidate_roots.append(Path(sp))
    except Exception:
        pass

    user_site = getattr(site, "getusersitepackages", lambda: None)()
    if user_site:
        candidate_roots.append(Path(user_site))

    candidate_roots.append(Path(sys.prefix) / "Lib" / "site-packages")

    added_paths: list[str] = []
    seen: set[str] = set()
    current_path = os.environ.get("PATH", "")

    for root in candidate_roots:
        nvidia_dir = root / "nvidia"
        if not nvidia_dir.is_dir():
            continue
        for sub in nvidia_dir.iterdir():
            for bin_name in ("bin", "lib"):
                dll_dir = sub / bin_name
                if dll_dir.is_dir():
                    norm = str(dll_dir.resolve())
                    if norm in seen:
                        continue
                    seen.add(norm)
                    if hasattr(os, "add_dll_directory"):
                        try:
                            handle = os.add_dll_directory(norm)
                            _DLL_HANDLES.append(handle)
                        except OSError:
                            pass
                    if norm not in current_path:
                        current_path = norm + os.pathsep + current_path
                    added_paths.append(norm)

    if added_paths:
        os.environ["PATH"] = current_path

    _INITIALIZED = True
    return added_paths


def _query_gpu_hardware() -> tuple[str | None, int | None]:
    """通过 nvidia-smi 静默获取显卡型号名称与总显存（MiB）。"""
    kwargs: dict[str, Any] = {
        "stdout": subprocess.PIPE,
        "stderr": subprocess.DEVNULL,
        "text": True,
        "timeout": 4,
    }
    if sys.platform == "win32":
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW

    try:
        res = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
            **kwargs,
        )
        if res.returncode == 0 and res.stdout.strip():
            first_line = res.stdout.strip().splitlines()[0]
            parts = [x.strip() for x in first_line.split(",")]
            name = parts[0] if parts else None
            vram_mb: int | None = None
            if len(parts) >= 2:
                try:
                    vram_mb = int(float(parts[1]))
                except ValueError:
                    vram_mb = None
            return name, vram_mb
    except Exception:
        pass
    return None, None


def detect_compute_backend() -> dict[str, Any]:
    """自动检测可用计算后端（优先 CUDA GPU，不可用则自动回退 CPU int8）。"""
    setup_cuda_dlls()

    try:
        import ctranslate2

        cuda_count = ctranslate2.get_cuda_device_count()
        if cuda_count > 0:
            supported = ctranslate2.get_supported_compute_types("cuda")
            gpu_name, vram_mb = _query_gpu_hardware()
            # 低显存（<= 4GB）或 GTX 16 系优先 int8_float16 以降低显存占用并避免 fp16 异常
            prefer_int8_fp16 = bool(
                (vram_mb is not None and vram_mb <= 4500)
                or (gpu_name and "GTX 16" in gpu_name.upper())
            )
            if prefer_int8_fp16 and "int8_float16" in supported:
                compute_type = "int8_float16"
            elif "float16" in supported:
                compute_type = "float16"
            elif "int8_float16" in supported:
                compute_type = "int8_float16"
            else:
                compute_type = "float32"

            gpu_display = gpu_name or "NVIDIA CUDA GPU"
            short_gpu = (
                gpu_display.replace("NVIDIA GeForce ", "")
                .replace("Laptop GPU", "Laptop")
                .strip()
            )
            return {
                "device": "cuda",
                "compute_type": compute_type,
                "is_gpu": True,
                "gpu_name": gpu_display,
                "vram_mb": vram_mb,
                "label": f"CUDA 加速 · {short_gpu} ({compute_type})",
            }
    except Exception:
        pass

    return {
        "device": "cpu",
        "compute_type": "int8",
        "is_gpu": False,
        "gpu_name": None,
        "vram_mb": None,
        "label": "CPU 模式 · INT8 量化加速",
    }
