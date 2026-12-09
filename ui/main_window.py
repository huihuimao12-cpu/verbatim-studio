"""Verbatim Studio 主工作台窗口：左侧录音控制舱 + 右侧编辑部纸感纯文本文档画布。"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSignalBlocker, Qt, QThread, Signal
from PySide6.QtGui import QColor, QFont, QGuiApplication
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from core.checkpoint import CheckpointState, inspect_checkpoint
from core.cuda_env import detect_compute_backend
from core.exporter import (
    EXPORT_FORMAT_SPECS,
    FORMAT_EXTENSIONS,
    SHORT_FORMAT_LABELS,
    ExportOptions,
    build_save_dialog_filters,
    export_document,
    infer_format_from_path_or_filter,
)
from core.ffmpeg_stream import MediaInfo, format_hms, probe_media_info
from core.transcriber import (
    LANGUAGE_CHOICES,
    MODEL_CHOICES,
    ProgressSnapshot,
    TranscribeConfig,
    TranscriptionEngine,
)
from ui.theme import FONT_PRESETS, OBSIDIAN_DARK, PAPER_LIGHT, ThemePalette, build_stylesheet
from ui.widgets import (
    AnimatedWaveIndicator,
    AudioDropCard,
    EditorialPaperEditor,
    SmoothProgressBar,
    StudioLogoMark,
)


class TranscribeWorker(QThread):
    """后台异步转写线程，通过 Qt 信号安全驱动主界面实时更新。"""

    status_changed = Signal(str)
    backend_ready = Signal(dict)
    initial_text_loaded = Signal(str, float)
    paragraphs_committed = Signal(list)
    active_preview_changed = Signal(str)
    progress_updated = Signal(object)
    checkpoint_saved = Signal(str, float)
    finished_result = Signal(dict)
    failed_error = Signal(str)

    def __init__(self, config: TranscribeConfig, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.engine = TranscriptionEngine(
            config=config,
            on_status=self.status_changed.emit,
            on_backend_ready=self.backend_ready.emit,
            on_initial_text=self.initial_text_loaded.emit,
            on_paragraphs_committed=self.paragraphs_committed.emit,
            on_active_preview=self.active_preview_changed.emit,
            on_progress=self.progress_updated.emit,
            on_checkpoint_saved=self.checkpoint_saved.emit,
        )

    def request_pause(self) -> None:
        self.engine.request_stop()

    def run(self) -> None:
        try:
            res = self.engine.run()
            self.finished_result.emit(res)
        except Exception as exc:
            self.failed_error.emit(str(exc))


class MainWindow(QMainWindow):
    """声稿 · Verbatim Studio 主界面。"""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("声稿 Verbatim Studio — 超长录音纯文本文档工作台")
        self.resize(1280, 840)
        self.setMinimumSize(980, 660)

        self._theme: ThemePalette = PAPER_LIGHT
        self._media_info: MediaInfo | None = None
        self._checkpoint_state: CheckpointState | None = None
        self._worker: TranscribeWorker | None = None
        self._font_size = 16
        self._font_key = "sans"

        self._backend_info = detect_compute_backend()

        self._build_ui()
        self._apply_theme(self._theme)
        self._refresh_backend_badge(self._backend_info)
        self._update_doc_stats()

    # ------------------------------------------------------------------
    # UI 布局搭建
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        root = QWidget(self)
        root.setObjectName("RootContainer")
        self.setCentralWidget(root)

        main_lay = QHBoxLayout(root)
        main_lay.setContentsMargins(0, 0, 0, 0)
        main_lay.setSpacing(0)

        main_lay.addWidget(self._build_sidebar(), 0)
        main_lay.addWidget(self._build_document_area(), 1)

    def _build_sidebar(self) -> QFrame:
        rail = QFrame(self)
        rail.setObjectName("SidebarRail")
        rail.setFixedWidth(404)

        rail_lay = QVBoxLayout(rail)
        rail_lay.setContentsMargins(0, 0, 0, 0)
        rail_lay.setSpacing(0)

        # 顶部品牌栏
        brand_bar = QWidget(rail)
        brand_lay = QHBoxLayout(brand_bar)
        brand_lay.setContentsMargins(18, 16, 18, 10)
        brand_lay.setSpacing(10)

        self._logo = StudioLogoMark(brand_bar)
        title_col = QVBoxLayout()
        title_col.setSpacing(1)
        title_lbl = QLabel("声稿 · Verbatim")
        f_brand = QFont("Microsoft YaHei UI", 13)
        f_brand.setBold(True)
        title_lbl.setFont(f_brand)
        sub_lbl = QLabel("超长录音 · 纯文本速记工作台")
        sub_lbl.setObjectName("MutedLabel")
        title_col.addWidget(title_lbl)
        title_col.addWidget(sub_lbl)

        self._theme_btn = QPushButton("☾ 夜读")
        self._theme_btn.setObjectName("GhostBtn")
        self._theme_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._theme_btn.clicked.connect(self._toggle_theme)

        brand_lay.addWidget(self._logo)
        brand_lay.addLayout(title_col, 1)
        brand_lay.addWidget(self._theme_btn)

        # 硬件加速状态徽章栏
        hw_bar = QWidget(rail)
        hw_lay = QHBoxLayout(hw_bar)
        hw_lay.setContentsMargins(18, 0, 18, 10)
        self._hw_badge = QLabel("正在检测计算后端…")
        self._hw_badge.setObjectName("GpuBadge")
        hw_lay.addWidget(self._hw_badge)
        hw_lay.addStretch(1)

        # 可滚动配置区（仅放音源与参数卡片，防超宽裁切）
        scroll = QScrollArea(rail)
        scroll.setObjectName("SidebarScroll")
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        content = QWidget(scroll)
        content.setObjectName("SidebarScrollContent")
        c_lay = QVBoxLayout(content)
        c_lay.setContentsMargins(16, 2, 16, 12)
        c_lay.setSpacing(12)

        # 1. 音源加载卡片 + 断点提示条
        src_card = self._make_card("01 · 音视频源载入")
        src_lay = src_card.layout()
        self._drop_card = AudioDropCard(src_card)
        self._drop_card.file_selected.connect(self._on_file_selected)
        src_lay.addWidget(self._drop_card)

        self._ckpt_banner = QFrame(src_card)
        self._ckpt_banner.setObjectName("CheckpointBanner")
        ckpt_lay = QVBoxLayout(self._ckpt_banner)
        ckpt_lay.setContentsMargins(12, 9, 12, 9)
        ckpt_lay.setSpacing(6)
        self._ckpt_info_lbl = QLabel("")
        self._ckpt_info_lbl.setWordWrap(True)
        f_ckpt = QFont("Microsoft YaHei UI", 9)
        f_ckpt.setBold(True)
        self._ckpt_info_lbl.setFont(f_ckpt)

        ckpt_btn_row = QHBoxLayout()
        ckpt_btn_row.setSpacing(6)
        self._resume_mode_btn = QPushButton("✓ 从断点继续转写")
        self._resume_mode_btn.setObjectName("PillToggleBtn")
        self._resume_mode_btn.setCheckable(True)
        self._resume_mode_btn.setChecked(True)

        self._restart_mode_btn = QPushButton("清空并重头转写")
        self._restart_mode_btn.setObjectName("PillToggleBtn")
        self._restart_mode_btn.setCheckable(True)

        self._ckpt_group = QButtonGroup(self)
        self._ckpt_group.setExclusive(True)
        self._ckpt_group.addButton(self._resume_mode_btn, 1)
        self._ckpt_group.addButton(self._restart_mode_btn, 0)
        self._ckpt_group.idClicked.connect(self._on_checkpoint_mode_changed)

        ckpt_btn_row.addWidget(self._resume_mode_btn)
        ckpt_btn_row.addWidget(self._restart_mode_btn)
        ckpt_btn_row.addStretch(1)

        ckpt_lay.addWidget(self._ckpt_info_lbl)
        ckpt_lay.addLayout(ckpt_btn_row)
        self._ckpt_banner.hide()
        src_lay.addWidget(self._ckpt_banner)

        # 2. 引擎与智能分段卡片
        cfg_card = self._make_card("02 · 识别引擎与文档输出")
        cfg_lay = cfg_card.layout()

        cfg_lay.addWidget(self._make_field_label("Faster-Whisper 模型规格"))
        self._model_combo = QComboBox(cfg_card)
        self._model_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self._model_combo.setMinimumContentsLength(12)
        for val, label in MODEL_CHOICES:
            self._model_combo.addItem(label, val)
        vram_mb = self._backend_info.get("vram_mb")
        has_high_vram = bool(
            self._backend_info.get("is_gpu") and (vram_mb is None or vram_mb >= 5500)
        )
        default_model = "large-v3-turbo" if has_high_vram else "small"
        idx_m = self._model_combo.findData(default_model)
        if idx_m >= 0:
            self._model_combo.setCurrentIndex(idx_m)
        cfg_lay.addWidget(self._model_combo)

        cfg_lay.addWidget(self._make_field_label("录音语言"))
        self._lang_combo = QComboBox(cfg_card)
        self._lang_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self._lang_combo.setMinimumContentsLength(10)
        for val, label in LANGUAGE_CHOICES:
            self._lang_combo.addItem(label, val)
        cfg_lay.addWidget(self._lang_combo)

        # 静音停顿换段阈值滑块
        pause_hdr = QHBoxLayout()
        pause_hdr.addWidget(self._make_field_label("说话停顿自然分段阈值"))
        self._pause_val_lbl = QLabel("2.0 秒")
        self._pause_val_lbl.setObjectName("SecondaryLabel")
        pause_hdr.addStretch(1)
        pause_hdr.addWidget(self._pause_val_lbl)
        cfg_lay.addLayout(pause_hdr)

        self._pause_slider = QSlider(Qt.Orientation.Horizontal, cfg_card)
        self._pause_slider.setRange(10, 50)  # 1.0s ~ 5.0s
        self._pause_slider.setSingleStep(5)
        self._pause_slider.setValue(20)
        self._pause_slider.valueChanged.connect(
            lambda v: self._pause_val_lbl.setText(f"{v / 10.0:.1f} 秒")
        )
        cfg_lay.addWidget(self._pause_slider)

        # 单段理想字数
        cfg_lay.addWidget(self._make_field_label("单段理想字数上限（句末自动换段）"))
        self._para_len_combo = QComboBox(cfg_card)
        self._para_len_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self._para_len_combo.setMinimumContentsLength(12)
        self._para_len_combo.addItem("紧凑短段 · 约 200 字/段", 200)
        self._para_len_combo.addItem("标准书稿 · 约 320 字/段（推荐）", 320)
        self._para_len_combo.addItem("长篇详述 · 约 480 字/段", 480)
        self._para_len_combo.setCurrentIndex(1)
        cfg_lay.addWidget(self._para_len_combo)

        # 默认输出文档格式（支持 TXT / DOCX / PDF / MD）
        cfg_lay.addWidget(self._make_field_label("输出文档格式（自由选择）"))
        self._format_combo = QComboBox(cfg_card)
        self._format_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self._format_combo.setMinimumContentsLength(12)
        for fmt_key, fmt_label, _flt in EXPORT_FORMAT_SPECS:
            self._format_combo.addItem(fmt_label, fmt_key)
        self._format_combo.currentIndexChanged.connect(self._on_sidebar_format_changed)
        cfg_lay.addWidget(self._format_combo)

        # 领域热词引导
        cfg_lay.addWidget(self._make_field_label("专有名词 / 热词提示（可选）"))
        self._hotwords_edit = QLineEdit(cfg_card)
        self._hotwords_edit.setPlaceholderText("例如：人名、行业术语、产品名（用顿号分隔）")
        cfg_lay.addWidget(self._hotwords_edit)

        self._indent_chk = QCheckBox("每段首行缩进两字符（　　）")
        self._mirror_chk = QCheckBox("国内镜像加速下载 (hf-mirror，海外可取消)")
        self._mirror_chk.setChecked(True)
        self._autosave_chk = QCheckBox("完成后自动在原目录生成所选格式文档")
        self._autosave_chk.setChecked(True)

        cfg_lay.addWidget(self._indent_chk)
        cfg_lay.addWidget(self._mirror_chk)
        cfg_lay.addWidget(self._autosave_chk)

        c_lay.addWidget(src_card)
        c_lay.addWidget(cfg_card)
        c_lay.addStretch(1)
        scroll.setWidget(content)

        # 3. 底部常驻遥测仪表盘与主控台（始终可见，无需滚动查找进度）
        bottom_dock = QFrame(rail)
        bottom_dock.setObjectName("TelemetryDock")
        dock_lay = QVBoxLayout(bottom_dock)
        dock_lay.setContentsMargins(18, 14, 18, 16)
        dock_lay.setSpacing(9)

        prog_top = QHBoxLayout()
        prog_top.setSpacing(8)
        self._wave_ind = AnimatedWaveIndicator(bottom_dock)
        self._status_lbl = QLabel("就绪 · 请先在上方选择音频文件")
        self._status_lbl.setObjectName("SecondaryLabel")
        self._status_lbl.setWordWrap(True)
        self._pct_lbl = QLabel("0.0%")
        self._pct_lbl.setObjectName("BigPercent")
        prog_top.addWidget(self._wave_ind)
        prog_top.addWidget(self._status_lbl, 1)
        prog_top.addWidget(self._pct_lbl)
        dock_lay.addLayout(prog_top)

        self._progress_bar = SmoothProgressBar(bottom_dock)
        dock_lay.addWidget(self._progress_bar)

        metrics_row = QHBoxLayout()
        metrics_row.setSpacing(8)
        self._time_metric = self._make_metric_box(metrics_row, "音频时间轴", "00:00:00 / 00:00:00")
        self._speed_metric = self._make_metric_box(metrics_row, "实时倍速", "—")
        self._eta_metric = self._make_metric_box(metrics_row, "预计剩余", "—")
        dock_lay.addLayout(metrics_row)

        self._ckpt_guard_lbl = QLabel("💾 守护机制：Silero VAD 静音过滤 · 每 5 分钟增量落盘 .part.txt")
        self._ckpt_guard_lbl.setObjectName("MutedLabel")
        self._ckpt_guard_lbl.setWordWrap(True)
        dock_lay.addWidget(self._ckpt_guard_lbl)

        self._start_btn = QPushButton("●  开始纯文本转写")
        self._start_btn.setObjectName("PrimaryActionBtn")
        self._start_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._start_btn.setEnabled(False)
        self._start_btn.clicked.connect(self._on_primary_action_clicked)
        dock_lay.addWidget(self._start_btn)

        rail_lay.addWidget(brand_bar)
        rail_lay.addWidget(hw_bar)
        rail_lay.addWidget(scroll, 1)
        rail_lay.addWidget(bottom_dock)
        return rail

    def _build_document_area(self) -> QWidget:
        area = QWidget(self)
        area_lay = QVBoxLayout(area)
        area_lay.setContentsMargins(0, 0, 0, 0)
        area_lay.setSpacing(0)

        # 顶部文档排版与导出工具栏
        toolbar = QFrame(area)
        toolbar.setObjectName("DocToolbar")
        toolbar.setFixedHeight(58)
        tb_lay = QHBoxLayout(toolbar)
        tb_lay.setContentsMargins(18, 0, 18, 0)
        tb_lay.setSpacing(6)

        self._doc_title_lbl = QLabel("未命名纯文本文稿")
        f_doc = QFont("Microsoft YaHei UI", 10)
        f_doc.setBold(True)
        self._doc_title_lbl.setFont(f_doc)

        self._stats_pill = QLabel("0 字 · 0 段")
        self._stats_pill.setObjectName("StatPill")
        self._stats_pill.setFixedHeight(26)

        tb_lay.addWidget(self._doc_title_lbl, 0, Qt.AlignmentFlag.AlignVCenter)
        tb_lay.addSpacing(4)
        tb_lay.addWidget(self._stats_pill, 0, Qt.AlignmentFlag.AlignVCenter)
        tb_lay.addStretch(1)

        # 字体风格三选一胶囊组
        self._font_group = QButtonGroup(self)
        self._font_group.setExclusive(True)
        for key, (label, _fam) in FONT_PRESETS.items():
            btn = QPushButton(label[:2])
            btn.setToolTip(f"切换文档阅读字体：{label}")
            btn.setObjectName("PillToggleBtn")
            btn.setCheckable(True)
            if key == "sans":
                btn.setChecked(True)
            btn.clicked.connect(lambda _checked, k=key: self._set_doc_font_preset(k))
            self._font_group.addButton(btn)
            tb_lay.addWidget(btn)

        btn_smaller = QPushButton("A-")
        btn_smaller.setObjectName("PillToggleBtn")
        btn_smaller.setToolTip("减小文档字号")
        btn_smaller.clicked.connect(lambda: self._adjust_font_size(-1))

        btn_larger = QPushButton("A+")
        btn_larger.setObjectName("PillToggleBtn")
        btn_larger.setToolTip("增大文档字号")
        btn_larger.clicked.connect(lambda: self._adjust_font_size(1))

        self._autoscroll_btn = QPushButton("自动滚动")
        self._autoscroll_btn.setObjectName("PillToggleBtn")
        self._autoscroll_btn.setCheckable(True)
        self._autoscroll_btn.setChecked(True)

        self._copy_btn = QPushButton("复制")
        self._copy_btn.setToolTip("一键复制全文纯文本到剪贴板")
        self._copy_btn.setObjectName("GhostBtn")
        self._copy_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._copy_btn.clicked.connect(self._copy_all_text)

        self._toolbar_fmt_combo = QComboBox(toolbar)
        self._toolbar_fmt_combo.setToolTip("快速切换文档导出格式（TXT / DOCX / PDF / MD）")
        self._toolbar_fmt_combo.setFixedWidth(86)
        for fmt_key, fmt_label, _flt in EXPORT_FORMAT_SPECS:
            self._toolbar_fmt_combo.addItem(SHORT_FORMAT_LABELS.get(fmt_key, fmt_key.upper()), fmt_key)
        self._toolbar_fmt_combo.currentIndexChanged.connect(self._on_toolbar_format_changed)

        self._export_btn = QPushButton("导出文档")
        self._export_btn.setObjectName("ExportBtn")
        self._export_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._export_btn.clicked.connect(self._export_doc_dialog)

        tb_lay.addWidget(btn_smaller, 0, Qt.AlignmentFlag.AlignVCenter)
        tb_lay.addWidget(btn_larger, 0, Qt.AlignmentFlag.AlignVCenter)
        tb_lay.addWidget(self._autoscroll_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        tb_lay.addSpacing(4)
        tb_lay.addWidget(self._copy_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        tb_lay.addWidget(self._toolbar_fmt_combo, 0, Qt.AlignmentFlag.AlignVCenter)
        tb_lay.addWidget(self._export_btn, 0, Qt.AlignmentFlag.AlignVCenter)

        # 居中仿真纸张画布容器
        canvas = QFrame(area)
        canvas.setObjectName("PaperCanvas")
        canvas_lay = QHBoxLayout(canvas)
        canvas_lay.setContentsMargins(36, 26, 36, 26)

        self._paper_sheet = QFrame(canvas)
        self._paper_sheet.setObjectName("PaperSheet")
        self._paper_sheet.setMaximumWidth(920)

        shadow = QGraphicsDropShadowEffect(self._paper_sheet)
        shadow.setBlurRadius(32)
        shadow.setOffset(0, 8)
        shadow.setColor(QColor(0, 0, 0, 22))
        self._paper_shadow = shadow
        self._paper_sheet.setGraphicsEffect(shadow)

        sheet_lay = QVBoxLayout(self._paper_sheet)
        sheet_lay.setContentsMargins(0, 0, 0, 0)
        sheet_lay.setSpacing(0)

        # 纸张顶部装饰性书眉（仅界面视觉呈现，不混入导出的 .txt 正文）
        sheet_header = QWidget(self._paper_sheet)
        sh_lay = QHBoxLayout(sheet_header)
        sh_lay.setContentsMargins(54, 28, 54, 10)
        self._sheet_kicker_lbl = QLabel("PLAIN TEXT TRANSCRIPT  ·  纯文本速记书稿")
        self._sheet_kicker_lbl.setObjectName("SectionTitle")
        self._sheet_meta_lbl = QLabel("UTF-8 · 无时间戳纯净格式")
        self._sheet_meta_lbl.setObjectName("MutedLabel")
        sh_lay.addWidget(self._sheet_kicker_lbl)
        sh_lay.addStretch(1)
        sh_lay.addWidget(self._sheet_meta_lbl)

        editor_wrap = QWidget(self._paper_sheet)
        ed_lay = QVBoxLayout(editor_wrap)
        ed_lay.setContentsMargins(54, 8, 46, 24)
        self._editor = EditorialPaperEditor(editor_wrap)
        self._editor.textChanged.connect(self._update_doc_stats)
        ed_lay.addWidget(self._editor, 1)

        # 纸张底部实时听写流提示条（仅在识别进行中且有未封段句子时显现）
        self._live_bar = QFrame(self._paper_sheet)
        self._live_bar.setObjectName("LiveStreamBar")
        live_lay = QHBoxLayout(self._live_bar)
        live_lay.setContentsMargins(54, 10, 54, 10)
        self._live_preview_lbl = QLabel("")
        self._live_preview_lbl.setObjectName("SecondaryLabel")
        self._live_preview_lbl.setWordWrap(True)
        live_lay.addWidget(self._live_preview_lbl, 1)
        self._live_bar.hide()

        sheet_lay.addWidget(sheet_header)
        sheet_lay.addWidget(editor_wrap, 1)
        sheet_lay.addWidget(self._live_bar)

        canvas_lay.addStretch(1)
        canvas_lay.addWidget(self._paper_sheet, 10)
        canvas_lay.addStretch(1)

        area_lay.addWidget(toolbar)
        area_lay.addWidget(canvas, 1)
        return area

    # ------------------------------------------------------------------
    # 小型构建辅助方法
    # ------------------------------------------------------------------
    def _make_card(self, section_title: str) -> QFrame:
        card = QFrame(self)
        card.setObjectName("StudioCard")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(15, 14, 15, 15)
        lay.setSpacing(10)
        hdr = QLabel(section_title)
        hdr.setObjectName("SectionTitle")
        lay.addWidget(hdr)
        return card

    @staticmethod
    def _make_field_label(text: str) -> QLabel:
        lbl = QLabel(text)
        lbl.setObjectName("SecondaryLabel")
        return lbl

    def _make_metric_box(self, parent_layout: QHBoxLayout, caption: str, init_val: str) -> QLabel:
        box = QWidget(self)
        v = QVBoxLayout(box)
        v.setContentsMargins(0, 4, 0, 2)
        v.setSpacing(2)
        cap = QLabel(caption)
        cap.setObjectName("MutedLabel")
        val = QLabel(init_val)
        val.setObjectName("MetricValue")
        v.addWidget(cap)
        v.addWidget(val)
        parent_layout.addWidget(box, 1)
        return val

    # ------------------------------------------------------------------
    # 主题与排版切换
    # ------------------------------------------------------------------
    def _toggle_theme(self) -> None:
        new_theme = OBSIDIAN_DARK if not self._theme.is_dark else PAPER_LIGHT
        self._apply_theme(new_theme)

    def _apply_theme(self, theme: ThemePalette) -> None:
        self._theme = theme
        self.setStyleSheet(build_stylesheet(theme))
        self._theme_btn.setText("☀ 宣纸" if theme.is_dark else "☾ 夜读")
        self._logo.set_accent(theme.accent)
        self._wave_ind.set_palette_colors(theme.accent, theme.text_muted)
        self._progress_bar.set_colors(theme.progress_track, theme.accent)
        self._drop_card.apply_theme(theme)
        self._editor.set_placeholder_color(theme.text_muted)
        self._paper_shadow.setColor(QColor(0, 0, 0, 90 if theme.is_dark else 22))

    def _set_doc_font_preset(self, preset_key: str) -> None:
        if preset_key not in FONT_PRESETS:
            return
        self._font_key = preset_key
        _, family = FONT_PRESETS[preset_key]
        self._editor.configure_typography(family, self._font_size)

    def _adjust_font_size(self, delta: int) -> None:
        self._font_size = max(13, min(24, self._font_size + delta))
        _, family = FONT_PRESETS[self._font_key]
        self._editor.configure_typography(family, self._font_size)

    def _refresh_backend_badge(self, info: dict) -> None:
        self._backend_info = info
        is_gpu = bool(info.get("is_gpu"))
        prefix = "⚡ " if is_gpu else "● "
        self._hw_badge.setText(prefix + str(info.get("label", "本地计算引擎")))
        self._hw_badge.setObjectName("GpuBadge" if is_gpu else "CpuBadge")
        self._hw_badge.style().unpolish(self._hw_badge)
        self._hw_badge.style().polish(self._hw_badge)

    # ------------------------------------------------------------------
    # 文件加载与断点检测逻辑
    # ------------------------------------------------------------------
    def _current_output_format(self) -> str:
        return str(self._format_combo.currentData() or "txt")

    def _sync_doc_title_ext(self) -> None:
        ext = FORMAT_EXTENSIONS.get(self._current_output_format(), ".txt")
        if self._media_info:
            stem = Path(self._media_info.path).stem
            vis_w = 0
            cut_chars: list[str] = []
            truncated = False
            for ch in stem:
                cw = 2 if ord(ch) > 127 else 1
                if vis_w + cw > 14:
                    truncated = True
                    break
                cut_chars.append(ch)
                vis_w += cw
            short_stem = ("".join(cut_chars) + "…") if truncated else stem
            self._doc_title_lbl.setText(f"{short_stem}{ext}")
            self._doc_title_lbl.setToolTip(f"{stem}{ext}")
        else:
            self._doc_title_lbl.setText(f"未命名文稿{ext}")

    def _on_sidebar_format_changed(self, index: int) -> None:
        with QSignalBlocker(self._toolbar_fmt_combo):
            self._toolbar_fmt_combo.setCurrentIndex(index)
        self._sync_doc_title_ext()

    def _on_toolbar_format_changed(self, index: int) -> None:
        with QSignalBlocker(self._format_combo):
            self._format_combo.setCurrentIndex(index)
        self._sync_doc_title_ext()

    def _build_export_options(self) -> ExportOptions:
        _, font_family = FONT_PRESETS.get(self._font_key, ("雅黑现代", "Microsoft YaHei UI"))
        title = Path(self._media_info.path).stem if self._media_info else "录音转写文稿"
        dur = self._media_info.duration_sec if self._media_info else None
        return ExportOptions(
            title=title,
            duration_sec=dur,
            font_family=font_family,
            indent_two_chars=self._indent_chk.isChecked(),
        )

    def _on_file_selected(self, file_path: str) -> None:
        if self._worker is not None and self._worker.isRunning():
            QMessageBox.information(self, "正在转写中", "请先暂停当前转写任务后再切换音频文件。")
            return

        try:
            info = probe_media_info(file_path)
        except Exception as exc:
            QMessageBox.warning(self, "无法读取音频文件", str(exc))
            return

        self._media_info = info
        self._drop_card.set_media_info(info)
        self._sync_doc_title_ext()
        self._sheet_meta_lbl.setText(
            f"音源时长 {format_hms(info.duration_sec)} · 支持导出 TXT / DOCX / PDF / MD"
        )
        self._start_btn.setEnabled(True)

        # 检查是否存在上次意外中断或暂停留下的 .part.txt 断点缓存
        ckpt = inspect_checkpoint(info.path)
        self._checkpoint_state = ckpt
        if ckpt is not None:
            pct = ckpt.progress_ratio * 100.0
            self._ckpt_info_lbl.setText(
                f"⚡ 检测到上次未完成的转写存档\n"
                f"已保存进度：{format_hms(ckpt.processed_sec)} / {format_hms(info.duration_sec)} "
                f"（{pct:.1f}% · 已存 {ckpt.char_count:,} 字）"
            )
            self._resume_mode_btn.setChecked(True)
            self._ckpt_banner.show()
            self._editor.set_plain_paragraphs(ckpt.existing_text)
            self._progress_bar.set_percent(pct)
            self._pct_lbl.setText(f"{pct:.1f}%")
            self._time_metric.setText(
                f"{format_hms(ckpt.processed_sec)} / {format_hms(info.duration_sec)}"
            )
            self._status_lbl.setText("已载入上次断点文稿，点击下方按钮即可无缝续传")
            self._start_btn.setText(f"▶  从 {format_hms(ckpt.processed_sec)} 继续转写")
        else:
            self._ckpt_banner.hide()
            self._editor.clear()
            self._progress_bar.set_percent(0.0)
            self._pct_lbl.setText("0.0%")
            self._time_metric.setText(f"00:00:00 / {format_hms(info.duration_sec)}")
            self._speed_metric.setText("—")
            self._eta_metric.setText("—")
            self._status_lbl.setText("音源就绪 · 点击下方按钮开始流式转写")
            self._start_btn.setText("●  开始纯文本转写")

    def _on_checkpoint_mode_changed(self, btn_id: int) -> None:
        if not self._media_info or not self._checkpoint_state:
            return
        if btn_id == 1:
            ckpt = self._checkpoint_state
            self._editor.set_plain_paragraphs(ckpt.existing_text)
            pct = ckpt.progress_ratio * 100.0
            self._progress_bar.set_percent(pct)
            self._pct_lbl.setText(f"{pct:.1f}%")
            self._start_btn.setText(f"▶  从 {format_hms(ckpt.processed_sec)} 继续转写")
        else:
            self._editor.clear()
            self._progress_bar.set_percent(0.0)
            self._pct_lbl.setText("0.0%")
            self._start_btn.setText("●  清空旧存档并从头转写")

    # ------------------------------------------------------------------
    # 启动、实时流式更新与暂停保存断点
    # ------------------------------------------------------------------
    def _on_primary_action_clicked(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            self._status_lbl.setText("正在安全暂停并将已识别文字写入 .part.txt 断点文件…")
            self._start_btn.setEnabled(False)
            self._worker.request_pause()
            return

        if not self._media_info:
            return

        resume_flag = (
            self._checkpoint_state is not None and self._resume_mode_btn.isChecked()
        )
        if not resume_flag:
            self._editor.clear()

        _, font_family = FONT_PRESETS.get(self._font_key, ("雅黑现代", "Microsoft YaHei UI"))
        cfg = TranscribeConfig(
            audio_path=self._media_info.path,
            model_size=str(self._model_combo.currentData()),
            language=str(self._lang_combo.currentData()),
            silence_break_sec=self._pause_slider.value() / 10.0,
            max_para_chars=int(self._para_len_combo.currentData()),
            indent_two_chars=self._indent_chk.isChecked(),
            custom_hotwords=self._hotwords_edit.text().strip(),
            resume_from_checkpoint=resume_flag,
            window_target_sec=300.0,  # 每 5 分钟自动落盘一次检查点
            use_hf_mirror=self._mirror_chk.isChecked(),
            auto_save_txt=self._autosave_chk.isChecked(),
            output_format=self._current_output_format(),
            font_family=font_family,
            defer_final_export_to_gui=True,
        )

        self._set_controls_locked(True)
        self._wave_ind.set_active(True)
        self._start_btn.setObjectName("StopActionBtn")
        self._start_btn.setText("■  暂停并保存断点 (.part.txt)")
        self._start_btn.style().unpolish(self._start_btn)
        self._start_btn.style().polish(self._start_btn)

        worker = TranscribeWorker(cfg, self)
        worker.status_changed.connect(self._status_lbl.setText)
        worker.backend_ready.connect(self._refresh_backend_badge)
        worker.initial_text_loaded.connect(self._on_worker_initial_text)
        worker.paragraphs_committed.connect(self._on_worker_paragraphs)
        worker.active_preview_changed.connect(self._on_worker_active_preview)
        worker.progress_updated.connect(self._on_worker_progress)
        worker.checkpoint_saved.connect(self._on_worker_checkpoint_saved)
        worker.finished_result.connect(self._on_worker_finished)
        worker.failed_error.connect(self._on_worker_failed)
        self._worker = worker
        worker.start()

    def _set_controls_locked(self, locked: bool) -> None:
        self._model_combo.setEnabled(not locked)
        self._lang_combo.setEnabled(not locked)
        self._pause_slider.setEnabled(not locked)
        self._para_len_combo.setEnabled(not locked)
        self._format_combo.setEnabled(not locked)
        self._hotwords_edit.setEnabled(not locked)
        self._indent_chk.setEnabled(not locked)
        self._mirror_chk.setEnabled(not locked)
        self._autosave_chk.setEnabled(not locked)
        self._ckpt_banner.setVisible(False if locked else (self._checkpoint_state is not None))

    def _on_worker_initial_text(self, text: str, _offset_sec: float) -> None:
        self._editor.set_plain_paragraphs(text)

    def _on_worker_paragraphs(self, paras: list[str]) -> None:
        self._editor.append_paragraphs(paras, auto_scroll=self._autoscroll_btn.isChecked())

    def _on_worker_active_preview(self, preview_text: str) -> None:
        if preview_text.strip():
            shown = preview_text if len(preview_text) <= 110 else ("…" + preview_text[-110:])
            self._live_preview_lbl.setText(f"● 正在听写：{shown}")
            self._live_bar.show()
        else:
            self._live_preview_lbl.clear()
            self._live_bar.hide()

    def _on_worker_progress(self, snap: ProgressSnapshot) -> None:
        self._progress_bar.set_percent(snap.percent)
        self._pct_lbl.setText(f"{snap.percent:.1f}%")
        self._time_metric.setText(
            f"{format_hms(snap.current_sec)} / {format_hms(snap.total_sec)}"
        )
        if snap.speed_x > 0.05:
            self._speed_metric.setText(f"{snap.speed_x:.1f}× 实时")
        if snap.eta_sec is not None:
            if snap.eta_sec >= 3600:
                self._eta_metric.setText(format_hms(snap.eta_sec))
            else:
                mins = int(snap.eta_sec) // 60
                secs = int(snap.eta_sec) % 60
                self._eta_metric.setText(f"{mins:02d}分{secs:02d}秒")

    def _on_worker_checkpoint_saved(self, part_path: str, saved_sec: float) -> None:
        part_name = Path(part_path).name
        self._ckpt_guard_lbl.setText(
            f"✓ 已增量守护落盘至 {format_hms(saved_sec)}（缓存文件：{part_name}）"
        )

    def _restore_primary_btn(self, text: str) -> None:
        self._wave_ind.set_active(False)
        self._live_bar.hide()
        self._start_btn.setEnabled(True)
        self._start_btn.setObjectName("PrimaryActionBtn")
        self._start_btn.setText(text)
        self._start_btn.style().unpolish(self._start_btn)
        self._start_btn.style().polish(self._start_btn)
        self._set_controls_locked(False)

    def _on_worker_finished(self, result: dict) -> None:
        status = result.get("status")
        if status == "paused" and self._media_info:
            self._checkpoint_state = inspect_checkpoint(self._media_info.path)
            saved_sec = float(result.get("processed_sec", 0.0))
            self._status_lbl.setText(
                f"已暂停并保存断点至 {format_hms(saved_sec)}，下次可直接续传"
            )
            self._restore_primary_btn(f"▶  从 {format_hms(saved_sec)} 继续转写")
            if self._checkpoint_state:
                pct = self._checkpoint_state.progress_ratio * 100.0
                self._ckpt_info_lbl.setText(
                    f"⚡ 断点已安全保存：{format_hms(saved_sec)} / "
                    f"{format_hms(self._media_info.duration_sec)} "
                    f"（{pct:.1f}% · 已存 {self._checkpoint_state.char_count:,} 字）"
                )
                self._resume_mode_btn.setChecked(True)
                self._ckpt_banner.show()
            return

        # 全部完成
        self._checkpoint_state = None
        self._ckpt_banner.hide()
        self._eta_metric.setText("已完成")
        out_path = result.get("output_txt_path")
        out_fmt = str(result.get("output_format") or self._current_output_format())
        if out_path:
            # 在主线程将编辑器中最终纯文本按用户所选格式（TXT/DOCX/PDF/MD）导出为成品文档
            final_plain = self._editor.export_clean_plain_text()
            saved_file = export_document(
                plain_text=final_plain,
                output_path=out_path,
                fmt=out_fmt,
                options=self._build_export_options(),
            )
            self._ckpt_guard_lbl.setText(f"✓ 已自动导出 {out_fmt.upper()} 文档：{saved_file}")
            self._status_lbl.setText(f"转写完成！文档已保存至 {Path(saved_file).name}")
        else:
            self._status_lbl.setText("转写完成！可在右上角自由选择 TXT / DOCX / PDF / MD 导出")

        self._restore_primary_btn("●  重新转写当前音频")

    def _on_worker_failed(self, err_msg: str) -> None:
        if self._media_info:
            self._checkpoint_state = inspect_checkpoint(self._media_info.path)
        resume_hint = (
            f"▶  从 {format_hms(self._checkpoint_state.processed_sec)} 继续转写"
            if self._checkpoint_state
            else "●  重试纯文本转写"
        )
        self._status_lbl.setText("转写遇到异常中断（已有 5 分钟检查点已保留）")
        self._restore_primary_btn(resume_hint)
        QMessageBox.critical(
            self,
            "转写过程中发生错误",
            f"错误详情：\n{err_msg}\n\n"
            "已完成的进度均已保存在 .part.txt 缓存中，排除问题后可直接断点续传。",
        )

    # ------------------------------------------------------------------
    # 文档统计、复制与导出
    # ------------------------------------------------------------------
    def _update_doc_stats(self) -> None:
        plain = self._editor.export_clean_plain_text()
        if not plain:
            self._stats_pill.setText("0 字 · 0 段")
            return
        char_count = sum(1 for c in plain if not c.isspace())
        para_count = len([p for p in plain.split("\n\n") if p.strip()])
        read_mins = max(1, round(char_count / 450))
        self._stats_pill.setText(f"{char_count:,} 字 · {para_count} 段 · 约 {read_mins} 分钟")

    def _copy_all_text(self) -> None:
        plain = self._editor.export_clean_plain_text()
        if not plain:
            QMessageBox.information(self, "暂无内容", "当前文档为空，请先执行录音转写。")
            return
        QGuiApplication.clipboard().setText(plain)
        self._status_lbl.setText("✓ 已将全部纯文本复制到系统剪贴板")

    def _export_doc_dialog(self) -> None:
        plain = self._editor.export_clean_plain_text()
        if not plain:
            QMessageBox.information(self, "暂无内容", "当前文档为空，请先完成或暂停录音转写后再导出。")
            return

        preferred_fmt = self._current_output_format()
        ext = FORMAT_EXTENSIONS.get(preferred_fmt, ".txt")

        default_dir = ""
        default_name = f"录音转写文稿{ext}"
        if self._media_info:
            src = Path(self._media_info.path)
            default_dir = str(src.parent)
            default_name = f"{src.stem}_转写文稿{ext}"

        init_target = str(Path(default_dir) / default_name) if default_dir else default_name
        all_filters, selected_flt = build_save_dialog_filters(preferred_fmt)
        save_path, chosen_flt = QFileDialog.getSaveFileName(
            self,
            "导出文档（支持 TXT / DOCX / PDF / Markdown）",
            init_target,
            all_filters,
            selected_flt,
        )
        if not save_path:
            return

        target_fmt = infer_format_from_path_or_filter(save_path, chosen_flt)
        try:
            final_file = export_document(
                plain_text=plain,
                output_path=save_path,
                fmt=target_fmt,
                options=self._build_export_options(),
            )
            self._status_lbl.setText(f"✓ 已成功导出 {target_fmt.upper()} 文档：{Path(final_file).name}")
        except Exception as exc:
            QMessageBox.critical(self, "导出文档失败", f"导出过程中发生错误：\n{exc}")

    def closeEvent(self, event) -> None:
        if self._worker is not None and self._worker.isRunning():
            ans = QMessageBox.question(
                self,
                "任务正在运行",
                "当前正在转写长音频。是否立即保存当前断点（.part.txt）并退出程序？\n下次打开同一文件可继续转写。",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if ans == QMessageBox.StandardButton.No:
                event.ignore()
                return
            self._worker.request_pause()
            self._worker.wait(8000)
        event.accept()
