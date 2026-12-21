"""看 PDF 插件：把 PDF 按页交给模型用。

dsh 的读文件工具只认纯文本，PDF 附件也只给模型文件名；pdf_view 按页交给模型：有字的页给文字，扫描页给图片。
只读这节课的文件夹和 dsh 存附件的目录；不跟出界的链接；一次最多 6 页。
"""
from __future__ import annotations

import base64
import io
import json
import os
import tempfile
import unittest
from pathlib import Path

from helpers import LessonSandbox, Mcp

import pdf_view

SENTENCE = "Lesson thirty: I used to be an English teacher. New words and the text are on this page."


def make_pdf(path: Path, kinds: list[str]) -> Path:
    """kinds 里每一项是一页：'text' 有文字层；'scan' 只有一张图（像扫描的书页）。"""
    from fpdf import FPDF
    from PIL import Image, ImageDraw
    pdf = FPDF(format="A5")
    for n, kind in enumerate(kinds, 1):
        pdf.add_page()
        if kind == "text":
            pdf.set_font("Helvetica", size=12)
            pdf.multi_cell(0, 8, f"Page {n}. {SENTENCE}")
        else:
            im = Image.new("RGB", (600, 800), "white")
            ImageDraw.Draw(im).rectangle((60, 80, 540, 300), outline="black", width=6)
            buf = io.BytesIO()
            im.save(buf, "PNG")
            buf.seek(0)
            pdf.image(buf, x=10, y=10, w=120)
    pdf.output(str(path))
    return path


class PagesTest(unittest.TestCase):
    def test_ut_pdf_01_page_numbers(self):
        self.assertEqual(pdf_view.read_pages(None, 40), list(range(1, 31)))
        self.assertEqual(pdf_view.read_pages(None, 3), [1, 2, 3])
        self.assertEqual(pdf_view.read_pages("3", 10), [3])
        self.assertEqual(pdf_view.read_pages("2-4", 10), [2, 3, 4])
        self.assertEqual(pdf_view.read_pages("5—3", 10), [3, 4, 5])
        self.assertEqual(pdf_view.read_pages("1,3，5、3", 10), [1, 3, 5])
        self.assertEqual(pdf_view.read_pages([2, 4], 10), [2, 4])
        for bad, why in (("11", "一共 10 页"), ("0", "一共 10 页"), ("第三页", "看不懂"), (",", "是空的")):
            with self.subTest(bad=bad), self.assertRaises(pdf_view.PdfViewError) as caught:
                pdf_view.read_pages(bad, 10)
            self.assertIn(why, str(caught.exception))
        with self.assertRaises(pdf_view.PdfViewError) as caught:
            pdf_view.read_pages("1-31", 40)
        self.assertIn("一次最多看 30 页", str(caught.exception))


class LookTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_ut_pdf_02_text_pages_give_text_scanned_pages_give_pictures(self):
        path = make_pdf(self.dir / "mixed.pdf", ["text", "scan", "text"])
        summary, images = pdf_view.look(path)
        self.assertEqual(summary["total_pages"], 3)
        self.assertEqual([(p["page"], p["as"]) for p in summary["pages"]], [(1, "文字"), (2, "图片"), (3, "文字")])
        self.assertIn("English teacher", summary["pages"][0]["text"])
        self.assertNotIn("text", summary["pages"][1])
        self.assertEqual([n for n, _ in images], [2])
        jpeg = images[0][1]
        self.assertTrue(jpeg.startswith(b"\xff\xd8"), "图片是 JPEG")
        from PIL import Image
        self.assertEqual(max(Image.open(io.BytesIO(jpeg)).size), pdf_view.LONG_SIDE)
        self.assertNotIn("more", summary)

    def test_ut_pdf_03_modes_and_more_pages(self):
        """一次 30 页，只限图片 10 张；图片够数就停，说从哪页接着看。"""
        path = make_pdf(self.dir / "long.pdf", ["text"] * 33)
        summary, images = pdf_view.look(path)
        self.assertEqual((len(summary["pages"]), len(images)), (30, 0), "文字页一次 30 页")
        self.assertIn("还有第 31—33 页", summary["more"])
        summary, images = pdf_view.look(path, mode="图片")
        self.assertEqual(len(images), 10)
        self.assertEqual(summary["pages"][-1]["page"], 10)
        self.assertIn("第 11 页起还没看", summary["more"])
        mixed = make_pdf(self.dir / "mixed12.pdf", ["scan", "text"] * 7)
        summary, images = pdf_view.look(mixed)
        self.assertEqual((len(summary["pages"]), len(images)), (14, 7), "图片不到 10 张就不停")
        summary, images = pdf_view.look(make_pdf(self.dir / "scan.pdf", ["scan"]), mode="文字")
        self.assertEqual(summary["pages"][0]["as"], "图片", "扫描页没有字可给，照样给图")
        with self.assertRaises(pdf_view.PdfViewError):
            pdf_view.look(path, mode="随便")

    def test_ut_pdf_04_broken_or_not_pdf(self):
        broken = self.dir / "broken.pdf"
        broken.write_bytes(b"%PDF-1.7\nnot really")
        with self.assertRaises(pdf_view.PdfViewError) as caught:
            pdf_view.look(broken)
        self.assertIn("打不开", str(caught.exception))


class FindTest(unittest.TestCase):
    """P0：只读这节课的文件夹和 dsh 存附件的目录。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.lesson = root / "tasks" / "t" / "lesson-a"
        self.home = root / "home"
        self.upload = self.home / "attachments" / "v1" / "files" / "ab" / "sha256abc"
        for d in (self.lesson / "资料", self.upload):
            d.mkdir(parents=True)
        self.pdf = make_pdf(self.upload / "第30课.pdf", ["text"])
        self.secret = make_pdf(root / "别人的.pdf", ["text"])
        self.places = pdf_view.roots(self.lesson, str(self.home))

    def tearDown(self):
        self.tmp.cleanup()

    def test_ut_pdf_05_finds_uploads_and_lesson_files(self):
        self.assertEqual(pdf_view.find_pdf(str(self.pdf), self.places, self.lesson), self.pdf.resolve())
        self.assertEqual(pdf_view.find_pdf("第30课.pdf", self.places, self.lesson), self.pdf.resolve(), "只写文件名也找得到")
        mine = make_pdf(self.lesson / "资料" / "讲义.pdf", ["text"])
        self.assertEqual(pdf_view.find_pdf("资料/讲义.pdf", self.places, self.lesson), mine.resolve())

    def test_ut_pdf_06_refuses_outside_links_and_non_pdf(self):
        for bad in (str(self.secret), "../../../别人的.pdf", ""):
            with self.subTest(bad=bad), self.assertRaises(pdf_view.PdfViewError):
                pdf_view.find_pdf(bad, self.places, self.lesson)
        os.symlink(self.secret, self.lesson / "资料" / "链接.pdf")
        with self.assertRaises(pdf_view.PdfViewError) as caught:
            pdf_view.find_pdf("资料/链接.pdf", self.places, self.lesson)
        self.assertIn("只能看", str(caught.exception))
        with self.assertRaises(pdf_view.PdfViewError):
            pdf_view.find_pdf("链接.pdf", self.places, self.lesson)   # 按名字找也不跟链接
        fake = self.lesson / "资料" / "假的.pdf"
        fake.write_text("不是 PDF", encoding="utf-8")
        with self.assertRaises(pdf_view.PdfViewError) as caught:
            pdf_view.find_pdf("资料/假的.pdf", self.places, self.lesson)
        self.assertIn("不是 PDF", str(caught.exception))


class McpTest(unittest.TestCase):
    def test_ut_pdf_07_tool_returns_json_and_pictures(self):
        """经真的 JSON-RPC：结果是一段 JSON（卡片读它）＋扫描页的图片块；出错照样是给智能体看的中文。"""
        with LessonSandbox() as box, tempfile.TemporaryDirectory() as home:
            upload = Path(home) / "attachments" / "v1" / "files" / "cd" / "sha256def"
            upload.mkdir(parents=True)
            pdf = make_pdf(upload / "教材.pdf", ["scan", "text"])
            with Mcp(box.env(toolset="pdf", BEIKE_DSH_HOME=home)) as mcp:
                self.assertEqual(mcp.names(), {"pdf_view"})
                result = mcp.request("tools/call", {"name": "pdf_view", "arguments": {"task_id": "lesson-a", "file": str(pdf)}})
                self.assertFalse(result.get("isError"))
                kinds = [part["type"] for part in result["content"]]
                self.assertEqual(kinds, ["text", "image"])
                summary = json.loads(result["content"][0]["text"])
                self.assertEqual([p["as"] for p in summary["pages"]], ["图片", "文字"])
                image = result["content"][1]
                self.assertEqual(image["mimeType"], "image/jpeg")
                self.assertTrue(base64.b64decode(image["data"]).startswith(b"\xff\xd8"))
                error, text = mcp.call("pdf_view", task_id="lesson-a", file="/etc/hosts")
                self.assertTrue(error)
                self.assertIn("只能看", text)
                error, text = mcp.call("pdf_view", task_id="lesson-b", file=str(pdf))
                self.assertTrue(error, "别的课的编号照样拒绝")


if __name__ == "__main__":
    unittest.main()
