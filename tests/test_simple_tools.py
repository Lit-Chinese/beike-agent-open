"""“简单任务”模式的小工具（scripts/simple_tools.py）：生成一张图、读一段话、标拼音。

模式分“简单 vs 复杂”，学生自己选；简单任务的产出放进任务文件夹的“素材”目录，复杂模式能直接拿来用。
这里生图、配音都用假的（不花钱、不联网）。
"""
import base64
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT))
import simple_tools as S

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")


def fake_image(prompt, ratio, style, work):
    fake_image.seen.append((prompt, ratio, style))
    out = work / "img.png"
    out.write_bytes(PNG)
    return out


def fake_voice(text, instructions, work):
    """假配音：每个字 0.01 秒静音的真 WAV（几句要接在一起，得是能读的 WAV）。"""
    import wave
    fake_voice.seen.append((text, instructions))
    out = work / "voice.wav"
    with wave.open(str(out), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(1000)
        w.writeframes(b"\x00\x00" * 10 * len(text))
    return out


def wav_seconds(path):
    import wave
    with wave.open(str(path), "rb") as w:
        return w.getnframes() / w.getframerate()


class SimpleToolsTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        fake_image.seen, fake_voice.seen = [], []

    def test_image_goes_to_material_folder_and_never_overwrites(self):
        first = S.make_image(self.folder, "两个学生在教室门口互相问好", "卡通", "4:3", generate=fake_image)
        second = S.make_image(self.folder, "两个学生在教室门口互相问好", "卡通", "4:3", generate=fake_image)
        self.assertEqual(first["path"], "素材/图片_两个学生在教室门口互相问好.png")
        self.assertEqual(second["path"], "素材/图片_两个学生在教室门口互相问好_2.png")
        prompt, ratio, style = fake_image.seen[0]
        self.assertTrue(prompt.startswith("国际中文课堂教学配图："), "按课堂用途画")
        self.assertEqual((ratio, "卡通" in style), ("4:3", True))
        with self.assertRaises(S.SimpleToolError):
            S.make_image(self.folder, "  ", generate=fake_image)

    def test_voice_uses_classroom_reading_and_refuses_pinyin_only(self):
        out = S.make_voice(self.folder, "请问，今天几号？", "再慢一点", generate=fake_voice)
        self.assertEqual(out["path"], "素材/朗读_请问今天几号.wav")
        text, instructions = fake_voice.seen[0]
        self.assertEqual(text, "请问，今天几号？")
        self.assertIn("再慢一点", instructions)
        with self.assertRaisesRegex(S.SimpleToolError, "没有汉字.*拼音请写成汉字"):
            S.make_voice(self.folder, "mǎi mài", generate=fake_voice)
        with self.assertRaisesRegex(S.SimpleToolError, "600"):
            S.make_voice(self.folder, "好" * 601, generate=fake_voice)

    def test_ut_voice_plugin_model_chooses_sentences(self):
        """怎么读可以由模型决定：智能体可以自己切好一句一句、每句带停顿；
        只有标点的句子不读；哪一句没有汉字就点名第几句，只改那一句。"""
        out = S.make_voice(self.folder, sentences=[{"text": "他问：“你去吗？”", "pause_ms": 1000}, "”", {"text": "“去！”"}],
                           generate=fake_voice)
        self.assertEqual([t for t, _ in fake_voice.seen], ["他问：“你去吗？”", "“去！”"], "只有标点的一句不送去读")
        self.assertEqual(out["sentences"], 2)
        self.assertEqual(out["pause_ms"], 1000)
        self.assertAlmostEqual(wav_seconds(self.folder / out["path"]), (9 + 4) * 0.01 + 1.0, places=2)
        with self.assertRaisesRegex(S.SimpleToolError, "第 2 句「26-1」没有汉字.*二十六之一.*只改这一句"):
            S.make_voice(self.folder, sentences=["这是第二十六课。", "26-1"], generate=fake_voice)
        with self.assertRaisesRegex(S.SimpleToolError, "pause_ms"):
            S.make_voice(self.folder, sentences=[{"text": "你好。", "pause_ms": "很久"}], generate=fake_voice)
        with self.assertRaisesRegex(S.SimpleToolError, "要给出读什么"):
            S.make_voice(self.folder, sentences=["……", "？！"], generate=fake_voice)

    def test_ut_voice_plugin_names_the_sentence_the_service_rejects(self):
        """配音服务拒读某一句时，不再整段失败、只给一句含糊的话：点名第几句、原文，让智能体只改这一句。"""
        from unittest import mock
        from pptkit import audio_agent

        def fake_generate(request):
            if "坏" in request.prompt:
                return mock.Mock(status="failed", audio_path=None, message="InvalidParameter: invalid text", model="m")
            path = fake_voice(request.prompt, "", request.output_dir)
            return mock.Mock(status="ready", audio_path=str(path), message="", model="m")
        with mock.patch.object(audio_agent, "generate_audio", fake_generate), mock.patch.object(S, "apply_media_profile", lambda: None):
            out = S.make_voice(self.folder, "第一句好。第二句也好。")
            self.assertEqual(out["sentences"], 2)
            with self.assertRaisesRegex(S.SimpleToolError, "第 2 句「这句坏了。」配音服务读不出来.*只改|别的句子不用改"):
                S.make_voice(self.folder, "第一句好。这句坏了。第三句好。")

    def test_ut_voice_slow_means_pauses_between_sentences(self):
        """配音模型不认语速，老师说“慢一点”时每句之间停 0.8 秒，并照实说明；不说慢就不停。"""
        out = S.make_voice(self.folder, "圣诞节快要到了。商店里东西很多。", "给初级学生听，慢一点", generate=fake_voice)
        self.assertEqual(out["pause_ms"], 800)
        self.assertIn("每句之间停 0.8 秒", out["reading_style"])
        self.assertIn("改不了", out["reading_style"])
        plain = S.make_voice(self.folder, "圣诞节快要到了。", "", generate=fake_voice)
        self.assertNotIn("pause_ms", plain)

    def test_voice_description_only_promises_what_the_model_does(self):
        """防这种情况：配音模型（qwen3-tts-flash）不认朗读要求，工具说明还写着“稍慢、句间停顿”，助理照着对老师说
        “按课堂示范的读法录的”，其实是默认读法。说明跟着模型走；真读的时候也在结果里写明没按要求读。"""
        import chain_mcp
        from unittest import mock
        voice = next(t for t in chain_mcp.TOOLS if t["name"] == "media_voice")
        self.assertFalse(chain_mcp.VOICE_READS_STYLE)
        self.assertNotIn("稍慢", voice["description"].split("；")[0].split("（")[1].split("默认")[0])
        self.assertIn("不认", voice["description"])
        with mock.patch.dict(os.environ, {"QWEN_TTS_MODEL": "qwen3-tts-instruct-flash"}):
            self.assertTrue(chain_mcp._voice_reads_style())

    def test_pinyin_lists_polyphones_to_check(self):
        out = S.to_pinyin("长城很长。")
        self.assertTrue(out["pinyin"].startswith("Cháng chéng hěn"), out)
        self.assertTrue(out["pinyin"].endswith("."))
        self.assertTrue(any(p.startswith("长：") for p in out["polyphones"]), out)

    def test_pinyin_follows_the_level_standard_list(self):
        """程序注音会把对不起注成 duì bù qǐ、朋友注成 péng yǒu；等级标准词表是 duìbuqǐ、péngyou。
        读音照表，一个音节一个空格。"""
        self.assertEqual(S.to_pinyin("对不起")["pinyin"], "duì bu qǐ")
        out = S.to_pinyin("我的朋友")
        self.assertEqual(out["pinyin"], "wǒ de péng you")
        self.assertIn("《等级标准》一级词表", out["sources"])

    def test_image_never_asked_to_write_words(self):
        """夹具里的 29 条生图描述：要把字画进图的 24 条一条不画（也不花钱），只要画面的 5 条照画。"""
        cases = json.loads((ROOT / "tests/fixtures/image_descriptions_20261001.json").read_text(encoding="utf-8"))["items"]
        for case in cases:
            self.assertEqual(bool(S.text_request(case["description"])), case["wants_text"], case["description"][:40])
        with self.assertRaisesRegex(S.SimpleToolError, "图里不放字.*print_cards"):
            S.make_image(self.folder, "黑板上写着“你好”两个字", "卡通", generate=fake_image)
        self.assertEqual(fake_image.seen, [], "挡回的没去生图")
        for fine in ("门上贴着福字的红纸", "画面表达“谢谢”的意思，不要出现任何文字", "不要出现汉字“你好”"):
            self.assertEqual(S.text_request(fine), "", fine)

    def test_real_generation_asks_for_no_text_and_explains_safety_rejections(self):
        from pptkit import image_agent
        seen = {}

        class Result:
            status, path, message, model = "failed", None, "图片服务的内容安全层拒绝了生成请求，没有返回任何图片文件。", "qwen-image-2.0"

        def fake_generate(request, use_prompt_planner=True):
            seen.update(negative=request.negative_prompt, planner=use_prompt_planner)
            return Result()

        original = image_agent.generate_image
        image_agent.generate_image = fake_generate
        try:
            with self.assertRaisesRegex(S.SimpleToolError, "常见原因：画面里有国旗"):
                S.make_image(self.folder, "穿不同服饰的孩子们围着地球仪", "卡通")
        finally:
            image_agent.generate_image = original
        self.assertEqual(seen, {"negative": S.NO_TEXT_NEGATIVE, "planner": False})
        self.assertIn("拼音", S.NO_TEXT_NEGATIVE)

    def test_needs_a_task_folder(self):
        with self.assertRaisesRegex(S.SimpleToolError, "任务文件夹"):
            S.make_image(None, "苹果", generate=fake_image)


class SimpleToolsetTest(unittest.TestCase):
    def test_simple_toolset_only_shows_lookup_and_small_tools(self):
        import importlib
        os.environ["BEIKE_TOOLSET"] = "simple"
        try:
            import chain_mcp
            importlib.reload(chain_mcp)
            names = {t["name"] for t in chain_mcp.visible_tools()}
        finally:
            os.environ.pop("BEIKE_TOOLSET", None)
        self.assertEqual(names, {"kb_search", "kb_get", "kb_lesson", "kb_level", "kb_books", "kb_toc", "kb_read",
                                 "media_image", "pinyin", "print_cards",
                                 "lesson_get", "lesson_edit", "exercise_make", "material_refresh", "copybook_make", "uno_make", "radical_cards_make",
                                 "game_cards_make"})

    def test_game_toolset_can_print(self):
        """游戏模式也要用得上打印工具（不然采访卡、记分板只好自己写网页）。
        游戏也露出小工具那套打印程序和游戏卡片，不露走图和课件工具。"""
        import importlib
        os.environ["BEIKE_TOOLSET"] = "game"
        try:
            import chain_mcp
            importlib.reload(chain_mcp)
            names = {t["name"] for t in chain_mcp.visible_tools()}
            instructions = chain_mcp.instructions()
        finally:
            os.environ.pop("BEIKE_TOOLSET", None)
        self.assertTrue({"print_cards", "exercise_make", "uno_make", "game_cards_make", "lesson_get", "kb_level"} <= names, names)
        self.assertFalse({n for n in names if n.startswith(("chain_", "ppt_"))} | ({"lesson_edit", "media_voice"} & names), names)
        self.assertIn("game_cards_make", instructions)


if __name__ == "__main__":
    unittest.main()
