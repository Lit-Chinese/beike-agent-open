"""PPT 工作区的课件工具（scripts/ppt_tools.py）：大纲要学生确认、逐页做、存一页算一页、导出过验收。

每页内容借样张《今天几号》里填好的；配图配音用假的（不花钱、不联网）。导出要 Node 和 pptxgenjs，缺了跳过。
"""
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT))
import ppt_tools as T
from pptkit.deck_export import EXPORT_DIR
from pptkit.sample_jintianjihao import OUTLINE_CONTRACT

PNG = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUg=="
WAV = "data:audio/wav;base64,UklGRiQAAABXQVZF"
fake_image = lambda prompt, ratio: (PNG, "qwen-image", "qwen-image-2.0", "ok")
fake_tts = lambda speech, hint: (WAV, "qwen-tts", "qwen3-tts-flash", "ok")
EXPORTER = shutil.which("node") and (EXPORT_DIR / "node_modules" / "pptxgenjs").exists()


def sample_pages(types=("cover", "objectives", "vocab_word", "text_dialogue", "summary")):
    """从样张里挑几页：大纲字段 + 这一页填好的内容。"""
    picked = []
    for s in OUTLINE_CONTRACT["slides"]:
        if s["pageType"] in types and s["pageType"] not in [p[0]["page_type"] for p in picked]:
            outline = {"page_type": s["pageType"], "title": s.get("title", ""), "teaching_purpose": s.get("teachingPurpose", ""),
                       "content_brief": s.get("contentBrief", ""), "needs_image": bool(s.get("needsImage")),
                       "image_purpose": s.get("imageTeachingPurpose", "")}
            picked.append((outline, s.get("screenContent") or s.get("slots")))
    return picked


class PptToolsTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.ws = T.Workspace(self.root / "runtime" / "ppt", self.root / "任务", "demo-lesson")
        self.pages = sample_pages()

    def outline(self, **extra):
        return T.save_outline(self.ws, {"title": "今天几号", "lesson_label": "第1课 · 今天几号",
                                        "pages": [p for p, _ in self.pages], **extra})

    def page(self, n):
        return T.make_page(self.ws, {"page": n, "slots": self.pages[n - 1][1]}, generate_image=fake_image, generate_tts=fake_tts)

    def test_catalog_lists_all_page_types_and_themes(self):
        c = T.catalog()
        self.assertEqual(len(c["page_types"]), 24)
        self.assertEqual([t["id"] for t in c["themes"]], ["daishan", "molan", "dunhuang"])
        self.assertTrue(all(p["slots"] for p in c["page_types"]))

    def test_pages_wait_for_the_student_to_confirm(self):
        """大纲要学生在卡片上点确认；智能体没有确认的工具，做页会被挡住。"""
        view = self.outline()
        self.assertEqual(view["status"], "awaiting_confirmation")
        self.assertEqual(len(view["pages"]), 5)
        with self.assertRaisesRegex(T.PptToolError, "输入框上方的大纲卡片"):
            self.page(1)
        with self.assertRaisesRegex(T.PptToolError, "不是最新"):
            T.confirm_outline(self.ws, view["outline_id"], "0" * 64)
        self.assertEqual(T.confirm_outline(self.ws, view["outline_id"], view["sha256"])["status"], "confirmed")
        self.assertEqual(self.page(1)["status"], "done")

    def test_new_outline_needs_a_new_confirmation(self):
        first = self.outline()
        T.confirm_outline(self.ws, first["outline_id"], first["sha256"])
        second = self.outline(theme="墨蓝")
        self.assertEqual(second["theme"]["id"], "molan")
        with self.assertRaisesRegex(T.PptToolError, "还没确认"):
            self.page(1)
        with self.assertRaisesRegex(T.PptToolError, "不是最新"):
            T.confirm_outline(self.ws, first["outline_id"], first["sha256"])

    def test_only_three_themes(self):
        with self.assertRaisesRegex(T.PptToolError, "三选一"):
            self.outline(theme="卡通风")

    def test_bad_page_type_and_bad_slots_are_explained(self):
        with self.assertRaisesRegex(T.PptToolError, "不在 24 种页型里"):
            T.save_outline(self.ws, {"title": "x", "pages": [{"page_type": "poster", "title": "海报"}]})
        view = self.outline()
        T.confirm_outline(self.ws, view["outline_id"], view["sha256"])
        with self.assertRaisesRegex(T.PptToolError, "第 3 页（生词精讲）没做成：缺少「拼音」"):
            T.make_page(self.ws, {"page": 3, "slots": {"hanzi": "请"}}, generate_image=fake_image, generate_tts=fake_tts)

    def test_media_and_progress_are_reported_per_page(self):
        view = self.outline()
        T.confirm_outline(self.ws, view["outline_id"], view["sha256"])
        word = self.page(3)
        self.assertEqual((word["images"], word["audio"]), ("1/1", "1/1"))
        self.assertEqual(word["progress"], "已做 1/5 页")
        self.assertEqual(word["remaining"], [1, 2, 4, 5])
        # 存一页算一页：换一个工作对象读回来，进度还在
        again = T.Workspace(self.ws.work, self.ws.folder, "demo-lesson")
        self.assertEqual(T.status(again)["done"], [3])

    def test_failed_media_only_warns(self):
        view = self.outline()
        T.confirm_outline(self.ws, view["outline_id"], view["sha256"])

        def broken(*_):
            raise RuntimeError("百炼不可用（测试）")

        out = T.make_page(self.ws, {"page": 3, "slots": self.pages[2][1]}, generate_image=broken, generate_tts=broken)
        self.assertEqual(out["status"], "done")
        self.assertTrue(out["warnings"])

    def test_page_reading_style_reaches_the_voice(self):
        """新版需求：这一页的朗读要求（如“再慢一点”）交给配音；页上记着，改页时看得到。"""
        view = self.outline()
        T.confirm_outline(self.ws, view["outline_id"], view["sha256"])
        styles = []

        def default_tts(output_dir, reading_style=""):
            styles.append(reading_style)
            return fake_tts

        original = T.media_filler._default_tts_generator
        T.media_filler._default_tts_generator = default_tts
        try:
            T.make_page(self.ws, {"page": 3, "slots": self.pages[2][1], "reading_style": "再慢一点，每个词读两遍"},
                        generate_image=fake_image)
        finally:
            T.media_filler._default_tts_generator = original
        self.assertEqual(styles, ["再慢一点，每个词读两遍"])
        self.assertEqual(T.Workspace(self.ws.work, self.ws.folder, "demo-lesson").deck()["pages"]["p03-vocab_word"]["reading_style"],
                         "再慢一点，每个词读两遍")

    # ── 只改一页不该全部重做，导出新一版不许盖掉旧版 ──
    def counted(self):
        calls = {"image": 0, "tts": 0}

        def image(prompt, ratio):
            calls["image"] += 1
            return fake_image(prompt, ratio)

        def tts(speech, hint):
            calls["tts"] += 1
            return fake_tts(speech, hint)
        return calls, image, tts

    def insert_section_at_3(self):
        """在第 3 页前插一张章节过渡页：原来的 3—5 页顺延成 4—6 页，内容不变。"""
        section = sample_pages(("section",))[0]
        pages = self.pages[:2] + [section] + self.pages[2:]
        return pages, T.save_outline(self.ws, {"title": "今天几号", "lesson_label": "第1课 · 今天几号",
                                               "pages": [o for o, _ in pages]})

    def test_changed_outline_keeps_unchanged_pages_and_media(self):
        view = self.outline()
        T.confirm_outline(self.ws, view["outline_id"], view["sha256"])
        calls, image, tts = self.counted()
        for n in range(1, 6):
            T.make_page(self.ws, {"page": n, "slots": self.pages[n - 1][1]}, generate_image=image, generate_tts=tts)
        made = dict(calls)
        pages, draft = self.insert_section_at_3()
        self.assertEqual(draft["kept"], [1, 2, 4, 5, 6])
        self.assertIn("只需做第 3 页", draft["note"])
        self.assertEqual([p["kept"] for p in draft["pages"]], [True, True, False, True, True, True])
        T.confirm_outline(self.ws, draft["outline_id"], draft["sha256"])
        st = T.status(self.ws)
        self.assertEqual((st["done"], st["carried"], st["remaining"]), ([1, 2, 4, 5, 6], [1, 2, 4, 5, 6], [3]))
        self.assertEqual(calls, made, "沿用时不再生成配图、朗读")
        word = T.Workspace(self.ws.work, self.ws.folder, "demo-lesson").deck()["pages"]["p04-vocab_word"]
        self.assertEqual((word["carried_from"], word["slide"]["order"]), (3, 4))
        kinds = [e.get("type") for e in word["slide"]["content"]["canvas"]["elements"]]
        self.assertIn("image", kinds)
        self.assertIn("audio", kinds)
        out = T.make_page(self.ws, {"page": 3, "slots": pages[2][1]}, generate_image=image, generate_tts=tts)
        self.assertEqual(out["remaining"], [])

    def test_redo_page_keeps_its_media_unless_asked(self):
        view = self.outline()
        T.confirm_outline(self.ws, view["outline_id"], view["sha256"])
        calls, image, tts = self.counted()
        T.make_page(self.ws, {"page": 3, "slots": self.pages[2][1]}, generate_image=image, generate_tts=tts)
        self.assertEqual(calls, {"image": 1, "tts": 1})
        again = T.make_page(self.ws, {"page": 3, "slots": self.pages[2][1]}, generate_image=image, generate_tts=tts)
        self.assertEqual((calls, again["reused_media"], again["images"], again["audio"]), ({"image": 1, "tts": 1}, 2, "1/1", "1/1"))
        T.make_page(self.ws, {"page": 3, "slots": self.pages[2][1], "redo_media": True}, generate_image=image, generate_tts=tts)
        self.assertEqual(calls, {"image": 2, "tts": 2})
        T.make_page(self.ws, {"page": 3, "slots": self.pages[2][1], "reading_style": "再慢一点"}, generate_image=image, generate_tts=tts)
        self.assertEqual(calls, {"image": 2, "tts": 3}, "读法改了：图沿用，朗读重配")

    @unittest.skipUnless(EXPORTER, "没有 Node 或 pptxgenjs")
    def test_versions_continue_across_outlines(self):
        view = self.outline()
        T.confirm_outline(self.ws, view["outline_id"], view["sha256"])
        for n in range(1, 6):
            self.page(n)
        self.assertEqual(T.export_deck(self.ws)["version"], 1)
        pages, draft = self.insert_section_at_3()
        T.confirm_outline(self.ws, draft["outline_id"], draft["sha256"])
        T.make_page(self.ws, {"page": 3, "slots": pages[2][1]}, generate_image=fake_image, generate_tts=fake_tts)
        second = T.export_deck(self.ws)
        self.assertEqual((second["version"], second["name"], second["pages"]), (2, "课件_今天几号_第2版.pptx", 6))
        self.assertTrue((self.ws.folder / "PPT" / "课件_今天几号_第1版.pptx").is_file(), "第 1 版还在")
        (self.ws.folder / "PPT" / "课件_今天几号_第5版.pptx").write_bytes(b"x")   # 文件夹里已有的也算
        self.assertEqual(T.export_deck(self.ws)["version"], 6)

    # ── 每次尝试都留记录：动没动手、改没改、被哪条规则挡了，都说得清 ──
    def test_every_attempt_is_recorded_with_plain_reasons(self):
        view = self.outline()
        with self.assertRaises(T.PptToolError):
            self.page(1)                               # 大纲还没确认
        T.confirm_outline(self.ws, view["outline_id"], view["sha256"])
        time.sleep(0.01)
        start = T.activity(self.ws)["now"]
        with self.assertRaises(T.PptToolError):
            T.make_page(self.ws, {"page": 3, "slots": {"hanzi": "请"}}, generate_image=fake_image, generate_tts=fake_tts)
        self.page(3)
        items = T.activity(self.ws, start)["items"]
        self.assertEqual([(i["kind"], i["ok"], i.get("page")) for i in items], [("page", False, 3), ("page", True, 3)])
        self.assertEqual((items[0]["reason"], items[0]["rule"]), ("缺少「拼音」", "生词精讲页型的要求"))
        self.assertEqual((items[1]["action"], items[1]["label"]), ("new", "生词精讲"))
        kinds = [i["kind"] for i in T.activity(self.ws)["items"]]
        self.assertEqual(kinds[:3], ["outline", "page", "confirm"])

    def test_redo_records_what_changed_and_keeps_the_old_page(self):
        view = self.outline()
        T.confirm_outline(self.ws, view["outline_id"], view["sha256"])
        self.page(3)
        slots = json.loads(json.dumps(self.pages[2][1]))
        slots["examples"][0]["zh"] = "请喝茶。"
        time.sleep(0.01)
        start = T.activity(self.ws)["now"]
        out = T.make_page(self.ws, {"page": 3, "slots": slots}, generate_image=fake_image, generate_tts=fake_tts)
        self.assertTrue(any("请喝茶。" in c for c in out["changed"]), out["changed"])
        item = T.activity(self.ws, start)["items"][-1]
        self.assertEqual(item["action"], "redo")
        self.assertEqual([(c["where"], c["after"]) for c in item["changes"]],
                         [("例句 1 · 中文", "请喝茶。"), ("例句 1 · 拼音", "Qǐng hē chá.")], "句子改了，拼音由程序跟着重注")
        self.assertIn("配图沿用原来的", item["media"])
        now, before = T.page_preview(self.ws, 3), T.page_preview(self.ws, 3, "previous")
        text = lambda v: json.dumps(v["slide"], ensure_ascii=False)
        self.assertIn("请喝茶", text(now))
        self.assertNotIn("请喝茶", text(before))
        images = [e for e in before["slide"]["content"]["canvas"]["elements"] if e.get("type") == "image"]
        self.assertTrue(images and images[0]["src"].startswith("data:image/"), "改前那页的图也还原得出来")

    def test_change_that_never_shows_on_the_page_is_refused(self):
        """防这种情况：生词总览没有标题栏，智能体把“标题”改成“今天的生词”，工具照收、记“改了 1 处”，页面一个字没变
        （嘴上改了、页面没动）。改了的字在排好的页面上找不到，就挡回、说清哪一栏不显示；页面上看得见的照常改。"""
        view = self.outline()
        T.confirm_outline(self.ws, view["outline_id"], view["sha256"])
        self.page(1)
        self.page(4)
        slots = dict(json.loads(json.dumps(self.pages[3][1])), title="今天的课文")
        with self.assertRaises(T.PptToolError) as caught:
            T.make_page(self.ws, {"page": 4, "slots": slots}, generate_image=fake_image, generate_tts=fake_tts)
        self.assertIn("不显示“标题”", str(caught.exception))
        self.assertNotIn("今天的课文", json.dumps(T.page_preview(self.ws, 4)["slide"], ensure_ascii=False), "这一页没动")
        self.assertEqual(T.activity(self.ws)["items"][-1]["ok"], False)
        cover = dict(json.loads(json.dumps(self.pages[0][1])), title="今天")
        out = T.make_page(self.ws, {"page": 1, "slots": cover}, generate_image=fake_image, generate_tts=fake_tts)
        self.assertTrue(any("今天" in c for c in out["changed"]), "封面的标题看得见，照常改")

    def test_outline_title_that_never_shows_is_reported(self):
        """改不动页面上的字，智能体就改大纲里这一页的标题，确认、重做后说“标题现在是‘今天的生词’”，页面照旧。
        这种页型不显示标题：重做时工具自己说明，目录里也标出哪些页型有标题。"""
        shows = {p["id"]: p["shows_title"] for p in T.catalog()["page_types"]}
        self.assertEqual((shows["vocab_overview"], shows["text_dialogue"], shows["cover"]), (False, False, True))
        view = self.outline()
        T.confirm_outline(self.ws, view["outline_id"], view["sha256"])
        self.page(4)
        self.pages[3][0]["title"] = "今天的课文"
        view = self.outline()
        T.confirm_outline(self.ws, view["outline_id"], view["sha256"])
        out = T.make_page(self.ws, {"page": 4, "slots": self.pages[3][1]}, generate_image=fake_image, generate_tts=fake_tts)
        self.assertIs(out.get("title_on_page"), False)
        self.assertTrue(any("页面上不显示标题" in w and "今天的课文" in w for w in out["warnings"]), out["warnings"])

    def test_pinyin_on_pages_comes_from_the_program(self):
        """拼音要规范、有间隔，不靠模型自己写。
        课件上有汉字又有拼音的地方，拼音换成程序按《等级标准》词表注的（一个音节一个空格），读音和模型写的不一样就提醒；
        语音页上的拼音本身就是教的内容，照写。"""
        out, notes = T.program_pinyin("text_dialogue", {"lines": [
            {"speaker": "A", "zh": "你好！", "pinyin": "Nǐ hǎo!"},
            {"speaker": "B", "zh": "对不起。", "pinyin": "Duì bù qǐ."}], "title": "问好"})
        self.assertEqual([line["pinyin"] for line in out["lines"]], ["Nǐ hǎo!", "Duì bu qǐ."])
        self.assertEqual(notes, ["「对不起。」的拼音按《等级标准》词表注成了 Duì bu qǐ.（原来写的是 Duì bù qǐ.）"])
        words, notes = T.program_pinyin("vocab_overview", {"words": [{"hanzi": "朋友", "pinyin": "péngyou"}]})
        self.assertEqual((words["words"][0]["pinyin"], notes), ("péng you", []), "只是连写、空格不一样，不提醒")
        mine = {"examples": [{"hanzi": "你好", "pinyin": "ní hǎo"}]}
        self.assertEqual(T.program_pinyin("phonetics_focus", mine), (mine, []), "讲变调的语音页照写")

    def test_outline_quote_is_a_reminder_not_a_block(self):
        """大纲里用引号点名的原话没出现：照样做，只提醒和大纲不一样（学生要改的就照改）。"""
        pages = sample_pages(("cover",))
        outline = dict(pages[0][0], content_brief="封面写“今天几号”")
        view = T.save_outline(self.ws, {"title": "今天几号", "pages": [outline]})
        T.confirm_outline(self.ws, view["outline_id"], view["sha256"])
        slots = dict(pages[0][1], title="几号")
        out = T.make_page(self.ws, {"page": 1, "slots": slots}, generate_image=fake_image, generate_tts=fake_tts)
        self.assertEqual(out["status"], "done")
        self.assertTrue(any("和大纲不一样" in w and "今天几号" in w for w in out["warnings"]), out["warnings"])

    def test_too_long_text_says_which_box_in_plain_words(self):
        view = self.outline()
        T.confirm_outline(self.ws, view["outline_id"], view["sha256"])
        slots = dict(self.pages[0][1], title="我当过英语老师我当过英语老师")
        with self.assertRaises(T.PptToolError) as caught:
            T.make_page(self.ws, {"page": 1, "slots": slots}, generate_image=fake_image, generate_tts=fake_tts)
        self.assertRegex(caught.exception.plain, r"^「.+」放不下：现在 \d+ 个字")
        self.assertEqual(caught.exception.rule, "页面排不下（字太多）")

    # ── 放密钥之前做的页缺图缺朗读，要能补上、插到对应位置，文字不动 ──
    def test_missing_media_is_listed_and_filled_without_touching_text(self):
        view = self.outline()
        T.confirm_outline(self.ws, view["outline_id"], view["sha256"])

        def broken(*_):
            return "", "qwen", "m", "音频智能体尚未配置 Qwen TTS（测试）"

        T.make_page(self.ws, {"page": 3, "slots": self.pages[2][1]}, generate_image=fake_image, generate_tts=broken)
        T.make_page(self.ws, {"page": 4, "slots": self.pages[3][1]}, generate_image=broken, generate_tts=broken)
        before = T.status(self.ws)["missing_media"]
        self.assertEqual([(m["page"], m["image"], m["audio"]) for m in before], [(3, 0, 1), (4, 0, 1)])
        text_before = json.dumps(self.ws.deck()["pages"]["p03-vocab_word"]["slots"], ensure_ascii=False)
        calls, image, tts = self.counted()
        out = T.make_page(self.ws, {"page": 3}, generate_image=image, generate_tts=tts)   # 不给内容：只补
        self.assertEqual((out["images"], out["audio"]), ("1/1", "1/1"))
        self.assertEqual(calls, {"image": 0, "tts": 1}, "原来的图沿用，只补朗读")
        self.assertEqual(json.dumps(self.ws.deck()["pages"]["p03-vocab_word"]["slots"], ensure_ascii=False), text_before)
        self.assertEqual(T.activity(self.ws)["items"][-1]["action"], "media")

    @unittest.skipUnless(EXPORTER, "没有 Node 或 pptxgenjs")
    def test_fill_button_fills_every_page_and_exports(self):
        view = self.outline()
        T.confirm_outline(self.ws, view["outline_id"], view["sha256"])

        def broken(*_):
            return "", "qwen", "m", "没配置（测试）"

        for n in range(1, 6):
            T.make_page(self.ws, {"page": n, "slots": self.pages[n - 1][1]}, generate_image=broken, generate_tts=broken)
        self.assertTrue(T.status(self.ws)["missing_media"])
        result = T.fill_media(self.ws, generate_image=fake_image, generate_tts=fake_tts)
        self.assertEqual([f["page"] for f in result["filled"]], [3, 4])
        self.assertEqual(result["still_missing"], [])
        self.assertEqual(result["export"]["name"], "课件_今天几号_第1版.pptx")
        self.assertTrue(result["export"]["abs_path"].endswith("PPT/课件_今天几号_第1版.pptx"))
        self.assertEqual(T.status(self.ws)["missing_media"], [])
        with zipfile.ZipFile(self.ws.folder / result["export"]["path"]) as z:
            names = z.namelist()
        self.assertTrue(any(n.endswith(".wav") for n in names) and any(n.startswith("ppt/media/image") for n in names))
        self.assertEqual(T.fill_media(self.ws, generate_image=fake_image, generate_tts=fake_tts)["export"], None, "没有缺的就不导出")

    def test_button_and_tools_share_one_media_profile(self):
        """防这种情况：网页按钮（ppt_tools.py fill）和智能体的工具各读各的设置，按钮会悄悄用回慢的默认。现在共用 MEDIA_PROFILE。"""
        import os
        from unittest import mock
        with mock.patch.dict(os.environ, {"QWEN_IMAGE_MODEL": "qwen-image-2.0-pro"}, clear=False):
            for name in T.MEDIA_PROFILE:
                if name != "QWEN_IMAGE_MODEL":
                    os.environ.pop(name, None)
            T.apply_media_profile()
            self.assertEqual(os.environ["QWEN_IMAGE_MODEL"], "qwen-image-2.0-pro", "启动环境里设了的以环境为准")
            self.assertEqual((os.environ["QWEN_IMAGE_PROMPT_EXTEND"], os.environ["QWEN_TTS_MODEL"], os.environ["WIKIMEDIA_ENABLED"]),
                             ("false", "qwen3-tts-flash", "false"))
        chain = (ROOT / "scripts/chain_mcp.py").read_text(encoding="utf-8")
        self.assertIn("ppt_tools.apply_media_profile()", chain)

    def test_page_can_use_an_image_from_the_material_folder(self):
        """简单任务做的图放进“素材”，PPT 里“把刚才那张图放到第 3 页”。"""
        view = self.outline()
        T.confirm_outline(self.ws, view["outline_id"], view["sha256"])
        self.page(3)
        material = self.ws.folder / "素材"
        material.mkdir(parents=True)
        (material / "图片_请.png").write_bytes(__import__("base64").b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="))
        calls, image, tts = self.counted()
        out = T.make_page(self.ws, {"page": 3, "image_file": "素材/图片_请.png"}, generate_image=image, generate_tts=tts)
        self.assertEqual((out["images"], calls["image"]), ("1/1", 0), "用现成的图，不再生成")
        media = self.ws.deck()["pages"]["p03-vocab_word"]["media"]["image"][0]
        self.assertEqual(media.get("provider"), "task_folder")
        with self.assertRaisesRegex(T.PptToolError, "没有这张图"):
            T.make_page(self.ws, {"page": 3, "image_file": "../../etc/passwd"}, generate_image=image, generate_tts=tts)
        self.page(1)
        with self.assertRaisesRegex(T.PptToolError, "没有放图的位置"):
            T.make_page(self.ws, {"page": 1, "image_file": "素材/图片_请.png"}, generate_image=image, generate_tts=tts)

    def test_page_can_use_an_image_the_teacher_uploaded(self):
        """防这种情况：老师在对话里上传一张图说“第 4 页换成这张”，智能体看得到附件路径，课件工具只认任务文件夹，放不进去。
        附件库里的图拷进“素材”再用（同一张只拷一次）；附件库外的、不是图的照样不收。"""
        from unittest import mock
        view = self.outline()
        T.confirm_outline(self.ws, view["outline_id"], view["sha256"])
        self.page(3)
        store = self.root / "home" / "attachments"
        obj = store / "v1" / "objects" / "ad" / "adc2fa1ea8f53b26"
        obj.parent.mkdir(parents=True)
        obj.write_bytes(__import__("base64").b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="))
        text = obj.with_name("ffff")
        text.write_text("不是图")
        calls, image, tts = self.counted()
        with mock.patch.dict(os.environ, {"BEIKE_ATTACHMENTS": str(store)}):
            out = T.make_page(self.ws, {"page": 3, "image_file": str(obj)}, generate_image=image, generate_tts=tts)
            self.assertEqual((out["images"], calls["image"]), ("1/1", 0))
            self.assertTrue((self.ws.folder / "素材" / "上传图片_adc2fa1ea8.png").is_file(), "拷进了这节课的素材")
            T.make_page(self.ws, {"page": 3, "image_file": str(obj)}, generate_image=image, generate_tts=tts)
            self.assertEqual(len(list((self.ws.folder / "素材").glob("上传图片_*"))), 1, "同一张只拷一次")
            with self.assertRaisesRegex(T.PptToolError, "不是 png、jpg、webp"):
                T.make_page(self.ws, {"page": 3, "image_file": str(text)}, generate_image=image, generate_tts=tts)
        with self.assertRaisesRegex(T.PptToolError, "没有这张图"):
            T.make_page(self.ws, {"page": 3, "image_file": str(obj)}, generate_image=image, generate_tts=tts)

    @unittest.skipUnless(EXPORTER, "没有 Node 或 pptxgenjs")
    def test_partial_then_complete_export(self):
        """没做完先导出：交付已完成的页、标“未完成稿”；做完再导出是第 2 版，旧版留着。"""
        view = self.outline()
        T.confirm_outline(self.ws, view["outline_id"], view["sha256"])
        for n in (1, 2, 3):
            self.page(n)
        partial = T.export_deck(self.ws)
        self.assertEqual((partial["status"], partial["pages"], partial["version"]), ("partial", 3, 1))
        self.assertIn("未完成稿", partial["warnings"][0])
        for n in (4, 5):
            self.page(n)
        full = T.export_deck(self.ws)
        self.assertEqual((full["status"], full["pages"], full["version"]), ("complete", 5, 2))
        self.assertEqual(full["path"], "PPT/课件_今天几号_第2版.pptx")
        self.assertTrue((self.ws.folder / "PPT" / "课件_今天几号_第1版.pptx").is_file())
        with zipfile.ZipFile(self.ws.folder / full["path"]) as z:
            names = z.namelist()
        self.assertEqual(len([n for n in names if n.startswith("ppt/slides/slide") and n.endswith(".xml")]), 5)
        self.assertTrue(any(n.startswith("ppt/media/") and n.endswith(".wav") for n in names))

    def test_confirm_command_line_for_the_web_plugin(self):
        """网页插件点“确认大纲”时调命令行；只认环境里绑定的任务。"""
        import os
        import subprocess
        view = self.outline()
        env = {**os.environ, "BEIKE_TASK_ROOT": str(self.root / "runtime-root"), "BEIKE_OWNER_ID": "demo",
               "BEIKE_TASK_ID": "demo-lesson", "BEIKE_TASK_DIR": str(self.ws.folder)}
        cmd_ws = T.Workspace(self.root / "runtime-root" / "demo" / "demo-lesson" / "ppt", self.ws.folder, "demo-lesson")
        cmd_ws.work.mkdir(parents=True)
        shutil.copy(self.ws.outline_path, cmd_ws.outline_path)
        run = lambda *args: json.loads(subprocess.run([sys.executable, str(ROOT / "scripts/ppt_tools.py"), *args], env=env,
                                                      capture_output=True, text=True, timeout=120).stdout)
        self.assertFalse(run("confirm", "zz", "yy")["ok"])
        self.assertEqual(run("confirm", view["outline_id"], view["sha256"])["status"], "confirmed")
        self.assertEqual(T.status(cmd_ws)["outline"]["status"], "confirmed")


class LessonWordsOnPagesTest(unittest.TestCase):
    """课件也从词表取词，词改了课件这边要有提示。课件上词表里的词，拼音、英文按词表来；每页记下用了哪些词的哪几样；
    词表改了，课件状态里列出哪几页用的是旧词，按新词表更新（只换拼音、英文），导出过的课件记在课包里、也列为受影响。"""

    def setUp(self):
        import lesson_store
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.ws = T.Workspace(self.root / "runtime" / "ppt", self.root / "任务", "demo-lesson")
        self.lesson = lesson_store.Lesson(self.root / "runtime" / "lesson")
        self.lesson.add([{"hanzi": "请", "english": "please"}, {"hanzi": "今天", "english": "today"},
                         {"hanzi": "星期", "english": "week"}])
        self.pages = sample_pages()
        view = T.save_outline(self.ws, {"title": "今天几号", "lesson_label": "第1课 · 今天几号", "pages": [p for p, _ in self.pages]})
        T.confirm_outline(self.ws, view["outline_id"], view["sha256"])

    def make_all(self):
        return [T.make_page(self.ws, {"page": n, "slots": slots}, generate_image=fake_image, generate_tts=fake_tts)
                for n, (_o, slots) in enumerate(self.pages, 1)]

    def slots(self, n):
        rows = self.ws.outline()["contract"]["slides"]
        return self.ws.deck()["pages"][rows[n - 1]["slideKey"]]["slots"]

    def test_words_on_pages_follow_the_lesson_list(self):
        out = self.make_all()
        self.assertEqual(self.slots(3)["gloss"], "please", "生词页的英文按词表")
        self.assertIn("「请」的英文按这节课的词表用了 please（原来写的是 v. please; to invite）", out[2]["warnings"])
        marks = self.ws.deck()["pages"][self.ws.outline()["contract"]["slides"][2]["slideKey"]]["words"]
        self.assertEqual(marks["w1"], {"text": "请", "revs": {"english": 1, "hanzi": 1, "pinyin": 1}})
        dialogue = self.ws.deck()["pages"][self.ws.outline()["contract"]["slides"][3]["slideKey"]]["words"]
        self.assertEqual(sorted(dialogue), ["w1", "w2", "w3"])
        self.assertNotIn("english", dialogue["w2"]["revs"], "对话页上没有英文：英文改了不算这一页旧了")

        # 老师确认了“星期”的另一种读音、改了“请”的英文：课件状态列出用到的那两页
        self.lesson.update("w3", {"pinyin": "xīng qí"})
        self.lesson.update("w1", {"english": "please (polite)"})
        changed = T.status(self.ws)["words_changed"]
        self.assertEqual([(c["page"], [(w["hanzi"], w["what"]) for w in c["words"]], c["redo"]) for c in changed],
                         [(3, [("请", "英文改了")], False), (4, [("星期", "拼音改了")], False)])
        result = T.refresh_words(self.ws, generate_image=fake_image, generate_tts=fake_tts)
        self.assertEqual(([x["page"] for x in result["updated"]], result["rewrite"], result["export"]), ([3, 4], [], None),
                         "没导出过就不导出")
        self.assertEqual(self.slots(3)["gloss"], "please (polite)")
        self.assertEqual(self.slots(4)["lines"][2]["pinyin"], "Jīn tiān xīng qí jǐ?", "一句话里词表里的词也按词表读")
        self.assertEqual(T.status(self.ws)["words_changed"], [])
        self.assertEqual(T.activity(self.ws)["items"][-1]["action"], "words")

        # 汉字改了：程序换不了，列出来要重写
        self.lesson.update("w2", {"hanzi": "今日"})
        redo = T.refresh_words(self.ws, generate_image=fake_image, generate_tts=fake_tts)
        self.assertEqual(redo["updated"], [])
        self.assertEqual([c["page"] for c in redo["rewrite"]], [1, 2, 4, 5])
        self.assertEqual(redo["rewrite"][0]["words"], [{"id": "w2", "hanzi": "今天", "what": "汉字改了", "now": "今日"}])

    @unittest.skipUnless(EXPORTER, "没有 node 或 pptxgenjs")
    def test_exported_deck_is_recorded_and_flagged_when_words_change(self):
        import toolbox_cli
        self.make_all()
        first = T.export_deck(self.ws)
        made = {m["id"]: m for m in self.lesson.summary()["materials"]}
        deck = next(m for m in made.values() if m["kind"] == "课件")
        self.assertEqual((deck["title"], deck["version"], deck["files"]), ("今天几号", 1, [first["path"]]))
        self.assertEqual(self.lesson.affected(), [])
        self.lesson.update("w3", {"english": "week (day of the week)"})
        self.assertEqual(self.lesson.affected(), [], "星期的英文没上课件：不算受影响")
        self.lesson.update("w1", {"english": "please (polite)"})
        self.assertEqual([(a["kind"], [w["what"] for w in a["words"]]) for a in self.lesson.affected()], [("课件", ["英文改了"])])
        # 小工具“按新词表更新课件”（和助理的 material_refresh 是同一个程序）。它会按配图朗读设置补环境变量，测完放回去
        saved = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(saved)))
        with toolbox_cli.folder_scope(self.ws.folder):
            done = toolbox_cli.run("refresh", {"id": deck["id"]}, self.lesson, pictures=False)
        self.assertEqual(done["message"], "第 3 页换上了新的拼音、英文；导出了第 2 版（旧版留着）")
        self.assertTrue((self.ws.folder / "PPT" / "课件_今天几号_第2版.pptx").is_file())
        self.assertEqual(self.lesson.affected(), [], "新的一版用的是现在的词表")


if __name__ == "__main__":
    unittest.main()
