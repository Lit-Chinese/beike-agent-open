"""打印素材：可打印的词卡 PDF（scripts/print_cards.py）。

- 插图只画图不画字；汉字、拼音、英文由程序按字体排，排完从 PDF 里逐张读回核对，对不上不交。
- A4 竖版一页三张 / 一页一张；插图按“画什么”记住，改版式、改文字不重画；一版一个文件、不覆盖；列出和上一版比改了什么。
这里生图用假的（不花钱、不联网）。要 fpdf2、pypdfium2 和字体（服务器装在系统字体目录；Mac 上 BEIKE_FONT_DIR 或
third_party/fonts），缺了就跳过。
"""
import base64
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT))
LOCAL_FONTS = ROOT / "third_party" / "fonts"
if not os.environ.get("BEIKE_FONT_DIR") and LOCAL_FONTS.is_dir():
    os.environ["BEIKE_FONT_DIR"] = str(LOCAL_FONTS)

import print_cards as P  # noqa: E402

try:
    import fpdf  # noqa: F401
    import pypdfium2  # noqa: F401
    P.font_file("kai"), P.font_file("sans")
    READY = ""
except Exception as exc:   # 没装排版组件或字体
    READY = f"排不了版：{exc}"


def painter():
    """假的生图：每次画一张不同颜色的 4:3 图，记下画了几次、按什么画的。"""
    from PIL import Image
    calls = []

    def generate(prompt, ratio, style, work):
        calls.append((prompt, ratio, style))
        out = Path(work) / "x.png"
        Image.new("RGB", (1024, 768), (80 + 20 * len(calls) % 170, 160, 200)).save(out)
        return out
    generate.calls = calls
    return generate


CARDS = [
    {"hanzi": "你好", "english": "hello", "picture": "两个学生在校门口微笑着挥手问好"},
    {"hanzi": "对不起", "english": "sorry", "picture": "一个学生不小心碰掉同学的书，低头道歉"},
    {"hanzi": "国家", "english": "country", "picture": "穿不同服饰的孩子们手拉手围着地球仪"},
]


def page_text(pdf: Path) -> str:
    import pypdfium2 as pdfium
    doc = pdfium.PdfDocument(str(pdf))
    try:
        return "".join(doc[i].get_textpage().get_text_range() for i in range(len(doc)))
    finally:
        doc.close()


@unittest.skipIf(READY, READY)
class PrintCardsTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name) / "task"
        self.work = Path(temp.name) / "work"
        self.folder.mkdir()

    def make(self, cards=None, generate=None, **extra):
        args = {"cards": [dict(c) for c in (cards or CARDS)], **extra}
        return P.make_cards(self.folder, self.work, args, generate=generate or self.gen)

    def test_words_are_typeset_by_the_program_and_read_back(self):
        self.gen = painter()
        out = self.make()
        pdf = self.folder / out["path"]
        self.assertEqual(out["path"], "素材/词卡_你好对不起国家_一页三张_第1版.pdf")
        self.assertEqual((out["version"], out["pages"], out["layout"]), (1, 1, "一页三张"))
        self.assertTrue(out["check"].startswith("程序核对通过：3 张卡"), out)
        text = page_text(pdf).replace("\r", "").replace("\n", "")
        for word in ("你好", "nǐ hǎo", "对不起", "duì bu qǐ", "国家", "guó jiā", "hello", "sorry", "country"):
            self.assertIn(word.replace(" ", ""), text.replace(" ", ""), word)
        self.assertIn(b"/FontFile", pdf.read_bytes(), "字体装进 PDF 了")
        self.assertEqual(len(self.gen.calls), 3)
        calls = {prompt: (ratio, style) for prompt, ratio, style in self.gen.calls}   # 几张同时画，先画完哪张不一定
        ratio, style = calls["国际中文课堂教学插图：两个学生在校门口微笑着挥手问好。"]
        self.assertEqual(ratio, "4:3")
        self.assertFalse(any("你好" in prompt for prompt in calls), "插图的提示词里没有要写的字")
        self.assertIn("卡通", style)
        self.assertEqual(sorted(p.name for p in (self.folder / "素材/插图").iterdir()),
                         ["插图_你好.jpg", "插图_国家.jpg", "插图_对不起.jpg"])
        cards = {c["hanzi"]: c for c in out["cards"]}
        self.assertEqual(cards["对不起"]["pinyin_from"], "《等级标准》一级词表")
        self.assertEqual(cards["你好"]["pinyin_from"], "按《等级标准》词表逐词拼的")

    def test_new_version_keeps_pictures_and_lists_changes(self):
        self.gen = painter()
        self.make()
        cards = [dict(c) for c in CARDS]
        cards[1]["english"] = "I'm sorry"
        out = self.make(cards, layout="一页一张")
        self.assertEqual(out["path"], "素材/词卡_你好对不起国家_一页一张_第2版.pdf")
        self.assertEqual(out["pages"], 3)
        self.assertEqual(out["changes"], ["版式：一页三张 → 一页一张", "第 2 张（对不起）：英文 sorry → I'm sorry"])
        self.assertEqual(len(self.gen.calls), 3, "改版式、改英文都不重画")
        self.assertEqual({c["picture"] for c in out["cards"]}, {"沿用画过的"})
        self.assertTrue((self.folder / "素材/词卡_你好对不起国家_一页三张_第1版.pdf").is_file(), "旧版留着")
        cards[2]["picture"] = "世界地图前站着几个不同肤色的孩子"
        out = self.make(cards, layout="一页一张")
        self.assertEqual(len(self.gen.calls), 4, "只重画改了“画什么”的那一张")
        self.assertEqual(out["version"], 3)
        self.assertIn("第 3 张（国家）：换了插图", out["changes"])

    def test_picture_descriptions_that_ask_for_words_are_refused_before_anything_is_drawn(self):
        self.gen = painter()
        cards = [dict(c) for c in CARDS]
        cards[0]["picture"] = "卡片右边三行文字：汉字“你好”、拼音“nǐ hǎo”"
        with self.assertRaisesRegex(P.PrintError, "第 1 张（你好）的插图描述要求图里写字"):
            self.make(cards)
        self.assertEqual(self.gen.calls, [])
        self.assertFalse((self.folder / "素材").exists(), "什么都没留下")

    def test_a_failed_picture_leaves_a_frame_and_is_reported(self):
        base = painter()

        def generate(prompt, ratio, style, work):
            if "地球仪" in prompt:
                raise P.S.SimpleToolError("图没生成出来：图片服务的内容安全层拒绝了生成请求。")
            return base(prompt, ratio, style, work)
        self.gen = generate
        out = self.make()
        self.assertEqual(out["missing_pictures"], ["第 3 张（国家）：图没生成出来：图片服务的内容安全层拒绝了生成请求。"])
        self.assertTrue(out["cards"][2]["picture"].startswith("没画成："))
        self.assertTrue((self.folder / out["path"]).is_file(), "PDF 照出")
        self.gen = base
        again = self.make()
        self.assertEqual(again["missing_pictures"], [], "再做一次只补没画成的那张")
        self.assertEqual(len(base.calls), 3)

    def test_pinyin_given_is_kept_but_differences_are_flagged(self):
        self.gen = painter()
        out = self.make([{"hanzi": "朋友", "pinyin": "peng2 you3", "english": "friend"}])
        card = out["cards"][0]
        self.assertEqual((card["pinyin"], card["pinyin_from"], card["picture"]), ("péng yǒu", "指定的拼音", "不配图"))
        self.assertEqual(out["to_check"], ["第 1 张（朋友）：指定的拼音 péng yǒu 和《等级标准》词表（péng you）不一样，按指定的排了，请核对"])
        same = self.make([{"hanzi": "朋友", "pinyin": "péngyou"}], title="朋友2")   # 连着写的也认，印出来按音节分开
        self.assertEqual(same["cards"][0]["pinyin"], "péng you")
        self.assertEqual((same["cards"][0]["pinyin_from"], same["to_check"]), ("《等级标准》一级词表", []))

    def test_limits_are_plain(self):
        self.gen = painter()
        with self.assertRaisesRegex(P.PrintError, "最多 8 个字"):
            self.make([{"hanzi": "中华人民共和国国歌"}])
        with self.assertRaisesRegex(P.PrintError, "没有汉字"):
            self.make([{"hanzi": "hello"}])
        with self.assertRaisesRegex(P.PrintError, "版式只有"):
            self.make(layout="一页四张")
        with self.assertRaisesRegex(P.PrintError, "字体里没有这几个字"):
            self.make([{"hanzi": "𠀀好"}])
        with self.assertRaisesRegex(P.PrintError, "任务文件夹"):
            P.make_cards(None, self.work, {"cards": CARDS}, generate=self.gen)

    def test_read_back_catches_text_that_did_not_come_out(self):
        self.gen = painter()
        cards = P.read_cards([dict(c) for c in CARDS])
        for card in cards:
            P.resolve_pinyin(card)
            card["picture_status"] = "none"
        target = self.folder / "check.pdf"
        placed, _pages = P.render(cards, "一页三张", "核对", target)
        self.assertEqual(P.verify(target, placed, cards), [])
        cards[1]["pinyin"] = "duì bù qǐ"   # 要排的和 PDF 里的不一样
        self.assertEqual(P.verify(target, placed, cards), ["第 2 张的拼音「duì bù qǐ」没能从 PDF 里原样读回来"])

    def test_web_sees_this_turns_versions_and_page_pictures(self):
        self.gen = painter()
        out = self.make()
        status = P.status(self.work, 0)
        job = status["jobs"][-1]
        self.assertEqual((job["version"], job["ok"], job["pdf"]), (1, True, out["path"]))
        self.assertEqual(P.status(self.work, job["at"] + 1)["jobs"], [], "之后没做过")
        image = P.page_image(self.work, job["id"], 1)["image"]
        self.assertTrue(image.startswith("data:image/jpeg;base64,"))
        from PIL import Image
        with Image.open(io.BytesIO(base64.b64decode(image.split(",", 1)[1]))) as im:
            self.assertAlmostEqual(im.width / im.height, 210 / 297, places=2)
        with self.assertRaises(P.PrintError):
            P.page_image(self.work, "../../etc", 1)
        with self.assertRaises(P.PrintError):
            P.page_image(self.work, job["id"], 9)
        failed = P.status(self.work, 0)
        self.assertTrue(all("name_part" not in j for j in failed["jobs"]))
        with self.assertRaises(P.PrintError):
            self.make([{"hanzi": "中华人民共和国国歌"}])
        self.assertEqual(len(P.status(self.work, 0)["jobs"]), 1, "内容不对、没开始排的不记")
        json.dumps(P.status(self.work, 0), ensure_ascii=False)


@unittest.skipIf(READY, READY)
class CardVersionsTest(unittest.TestCase):
    """同一组词卡切换讲解版、认读版（藏拼音）、回忆版（藏汉字）；从本课词表选词。"""

    def setUp(self):
        import lesson_store
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name) / "task"
        self.work = Path(temp.name) / "print"
        self.folder.mkdir()
        self.lesson = lesson_store.Lesson(Path(temp.name) / "lesson")
        self.lesson.add([{"hanzi": "苹果", "english": "apple", "picture": "一个红苹果"},
                         {"hanzi": "香蕉", "english": "banana", "picture": "一串黄香蕉"},
                         {"hanzi": "多少钱", "english": "how much"}])
        self.gen = painter()

    def make(self, **args):
        return P.make_cards(self.folder, self.work, {"word_ids": ["w1", "w2", "w3"], "title": "买水果", **args},
                            generate=self.gen, lesson=self.lesson)

    def test_three_versions_hide_the_right_thing(self):
        full = self.make()
        read = self.make(version="认读")
        recall = self.make(version="回忆")
        self.assertEqual([full["name"], read["name"], recall["name"]],
                         ["词卡_买水果_一页三张_第1版.pdf", "词卡_买水果_认读_一页三张_第2版.pdf", "词卡_买水果_回忆_一页三张_第3版.pdf"])
        squash = lambda pdf: page_text(self.folder / pdf).replace("\r", "").replace("\n", "").replace(" ", "")
        self.assertIn("píngguǒ", squash(full["path"]))   # squash 去掉了空格
        self.assertNotIn("píngguǒ", squash(read["path"]), "认读版：拼音不印")
        self.assertIn("苹果", squash(read["path"]))
        self.assertNotIn("苹果", squash(recall["path"]).replace("买水果", ""), "回忆版：汉字不印（页脚标题除外）")
        self.assertIn("xiāngjiāo", squash(recall["path"]))
        self.assertIn("拼音确实没印出来", read["check"])
        self.assertTrue(read["check"].startswith("程序核对通过：3 张卡的汉字、英文都"), read["check"])
        self.assertIn("汉字确实没印出来", recall["check"])
        self.assertEqual(read["changes"], ["版本：讲解 → 认读"])
        self.assertEqual(len(self.gen.calls), 2, "三个版本共用插图，只画了两张（多少钱不配图）")

    def test_cards_come_from_the_word_list_and_are_recorded(self):
        self.lesson.update("w3", {"pinyin": "duōshǎo qián"})   # 老师纠正过的读音，词卡照它印
        out = self.make()
        self.assertEqual([c["pinyin"] for c in out["cards"]], ["píng guǒ", "xiāng jiāo", "duō shǎo qián"])
        self.assertEqual(out["cards"][2]["pinyin_from"], "老师确认过的")
        materials = self.lesson.materials()
        self.assertEqual(list(materials), ["词卡:买水果:讲解"])
        used = materials["词卡:买水果:讲解"]["versions"][0]["words"]
        self.assertEqual({k: v["pinyin"] for k, v in used.items()}, {"w1": 1, "w2": 1, "w3": 2})
        self.assertEqual(sorted(used["w1"]), ["english", "hanzi", "picture", "pinyin"], "配了图：插图也算用到")
        self.assertEqual(sorted(used["w3"]), ["english", "hanzi", "picture", "pinyin"])
        affected = self.lesson.update("w1", {"english": "an apple"})["affected"]
        self.assertEqual([(a["title"], a["version"]) for a in affected], [("买水果（讲解版）", 1)])
        with self.assertRaisesRegex(P.PrintError, "w9"):
            self.make(word_ids=["w1", "w9"])
        with self.assertRaisesRegex(P.PrintError, "版本只有"):
            self.make(version="默写")

    def test_cards_written_out_directly_still_link_to_the_word_list(self):
        out = P.make_cards(self.folder, self.work, {"cards": [{"hanzi": "苹果"}, {"hanzi": "梨"}], "title": "水果"},
                           generate=self.gen, lesson=self.lesson)
        self.assertEqual(out["version"], 1)
        self.assertEqual(list(self.lesson.materials()["词卡:水果:讲解"]["versions"][0]["words"]), ["w1"], "梨不在词表里，不记")


if __name__ == "__main__":
    unittest.main()
