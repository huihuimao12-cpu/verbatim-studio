"""Verbatim Studio 核心模块离线单元测试（无需下载大模型，秒级运行）。"""

from __future__ import annotations

import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path

import numpy as np

from core.checkpoint import CheckpointManager, compute_file_fingerprint, inspect_checkpoint
from core.exporter import ExportOptions, export_document, infer_format_from_path_or_filter
from core.ffmpeg_stream import SAMPLE_RATE, find_optimal_silence_cut, format_hms
from core.paragrapher import ParagraphAssembler


class TestParagraphAssembler(unittest.TestCase):
    def test_silence_break_and_cjk_punctuation_normalization(self) -> None:
        pa = ParagraphAssembler(silence_break_sec=2.0, max_para_chars=120)
        self.assertEqual(pa.push_segment(0.0, 2.5, "今天我们讨论流式解码,避免内存溢出"), [])
        self.assertEqual(pa.push_segment(3.0, 5.5, "保证数小时稳定运行!"), [])
        # 停顿超过 2 秒，自动封段开启新自然段
        out = pa.push_segment(8.2, 11.0, "第二段从这里开始。")
        self.assertEqual(
            out,
            ["今天我们讨论流式解码，避免内存溢出，保证数小时稳定运行！"],
        )
        self.assertEqual(pa.flush(), ["第二段从这里开始。"])

    def test_hallucination_watermark_filtered(self) -> None:
        pa = ParagraphAssembler()
        self.assertEqual(pa.push_segment(0.0, 2.0, "字幕由Amara.org社区提供", 0.8), [])
        self.assertEqual(pa.push_segment(2.5, 4.0, "谢谢观看。", 0.7), [])
        self.assertEqual(pa.flush(), [])

    def test_indent_two_chars(self) -> None:
        pa = ParagraphAssembler(indent_two_chars=True)
        pa.push_segment(0.0, 3.0, "这是一段带首行缩进的正文。")
        self.assertEqual(pa.flush(), ["　　这是一段带首行缩进的正文。"])


class TestSilenceCut(unittest.TestCase):
    def test_finds_quiet_valley_near_target(self) -> None:
        # 构造 32 秒音频：全程 0.3 幅度正弦波，唯独 28.5s ~ 29.8s 之间为纯静音谷
        t = np.linspace(0, 32.0, 32 * SAMPLE_RATE, endpoint=False, dtype=np.float32)
        audio = 0.3 * np.sin(2 * np.pi * 440.0 * t).astype(np.float32)
        audio[int(28.5 * SAMPLE_RATE) : int(29.8 * SAMPLE_RATE)] = 0.0

        cut = find_optimal_silence_cut(audio, min_window_sec=26.0, target_window_sec=30.0)
        cut_sec = cut / float(SAMPLE_RATE)
        self.assertGreaterEqual(cut_sec, 28.4)
        self.assertLessEqual(cut_sec, 29.9)

    def test_format_hms(self) -> None:
        self.assertEqual(format_hms(0), "00:00:00")
        self.assertEqual(format_hms(3661), "01:01:01")


class TestCheckpointAndExport(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="verbatim_test_"))
        self.fake_audio = self.tmp_dir / "lecture_demo.m4a"
        self.fake_audio.write_bytes(b"FAKE_M4A_HEADER_" + (b"01234567" * 20000))

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_checkpoint_append_inspect_and_finalize(self) -> None:
        fp1 = compute_file_fingerprint(str(self.fake_audio))
        self.assertEqual(len(fp1), 24)

        mgr = CheckpointManager(
            audio_path=str(self.fake_audio),
            total_duration_sec=600.0,
            model_size="small",
            language="zh",
            resume=False,
        )
        part_path = mgr.append_paragraphs(["第一段测试内容。"], processed_sec=300.0)
        self.assertTrue(Path(part_path).is_file())

        state = inspect_checkpoint(str(self.fake_audio))
        self.assertIsNotNone(state)
        assert state is not None
        self.assertAlmostEqual(state.processed_sec, 300.0, places=1)
        self.assertIn("第一段测试内容。", state.existing_text)

        # 断点续传再追加一段并完成导出
        mgr2 = CheckpointManager(
            audio_path=str(self.fake_audio),
            total_duration_sec=600.0,
            model_size="small",
            language="zh",
            resume=True,
        )
        self.assertAlmostEqual(mgr2.start_offset_sec, 300.0, places=1)
        mgr2.append_paragraphs(["第二段续传内容。"], processed_sec=600.0)
        final_out = Path(mgr2.finalize(output_format="txt"))
        self.assertTrue(final_out.is_file())
        content = final_out.read_text(encoding="utf-8")
        self.assertIn("第一段测试内容。", content)
        self.assertIn("第二段续传内容。", content)
        self.assertIsNone(inspect_checkpoint(str(self.fake_audio)))

    def test_multi_format_export(self) -> None:
        sample = "第一段测试正文内容，用于校验四种格式导出。\n\n第二段继续验证段落间距与编码规范。"
        opts = ExportOptions(
            title="自动化测试书稿",
            duration_sec=1805.0,
            font_family="Microsoft YaHei UI",
            indent_two_chars=True,
        )

        p_txt = Path(export_document(sample, self.tmp_dir / "out.txt", "txt", opts))
        p_md = Path(export_document(sample, self.tmp_dir / "out.md", "md", opts))
        p_docx = Path(export_document(sample, self.tmp_dir / "out.docx", "docx", opts))
        p_pdf = Path(export_document(sample, self.tmp_dir / "out.pdf", "pdf", opts))

        self.assertIn("　　第一段", p_txt.read_text(encoding="utf-8"))
        self.assertIn("# 自动化测试书稿", p_md.read_text(encoding="utf-8"))
        self.assertGreater(p_pdf.stat().st_size, 4000)

        with zipfile.ZipFile(p_docx, "r") as zf:
            doc_xml = zf.read("word/document.xml").decode("utf-8")
            footer_xml = zf.read("word/footer1.xml").decode("utf-8")
            self.assertIn('w:eastAsia="微软雅黑"', doc_xml)
            self.assertIn("PAGE", footer_xml)

        self.assertEqual(infer_format_from_path_or_filter("note.docx"), "docx")
        self.assertEqual(infer_format_from_path_or_filter("note", "PDF 文档 (*.pdf)"), "pdf")


if __name__ == "__main__":
    unittest.main()
