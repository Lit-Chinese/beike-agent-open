"""教案 Word 排版和教案模式的 lesson_word 工具。"""
import json
import os
import re
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from docx import Document

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import chain_mcp
import check_lesson_docx
import lesson_docx
from chain_step import ChainError

PLAN = """# 《晚会开得非常成功》教案

## 一、课型

初级汉语综合课

## 三、教学对象

本班学生 15 人，年龄在 18—25 岁之间，学过"吃、玩儿、做、唱、跳舞、讲"这类动词，“得”读 de。

## 四、教学内容

（1）结束：晚会结束、学期结束、结束得很晚

## 六、教学重点和难点

（一）教学重点

1. 情态补语"动词＋得＋形容词"的格式，第 29 课的**重点**。

## 十、教学步骤

### （一）组织教学（1分钟）

师：（指着图片）他们玩儿得怎么样?

#### 1. 生词讲练（8分钟）

##### （1）认读与纠音（2.5分钟）

材料：PPT 第 2 页。

例：他跑得很快。

受控操练（2分钟）

| 教学环节 | 时间 |
|---|---|
| 组织教学 | 1分钟 |
| 合计 | 45分钟 |
"""


def xml(path, part):
    return zipfile.ZipFile(path).read(part).decode()


def east_fonts(run):
    return run._element.rPr.find(lesson_docx.qn("w:rFonts")).get(lesson_docx.qn("w:eastAsia"))


def hint(run):
    return run._element.rPr.find(lesson_docx.qn("w:rFonts")).get(lesson_docx.qn("w:hint"))


def all_runs(doc):
    pars = list(doc.paragraphs) + [p for t in doc.tables for row in t.rows for c in row.cells for p in c.paragraphs]
    for section in doc.sections:
        pars += section.header.paragraphs + section.footer.paragraphs
    return [r for p in pars for r in p.runs if r.text]


class NormalizeTest(unittest.TestCase):
    def test_chinese_text_gets_chinese_punctuation(self):
        n = lesson_docx.normalize
        self.assertEqual(n('会用"怎么样"提问'), "会用“怎么样”提问")
        self.assertEqual(n("他跑得快吗?"), "他跑得快吗？")
        self.assertEqual(n("结束(jiéshù)"), "结束（jiéshù）")
        self.assertEqual(n("第 29 课，共 12 个生词"), "第29课，共12个生词")

    def test_western_text_is_left_alone(self):
        n = lesson_docx.normalize
        self.assertEqual(n('A: "How are you?"'), 'A: "How are you?"')
        self.assertEqual(n("2.5分钟"), "2.5分钟")
        self.assertEqual(n("10:30"), "10:30")

    def test_file_name_carries_the_title(self):
        self.assertEqual(lesson_docx.word_name("《晚会开得非常成功》教案"), "《晚会开得非常成功》教案.docx")
        self.assertEqual(lesson_docx.word_name("《你好》"), "《你好》教案.docx")
        self.assertEqual(lesson_docx.word_name('a/b:c'), "abc教案.docx")


class ConvertTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.src = Path(temp.name) / "教案" / "教案.md"
        self.src.parent.mkdir()
        self.src.write_text(PLAN, encoding="utf-8")
        self.out = lesson_docx.convert(self.src)
        self.doc = Document(self.out)

    def test_default_output_sits_next_to_the_plan(self):
        self.assertEqual(self.out, self.src.with_name("《晚会开得非常成功》教案.docx"))

    def test_every_heading_level_becomes_a_word_heading(self):
        headings = [(p.style.name, p.text) for p in self.doc.paragraphs if p.style.name.startswith("Heading")]
        self.assertIn(("Heading 1", "一、课型"), headings)
        self.assertIn(("Heading 2", "（一）教学重点"), headings)            # 正文里没用 # 的小标题
        self.assertIn(("Heading 2", "（一）组织教学\t1分钟"), headings)      # 时间靠右
        self.assertIn(("Heading 3", "1. 生词讲练\t8分钟"), headings)
        self.assertIn(("Heading 4", "（1）认读与纠音\t2.5分钟"), headings)   # 模型现写的脚本漏过这一级
        self.assertIn(("Heading 5", "受控操练\t2分钟"), headings)
        self.assertFalse([p.text for p in self.doc.paragraphs if p.text.startswith("#")])

    def test_only_the_agreed_fonts_and_colors(self):
        text = "".join(xml(self.out, part) for part in ("word/document.xml", "word/header1.xml", "word/footer1.xml"))
        self.assertLessEqual(set(re.findall(r'w:eastAsia="([^"]+)"', text)), {"宋体", "黑体", "楷体"})
        self.assertEqual(set(re.findall(r'w:ascii="([^"]+)"', text)), {"Times New Roman"})
        # 教案用到的样式：学生在 Word 里接着打字，也是这几种字体
        for name in ("Normal", "教案题目", "Heading 1", "Heading 2", "Heading 3", "Heading 4", "Heading 5"):
            fonts = self.doc.styles[name].element.rPr.rFonts
            self.assertEqual(fonts.get(lesson_docx.qn("w:ascii")), "Times New Roman", name)
            self.assertIn(fonts.get(lesson_docx.qn("w:eastAsia")), {"宋体", "黑体"}, name)
        colors = set(re.findall(r'<w:color w:val="([0-9A-F]{6})"', xml(self.out, "word/document.xml")))
        self.assertLessEqual(colors, {lesson_docx.MAIN, lesson_docx.INK})   # 只有蓝和黑

    def test_punctuation_in_chinese_uses_the_chinese_font(self):
        """“吃、玩儿…”的引号、18—25 的连接号都要宋体，不要 Times New Roman。"""
        line = next(p for p in self.doc.paragraphs if p.text.startswith("本班学生"))
        self.assertEqual(line.text, "本班学生15人，年龄在18—25岁之间，学过“吃、玩儿、做、唱、跳舞、讲”这类动词，“得”读de。")
        pieces = {r.text: (east_fonts(r), hint(r)) for r in line.runs}
        self.assertEqual(pieces["—"], ("宋体", "eastAsia"))
        self.assertEqual(pieces["15"][1], None)
        self.assertEqual(pieces["18"][1], None)
        quoted = next(r for r in line.runs if "“吃" in r.text)
        self.assertEqual((east_fonts(quoted), hint(quoted)), ("宋体", "eastAsia"))
        # 整份文件：凡是带中文或中文标点的一段都标成中文；只有英文、数字、拼音的一段不标
        for r in all_runs(self.doc):
            chinese = lesson_docx.LATIN.fullmatch(r.text) is None
            self.assertEqual(hint(r), "eastAsia" if chinese else None, r.text)

    def test_numbers_in_list_markers_are_times_new_roman(self):
        """“（1）”“1.”“2.”里的数字要 Times New Roman；括号跟正文一样用宋体。"""
        item = next(p for p in self.doc.paragraphs if p.text.startswith("（1）结束"))
        self.assertEqual([(r.text, east_fonts(r), hint(r)) for r in item.runs][:3],
                         [("（", "宋体", "eastAsia"), ("1", "宋体", None), ("）结束：晚会结束、学期结束、结束得很晚", "宋体", "eastAsia")])
        step = next(p for p in self.doc.paragraphs if p.text.startswith("1. 生词讲练"))
        self.assertEqual((step.runs[0].text, hint(step.runs[0])), ("1. ", None))
        self.assertEqual(self.doc.styles["Normal"].element.rPr.rFonts.get(lesson_docx.qn("w:ascii")), "Times New Roman")

    def test_title_and_level_one_headings_are_bold(self):
        """“一、课型”这一级统一加粗。"""
        for p in self.doc.paragraphs:
            if p.style.name in ("Heading 1", "教案题目"):
                self.assertTrue(all(r.bold for r in p.runs), p.text)
            elif p.style.name.startswith("Heading"):
                self.assertFalse(any(r.bold for r in p.runs), p.text)

    def test_plain_tables_are_centered_both_ways(self):
        """教学时间安排的表格内容上下左右都居中。"""
        for row in self.doc.tables[0].rows:
            for cell in row.cells:
                self.assertEqual(cell.vertical_alignment, lesson_docx.WD_CELL_VERTICAL_ALIGNMENT.CENTER)
                for p in cell.paragraphs:
                    self.assertEqual(p.alignment, lesson_docx.WD_ALIGN_PARAGRAPH.CENTER, p.text)

    def test_speech_is_kaiti_and_actions_are_songti(self):
        line = next(p for p in self.doc.paragraphs if p.text.startswith("师："))
        self.assertEqual(line.text, "师：（指着图片）他们玩儿得怎么样？")
        fonts = [(r.text, east_fonts(r)) for r in line.runs]
        self.assertEqual(fonts, [("师：", "黑体"), ("（指着图片）", "宋体"), ("他们玩儿得怎么样？", "楷体")])
        example = next(p for p in self.doc.paragraphs if p.text.startswith("例："))
        self.assertEqual(east_fonts(example.runs[1]), "楷体")

    def test_key_points_have_no_red_and_no_side_bar(self):
        """教学重点、难点不要红色，也不要左边的竖条；重点靠加粗。"""
        key = next(p for p in self.doc.paragraphs if p.text == "（一）教学重点")
        self.assertEqual(key.style.name, "Heading 2")
        self.assertEqual(str(key.runs[0].font.color.rgb), lesson_docx.MAIN)
        self.assertNotRegex(xml(self.out, "word/document.xml"), r"<w:pBdr>(?:(?!</w:pBdr>).)*<w:left ")
        bold = [r.text for p in self.doc.paragraphs for r in p.runs if r.bold]
        self.assertIn("重点", bold)

    def test_watermark_and_page_numbers(self):
        header = "".join(re.findall(r"<w:t[^>]*>([^<]*)</w:t>", xml(self.out, "word/header1.xml")))
        self.assertEqual(header, "《晚会开得非常成功》教案梁老师团队——备课智能体")
        self.assertIn(lesson_docx.LIGHT, xml(self.out, "word/header1.xml"))
        footer = xml(self.out, "word/footer1.xml")
        self.assertEqual(re.findall(r'w:instr="([^"]+)"', footer), ["PAGE", "NUMPAGES"])

    def test_table_header_repeats_and_total_is_bold(self):
        table = self.doc.tables[0]
        self.assertIn("<w:tblHeader/>", table.rows[0]._tr.xml)
        self.assertTrue(all(r.bold for r in table.rows[-1].cells[0].paragraphs[0].runs))


class CheckerTest(unittest.TestCase):
    """check_lesson_docx.py：版式检查单。"""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)

    def failed(self, path):
        return {name for name, ok, _ in check_lesson_docx.check(path) if not ok}

    def test_our_word_passes_every_rule(self):
        src = self.folder / "教案.md"
        src.write_text(PLAN, encoding="utf-8")
        self.assertEqual(self.failed(lesson_docx.convert(src)), set())

    def test_a_word_made_with_defaults_is_caught(self):
        """模型自己用 python-docx 默认设置写的那种 Word：漏标题、英文引号、没页眉页码、主题蓝。"""
        doc = Document()
        doc.add_heading("《晚会开得非常成功》教案", 0)
        doc.add_heading("一、课型", 1)
        doc.add_paragraph("##### （1）认读与纠音")
        doc.add_paragraph('会用"怎么样"提问')
        path = self.folder / "教案.docx"
        doc.save(path)
        failed = self.failed(path)
        for rule in ("文件名带课题", "中文里不夹半角标点、全角数字", "颜色只有蓝和黑（不用红）",
                     "五级标题都排成 Word 标题（没有露出 #）", "页眉灰色水印“梁老师团队——备课智能体”",
                     "页脚有页码（第 X 页　共 Y 页）"):
            self.assertIn(rule, failed)


class LessonWordToolTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name) / "demo-lesson"
        (self.folder / "教案").mkdir(parents=True)
        self.env = {"BEIKE_TOOLSET": "chain", "BEIKE_OWNER_ID": "teacher_a", "BEIKE_TASK_ID": "task_a",
                    "BEIKE_TASK_ROOT": str(Path(temp.name) / "runtime"), "BEIKE_TASK_DIR": str(self.folder)}

    def call(self):
        with patch.dict(os.environ, self.env):
            return json.loads(chain_mcp.call_tool("lesson_word", {"task_id": "task_a"}))

    def test_only_the_lesson_workspace_has_it(self):
        with patch.dict(os.environ, {"BEIKE_TOOLSET": "chain"}):
            self.assertIn("lesson_word", {t["name"] for t in chain_mcp.visible_tools()})
        with patch.dict(os.environ, {"BEIKE_TOOLSET": "lookup"}):
            self.assertNotIn("lesson_word", {t["name"] for t in chain_mcp.visible_tools()})

    def test_writes_the_word_into_the_bound_task_folder(self):
        (self.folder / "教案" / "教案.md").write_text(PLAN, encoding="utf-8")
        reply = self.call()
        self.assertEqual(reply, {"path": "教案/《晚会开得非常成功》教案.docx", "name": "《晚会开得非常成功》教案.docx"})
        self.assertTrue((self.folder / reply["path"]).is_file())

    def test_no_plan_yet_is_explained(self):
        with self.assertRaisesRegex(ChainError, "还没有教案"):
            self.call()


if __name__ == "__main__":
    unittest.main()
