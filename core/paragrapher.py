"""纯文本智能分段与静音幻觉清洗模块。

严格遵循要求：
1. 不输出任何时间戳、字幕序号或 Markdown 标记。
2. 根据相邻语音片段之间的静音间隔（如停顿超过 2 秒）或累计字数达到上限且遇到句末标点，
   自动划分自然段，生成适合长文阅读的纯文本文档。
3. 过滤长录音背景底噪可能触发的典型字幕幻觉词。
"""

from __future__ import annotations

import re

TERMINAL_PUNCT = set("。！？!?…")
CLAUSE_PUNCT = set("，、：；,;:")
CLOSING_BRACKETS = set("”’》）】\"')}]")

# Whisper 在极微弱背景噪音/音乐下偶发的典型字幕幻觉短语
_HALLUCINATION_PATTERNS = [
    re.compile(r"字幕由\s*Amara\.org", re.IGNORECASE),
    re.compile(r"Amara\.org\s*社区提供", re.IGNORECASE),
    re.compile(r"优优独播剧场"),
    re.compile(r"请不吝点赞\s*订阅\s*转发"),
    re.compile(r"打赏支持明镜与点点"),
    re.compile(r"^谢谢观看[。！!.\s]*$"),
    re.compile(r"^感谢收看[。！!.\s]*$"),
    re.compile(r"^字幕制作[:：]"),
]


def _is_cjk(ch: str) -> bool:
    if not ch:
        return False
    cp = ord(ch)
    return (
        0x4E00 <= cp <= 0x9FFF
        or 0x3400 <= cp <= 0x4DBF
        or 0x3040 <= cp <= 0x30FF
        or 0xAC00 <= cp <= 0xD7AF
    )


def _ends_with_terminal(text: str) -> bool:
    s = text.rstrip()
    while s and s[-1] in CLOSING_BRACKETS:
        s = s[:-1]
    return bool(s) and s[-1] in TERMINAL_PUNCT


def _ends_with_any_punct(text: str) -> bool:
    s = text.rstrip()
    return bool(s) and s[-1] in (TERMINAL_PUNCT | CLAUSE_PUNCT | CLOSING_BRACKETS)


def _normalize_paragraph_ending(text: str) -> str:
    """段落收尾时，若末尾是逗号/顿号，自动规范化为句号。"""
    s = text.strip()
    if not s:
        return ""
    if s[-1] in ("，", "、", "；"):
        return s[:-1] + "。"
    if s[-1] in (",", ";"):
        return s[:-1] + "."
    if not _ends_with_any_punct(s):
        return s + ("。" if _is_cjk(s[-1]) else ".")
    return s


def _clean_segment_text(raw: str, no_speech_prob: float = 0.0) -> str:
    """清理单个语音片段文本，剔除幻觉水印与连续空白。"""
    text = raw.strip()
    if not text:
        return ""

    for pat in _HALLUCINATION_PATTERNS:
        if pat.search(text):
            return ""

    # 高无语音概率且文本极短/纯重复字符时过滤
    if no_speech_prob > 0.72 and len(text) <= 6:
        return ""

    # 将中文语境下偶发的半角标点规范化为全角中文标点
    text = re.sub(r"(?<=[\u4e00-\u9fff]),\s*", "，", text)
    text = re.sub(r"\s*,(?=[\u4e00-\u9fff])", "，", text)
    text = re.sub(r"(?<=[\u4e00-\u9fff])\?\s*", "？", text)
    text = re.sub(r"(?<=[\u4e00-\u9fff])!\s*", "！", text)

    # 压缩单句内异常连续重复标点
    text = re.sub(r"([，。！？、；：,.!?])\1+", r"\1", text)
    return text


class ParagraphAssembler:
    """流式自然段组装器。"""

    def __init__(
        self,
        silence_break_sec: float = 2.0,
        max_para_chars: int = 320,
        indent_two_chars: bool = False,
    ) -> None:
        self.silence_break_sec = max(0.8, float(silence_break_sec))
        self.max_para_chars = max(80, int(max_para_chars))
        self.indent_two_chars = bool(indent_two_chars)

        self._buffer: str = ""
        self._last_end_sec: float | None = None

    def _format_final_para(self, raw_para: str) -> str:
        clean = _normalize_paragraph_ending(raw_para)
        if not clean:
            return ""
        if self.indent_two_chars:
            return "　　" + clean
        return clean

    def push_segment(
        self,
        global_start_sec: float,
        global_end_sec: float,
        raw_text: str,
        no_speech_prob: float = 0.0,
    ) -> list[str]:
        """推入一个新的识别片段，返回本轮刚闭合完成的自然段列表（通常为 0 或 1 段）。"""
        text = _clean_segment_text(raw_text, no_speech_prob)
        if not text:
            return []

        completed: list[str] = []
        gap = (
            max(0.0, global_start_sec - self._last_end_sec)
            if self._last_end_sec is not None
            else 0.0
        )

        if self._buffer:
            should_break = False
            ended_sentence = _ends_with_terminal(self._buffer)

            # 条件 1：句末标点已闭合 + （停顿超过阈值 或 段落字数已达理想长度）
            if ended_sentence and (
                gap >= self.silence_break_sec or len(self._buffer) >= self.max_para_chars
            ):
                should_break = True
            # 条件 2：超长静音停顿（超过阈值 1.75 倍），即便模型漏打句号也自然换段
            elif gap >= self.silence_break_sec * 1.75 and len(self._buffer) >= 24:
                should_break = True
            # 条件 3：连续长篇讲话未打句号但已远超字数上限，在分句标点处优雅换段
            elif len(self._buffer) >= int(self.max_para_chars * 1.55) and (
                self._buffer[-1] in CLAUSE_PUNCT or gap >= 0.8
            ):
                should_break = True

            if should_break:
                para = self._format_final_para(self._buffer)
                if para:
                    completed.append(para)
                self._buffer = text
            else:
                self._buffer = self._join_clauses(self._buffer, text, gap)
        else:
            self._buffer = text

        self._last_end_sec = max(global_end_sec, self._last_end_sec or 0.0)
        return completed

    @staticmethod
    def _join_clauses(prev: str, curr: str, gap: float) -> str:
        """在段内自然衔接前后两个识别分片。"""
        prev = prev.rstrip()
        curr = curr.lstrip()
        if not prev:
            return curr
        if not curr:
            return prev

        if _ends_with_any_punct(prev):
            # 英文标点后补空格，中文标点直接相连
            if prev[-1].isascii() and curr[0].isascii():
                return f"{prev} {curr}"
            return f"{prev}{curr}"

        # 前片末尾无标点时：中文按停顿补逗号，英文补空格
        if _is_cjk(prev[-1]) or _is_cjk(curr[0]):
            if gap >= 0.35 or len(prev) >= 16:
                return f"{prev}，{curr}"
            return f"{prev}{curr}"

        return f"{prev} {curr}"

    def get_active_paragraph(self) -> str:
        """获取当前正在流式增长、尚未封段的活跃段落预览。"""
        if not self._buffer:
            return ""
        return ("　　" + self._buffer) if self.indent_two_chars else self._buffer

    def flush(self) -> list[str]:
        """在 5 分钟检查点边界或全文结束时，将缓冲区剩余内容闭合为完整自然段。"""
        if not self._buffer.strip():
            self._buffer = ""
            return []
        para = self._format_final_para(self._buffer)
        self._buffer = ""
        return [para] if para else []
