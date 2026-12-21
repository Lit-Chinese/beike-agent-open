"""中文 UNO（scripts/uno_cards.py）。

“词就当数字用”：每个词红黄绿蓝四色各一张，同色或同一个词能出、出牌要读出来；每种颜色跳过、反转、+2，万能 4 张；
6 个词正好 40 张，附规则卡、牌背。牌上印颜色的名字。排完一张张读回核对。要 fpdf2、pypdfium2 和字体，缺了就跳过。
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

import lesson_store as L  # noqa: E402
import uno_cards as U  # noqa: E402

try:
    import fpdf  # noqa: F401
    import pypdfium2  # noqa: F401
    U.P.font_file("kai"), U.P.font_file("sans")
    READY = ""
except Exception as exc:
    READY = f"排不了版：{exc}"

WORDS = [{"hanzi": "苹果", "english": "apple"}, {"hanzi": "香蕉", "english": "banana"}, {"hanzi": "多少钱", "english": "how much"},
         {"hanzi": "斤", "english": "jin (500 g)"}, {"hanzi": "贵", "english": "expensive"}, {"hanzi": "便宜", "english": "cheap"}]


@unittest.skipIf(READY, READY)
class UnoTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name) / "task"
        self.work = Path(temp.name) / "work"
        self.folder.mkdir()
        self.lesson = L.Lesson(Path(temp.name) / "lesson")
        self.lesson.add([dict(w) for w in WORDS])

    def make(self, **args):
        return U.make_uno(self.folder, self.work, {"word_ids": ["w1", "w2", "w3", "w4", "w5", "w6"], "title": "买水果", **args},
                          lesson=self.lesson)

    def test_six_words_make_a_forty_card_deck(self):
        out = self.make()
        self.assertEqual((out["cards"], out["pages"], out["path"]), (40, 6, "素材/中文UNO_买水果_第1版.pdf"))
        self.assertEqual(out["deck"], "6 个词 × 4 色 = 24 张，功能牌 12 张，万能 4 张，共 40 张；另有规则卡 1 张、牌背 1 页")
        self.assertTrue(out["check"].startswith("程序核对通过：41 张牌"), out["check"])
        text = U.P._squash(__import__("exercises")._texts(self.folder / out["path"]))
        for want in ("苹果", "píngguǒ", "duōshaoqián", "红·red", "黄·yellow", "绿·green", "蓝·blue", "跳过", "反转", "+2", "万能",
                     "怎么玩", "中文UNO"):
            self.assertIn(want, text)
        self.assertEqual(out["material"], {"id": "UNO:买水果", "v": 1})
        recorded = self.lesson.materials()["UNO:买水果"]["versions"][0]
        self.assertEqual(sorted(recorded["words"]), ["w1", "w2", "w3", "w4", "w5", "w6"])
        self.assertEqual(set(recorded["words"]["w1"]), {"hanzi", "pinyin"}, "汉字＋拼音的牌面：改英文不算受影响")

    def test_every_word_comes_in_four_colours_and_actions_can_be_dropped(self):
        words = [{"id": "w1", "hanzi": "苹果", "pinyin": "píng guǒ", "english": ""},
                 {"id": "w2", "hanzi": "贵", "pinyin": "guì", "english": ""}]
        cards = U.deck(words, {"skip": True, "reverse": False, "draw2": True}, wild=False)
        self.assertEqual(len(cards), 2 * 4 + 2 * 4)
        for word in words:
            colours = [c["color"][0] for c in cards if c["kind"] == "word" and c["word"] is word]
            self.assertEqual(colours, ["红", "黄", "绿", "蓝"])
        self.assertEqual(sorted({c["action"][0] for c in cards if c["kind"] == "action"}), ["+2", "跳过"])

    def test_faces(self):
        english = self.make(face="英文", title="英文牌")
        text = U.P._squash(__import__("exercises")._texts(self.folder / english["path"]))
        self.assertIn("banana", text)
        self.assertNotIn("香蕉", text, "英文牌面上不印汉字")
        self.lesson.update("w2", {"english": ""})
        with self.assertRaisesRegex(U.UnoError, "这几个词还没写英文：香蕉"):
            self.make(face="英文", title="英文牌")

    def test_plain_errors(self):
        with self.assertRaisesRegex(U.UnoError, "至少要 3 个词"):
            self.make(word_ids=["w1", "w2"])
        with self.assertRaisesRegex(U.UnoError, "牌面只有"):
            self.make(face="图片")
        thirteen = list("一二三四五六七八九十") + ["一字", "二字", "三字"]
        with self.assertRaisesRegex(U.UnoError, "最多 12 个词"):
            U.make_uno(self.folder, self.work, {"words": thirteen})


if __name__ == "__main__":
    unittest.main()
