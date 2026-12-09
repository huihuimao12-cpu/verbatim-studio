"""多格式书稿级文档导出引擎（支持 TXT / DOCX / PDF / Markdown）。

设计目标：
1. 纯文本 (.txt)：保持 100% 纯净正文，UTF-8 编码，无多余元信息干扰。
2. Word 文档 (.docx)：A4 标准书稿版式，完整配置中文字体（w:eastAsia）、标题与时长字数题头、
   段落底部分隔线、1.6 倍行距、可选首行缩进 2 字符，以及页脚动态页码（第 X / Y 页）。
3. PDF 文档 (.pdf)：基于 Qt 原生 DirectWrite 矢量排版引擎（QPdfWriter + QTextDocument），
   零生僻字乱码，自动按行分页绝不拦腰裁切文字，带书眉题头与居中页码。
4. Markdown 文档 (.md)：结构化标题、引用块元信息与标准空行分段，方便导入知识库软件。
"""

from __future__ import annotations

import datetime as _dt
import html
from dataclasses import dataclass
from pathlib import Path

from core.ffmpeg_stream import format_hms

# (format_key, UI下拉显示名称, 文件保存对话框过滤器)
EXPORT_FORMAT_SPECS: list[tuple[str, str, str]] = [
    ("txt", "纯文本文档 (.txt)", "纯文本文档 (*.txt)"),
    ("docx", "Word 书稿文档 (.docx)", "Word 文档 (*.docx)"),
    ("pdf", "PDF 排版文档 (.pdf)", "PDF 文档 (*.pdf)"),
    ("md", "Markdown 笔记 (.md)", "Markdown 文档 (*.md)"),
]

FORMAT_EXTENSIONS: dict[str, str] = {k: f".{k}" for k, _, _ in EXPORT_FORMAT_SPECS}
SHORT_FORMAT_LABELS: dict[str, str] = {
    "txt": "TXT",
    "docx": "DOCX",
    "pdf": "PDF",
    "md": "MD",
}

# 将 UI 字体映射到 Word / PDF 最稳妥的中文字体名
_WORD_FONT_MAP: dict[str, str] = {
    "Microsoft YaHei UI": "微软雅黑",
    "DengXian": "等线",
    "STZhongsong": "华文中宋",
}


@dataclass
class ExportOptions:
    title: str = "录音转写文稿"
    duration_sec: float | None = None
    font_family: str = "Microsoft YaHei UI"
    indent_two_chars: bool = False


def build_save_dialog_filters(preferred_fmt: str = "txt") -> tuple[str, str]:
    """构建 QFileDialog 的多格式过滤器字符串，并返回默认选中的过滤器项。"""
    fmt = preferred_fmt.lower().lstrip(".")
    filters = [spec[2] for spec in EXPORT_FORMAT_SPECS]
    selected = filters[0]
    for k, _, flt in EXPORT_FORMAT_SPECS:
        if k == fmt:
            selected = flt
            break
    return ";;".join(filters), selected


def infer_format_from_path_or_filter(path_str: str, selected_filter: str = "") -> str:
    """根据用户输入的后缀或所选过滤器推断目标文档格式。"""
    ext = Path(path_str).suffix.lower().lstrip(".")
    if ext in FORMAT_EXTENSIONS:
        return ext
    for k, _, flt in EXPORT_FORMAT_SPECS:
        if k in selected_filter.lower():
            return k
    return "txt"


def _split_clean_paragraphs(plain_text: str) -> tuple[list[str], int]:
    """拆分自然段并移除段首全角空格以便在 DOCX/PDF 中使用精确排版缩进。"""
    raw_blocks = [b.strip() for b in plain_text.strip().split("\n\n") if b.strip()]
    if len(raw_blocks) <= 1 and "\n" in plain_text.strip():
        raw_blocks = [b.strip() for b in plain_text.strip().splitlines() if b.strip()]

    cleaned: list[str] = []
    char_count = 0
    for b in raw_blocks:
        stripped = b.lstrip("　 \t")
        if stripped:
            cleaned.append(stripped)
            char_count += sum(1 for c in stripped if not c.isspace())
    return cleaned, char_count


def _build_meta_summary(paras_count: int, char_count: int, duration_sec: float | None) -> str:
    parts: list[str] = []
    if duration_sec and duration_sec > 0:
        parts.append(f"音源时长 {format_hms(duration_sec)}")
    parts.append(f"全文 {char_count:,} 字")
    parts.append(f"共 {paras_count} 段")
    parts.append(f"导出日期 {_dt.date.today().isoformat()}")
    return "  ·  ".join(parts)


def export_document(
    plain_text: str,
    output_path: str | Path,
    fmt: str | None = None,
    options: ExportOptions | None = None,
) -> str:
    """统一多格式文档导出入口，返回最终生成的绝对路径字符串。"""
    opts = options or ExportOptions()
    target = Path(output_path)
    target_fmt = (fmt or target.suffix.lstrip(".") or "txt").lower().lstrip(".")
    if target_fmt not in FORMAT_EXTENSIONS:
        target_fmt = "txt"

    expected_ext = FORMAT_EXTENSIONS[target_fmt]
    if target.suffix.lower() != expected_ext:
        target = target.with_suffix(expected_ext)

    target.parent.mkdir(parents=True, exist_ok=True)

    if target_fmt == "txt":
        _export_txt(plain_text, target, opts)
    elif target_fmt == "md":
        _export_markdown(plain_text, target, opts)
    elif target_fmt == "docx":
        _export_docx(plain_text, target, opts)
    elif target_fmt == "pdf":
        _export_pdf(plain_text, target, opts)

    return str(target.resolve())


def _export_txt(plain_text: str, target: Path, opts: ExportOptions) -> None:
    paras, _ = _split_clean_paragraphs(plain_text)
    if opts.indent_two_chars:
        lines = [f"　　{p}" for p in paras]
    else:
        lines = paras
    body = "\n\n".join(lines)
    target.write_text(body + ("\n" if body else ""), encoding="utf-8", newline="\n")


def _export_markdown(plain_text: str, target: Path, opts: ExportOptions) -> None:
    paras, char_count = _split_clean_paragraphs(plain_text)
    meta_line = _build_meta_summary(len(paras), char_count, opts.duration_sec)
    title_clean = opts.title.strip() or "录音转写文稿"

    md_parts = [
        f"# {title_clean}",
        "",
        f"> {meta_line}",
        "",
        "---",
        "",
    ]
    for p in paras:
        md_parts.append(p)
        md_parts.append("")

    target.write_text("\n".join(md_parts).rstrip() + "\n", encoding="utf-8", newline="\n")


def _export_docx(plain_text: str, target: Path, opts: ExportOptions) -> None:
    import docx
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Cm, Pt, RGBColor

    paras, char_count = _split_clean_paragraphs(plain_text)
    meta_line = _build_meta_summary(len(paras), char_count, opts.duration_sec)
    cjk_font = _WORD_FONT_MAP.get(opts.font_family, opts.font_family or "微软雅黑")

    def set_run_font(run, font_name: str, size_pt: float, color: RGBColor, bold: bool = False) -> None:
        run.bold = bold
        run.font.name = font_name
        run.font.size = Pt(size_pt)
        run.font.color.rgb = color
        rPr = run._element.get_or_add_rPr()
        rFonts = rPr.get_or_add_rFonts()
        rFonts.set(qn("w:ascii"), font_name)
        rFonts.set(qn("w:hAnsi"), font_name)
        rFonts.set(qn("w:eastAsia"), font_name)

    def add_bottom_border(paragraph, color_hex: str = "DDD7C8", sz: str = "6") -> None:
        pPr = paragraph._p.get_or_add_pPr()
        pBdr = OxmlElement("w:pBdr")
        bottom = OxmlElement("w:bottom")
        bottom.set(qn("w:val"), "single")
        bottom.set(qn("w:sz"), sz)
        bottom.set(qn("w:space"), "8")
        bottom.set(qn("w:color"), color_hex)
        pBdr.append(bottom)
        pPr.append(pBdr)

    def append_xml_field(paragraph, field_expr: str, font_name: str) -> None:
        muted = RGBColor(0x88, 0x83, 0x78)
        r_begin = paragraph.add_run()
        set_run_font(r_begin, font_name, 9.0, muted)
        fld_begin = OxmlElement("w:fldChar")
        fld_begin.set(qn("w:fldCharType"), "begin")
        r_begin._r.append(fld_begin)

        r_instr = paragraph.add_run()
        set_run_font(r_instr, font_name, 9.0, muted)
        instr = OxmlElement("w:instrText")
        instr.set(qn("xml:space"), "preserve")
        instr.text = f" {field_expr} "
        r_instr._r.append(instr)

        r_sep = paragraph.add_run()
        fld_sep = OxmlElement("w:fldChar")
        fld_sep.set(qn("w:fldCharType"), "separate")
        r_sep._r.append(fld_sep)

        r_end = paragraph.add_run()
        fld_end = OxmlElement("w:fldChar")
        fld_end.set(qn("w:fldCharType"), "end")
        r_end._r.append(fld_end)

    doc = docx.Document()

    # A4 标准书稿页边距
    for sec in doc.sections:
        sec.page_width = Cm(21.0)
        sec.page_height = Cm(29.7)
        sec.top_margin = Cm(2.54)
        sec.bottom_margin = Cm(2.4)
        sec.left_margin = Cm(2.8)
        sec.right_margin = Cm(2.8)

        # 页脚居中页码：— 第 X / Y 页 —
        footer_p = sec.footer.paragraphs[0]
        footer_p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        muted_col = RGBColor(0x88, 0x83, 0x78)
        r1 = footer_p.add_run("—  第 ")
        set_run_font(r1, cjk_font, 9.0, muted_col)
        append_xml_field(footer_p, "PAGE", cjk_font)
        r2 = footer_p.add_run(" / ")
        set_run_font(r2, cjk_font, 9.0, muted_col)
        append_xml_field(footer_p, "NUMPAGES", cjk_font)
        r3 = footer_p.add_run(" 页  —")
        set_run_font(r3, cjk_font, 9.0, muted_col)

    # 设置默认正文样式字体
    normal_style = doc.styles["Normal"]
    normal_style.font.name = cjk_font
    normal_style.font.size = Pt(11.0)
    ns_rPr = normal_style.element.get_or_add_rPr()
    ns_rFonts = ns_rPr.get_or_add_rFonts()
    ns_rFonts.set(qn("w:ascii"), cjk_font)
    ns_rFonts.set(qn("w:hAnsi"), cjk_font)
    ns_rFonts.set(qn("w:eastAsia"), cjk_font)

    # 1. 文档主标题
    title_p = doc.add_paragraph()
    title_p.paragraph_format.space_before = Pt(0)
    title_p.paragraph_format.space_after = Pt(4)
    title_p.paragraph_format.keep_with_next = True
    r_title = title_p.add_run(opts.title.strip() or "录音转写文稿")
    set_run_font(r_title, cjk_font, 17.0, RGBColor(0x1C, 0x1B, 0x18), bold=True)

    # 2. 元信息副标题 + 底部分隔细线
    meta_p = doc.add_paragraph()
    meta_p.paragraph_format.space_before = Pt(0)
    meta_p.paragraph_format.space_after = Pt(16)
    meta_p.paragraph_format.keep_with_next = True
    r_meta = meta_p.add_run(meta_line)
    set_run_font(r_meta, cjk_font, 9.5, RGBColor(0x78, 0x73, 0x68))
    add_bottom_border(meta_p)

    # 3. 逐段写入正文（绝不在单段内混入换行符）
    ink_color = RGBColor(0x22, 0x21, 0x1E)
    for text_block in paras:
        p = doc.add_paragraph()
        pf = p.paragraph_format
        pf.line_spacing = 1.65
        pf.space_before = Pt(0)
        pf.space_after = Pt(8)
        if opts.indent_two_chars:
            pf.first_line_indent = Pt(22.0)  # 11pt 字号精确缩进 2 个汉字宽度
        run = p.add_run(text_block)
        set_run_font(run, cjk_font, 11.0, ink_color)

    doc.save(str(target))


def _export_pdf(plain_text: str, target: Path, opts: ExportOptions) -> None:
    from PySide6.QtCore import QMarginsF, QRectF, QSizeF, Qt
    from PySide6.QtGui import (
        QColor,
        QFont,
        QGuiApplication,
        QPageLayout,
        QPageSize,
        QPainter,
        QPdfWriter,
        QPen,
        QTextDocument,
    )

    # 确保在命令行无界面调用时也具备 Qt 字体渲染上下文
    _app = QGuiApplication.instance() or QGuiApplication([])

    paras, char_count = _split_clean_paragraphs(plain_text)
    meta_line = _build_meta_summary(len(paras), char_count, opts.duration_sec)
    font_family = opts.font_family or "Microsoft YaHei UI"
    title_html = html.escape(opts.title.strip() or "录音转写文稿")
    meta_html = html.escape(meta_line)

    writer = QPdfWriter(str(target))
    writer.setTitle(opts.title.strip() or "录音转写文稿")
    writer.setCreator("Verbatim Studio")
    writer.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
    writer.setResolution(96)
    writer.setPageMargins(QMarginsF(22.0, 22.0, 22.0, 18.0), QPageLayout.Unit.Millimeter)

    painter = QPainter(writer)
    painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)

    vp = painter.viewport()
    page_w = float(vp.width())
    page_h = float(vp.height())
    footer_h = 30.0
    body_h = max(200.0, page_h - footer_h)

    indent_css = "text-indent: 30px;" if opts.indent_two_chars else ""
    para_tags = "\n".join(
        f'<p style="margin-top: 0px; margin-bottom: 12px; line-height: 175%; '
        f'color: #22211E; font-size: 15px; {indent_css}">{html.escape(p)}</p>'
        for p in paras
    )

    doc_html = f"""
    <html>
    <body style="font-family: '{html.escape(font_family)}', 'Microsoft YaHei UI', sans-serif; margin: 0; padding: 0;">
        <div style="font-size: 22px; font-weight: 700; color: #1C1B18; margin-bottom: 6px;">
            {title_html}
        </div>
        <div style="font-size: 12px; color: #7A756B; padding-bottom: 10px; margin-bottom: 18px; border-bottom: 1px solid #DDD7C8;">
            {meta_html}
        </div>
        {para_tags}
    </body>
    </html>
    """

    doc = QTextDocument()
    base_font = QFont(font_family)
    base_font.setPixelSize(15)
    doc.setDefaultFont(base_font)
    doc.setDocumentMargin(0.0)
    doc.setHtml(doc_html)
    doc.setPageSize(QSizeF(page_w, body_h))

    total_pages = max(1, doc.pageCount())
    footer_font = QFont("Microsoft YaHei UI")
    footer_font.setPixelSize(11)
    footer_pen = QPen(QColor("#8A8478"))
    rule_pen = QPen(QColor("#E6E1D5"), 1.0)

    for page_idx in range(total_pages):
        if page_idx > 0:
            writer.newPage()

        painter.save()
        painter.translate(0.0, -page_idx * body_h)
        clip = QRectF(0.0, page_idx * body_h, page_w, body_h)
        doc.drawContents(painter, clip)
        painter.restore()

        # 绘制页脚细线与居中页码
        painter.setPen(rule_pen)
        painter.drawLine(0, int(body_h + 4), int(page_w), int(body_h + 4))
        painter.setFont(footer_font)
        painter.setPen(footer_pen)
        painter.drawText(
            QRectF(0.0, body_h + 8.0, page_w, 22.0),
            Qt.AlignmentFlag.AlignCenter,
            f"—  {page_idx + 1} / {total_pages}  —",
        )

    painter.end()
