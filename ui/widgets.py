"""自绘高颜值工作室组件：矢量声稿徽标、动态听写声波、零拷贝拖拽音轨卡与纸感文档编辑器。"""

from __future__ import annotations

import math
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, Signal, QRectF
from PySide6.QtGui import (
    QColor,
    QDragEnterEvent,
    QDropEvent,
    QFont,
    QPainter,
    QPainterPath,
    QPen,
    QTextBlockFormat,
    QTextCharFormat,
    QTextCursor,
)
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from core.ffmpeg_stream import MediaInfo, SUPPORTED_EXTENSIONS, format_hms
from ui.theme import PAPER_LIGHT, ThemePalette


class StudioLogoMark(QWidget):
    """矢量绘制的工作室品牌徽标：左侧声波脉冲过渡为右侧书稿横线。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(36, 36)
        self._accent = QColor(PAPER_LIGHT.accent)

    def set_accent(self, hex_color: str) -> None:
        self._accent = QColor(hex_color)
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        rect = QRectF(1.0, 1.0, 34.0, 34.0)
        path = QPainterPath()
        path.addRoundedRect(rect, 9.5, 9.5)
        p.fillPath(path, self._accent)

        pen = QPen(QColor("#FFFFFF"), 2.1, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        p.setPen(pen)

        # 左侧三条声波竖纹
        p.drawLine(9, 15, 9, 21)
        p.drawLine(14, 10, 14, 26)
        p.drawLine(19, 13, 19, 23)

        # 右侧三条纯文本书稿横纹
        pen_thin = QPen(QColor(255, 255, 255, 230), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        p.setPen(pen_thin)
        p.drawLine(23, 13, 28, 13)
        p.drawLine(23, 18, 29, 18)
        p.drawLine(23, 23, 27, 23)


class AnimatedWaveIndicator(QWidget):
    """实时状态律动声波条（转写运行时律动，空闲时优雅静止）。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(24, 18)
        self._active = False
        self._phase = 0.0
        self._color = QColor(PAPER_LIGHT.accent)
        self._muted = QColor(PAPER_LIGHT.text_muted)

        self._timer = QTimer(self)
        self._timer.setInterval(65)
        self._timer.timeout.connect(self._tick)

    def set_palette_colors(self, accent: str, muted: str) -> None:
        self._color = QColor(accent)
        self._muted = QColor(muted)
        self.update()

    def set_active(self, active: bool) -> None:
        self._active = active
        if active and not self._timer.isActive():
            self._timer.start()
        elif not active and self._timer.isActive():
            self._timer.stop()
        self.update()

    def _tick(self) -> None:
        self._phase += 0.45
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        color = self._color if self._active else self._muted
        pen = QPen(color, 2.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        p.setPen(pen)

        cy = self.height() / 2.0
        xs = [3.5, 8.5, 13.5, 18.5]
        for i, x in enumerate(xs):
            if self._active:
                amp = 2.5 + 4.8 * abs(math.sin(self._phase + i * 0.85))
            else:
                amp = 1.8 if i % 2 == 0 else 3.2
            p.drawLine(int(x), int(cy - amp), int(x), int(cy + amp))


class SmoothProgressBar(QWidget):
    """自绘圆角胶囊进度条，支持平滑百分比渲染。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(8)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._percent = 0.0
        self._track_color = QColor(PAPER_LIGHT.progress_track)
        self._fill_color = QColor(PAPER_LIGHT.accent)

    def set_colors(self, track_hex: str, fill_hex: str) -> None:
        self._track_color = QColor(track_hex)
        self._fill_color = QColor(fill_hex)
        self.update()

    def set_percent(self, pct: float) -> None:
        self._percent = max(0.0, min(100.0, float(pct)))
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        w = float(self.width())
        h = float(self.height())
        radius = h / 2.0

        track_path = QPainterPath()
        track_path.addRoundedRect(QRectF(0, 0, w, h), radius, radius)
        p.fillPath(track_path, self._track_color)

        if self._percent > 0.2:
            fill_w = max(h, w * (self._percent / 100.0))
            fill_path = QPainterPath()
            fill_path.addRoundedRect(QRectF(0, 0, min(w, fill_w), h), radius, radius)
            p.fillPath(fill_path, self._fill_color)


class AudioDropCard(QFrame):
    """支持原生拖拽（零文件拷贝秒读数 GB 文件）与点击浏览的音源卡片。"""

    file_selected = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(98)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        self._hovering = False
        self._dragging = False
        self._theme: ThemePalette = PAPER_LIGHT
        self._has_file = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(6)

        # 空状态视图
        self._empty_box = QWidget(self)
        empty_lay = QVBoxLayout(self._empty_box)
        empty_lay.setContentsMargins(0, 4, 0, 4)
        empty_lay.setSpacing(5)

        self._icon_lbl = QLabel("◎  拖入长录音或视频文件，或点击此处选择")
        self._icon_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        f_title = QFont("Microsoft YaHei UI", 10)
        f_title.setBold(True)
        self._icon_lbl.setFont(f_title)

        self._hint_lbl = QLabel("支持 MP3 · M4A · WAV · AAC · FLAC · MP4 · MKV\n本地流式直读，数百 MB 至数 GB 大文件零拷贝秒开")
        self._hint_lbl.setObjectName("MutedLabel")
        self._hint_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._hint_lbl.setWordWrap(True)

        empty_lay.addWidget(self._icon_lbl)
        empty_lay.addWidget(self._hint_lbl)

        # 已加载文件详情视图
        self._loaded_box = QWidget(self)
        loaded_lay = QVBoxLayout(self._loaded_box)
        loaded_lay.setContentsMargins(0, 0, 0, 0)
        loaded_lay.setSpacing(8)

        top_row = QHBoxLayout()
        top_row.setSpacing(8)
        self._file_tag = QLabel("AUDIO")
        self._file_tag.setObjectName("GpuBadge")
        self._filename_lbl = QLabel("")
        f_name = QFont("Microsoft YaHei UI", 10)
        f_name.setBold(True)
        self._filename_lbl.setFont(f_name)
        self._filename_lbl.setWordWrap(True)

        self._change_btn = QPushButton("更换文件")
        self._change_btn.setObjectName("GhostBtn")
        self._change_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._change_btn.setFixedWidth(74)
        self._change_btn.clicked.connect(self.open_file_dialog)

        top_row.addWidget(self._file_tag, 0, Qt.AlignmentFlag.AlignTop)
        top_row.addWidget(self._filename_lbl, 1)
        top_row.addWidget(self._change_btn, 0, Qt.AlignmentFlag.AlignTop)

        self._meta_lbl = QLabel("")
        self._meta_lbl.setObjectName("SecondaryLabel")

        loaded_lay.addLayout(top_row)
        loaded_lay.addWidget(self._meta_lbl)
        self._loaded_box.hide()

        layout.addWidget(self._empty_box)
        layout.addWidget(self._loaded_box)

    def apply_theme(self, theme: ThemePalette) -> None:
        self._theme = theme
        self.update()

    def set_media_info(self, info: MediaInfo) -> None:
        self._has_file = True
        self._file_tag.setText(info.format_name[:6])
        self._filename_lbl.setText(info.filename)
        sr_str = f"{info.sample_rate // 1000}kHz" if info.sample_rate else "流式"
        self._meta_lbl.setText(
            f"总时长 {format_hms(info.duration_sec)}   ·   体积 {info.size_human}   ·   {info.codec_name.upper()} / {sr_str}"
        )
        self._empty_box.hide()
        self._loaded_box.show()
        self.update()

    def open_file_dialog(self) -> None:
        exts = " ".join(f"*{ext}" for ext in sorted(SUPPORTED_EXTENSIONS))
        path, _ = QFileDialog.getOpenFileName(
            self,
            "选择长录音或音视频文件",
            "",
            f"音视频文件 ({exts});;所有文件 (*.*)",
        )
        if path:
            self.file_selected.emit(path)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and not self._has_file:
            self.open_file_dialog()
        super().mousePressEvent(event)

    def enterEvent(self, event) -> None:
        self._hovering = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovering = False
        self.update()
        super().leaveEvent(event)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            for url in event.mimeData().urls():
                local = url.toLocalFile()
                if local and Path(local).suffix.lower() in SUPPORTED_EXTENSIONS:
                    self._dragging = True
                    self.update()
                    event.acceptProposedAction()
                    return
        event.ignore()

    def dragLeaveEvent(self, event) -> None:
        self._dragging = False
        self.update()
        super().dragLeaveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        self._dragging = False
        self.update()
        for url in event.mimeData().urls():
            local = url.toLocalFile()
            if local and Path(local).is_file():
                self.file_selected.emit(local)
                event.acceptProposedAction()
                return

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        t = self._theme

        rect = QRectF(1.0, 1.0, self.width() - 2.0, self.height() - 2.0)
        path = QPainterPath()
        path.addRoundedRect(rect, 11.0, 11.0)

        if self._dragging:
            bg = QColor(t.accent_soft)
            border_color = QColor(t.accent)
            pen_style = Qt.PenStyle.SolidLine
            pen_w = 1.8
        elif self._has_file:
            bg = QColor(t.card_bg)
            border_color = QColor(t.border_strong if self._hovering else ("#E3DECF" if not t.is_dark else "#2B2F3A"))
            pen_style = Qt.PenStyle.SolidLine
            pen_w = 1.2
        else:
            bg = QColor(t.accent_soft if self._hovering else t.input_bg)
            border_color = QColor(t.accent if self._hovering else t.border_strong)
            pen_style = Qt.PenStyle.DashLine
            pen_w = 1.4

        p.fillPath(path, bg)
        pen = QPen(border_color, pen_w, pen_style)
        if pen_style == Qt.PenStyle.DashLine:
            pen.setDashPattern([5, 4])
        p.setPen(pen)
        p.drawPath(path)


class EditorialPaperEditor(QTextEdit):
    """仿真纸感纯文本编辑器：拥有 1.85 倍舒适行高、自然段间距、空状态引导与 O(1) 增量追加。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("PaperEditor")
        self.setAcceptRichText(False)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.document().setDocumentMargin(0)

        self._font_family = "Microsoft YaHei UI"
        self._font_size = 15
        self._line_height_pct = 188.0
        self._para_spacing = 14.0
        self._placeholder_color = QColor(PAPER_LIGHT.text_muted)

        self._apply_editor_font()

    def set_placeholder_color(self, hex_color: str) -> None:
        self._placeholder_color = QColor(hex_color)
        self.viewport().update()

    def configure_typography(self, family: str, size_px: int) -> None:
        self._font_family = family
        self._font_size = max(12, min(26, int(size_px)))
        self._apply_editor_font()
        self._reformat_existing_blocks()

    def _apply_editor_font(self) -> None:
        font = QFont(self._font_family)
        font.setPixelSize(self._font_size)
        self.setFont(font)

    def _make_block_format(self) -> QTextBlockFormat:
        bf = QTextBlockFormat()
        bf.setLineHeight(
            self._line_height_pct,
            QTextBlockFormat.LineHeightTypes.ProportionalHeight.value,
        )
        bf.setBottomMargin(self._para_spacing)
        return bf

    def _make_char_format(self) -> QTextCharFormat:
        cf = QTextCharFormat()
        f = QFont(self._font_family)
        f.setPixelSize(self._font_size)
        cf.setFont(f)
        return cf

    def _reformat_existing_blocks(self) -> None:
        if self.document().isEmpty():
            return
        cursor = QTextCursor(self.document())
        cursor.beginEditBlock()
        cursor.select(QTextCursor.SelectionType.Document)
        cursor.mergeBlockFormat(self._make_block_format())
        cursor.mergeCharFormat(self._make_char_format())
        cursor.endEditBlock()

    def set_plain_paragraphs(self, full_text: str) -> None:
        """载入已有纯文本（例如断点续传缓存 .part.txt）并应用纸感段落排版。"""
        self.clear()
        clean = full_text.strip()
        if not clean:
            return
        paras = [p.strip("\r") for p in clean.split("\n\n") if p.strip()]
        if not paras:
            paras = [p for p in clean.splitlines() if p.strip()]
        self.append_paragraphs(paras, auto_scroll=True)

    def append_paragraphs(self, paragraphs: list[str], auto_scroll: bool = True) -> None:
        """O(1) 增量向文档末尾追加新完成的自然段，不打断用户正在阅读或选中的光标。"""
        valid = [p for p in paragraphs if p and p.strip()]
        if not valid:
            return

        sb = self.verticalScrollBar()
        was_near_bottom = sb.value() >= max(0, sb.maximum() - 48)

        cursor = QTextCursor(self.document())
        cursor.movePosition(QTextCursor.MoveOperation.End)
        bf = self._make_block_format()
        cf = self._make_char_format()

        cursor.beginEditBlock()
        is_doc_empty = self.document().isEmpty()
        for idx, para in enumerate(valid):
            if is_doc_empty and idx == 0:
                cursor.setBlockFormat(bf)
                cursor.setCharFormat(cf)
                cursor.insertText(para, cf)
            else:
                cursor.insertBlock(bf, cf)
                cursor.insertText(para, cf)
        cursor.endEditBlock()

        if auto_scroll and was_near_bottom:
            sb.setValue(sb.maximum())

    def export_clean_plain_text(self) -> str:
        """导出 100% 纯净、段落之间以空行分隔的纯文本内容（UTF-8）。"""
        doc = self.document()
        blocks: list[str] = []
        block = doc.begin()
        while block.isValid():
            txt = block.text().rstrip()
            if txt.strip():
                blocks.append(txt)
            block = block.next()
        return "\n\n".join(blocks)

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if not self.document().isEmpty():
            return

        # 纸张空白时的极简杂志风引导排版
        p = QPainter(self.viewport())
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        p.setPen(self._placeholder_color)

        title_font = QFont(self._font_family)
        title_font.setPixelSize(17)
        title_font.setBold(True)
        p.setFont(title_font)

        w = self.viewport().width()
        h = self.viewport().height()
        top_y = max(48, int(h * 0.24))

        p.drawText(
            QRectF(0, top_y, w, 32),
            Qt.AlignmentFlag.AlignHCenter,
            "等待载入长录音 · 生成纯文本书稿",
        )

        body_font = QFont("Microsoft YaHei UI")
        body_font.setPixelSize(13)
        p.setFont(body_font)
        guide_lines = (
            "1. 在左侧拖入数小时录音或视频文件（支持 MP3 / M4A / WAV / MP4 / MKV）\n"
            "2. 自动启用 FFmpeg 流式分窗解码与 Silero VAD 静音防幻觉过滤\n"
            "3. 每完成 5 分钟进度自动增量守护写入 .part.txt，随时支持断点续传\n"
            "4. 零时间戳、零字幕序号，按说话停顿与语义自动编排为干净自然段"
        )
        p.drawText(
            QRectF(24, top_y + 44, max(200, w - 48), 140),
            Qt.AlignmentFlag.AlignHCenter,
            guide_lines,
        )
