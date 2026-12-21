"""游戏卡片（scripts/game_cards.py）：游戏模式用的打印工具。

采访卡、任务卡、记分板这类“一张卡上写几行字”的游戏材料：一页 1/2/4/6/8 张、每张印几份、可注拼音；排完读回核对，
字体里没有的符号退回；同样的标题和种类再做是新的一版；记进课包，接着改、按新词表重做走同一个程序。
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
import game_cards as G  # noqa: E402
import lesson_store as L  # noqa: E402
import toolbox_cli  # noqa: E402

try:
    import fpdf  # noqa: F401
    import pypdfium2  # noqa: F401
    G.P.font_file("kai"), G.P.font_file("sans")
    READY = ""
except Exception as exc:
    READY = f"排不了版：{exc}"

CARDS = [{"heading": "采访卡", "lines": ["问：你家有几口人？", "记：他家有（　）口人。", "□爸爸 □妈妈 □哥哥"]},
         {"heading": "星星板", "lines": ["☆ ☆ ☆ ☆ ☆"]}]


@unittest.skipIf(READY, READY)
class GameCardsTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name) / "task"
        self.work = Path(temp.name) / "work"
        self.folder.mkdir()
        self.lesson = L.Lesson(Path(temp.name) / "lesson")
        self.lesson.add([{"hanzi": "哥哥"}, {"hanzi": "妈妈"}])

    def make(self, **args):
        return G.make_game_cards(self.folder, self.work, {"cards": CARDS, "kind": "采访卡", "title": "谁的家", **args},
                                 lesson=self.lesson)

    def test_cards_copies_pinyin_and_check(self):
        out = self.make(per_page=4, copies=3, pinyin=True)
        self.assertEqual((out["path"], out["pages"], out["total"]), ("素材/采访卡_谁的家_第1版.pdf", 2, 6))
        self.assertTrue(out["check"].startswith("程序核对通过：6 张卡上的字和拼音"), out["check"])
        text = exercises._texts(self.folder / out["path"])
        for want in ("问：你家有几口人？", "jiā yǒu jǐ kǒu rén", "□爸爸", "谁的家 · 采访卡 · 第 1 页"):
            self.assertIn(want.replace(" ", ""), text.replace(" ", ""))
        again = self.make(per_page=8)
        self.assertEqual((again["version"], again["pages"]), (2, 1), "同样的标题和种类是新的一版")
        item = self.lesson.materials()["游戏卡片:采访卡:谁的家"]
        self.assertEqual((item["kind"], len(item["versions"])), ("游戏卡片", 2))
        self.assertEqual(set(item["versions"][-1]["words"]), {"w1", "w2"}, "卡上出现的本课词记进课包")

    def test_refusals(self):
        with self.assertRaisesRegex(G.GameCardError, "字体里没有"):
            G.make_game_cards(self.folder, self.work, {"cards": [{"lines": ["☐爸爸"]}]})
        with self.assertRaisesRegex(G.GameCardError, "1、2、4、6、8"):
            self.make(per_page=5)
        with self.assertRaisesRegex(G.GameCardError, "最多 8 行"):
            G.make_game_cards(self.folder, self.work, {"cards": [{"lines": ["一"] * 9}]})
        with self.assertRaisesRegex(G.GameCardError, "一行放不下"):
            G.make_game_cards(self.folder, self.work, {"per_page": 8, "cards": [{"lines": ["这是一句特别长特别长的话" * 3]}]})

    def test_continue_through_the_toolbox(self):
        """助理“接着改”和网页按钮走同一个程序：base_id 出发，写了的项盖上去，出来是这一份的新一版。"""
        first = self.make()
        with toolbox_cli.folder_scope(self.folder):
            out = toolbox_cli.run("game_cards", {"base_id": first["material"]["id"], "copies": 2}, self.lesson, pictures=False)
        self.assertEqual((out["version"], out["total"], out["kind"]), (2, 4, "采访卡"))


if __name__ == "__main__":
    unittest.main()
