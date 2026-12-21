"""字帖（scripts/copybook.py）。

照老师备“买水果”的做法走：从本课词表勾词 → 拆成单字（同一个字只写一次）→ 一个字一行：示范、描红、写到一半、自己写，
上面一排笔顺 → 排完把每页重新画一遍看墨、读回拼音 → 记进课包。要 fpdf2、pypdfium2、字体和笔顺数据，缺了就跳过。
"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
LOCAL_FONTS = ROOT / "third_party" / "fonts"
if not os.environ.get("BEIKE_FONT_DIR") and LOCAL_FONTS.is_dir():
    os.environ["BEIKE_FONT_DIR"] = str(LOCAL_FONTS)

import copybook as C  # noqa: E402
import lesson_store as L  # noqa: E402
import pinyin_std  # noqa: E402

try:
    import fpdf  # noqa: F401
    import pypdfium2  # noqa: F401
    C.P.font_file("kai"), C.P.font_file("sans")
    C.strokes_of("你")
    READY = ""
except Exception as exc:   # 没装排版组件、字体或笔顺数据
    READY = f"做不了字帖：{exc}"


@unittest.skipIf(READY, READY)
class CopybookTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name) / "task"
        self.work = Path(temp.name) / "work"
        self.folder.mkdir()
        self.lesson = L.Lesson(Path(temp.name) / "lesson")
        self.lesson.add([{"hanzi": "便宜"}, {"hanzi": "朋友"}, {"hanzi": "一点儿"}, {"hanzi": "你好"}, {"hanzi": "好吃"}])

    def make(self, **args):
        return C.make_copybook(self.folder, self.work, {"title": "买水果", **args}, lesson=self.lesson)

    def test_characters_come_from_the_words_with_the_reading_in_that_word(self):
        """便宜的“便”是 pián；朋友的“友”在词里读轻声，单写用本来的声调 yǒu；一点儿拆成 一 点 儿（儿 读 ér）；
        “好”在两个词里都有，只写一次。直接打的多音字要老师核对。"""
        items, notes = C.plan_chars(self.lesson, ["w1", "w2", "w3", "w4", "w5"], "学")
        self.assertEqual([(i["char"], i["pinyin"]) for i in items],
                         [("便", "pián"), ("宜", "yí"), ("朋", "péng"), ("友", "yǒu"), ("一", "yī"), ("点", "diǎn"),
                          ("儿", "ér"), ("你", "nǐ"), ("好", "hǎo"), ("吃", "chī"), ("学", "xué")])
        self.assertEqual(notes, [])
        self.assertEqual(C.plan_chars(None, None, "好")[1], ["好：注了 hǎo（还可读 hào）"])
        self.assertEqual([(i["hand"], i["level"]) for i in items[:2]], [("中等", "二级"), ("中等", "二级")])

    def test_every_character_in_the_level_standard_has_stroke_data(self):
        """《等级标准》汉字表 3000 个字都有笔顺数据，路径只有 M L Q C Z，每一笔都围出面积。"""
        chars = []
        for path in sorted(pinyin_std.DATA.glob("5.[1-7]*汉字表.json")):
            chars += [e["hanzi"] for e in json.loads(path.read_text(encoding="utf-8"))["entries"]]
        if len(chars) < 3000:
            self.skipTest("没有《等级标准》汉字表（data/processed）")
        lacking = [c for c in chars if C.strokes_of(c) is None]
        self.assertEqual(lacking, [])
        thin = [c for c in chars[:600] if min(C.stroke_areas(C.strokes_of(c)["strokes"])) <= 0]
        self.assertEqual(thin, [])

    def test_one_row_per_character_look_trace_finish_write(self):
        out = self.make(word_ids=["w1", "w4"])
        pdf = self.folder / out["path"]
        self.assertEqual(out["path"], "素材/字帖_买水果_米字格_第1版.pdf")
        self.assertEqual((out["version"], out["pages"], out["grid"], out["size"]), (1, 1, "米字格", "中"))
        self.assertEqual(out["row"], "一行 11 格：示范 1 格、描红 3 格、写到一半 2 格、自己写 5 格")
        self.assertTrue(out["check"].startswith("程序核对通过：4 个字一字一行"), out["check"])
        text = C.X._texts(pdf)
        for py in ("pián", "yí", "nǐ", "hǎo", "买水果", "先看示范"):
            self.assertIn(py, text)
        self.assertIn(b"/FontFile", pdf.read_bytes())
        self.assertEqual(out["material"], {"id": "字帖:买水果", "v": 1})
        used = self.lesson.materials()["字帖:买水果"]["versions"][0]
        self.assertEqual(sorted(used["words"]), ["w1", "w4"])
        self.assertEqual(used["params"]["grid"], "米字格")
        # 同样的标题再做一次：新的一版，旧版留着
        again = self.make(word_ids=["w1"], grid="田字格", size="大", trace=2, partial=1, strokes=False, pinyin=False)
        self.assertEqual((again["version"], again["path"]), (2, "素材/字帖_买水果_田字格_第2版.pdf"))
        self.assertEqual(again["row"], "一行 8 格：示范 1 格、描红 2 格、写到一半 1 格、自己写 4 格")
        self.assertTrue(pdf.is_file())
        self.assertNotIn("pián", C.X._texts(self.folder / again["path"]), "不加拼音就没有拼音")

    def test_all_five_grids_draw_and_pass_the_check(self):
        for grid in C.GRIDS:
            out = C.make_copybook(self.folder, self.work, {"text": "永", "grid": grid, "title": grid})
            self.assertTrue(out["check"].startswith("程序核对通过"), (grid, out["check"]))

    def test_partial_cells_give_the_first_strokes_and_fewer_each_time(self):
        self.assertEqual([C.shown_strokes(7, j, 2) for j in (1, 2)], [5, 3])
        self.assertEqual([C.shown_strokes(2, j, 2) for j in (1, 2)], [1, 1], "至少给一笔、至少留一笔")
        self.assertEqual(C.shown_strokes(1, 1, 2), 0, "一笔的字（一）写到一半那格就空着让学生写")

    def test_the_check_catches_cells_that_came_out_wrong(self):
        """核对是真看墨：把一格的“该是什么”说错，核对就不通过。"""
        items, _notes = C.plan_chars(None, None, "你好")
        options = C.options_from({})
        draft = self.folder / "check.pdf"
        placed = C.render(items, options, "核对", draft)
        self.assertEqual(C.verify(draft, placed, items, "核对"), [])
        cells = placed["cells"]
        trace = next(c for c in cells if c["role"] == "trace")
        blank = next(c for c in cells if c["role"] == "blank")
        trace["role"], blank["role"] = "blank", "trace"
        problems = C.verify(draft, placed, items, "核对")
        self.assertTrue(any("空格里有东西" in p for p in problems), problems)
        self.assertTrue(any("描红是空的" in p for p in problems), problems)

    def test_plain_errors(self):
        with self.assertRaisesRegex(C.CopybookError, "没有笔顺数据，画不了：龘"):
            C.make_copybook(self.folder, self.work, {"text": "你龘"})
        with self.assertRaisesRegex(C.CopybookError, "要说明写哪些字"):
            C.make_copybook(self.folder, self.work, {"text": "abc，。"})
        with self.assertRaisesRegex(C.CopybookError, "一行只有 8 格"):
            C.make_copybook(self.folder, self.work, {"text": "你", "size": "大", "trace": 5, "partial": 3})
        with self.assertRaisesRegex(C.CopybookError, "格子只有"):
            C.make_copybook(self.folder, self.work, {"text": "你", "grid": "方格"})
        with self.assertRaisesRegex(C.CopybookError, "最多 60 个字"):
            C.plan_chars(None, None, "".join(sorted(C._char_levels())[:61]))


if __name__ == "__main__":
    unittest.main()
