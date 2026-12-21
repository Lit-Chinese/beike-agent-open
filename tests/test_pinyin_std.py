"""拼音按规范注（scripts/pinyin_std.py）：词的读音先查《等级标准》词汇表，表里没有的字才程序注。

程序注音（pypinyin）会把对不起注成 duì bù qǐ、朋友注成 péng yǒu，轻声全丢、也不提醒；
等级标准词表写的是 duìbuqǐ、péngyou（轻声照表）。
拼音不连写：读音照表，一个音节一个空格——duì bu qǐ、péng you。
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import pinyin_std as P  # noqa: E402


@unittest.skipUnless(P.lexicon(), "没有等级标准词汇表（data/processed）")
class StandardPinyinTest(unittest.TestCase):
    def test_words_follow_the_level_standard_list(self):
        for word, want in (("对不起", "duì bu qǐ"), ("朋友", "péng you"), ("东西", "dōng xi"), ("国家", "guó jiā"),
                           ("爸爸", "bà ba"), ("有些", "yǒu xiē"), ("有一些", "yǒu yī xiē"), ("第二", "dì èr"),
                           ("茅台酒", "Máo tái jiǔ")):
            out = P.standard_pinyin(word)
            self.assertEqual(out["pinyin"], want, word)
            self.assertTrue(out["words"][0]["source"].startswith("《等级标准》"), out)
        self.assertEqual(P.standard_pinyin("对不起")["words"][0]["source"], "《等级标准》一级词表")

    def test_words_joined_and_spaced_polyphones_listed(self):
        out = P.standard_pinyin("你好")
        self.assertEqual(out["pinyin"], "nǐ hǎo")
        self.assertEqual([w["text"] for w in out["words"]], ["你", "好"])
        self.assertIn("好：注了 hǎo（还可读 hào）", out["polyphones"])

    def test_sentences_get_a_capital_and_ascii_punctuation(self):
        out = P.standard_pinyin("长城很长。")
        self.assertTrue(out["pinyin"].startswith("Cháng chéng hěn "), out)
        self.assertTrue(out["pinyin"].endswith("."))
        self.assertTrue(any(p.startswith("长：") for p in out["polyphones"]), out)
        self.assertEqual(P.standard_pinyin("我有3个苹果。")["pinyin"], "Wǒ yǒu 3 gè píng guǒ.")
        self.assertEqual(P.standard_pinyin("他说：“你好！”")["pinyin"], "Tā shuō: “nǐ hǎo!”")

    def test_one_space_between_syllables(self):
        """切音节：a、o、e 开头的音节前面一定有隔音符号（xīnán 只能是 xī nán）；儿化的 r 贴在前一个音节上；
        “女儿”的 ér 是一个音节。老师连着写、写数字声调的，也按音节分开。"""
        for word, want in (("苹果", "píng guǒ"), ("女儿", "nǚ ér"), ("一点儿", "yī diǎnr"), ("哪儿", "nǎr"),
                           ("西南", "xī nán"), ("热闹", "rè nao"), ("中国", "Zhōng guó")):
            self.assertEqual(P.word_reading(word)["pinyin"], want, word)
        self.assertEqual(P.word_reading("苹果", "píngguǒ")["pinyin"], "píng guǒ")
        self.assertEqual(P.word_reading("苹果", "ping2guo3")["pinyin"], "píng guǒ")
        self.assertEqual(P.word_reading("苹果", "píng guǒ")["notes"], [], "只是空格不一样，不算和词表不一样")

    def test_every_word_in_the_list_splits_one_way(self):
        """词表里每个词的拼音都切得开、只有一种切法（带“/”两读的单字不用切）。"""
        bad = [(w, py) for w, readings in P.lexicon().items() for py, _lv in readings
               if "/" not in py and P.split_syllables(py, w) is None]
        self.assertEqual(bad, [])

    def test_program_reading_for_characters_not_in_the_list(self):
        out = P.standard_pinyin("饕餮")
        self.assertTrue(all(w["source"].startswith("程序注音") for w in out["words"]), out)
        self.assertEqual(out["pinyin"], "tāo tiè")


class ToneNumbersTest(unittest.TestCase):
    def test_numbers_become_marks(self):
        self.assertEqual(P.marks_from_numbers("ni3 hao3"), "nǐ hǎo")
        self.assertEqual(P.marks_from_numbers("lv4 se4, nu:3"), "lǜ sè, nǚ")
        self.assertEqual(P.marks_from_numbers("dui4 bu5 qi3"), "duì bu qǐ")
        self.assertEqual(P.marks_from_numbers("Zhong1guo2 gui4 xiu4 lou2"), "Zhōngguó guì xiù lóu")
        self.assertEqual(P.marks_from_numbers("nǐ hǎo"), "nǐ hǎo", "本来带调号的不动")

    def test_same_reading_ignores_spacing_and_case(self):
        self.assertTrue(P.same_reading("duì bù qǐ".replace("bù", "bu"), "duìbuqǐ"))
        self.assertTrue(P.same_reading("Péng-you", "péngyou"))
        self.assertFalse(P.same_reading("péng yǒu", "péngyou"))


class LessonOverridesTest(unittest.TestCase):
    """课件上的句子里出现了这节课词表里的词，用词表里的拼音（老师确认过的读音优先）；
    词要和切词的边界对得上才换，对不上的照《等级标准》注。"""

    def test_list_readings_win_inside_sentences(self):

        self.assertEqual(P.standard_pinyin("我等一会儿再去。", {"一会儿": "yí huìr"})["pinyin"], "Wǒ děng yí huìr zài qù.")
        out = P.standard_pinyin("苹果多少钱一斤？", {"多少钱": "duō shǎo qián", "苹果": "píngguǒ"})
        self.assertEqual(out["pinyin"], "Píng guǒ duō shǎo qián yī jīn?", "连写的也按音节分开")
        self.assertEqual([w["source"] for w in out["words"]][:2], ["这节课的词表", "这节课的词表"])
        self.assertEqual(P.standard_pinyin("今天星期几？", {"星期": "xīng qí"})["pinyin"], "Jīn tiān xīng qí jǐ?")
        self.assertEqual(P.standard_pinyin("今天星期几？", {})["pinyin"], P.standard_pinyin("今天星期几？")["pinyin"])


if __name__ == "__main__":
    unittest.main()
