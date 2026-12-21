"""部首卡（scripts/radical_cards.py）。

大字上的部首一个颜色，旁边拆开画（你 = 亻 + 尔）；哪几笔是部首按笔顺数据（不联网）；独体字标出来不拆；
部首名称留横线；拼音、出处读回核对，大字和拆开的两格看颜色核对。要 fpdf2、pypdfium2、字体和笔顺数据，缺了就跳过。
"""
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

import exercises  # noqa: E402
import lesson_store as L  # noqa: E402
import radical_cards as R  # noqa: E402

try:
    import fpdf  # noqa: F401
    import pypdfium2  # noqa: F401
    R.P.font_file("kai"), R.P.font_file("sans")
    R.CB.strokes_of("你")
    READY = ""
except Exception as exc:
    READY = f"做不了部首卡：{exc}"


@unittest.skipIf(READY, READY)
class RadicalCardsTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name) / "task"
        self.work = Path(temp.name) / "work"
        self.folder.mkdir()
        self.lesson = L.Lesson(Path(temp.name) / "lesson")
        self.lesson.add([{"hanzi": "你好", "english": "hello"}, {"hanzi": "便宜", "english": "cheap"}])

    def test_radical_strokes_come_from_the_stroke_data(self):
        self.assertEqual(R.parts("你"), ([0, 1], False), "你：前两笔是亻")
        self.assertEqual(R.parts("人")[1], True, "人是独体字")
        self.assertEqual(R.parts("口")[1], True)

    def test_cards_split_the_radical_and_mark_single_component_characters(self):
        out = R.make_radical_cards(self.folder, self.work, {"word_ids": ["w1", "w2"], "text": "人", "exclude": "好", "title": "买水果"},
                                   lesson=self.lesson)
        self.assertEqual(out["path"], "素材/部首卡_买水果_第1版.pdf")
        self.assertEqual([(c["char"], c["pinyin"], c["split"]) for c in out["cards"]],
                         [("你", "nǐ", "部首和其余部分拆开画"), ("便", "pián", "部首和其余部分拆开画"),
                          ("宜", "yí", "部首和其余部分拆开画"), ("人", "rén", "独体字，不拆")])
        self.assertTrue(out["check"].startswith("程序核对通过：4 张卡"), out["check"])
        self.assertIn("独体字不拆：人", out["note"])
        text = exercises._texts(self.folder / out["path"])
        for want in ("nǐ", "pián", "出自：便宜", "cheap", "部首名称", "独体字"):
            self.assertIn(want, text)
        self.assertEqual(out["material"], {"id": "部首卡:买水果", "v": 1})
        again = R.make_radical_cards(self.folder, self.work, {"word_ids": ["w1"], "per_page": 4, "title": "买水果"}, lesson=self.lesson)
        self.assertEqual((again["version"], again["per_page"]), (2, 4))
        self.assertEqual((out["char_size"], again["char_size"]), ("大字边长 45 毫米", "大字边长 67 毫米"), "一页 4 张的字真的大一些")

    def test_unmarked_characters_are_not_called_single(self):
        """防这种情况：“哥”在笔顺数据里没标部首，卡上就写成了“独体字”，可哥是上下结构。没标部首的字不全是独体字，
        只有确认过的独体字才写“独体字”；其余只画大字、不拆、不下结论，说明里点名。"""
        self.assertEqual([R.kind(c) for c in "哥就人工生你"], ["unmarked", "unmarked", "single", "single", "single", "split"])
        out = R.make_radical_cards(self.folder, self.work, {"text": "哥人", "title": "家人"})
        self.assertEqual([(c["char"], c["split"]) for c in out["cards"]], [("哥", "数据里没标部首，没拆"), ("人", "独体字，不拆")])
        self.assertTrue(out["check"].startswith("程序核对通过"), out["check"])
        self.assertIn("哥：笔顺数据里没标部首", out["note"])
        self.assertIn("独体字不拆：人。", out["note"])
        self.assertEqual(exercises._texts(self.folder / out["path"]).count("独体字"), 1, "只有“人”那张写了独体字")

    def test_titles_do_not_repeat_the_kind(self):
        """助理有时把标题写成“买水果（部首卡）”：文件名、课包里会再加种类名，这里去掉，不重复。"""
        out = R.make_radical_cards(self.folder, self.work, {"text": "你", "title": "买水果（部首卡）"})
        self.assertEqual((out["title"], out["path"]), ("买水果", "素材/部首卡_买水果_第1版.pdf"))

    def test_the_check_looks_at_the_colours(self):
        """核对是真看颜色：把“独体字”说成要拆的，核对就不通过。"""
        items, _notes = R.CB.plan_chars(None, None, "你人")
        draft = self.folder / "check.pdf"
        placed, _pages = R.render(items, 6, "核对", draft)
        self.assertEqual(R.verify(draft, placed), [])
        placed[1]["single"] = False
        placed[1]["boxes"].update(radical=placed[0]["boxes"]["rest"], rest=placed[0]["boxes"]["radical"])
        problems = R.verify(draft, placed)
        self.assertTrue(any("人" in p and "部首的颜色" in p for p in problems), problems)

    def test_plain_errors(self):
        with self.assertRaisesRegex(R.RadicalError, "没有笔顺数据，画不了：龘"):
            R.make_radical_cards(self.folder, self.work, {"text": "你龘"})
        with self.assertRaisesRegex(R.RadicalError, "一页只能放 6 张或 4 张"):
            R.make_radical_cards(self.folder, self.work, {"text": "你", "per_page": 5})
        with self.assertRaisesRegex(R.RadicalError, "要说明写哪些字"):
            R.make_radical_cards(self.folder, self.work, {"text": ""})


if __name__ == "__main__":
    unittest.main()
