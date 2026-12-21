"""课包与词表（scripts/lesson_store.py；一份课的内容、两个入口、一套工具）。

照一位老师备“买水果”这节课的真实操作走：贴对话 → 程序切出词、标等级和拼音 → 挑进词表 → 纠正读音 →
做了成品以后再改词，系统列出受影响的成品 → 删词。
"""
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import lesson_store as L  # noqa: E402
import pinyin_std  # noqa: E402

DIALOGUE = "A：你好，苹果多少钱一斤？\nB：五块钱一斤。\nA：我要两斤苹果。"


@unittest.skipUnless(pinyin_std.lexicon(), "没有等级标准词汇表（data/processed）")
class LessonStoreTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.lesson = L.Lesson(Path(temp.name) / "lesson")

    def test_a_teacher_builds_the_word_list_from_a_dialogue(self):
        found = self.lesson.candidates(DIALOGUE)["candidates"]
        words = [c["hanzi"] for c in found]
        self.assertEqual(words[:5], ["你", "好", "苹果", "多少", "钱"], "按课文里出现的顺序")
        apple = next(c for c in found if c["hanzi"] == "苹果")
        self.assertEqual((apple["pinyin"], apple["levels"], apple["in_list"]), ("píng guǒ", ["三级"], False))
        self.assertNotIn("A", words, "说话人的字母不算")
        out = self.lesson.add([{"hanzi": "苹果", "english": "apple"}, "斤", {"hanzi": "多少钱"}])
        self.assertEqual([w["id"] for w in out["added"]], ["w1", "w2", "w3"])
        apple, jin, price = out["added"]
        self.assertEqual((jin["pinyin"], jin["levels"]), ("jīn", ["二级"]))
        self.assertEqual((price["pinyin"], price["pinyin_source"]), ("duō shao qián", "按《等级标准》词表逐词拼的"))
        self.assertIn("一个词一个词按词表注的，请核对", price["notes"][-1])
        self.assertTrue(next(c for c in self.lesson.candidates(DIALOGUE)["candidates"] if c["hanzi"] == "苹果")["in_list"])
        again = self.lesson.add(["苹果"])
        self.assertEqual((again["added"], again["existed"]), ([], ["w1"]), "同一个词不重复加")

    def test_correcting_a_reading_marks_the_materials_that_used_it(self):
        self.lesson.add([{"hanzi": "苹果"}, {"hanzi": "多少钱"}, {"hanzi": "斤"}])
        made = self.lesson.record("cards:买水果:讲解", "词卡", "买水果词卡", ["素材/词卡_买水果_第1版.pdf"],
                                  ["w1", "w2", "w3"], {"layout": "一页三张"})
        all_first = {"hanzi": 1, "pinyin": 1, "english": 1, "picture": 1}
        self.assertEqual((made["v"], made["words"]), (1, {"w1": all_first, "w2": all_first, "w3": all_first}))
        self.assertEqual(self.lesson.affected(), [])
        # 只点“确认”，读音没变（老师连着写的也一样）：不算改动，词卡不受影响
        same = self.lesson.update("w1", {"pinyin": "píngguǒ"})
        self.assertEqual((same["changed"], same["confirmed"], same["word"]["rev"]), ([], True, 1))
        self.assertTrue(same["word"]["pinyin_confirmed"])
        self.assertEqual(self.lesson.affected(), [])
        # 改了读音：受影响的成品列出来
        fixed = self.lesson.update("w2", {"pinyin": "duo1shao qian2"})
        self.assertEqual((fixed["word"]["pinyin"], fixed["word"]["pinyin_source"], fixed["word"]["rev"]),
                         ("duō shao qián", "老师确认过的", 1), "数字声调转成调号；和原来一样就不算改")
        changed = self.lesson.update("w2", {"pinyin": "duōshǎo qián"})
        self.assertEqual((changed["changed"], changed["word"]["rev"]), (["pinyin"], 2))
        self.assertEqual(changed["affected"], [{"id": "cards:买水果:讲解", "kind": "词卡", "title": "买水果词卡", "version": 1,
                                                "files": ["素材/词卡_买水果_第1版.pdf"],
                                                "words": [{"id": "w2", "hanzi": "多少钱", "what": "拼音改了"}]}])
        # 照新词表重出一版以后就不受影响了，旧版的记录还在
        again = self.lesson.record("cards:买水果:讲解", "词卡", "买水果词卡", ["素材/词卡_买水果_第2版.pdf"],
                                   ["w1", "w2", "w3"], {"layout": "一页三张"})
        self.assertEqual(again["v"], 2)
        self.assertEqual(self.lesson.affected(), [])
        self.assertEqual(len(self.lesson.materials()["cards:买水果:讲解"]["versions"]), 2)
        # 删了一个词：也算受影响
        self.lesson.remove("w3")
        self.assertEqual(self.lesson.affected()[0]["words"], [{"id": "w3", "what": "删了"}])

    def test_only_the_parts_a_material_uses_count(self):
        """只改英文：用到英文的词卡受影响，只用汉字的挖空练习不受影响（少返工）。"""
        self.lesson.add([{"hanzi": "苹果", "english": "apple"}])
        self.lesson.record("词卡:买水果:讲解", "词卡", "买水果（讲解版）", ["a.pdf"], ["w1"], {})
        self.lesson.record("练习:买水果:挖空", "练习", "买水果（挖空）", ["b.pdf", "c.pdf"], ["w1"], {}, fields=("hanzi",))
        hit = self.lesson.update("w1", {"english": "an apple"})["affected"]
        self.assertEqual([(a["title"], a["words"][0]["what"]) for a in hit], [("买水果（讲解版）", "英文改了")])
        hit = self.lesson.update("w1", {"hanzi": "苹果儿"})["affected"]
        self.assertEqual(sorted(a["title"] for a in hit), ["买水果（挖空）", "买水果（讲解版）"])
        self.assertEqual(hit[0]["words"][0]["what"], "汉字、拼音、英文改了" if hit[0]["title"].endswith("讲解版）") else "汉字改了")

    def test_english_picture_and_hanzi_edits(self):
        self.lesson.add([{"hanzi": "苹果"}])
        out = self.lesson.update("w1", {"english": "apple", "picture": "一个红苹果"})
        self.assertEqual((sorted(out["changed"]), out["word"]["rev"]), (["english", "picture"], 2))
        out = self.lesson.update("w1", {"hanzi": "香蕉"})
        self.assertEqual((out["word"]["hanzi"], out["word"]["pinyin"], out["word"]["levels"]), ("香蕉", "xiāng jiāo", ["三级"]))
        self.lesson.add(["斤"])
        with self.assertRaisesRegex(L.LessonError, "已经有“斤”"):
            self.lesson.update("w1", {"hanzi": "斤"})
        cleared = self.lesson.update("w1", {"pinyin": "xiang1 jiao1"})
        self.assertTrue(cleared["word"]["pinyin_confirmed"])
        back = self.lesson.update("w1", {"pinyin": ""})
        self.assertEqual((back["word"]["pinyin_confirmed"], back["word"]["pinyin_source"]), (False, "《等级标准》三级词表"))

    def test_plain_errors(self):
        with self.assertRaisesRegex(L.LessonError, "没有汉字"):
            self.lesson.add(["hello"])
        with self.assertRaisesRegex(L.LessonError, "先贴一段"):
            self.lesson.candidates("  ")
        with self.assertRaisesRegex(L.LessonError, "没有 w9"):
            self.lesson.update("w9", {"english": "x"})
        with self.assertRaisesRegex(L.LessonError, "没有 w9"):
            self.lesson.pick(["w9"])
        self.lesson.add(["苹果", "斤"])
        self.assertEqual([w["hanzi"] for w in self.lesson.pick(["w2", "w1"])], ["斤", "苹果"], "按选的顺序")

    def test_sources_are_kept_once(self):
        first = self.lesson.add_source(DIALOGUE, "买水果对话")
        second = self.lesson.add_source(DIALOGUE)
        self.assertEqual((first["id"], second["id"], len(self.lesson.sources())), ("s1", "s1", 1))

    def test_button_and_assistant_writing_at_once_lose_nothing(self):
        """网页按钮和助理同时往词表里加词：两边加的都在。"""
        names = ["苹果", "香蕉", "水果", "斤", "块", "钱", "买", "卖"]
        threads = [threading.Thread(target=self.lesson.add, args=([name],)) for name in names]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        words = self.lesson.words()
        self.assertEqual(sorted(w["hanzi"] for w in words), sorted(names))
        self.assertEqual(len({w["id"] for w in words}), len(names), "编号不重复")
        summary = self.lesson.summary()
        json.dumps(summary, ensure_ascii=False)
        self.assertEqual(len(summary["words"]), len(names))


if __name__ == "__main__":
    unittest.main()
