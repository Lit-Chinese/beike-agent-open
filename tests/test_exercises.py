"""配套练习（scripts/exercises.py）：挖空、排序、配对，学生版＋教师版。

照老师备“买水果”的做法走：贴对话 → 从本课词表选目标词 → 出挖空、对话排序、连词成句、配对 → 学生版、教师版各一份，
程序读回核对（学生版没印答案、教师版答案都在）→ 记进课包，词表改了列为受影响。出题不调用 AI。
"""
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

import exercises as X  # noqa: E402
import lesson_store as L  # noqa: E402

try:
    import fpdf  # noqa: F401
    import pypdfium2  # noqa: F401
    X.P.font_file("kai"), X.P.font_file("sans")
    READY = ""
except Exception as exc:
    READY = f"排不了版：{exc}"

DIALOGUE = "A：你好，苹果多少钱一斤？\nB：五块钱一斤。\nA：香蕉呢？\nB：香蕉四块钱一斤。\nA：我要两斤苹果。"


@unittest.skipIf(READY, READY)
class ExercisesTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name) / "task"
        self.folder.mkdir()
        self.lesson = L.Lesson(Path(temp.name) / "lesson")
        self.lesson.add([{"hanzi": "苹果", "english": "apple"}, {"hanzi": "香蕉", "english": "banana"},
                         {"hanzi": "多少钱", "english": "how much"}, {"hanzi": "斤", "english": "jin"},
                         {"hanzi": "你好", "english": "hello"}])

    def make(self, **args):
        return X.make_exercise(self.folder, {"text": DIALOGUE, "title": "买水果", **args}, lesson=self.lesson)

    def text_of(self, rel):
        return X._texts(self.folder / rel)

    def test_cloze_one_blank_per_word_spread_over_lines(self):
        out = self.make(type="挖空", target_ids=["w1", "w2", "w3", "w4"])
        self.assertEqual((out["student"], out["teacher"]),
                         ("素材/练习_买水果_挖空_学生版_第1版.pdf", "素材/练习_买水果_挖空_教师版_第1版.pdf"))
        content = out["content"]
        self.assertEqual(sorted(content["answers"]), sorted(["苹果", "香蕉", "多少钱", "斤"]), "每个目标词只挖一次")
        per_line = [sum("blank" in p for p in item["parts"]) for item in content["items"]]
        self.assertLessEqual(max(per_line), 1, f"一句最多一个空：{per_line}")
        self.assertEqual(sorted(content["bank"]), sorted(content["answers"]))
        student, teacher = self.text_of(out["student"]), self.text_of(out["teacher"])
        self.assertNotIn("你好，苹果多少钱一斤", student, "学生版里原句被挖开了")
        self.assertIn("你好，苹果", student)
        for answer in content["answers"]:
            self.assertIn(answer, teacher)
        self.assertIn("4 个空都挖开了", out["check"])

    def test_cloze_reports_missing_targets_and_refuses_when_nothing_matches(self):
        out = self.make(type="挖空", targets=["苹果", "葡萄"])
        self.assertEqual(out["notes"], ["目标词“葡萄”在材料里没出现，没挖"])
        with self.assertRaisesRegex(X.ExerciseError, "一个目标词都没找到"):
            self.make(type="挖空", targets=["葡萄"])
        with self.assertRaisesRegex(X.ExerciseError, "要选目标词"):
            self.make(type="挖空")

    def test_same_settings_same_questions_seed_reshuffles(self):
        a = self.make(type="排序", order_mode="对话排序")
        b = self.make(type="排序", order_mode="对话排序")
        c = self.make(type="排序", order_mode="对话排序", seed=7)
        order = lambda out: [item["answer"] for item in out["content"]["items"]]
        self.assertEqual(order(a), order(b), "同样的材料和设置，出的题一样")
        self.assertNotEqual(order(a), [1, 2, 3, 4, 5], "打乱了")
        self.assertNotEqual(order(a), order(c), "换 seed 换一种顺序")
        self.assertEqual((a["version"], b["version"], c["version"]), (1, 2, 3))
        for line in DIALOGUE.split("\n"):
            self.assertIn(line.replace(" ", ""), self.text_of(a["student"]))

    def test_build_sentences_keeps_word_list_words_whole_and_hides_the_answer(self):
        out = self.make(type="排序", order_mode="连词成句")
        first = out["content"]["items"][0]
        self.assertEqual(sorted(first["pieces"]), sorted(["你好", "苹果", "多少钱", "一斤"]), "词表里的词不拆，数量词合一块，逗号不进小块")
        self.assertEqual((first["end"], first["answer"]), ("？", "你好，苹果多少钱一斤？"))
        student, teacher = self.text_of(out["student"]), self.text_of(out["teacher"])
        self.assertNotIn("你好，苹果多少钱一斤？", student)
        self.assertIn("你好，苹果多少钱一斤？", teacher)

    def test_build_sentences_one_sentence_per_question(self):
        """防这种情况：“你好！苹果多少钱一斤？”两句混成一题，“你好”切成“你 / 好”，句中的“！”成了一块。"""
        import random
        out = X.build_order_words("A：你好！苹果多少钱一斤？\nB：五块一斤。\nA：太贵了！便宜一点儿吧。", ["苹果", "多少钱", "斤", "便宜"],
                                  random.Random(0))
        self.assertEqual([item["answer"] for item in out["items"]], ["苹果多少钱一斤？", "太贵了！", "便宜一点儿吧。"])
        for item in out["items"]:
            self.assertFalse(set("！？。，") & set("".join(item["pieces"])), item)
        self.assertEqual(out["notes"], ["“你好！”太短，没出题", "“五块一斤。”太短，没出题"])
        greeting = X.build_order_words("你好，我叫大卫。", [], random.Random(0))
        self.assertIn("你好", greeting["items"][0]["pieces"])
        prices = {"四块五，你要几斤": ["四块五", "你", "要", "几斤"], "十五块钱一斤": ["十五块", "钱", "一斤"],
                  "一共四块五毛": ["一共", "四块", "五毛"], "我要两斤半苹果": ["我", "要", "两斤半", "苹果"]}
        for sentence, pieces in prices.items():
            self.assertEqual(X._chunks(sentence, ["苹果"]), pieces, "钱数、斤数整块不拆")

    def test_match_uses_english_or_falls_back_to_pinyin(self):
        out = self.make(type="配对", target_ids=["w1", "w2", "w5"], text="")
        content = out["content"]
        self.assertEqual(content["by"], "英文")
        answers = {item["text"]: item["answer"] for item in content["left"]}
        right = {item["letter"]: item["text"] for item in content["right"]}
        self.assertEqual({k: right[v] for k, v in answers.items()}, {"苹果": "apple", "香蕉": "banana", "你好": "hello"})
        self.lesson.add([{"hanzi": "水果"}])
        out = self.make(type="配对", target_ids=["w1", "w6"], text="")
        self.assertEqual((out["content"]["by"], out["notes"]), ("拼音", ["有的词没有英文，改成汉字配拼音"]))

    def test_recorded_in_the_lesson_and_flagged_when_words_change(self):
        out = self.make(type="挖空", target_ids=["w1", "w3"])
        self.assertEqual(out["material"], {"id": "练习:买水果:挖空", "v": 1})
        affected = self.lesson.update("w3", {"hanzi": "多少"})["affected"]
        self.assertEqual([(a["title"], a["version"]) for a in affected], [("买水果（挖空）", 1)])

    def test_plain_errors(self):
        with self.assertRaisesRegex(X.ExerciseError, "题型只有"):
            self.make(type="听写")
        with self.assertRaisesRegex(X.ExerciseError, "至少要两句"):
            self.make(type="排序", text="你好。")
        with self.assertRaisesRegex(X.ExerciseError, "w9"):
            self.make(type="挖空", target_ids=["w9"])
        with self.assertRaisesRegex(X.ExerciseError, "任务文件夹"):
            X.make_exercise(None, {"text": DIALOGUE, "type": "挖空", "targets": ["苹果"]})


@unittest.skipIf(READY, READY)
class EditItemsTest(unittest.TestCase):
    """小工具里能直接改某一道题上的文字，不只是换选项重新生成。
    每份练习都有一个文字版（一行一题），老师改哪一道就改哪一行，按改好的重排：还是学生版、教师版两份，还是读回核对，
    出来是这一份的新一版（旧版留着）。之后换一种顺序、换掉选词框都照着改好的题目来；改过的题目里用的词在词表里改了，
    “重做一版”时照着改过来。"""

    def setUp(self):
        import toolbox_cli
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name) / "task"
        self.folder.mkdir()
        self.lesson = L.Lesson(Path(temp.name) / "lesson")
        self.lesson.add([{"hanzi": "苹果", "english": "apple"}, {"hanzi": "香蕉", "english": "banana"},
                         {"hanzi": "多少钱", "english": "how much"}])
        self.tb = toolbox_cli

    def run_tool(self, action, **args):
        with self.tb.folder_scope(self.folder):
            return self.tb.run(action, args, self.lesson, pictures=False)

    def test_every_kind_round_trips_through_its_text(self):
        for args in ({"type": "挖空", "target_ids": ["w1", "w3"]}, {"type": "排序", "order_mode": "对话排序"},
                     {"type": "排序", "order_mode": "连词成句"}, {"type": "配对", "target_ids": ["w1", "w2", "w3"]}):
            made = self.run_tool("exercise", text=DIALOGUE, title="买水果", **args)
            again = self.run_tool("exercise", base_id=made["material"]["id"], items_text=made["items_text"])
            self.assertEqual(again["items_text"], made["items_text"], args)
            drop = lambda c: {k: v for k, v in c.items() if k != "notes"}
            self.assertEqual(drop(again["content"]), drop(made["content"]), f"照原样交回去，题目和顺序都不变：{args}")
            self.assertEqual(again["version"], made["version"] + 1)

    def test_teacher_rewrites_one_cloze_question(self):
        made = self.run_tool("exercise", text=DIALOGUE, title="买水果", type="挖空", target_ids=["w1", "w3"])
        lines = made["items_text"].split("\n")
        self.assertEqual((lines[0], lines[4]), ("A：你好，苹果【多少钱】一斤？", "A：我要两斤【苹果】。"), "两个空分在两句里")
        lines[0] = "A：你好，苹果多少钱一斤？"   # 这一道不挖了
        lines[1] = "B：【五块钱】一斤。"         # 这一道挖一个
        edited = self.run_tool("exercise", base_id=made["material"]["id"], items_text="\n".join(lines))
        self.assertEqual(edited["edited"], True)
        self.assertEqual(edited["content"]["answers"], ["五块钱", "苹果"])
        self.assertEqual(sorted(edited["content"]["bank"]), ["五块钱", "苹果"])
        student, teacher = X._texts(self.folder / edited["student"]), X._texts(self.folder / edited["teacher"])
        self.assertNotIn("五块钱一斤", student, "学生版里新挖的空挖开了")
        self.assertIn("多少钱一斤", student, "不挖的那个词印出来了")
        self.assertIn("五块钱", teacher)
        # 换掉选词框、换一种顺序：照着改好的题目来，不按材料重新出
        plain = self.run_tool("exercise", base_id=made["material"]["id"], word_bank=False, seed=1)
        self.assertEqual((plain["content"]["answers"], plain["content"]["bank"]), (["五块钱", "苹果"], []))
        # 换了材料：按新的材料重新出题
        fresh = self.run_tool("exercise", base_id=made["material"]["id"], text="A：香蕉多少钱？")
        self.assertEqual(fresh["edited"], False)

    def test_sentences_and_pairs_written_by_the_teacher(self):
        made = self.run_tool("exercise", text=DIALOGUE, title="买水果", type="排序", order_mode="连词成句")
        self.assertIn("你好 / ， / 苹果 / 多少钱 / 一斤？", made["items_text"])
        edited = self.run_tool("exercise", base_id=made["material"]["id"],
                               items_text="我 / 想 / 买 / 两斤 / 苹果。\n香蕉 / 多少钱 / 一斤？")
        self.assertEqual([i["answer"] for i in edited["content"]["items"]], ["我想买两斤苹果。", "香蕉多少钱一斤？"])
        self.assertNotIn("我想买两斤苹果", X._texts(self.folder / edited["student"]), "学生版不印原句")
        pairs = self.run_tool("exercise", title="水果", type="配对", target_ids=["w1", "w2"])
        self.assertEqual(pairs["items_text"], "苹果 = apple\n香蕉 = banana")
        fixed = self.run_tool("exercise", base_id=pairs["material"]["id"], items_text="苹果 = an apple\n香蕉 = a banana")
        self.assertIn("anapple", X._texts(self.folder / fixed["teacher"]).replace(" ", ""))

    def test_plain_errors_name_the_line(self):
        made = self.run_tool("exercise", text=DIALOGUE, title="买水果", type="挖空", target_ids=["w1"])
        for text, error in (("你好，【苹果多少钱？", "第 1 行的【】没配对"), ("你好。\n【】多少钱？", "第 2 行有空的【】"),
                            ("你好。", "一个空都没有")):
            with self.assertRaisesRegex(X.ExerciseError, error):
                self.run_tool("exercise", base_id=made["material"]["id"], items_text=text)
        words = self.run_tool("exercise", text=DIALOGUE, title="买水果", type="排序", order_mode="连词成句")
        with self.assertRaisesRegex(X.ExerciseError, "第 1 行要用 / 把句子隔成几块"):
            self.run_tool("exercise", base_id=words["material"]["id"], items_text="我想买苹果。")
        pairs = self.run_tool("exercise", title="水果", type="配对", target_ids=["w1", "w2"])
        with self.assertRaisesRegex(X.ExerciseError, "第 2 行要写成“汉字 = 英文（或拼音）”"):
            self.run_tool("exercise", base_id=pairs["material"]["id"], items_text="苹果 = apple\n香蕉 banana")

    def test_word_changed_after_editing_is_carried_into_the_edited_questions(self):
        made = self.run_tool("exercise", text=DIALOGUE, title="买水果", type="挖空", target_ids=["w1"])
        edited = self.run_tool("exercise", base_id=made["material"]["id"], items_text="你好，【苹果】多少钱？\n我要【香蕉】。")
        self.assertEqual(edited["content"]["answers"], ["苹果", "香蕉"])
        self.lesson.update("w1", {"hanzi": "青苹果"})
        affected = self.lesson.affected()
        self.assertEqual([(a["id"], a["words"][0]["what"]) for a in affected], [(made["material"]["id"], "汉字改了")])
        redone = self.run_tool("refresh", id=made["material"]["id"])
        self.assertEqual(redone["content"]["answers"], ["青苹果", "香蕉"], "改过的题目里的词照着词表改过来")
        self.assertEqual(self.lesson.affected(), [])


if __name__ == "__main__":
    unittest.main()
