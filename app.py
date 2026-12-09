"""声稿 Verbatim Studio — 超长录音转纯文本文档应用入口。"""

from __future__ import annotations

import sys

from core.cuda_env import setup_cuda_dlls


def main() -> int:
    # 1. 启动最早期挂载虚拟环境内的 NVIDIA cuBLAS / cuDNN 动态库
    setup_cuda_dlls()

    # 2. 启动高分屏自适应桌面应用
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication
    from ui.main_window import MainWindow

    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )

    app = QApplication(sys.argv)
    app.setApplicationName("Verbatim Studio")
    app.setOrganizationName("VerbatimStudio")

    win = MainWindow()
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
