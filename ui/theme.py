"""双主题编辑部纸感视觉系统（Editorial Paper Light / Obsidian Studio Dark）。"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ThemePalette:
    name: str
    is_dark: bool
    app_bg: str
    sidebar_bg: str
    card_bg: str
    card_hover: str
    input_bg: str
    paper_canvas_bg: str
    paper_sheet_bg: str
    border: str
    border_strong: str
    text_primary: str
    text_secondary: str
    text_muted: str
    accent: str
    accent_hover: str
    accent_soft: str
    accent_text: str
    success: str
    success_soft: str
    warning: str
    warning_soft: str
    progress_track: str
    scrollbar_thumb: str


PAPER_LIGHT = ThemePalette(
    name="paper",
    is_dark=False,
    app_bg="#F2EFE7",
    sidebar_bg="#FAF8F3",
    card_bg="#FFFFFF",
    card_hover="#FCFBF7",
    input_bg="#F7F5EE",
    paper_canvas_bg="#EDE9DF",
    paper_sheet_bg="#FFFEFA",
    border="#E3DECFE6",
    border_strong="#CFC8B6",
    text_primary="#1C1B18",
    text_secondary="#5F5B52",
    text_muted="#918B7E",
    accent="#C4532D",
    accent_hover="#AC4320",
    accent_soft="#FCEEE8",
    accent_text="#FFFFFF",
    success="#1F6E4E",
    success_soft="#E5F3EC",
    warning="#9C5B14",
    warning_soft="#FDF3E1",
    progress_track="#E5E0D3",
    scrollbar_thumb="#CFC9BA",
)

OBSIDIAN_DARK = ThemePalette(
    name="obsidian",
    is_dark=True,
    app_bg="#121316",
    sidebar_bg="#17191E",
    card_bg="#1E2128",
    card_hover="#252932",
    input_bg="#15171C",
    paper_canvas_bg="#101114",
    paper_sheet_bg="#191C22",
    border="#2B2F3A",
    border_strong="#3B4150",
    text_primary="#ECE9E2",
    text_secondary="#A39F95",
    text_muted="#6E6B63",
    accent="#DF6A42",
    accent_hover="#EB7B55",
    accent_soft="#2E1F1B",
    accent_text="#FFFFFF",
    success="#46B886",
    success_soft="#182C24",
    warning="#E5A44C",
    warning_soft="#2C2317",
    progress_track="#2A2E38",
    scrollbar_thumb="#383D4B",
)

# 适配中文 Windows 10/11 预装字体的三套书稿排版预设
FONT_PRESETS: dict[str, tuple[str, str]] = {
    "sans": ("雅黑现代", "Microsoft YaHei UI"),
    "editorial": ("等线轻盈", "DengXian"),
    "serif": ("书稿宋体", "STZhongsong"),
}


def build_stylesheet(t: ThemePalette) -> str:
    """根据当前主题调色板生成全局精致 QSS 样式表。"""
    border_hex = "#E3DECF" if not t.is_dark else "#2B2F3A"
    return f"""
    QMainWindow, QWidget#RootContainer {{
        background-color: {t.app_bg};
        color: {t.text_primary};
        font-family: "Microsoft YaHei UI", "PingFang SC", "Segoe UI", sans-serif;
        font-size: 13px;
    }}

    QFrame#SidebarRail {{
        background-color: {t.sidebar_bg};
        border-right: 1px solid {border_hex};
    }}

    QScrollArea#SidebarScroll {{
        background: transparent;
        border: none;
    }}
    QWidget#SidebarScrollContent {{
        background: transparent;
    }}

    QFrame#StudioCard {{
        background-color: {t.card_bg};
        border: 1px solid {border_hex};
        border-radius: 12px;
    }}

    QFrame#TelemetryDock {{
        background-color: {t.card_bg};
        border-top: 1px solid {border_hex};
    }}

    QFrame#CheckpointBanner {{
        background-color: {t.warning_soft};
        border: 1px solid {t.warning};
        border-radius: 10px;
    }}

    QFrame#DocToolbar {{
        background-color: {t.sidebar_bg};
        border-bottom: 1px solid {border_hex};
    }}

    QFrame#PaperCanvas {{
        background-color: {t.paper_canvas_bg};
        border: none;
    }}

    QFrame#PaperSheet {{
        background-color: {t.paper_sheet_bg};
        border: 1px solid {border_hex};
        border-radius: 14px;
    }}

    QFrame#LiveStreamBar {{
        background-color: {t.accent_soft};
        border-top: 1px solid {border_hex};
        border-bottom-left-radius: 13px;
        border-bottom-right-radius: 13px;
    }}

    QLabel {{
        color: {t.text_primary};
        background: transparent;
    }}

    QLabel#SectionTitle {{
        color: {t.text_secondary};
        font-size: 11px;
        font-weight: 700;
        letter-spacing: 1px;
    }}

    QLabel#MutedLabel {{
        color: {t.text_muted};
        font-size: 12px;
    }}

    QLabel#SecondaryLabel {{
        color: {t.text_secondary};
        font-size: 12px;
    }}

    QLabel#MetricValue {{
        color: {t.text_primary};
        font-size: 14px;
        font-weight: 700;
    }}

    QLabel#BigPercent {{
        color: {t.accent};
        font-size: 22px;
        font-weight: 700;
    }}

    QLabel#GpuBadge {{
        background-color: {t.success_soft};
        color: {t.success};
        border-radius: 10px;
        padding: 4px 10px;
        font-size: 11px;
        font-weight: 600;
    }}

    QLabel#CpuBadge {{
        background-color: {t.input_bg};
        color: {t.text_secondary};
        border: 1px solid {border_hex};
        border-radius: 10px;
        padding: 4px 10px;
        font-size: 11px;
        font-weight: 600;
    }}

    QLabel#StatPill {{
        background-color: {t.input_bg};
        color: {t.text_secondary};
        border: 1px solid {border_hex};
        border-radius: 12px;
        padding: 2px 12px;
        font-size: 12px;
    }}

    QComboBox, QLineEdit {{
        background-color: {t.input_bg};
        color: {t.text_primary};
        border: 1px solid {border_hex};
        border-radius: 8px;
        padding: 6px 10px;
        min-height: 20px;
        font-size: 12px;
        selection-background-color: {t.accent};
    }}

    QComboBox:hover, QLineEdit:hover, QLineEdit:focus {{
        border: 1px solid {t.border_strong};
    }}

    QComboBox::drop-down {{
        border: none;
        width: 24px;
    }}

    QComboBox QAbstractItemView {{
        background-color: {t.card_bg};
        color: {t.text_primary};
        border: 1px solid {t.border_strong};
        selection-background-color: {t.accent_soft};
        selection-color: {t.accent};
        padding: 4px;
        outline: 0;
    }}

    QSlider::groove:horizontal {{
        height: 5px;
        background: {t.progress_track};
        border-radius: 2px;
    }}

    QSlider::sub-page:horizontal {{
        background: {t.accent};
        border-radius: 2px;
    }}

    QSlider::handle:horizontal {{
        background: {t.card_bg};
        border: 2px solid {t.accent};
        width: 14px;
        height: 14px;
        margin: -5px 0;
        border-radius: 8px;
    }}

    QCheckBox {{
        color: {t.text_secondary};
        font-size: 12px;
        spacing: 7px;
    }}

    QCheckBox::indicator {{
        width: 15px;
        height: 15px;
        border-radius: 4px;
        border: 1px solid {t.border_strong};
        background-color: {t.input_bg};
    }}

    QCheckBox::indicator:checked {{
        background-color: {t.accent};
        border-color: {t.accent};
    }}

    QPushButton#PrimaryActionBtn {{
        background-color: {t.accent};
        color: {t.accent_text};
        border: none;
        border-radius: 10px;
        padding: 11px 18px;
        font-size: 14px;
        font-weight: 700;
    }}
    QPushButton#PrimaryActionBtn:hover {{
        background-color: {t.accent_hover};
    }}
    QPushButton#PrimaryActionBtn:disabled {{
        background-color: {t.progress_track};
        color: {t.text_muted};
    }}

    QPushButton#StopActionBtn {{
        background-color: {t.warning_soft};
        color: {t.warning};
        border: 1px solid {t.warning};
        border-radius: 10px;
        padding: 11px 18px;
        font-size: 14px;
        font-weight: 700;
    }}
    QPushButton#StopActionBtn:hover {{
        background-color: {t.warning};
        color: #FFFFFF;
    }}

    QPushButton#ExportBtn {{
        background-color: {t.text_primary};
        color: {t.paper_sheet_bg};
        border: none;
        border-radius: 8px;
        padding: 6px 16px;
        min-height: 22px;
        font-size: 12px;
        font-weight: 700;
    }}
    QPushButton#ExportBtn:hover {{
        background-color: {t.accent};
        color: #FFFFFF;
    }}

    QPushButton#GhostBtn {{
        background-color: {t.card_bg};
        color: {t.text_secondary};
        border: 1px solid {border_hex};
        border-radius: 8px;
        padding: 6px 12px;
        font-size: 12px;
        font-weight: 600;
    }}
    QPushButton#GhostBtn:hover {{
        background-color: {t.card_hover};
        color: {t.text_primary};
        border-color: {t.border_strong};
    }}

    QPushButton#PillToggleBtn {{
        background-color: transparent;
        color: {t.text_secondary};
        border: 1px solid transparent;
        border-radius: 6px;
        padding: 4px 9px;
        font-size: 12px;
    }}
    QPushButton#PillToggleBtn:hover {{
        color: {t.text_primary};
        background-color: {t.input_bg};
    }}
    QPushButton#PillToggleBtn:checked {{
        background-color: {t.accent_soft};
        color: {t.accent};
        border: 1px solid {t.accent};
        font-weight: 700;
    }}

    QTextEdit#PaperEditor {{
        background-color: transparent;
        color: {t.text_primary};
        border: none;
        selection-background-color: {t.accent_soft};
        selection-color: {t.accent};
    }}

    QScrollBar:vertical {{
        background: transparent;
        width: 8px;
        margin: 4px 2px 4px 0px;
    }}
    QScrollBar::handle:vertical {{
        background: {t.scrollbar_thumb};
        min-height: 32px;
        border-radius: 4px;
    }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
        height: 0px;
    }}
    """
