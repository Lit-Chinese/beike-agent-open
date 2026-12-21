"""VR 场景课件（scripts/vr_scene.py，游戏模式的功能）。

画图、看图找位置都换成假的（不花钱、不联网）：假画师画一张小彩图，假眼睛按事先给的位置“找到”东西。
用例编号见 docs/spec/09_单元测试计划.md 4.17。
"""
from __future__ import annotations

import io
import json
import re
import unittest
from unittest import mock

from helpers import LessonSandbox, Mcp

import toolbox_cli
import vr_activities as AC
import vr_scene as V

MARKET = "热闹的露天水果市场，站在摊位中间，四周是水果摊"
ITEMS = [{"hanzi": "苹果", "english": "apple", "find": "一筐红苹果", "sentences": ["苹果多少钱一斤？", "我要两斤苹果。"]},
         {"hanzi": "香蕉", "english": "banana"}, {"hanzi": "西瓜", "english": "watermelon"},
         {"hanzi": "老板", "english": "stall owner", "sentences": ["欢迎光临！"]}]


def fake_painter():
    calls = []

    def generate(prompt):
        from PIL import Image
        calls.append(prompt)
        buffer = io.BytesIO()
        Image.new("RGB", (400, 200), (200 + len(calls), 120, 60)).save(buffer, "PNG")
        return buffer.getvalue()
    generate.calls = calls
    return generate


def fake_eyes(where=None):
    where = where if where is not None else {"苹果": (30, 70), "香蕉": (8, 60), "西瓜": (80, 68), "老板": (50, 55)}
    calls = []

    def locate(image, items):
        calls.append([i["hanzi"] for i in items])
        return {i["hanzi"]: where.get(i["hanzi"]) for i in items}
    locate.calls = calls
    return locate


def fake_depth_maker(kind="good"):
    """假的“画深度图”：good 下白上黑（脚下近、天上远）；color 彩色的；flat 一片灰；upside 上白下黑；boom 出错。"""
    calls = []

    def depth(image):
        from PIL import Image
        calls.append(len(image))
        if kind == "boom":
            raise RuntimeError("网络断了")
        size = (720, 360)
        if kind == "color":
            im = Image.new("RGB", size, (200, 40, 40))
        elif kind == "flat":
            im = Image.new("RGB", size, (128, 128, 128))
        else:
            grad = Image.linear_gradient("L").resize(size)   # 上黑下白
            im = (grad if kind == "good" else grad.transpose(Image.Transpose.FLIP_TOP_BOTTOM)).convert("RGB")
        buffer = io.BytesIO()
        im.save(buffer, "PNG")
        return buffer.getvalue()
    depth.calls = calls
    return depth


_patches = []


def setUpModule():
    """这一组测试一律不连网：做深度图、补接缝默认换成假的（单个用例要别的再自己传）。"""
    def no_mend(*args):
        raise AssertionError("测试里不该去真的补接缝")
    for name, fake in (("default_depth", fake_depth_maker()), ("default_mend", no_mend)):
        patch = mock.patch.object(V, name, fake)
        patch.start()
        _patches.append(patch)


def tearDownModule():
    for patch in _patches:
        patch.stop()


def page_data(path):
    text = path.read_text(encoding="utf8")
    return json.loads(re.search(r'<script id="data" type="application/json">(.*?)</script>', text, re.S).group(1)), text


class ReadArgsTest(unittest.TestCase):
    def test_ut_vr_01_items_rules(self):
        cases = [([{"hanzi": "苹果"}, {"hanzi": "香蕉"}], "要放 3—8 样东西"),
                 ([{"hanzi": f"词{i}"} for i in range(9)], "要放 3—8 样东西"),
                 ([{"hanzi": "apple"}, {"hanzi": "香蕉"}, {"hanzi": "西瓜"}], "要写汉字名字"),
                 ([{"hanzi": "苹果", "sentences": ["一", "二", "三", "四", "五"]}, {"hanzi": "香蕉"}, {"hanzi": "西瓜"}], "最多 4 句"),
                 ([{"hanzi": "苹果苹果苹果苹果苹"}, {"hanzi": "香蕉"}, {"hanzi": "西瓜"}], "太长了")]
        for items, message in cases:
            with self.subTest(items=items[0]), self.assertRaisesRegex(V.VrSceneError, message):
                V.read_items({"items": items})
        same = V.read_items({"items": [{"hanzi": "苹果"}, {"hanzi": "苹果"}, {"hanzi": "香蕉"}, {"hanzi": "西瓜"}]})
        self.assertEqual([i["hanzi"] for i in same], ["苹果", "香蕉", "西瓜"], "重复的只放一个")
        self.assertEqual(same[0]["find"], "苹果", "没写样子就按名字找")

    def test_ut_vr_02_positions_rules(self):
        self.assertEqual(V.read_positions([{"hanzi": "苹果", "x": 30, "y": "72.5"}]), {"苹果": (30.0, 72.5)})
        for bad, message in (([{"hanzi": "苹果", "x": 120, "y": 5}], "0—100"), ([{"hanzi": "苹果", "x": "左边"}], "x、y 是 0—100 的数")):
            with self.subTest(bad=bad), self.assertRaisesRegex(V.VrSceneError, message):
                V.read_positions(bad)


class MakeTest(unittest.TestCase):
    def test_ut_vr_03_first_version_page_contents(self):
        with LessonSandbox() as box:
            paint, eyes = fake_painter(), fake_eyes()
            out = V.make_vr_scene(box.folder("lesson-a"), box.runtime("lesson-a") / "vr",
                                  {"title": "买水果", "scene": MARKET, "items": ITEMS}, generate=paint, locate=eyes)
            self.assertEqual(out["path"], "游戏/VR场景_买水果_第1版.html")
            self.assertEqual((len(paint.calls), out["drew_new_image"], out["unplaced"]), (1, True, []))
            self.assertIn("不要出现任何文字", paint.calls[0], "场景图不画字")
            self.assertIn("一筐红苹果", paint.calls[0], "按写的样子画")
            data, text = page_data(box.folder("lesson-a") / out["path"])
            apple = next(i for i in data["items"] if i["hz"] == "苹果")
            self.assertEqual((apple["pinyin"], apple["english"], apple["x"], apple["y"]), ("píng guǒ", "apple", 30, 70))
            self.assertEqual([s["pinyin"] for s in apple["sentences"]], ["Píng guǒ duō shao qián yī jīn?", "Wǒ yào liǎng jīn píng guǒ."],
                             "拼音由 pinyin_std 标，一个音节一个空格")
            self.assertRegex(text, r'window\.SCENE_IMAGE = "data:image/jpeg;base64,')
            self.assertIn("THREE.WebGLRenderer", text)
            self.assertNotIn("/*THREE*/", text)
            self.assertEqual(V.verify(text, data), [])
            self.assertEqual(len([f for f in (box.runtime("lesson-a") / "vr" / "store").glob("*.jpg") if ".depth." not in f.name]), 1, "场景图存进运行目录")

    def test_ut_vr_04_new_version_never_overwrites_and_keeps_the_picture(self):
        with LessonSandbox() as box:
            folder, work = box.folder("lesson-a"), box.runtime("lesson-a") / "vr"
            paint, eyes = fake_painter(), fake_eyes()
            first = V.make_vr_scene(folder, work, {"title": "买水果", "scene": MARKET, "items": ITEMS}, generate=paint, locate=eyes)
            old = (folder / first["path"]).read_bytes()
            second = V.make_vr_scene(folder, work, {"title": "买水果", "items": ITEMS, "image": first["image"],
                                                    "positions": [{"hanzi": "苹果", "x": 33, "y": 75}]}, generate=paint, locate=eyes)
            self.assertEqual(second["path"], "游戏/VR场景_买水果_第2版.html")
            self.assertEqual(len(paint.calls), 1, "沿用原来的图，不重画")
            self.assertEqual(eyes.calls[-1], ["香蕉", "西瓜", "老板"], "给了位置的不再去找")
            self.assertEqual((folder / first["path"]).read_bytes(), old, "第 1 版一个字节都没变")
            apple = next(i for i in page_data(folder / second["path"])[0]["items"] if i["hz"] == "苹果")
            self.assertEqual((apple["x"], apple["y"]), (33, 75))
            third = V.make_vr_scene(folder, work, {"title": "买水果", "scene": MARKET, "items": ITEMS, "image": first["image"],
                                                   "regenerate": True}, generate=paint, locate=eyes)
            self.assertEqual((len(paint.calls), third["drew_new_image"], third["version"]), (2, True, 3), "要重画才重画")

    def test_ut_vr_05_text_in_the_picture_is_refused_before_drawing(self):
        with LessonSandbox() as box:
            paint = fake_painter()
            with self.assertRaisesRegex(V.VrSceneError, "生图模型写不对汉字"):
                V.make_vr_scene(box.folder("lesson-a"), box.runtime("lesson-a") / "vr",
                                {"scene": "水果市场，招牌上写着“水果店”三个字", "items": ITEMS}, generate=paint, locate=fake_eyes())
            self.assertEqual(paint.calls, [], "一张都没画")
            with self.assertRaisesRegex(V.VrSceneError, "要写清楚是什么场景"):
                V.make_vr_scene(box.folder("lesson-a"), box.runtime("lesson-a") / "vr", {"items": ITEMS}, generate=paint, locate=fake_eyes())

    def test_ut_vr_06_too_few_found_delivers_nothing(self):
        with LessonSandbox() as box:
            eyes = fake_eyes({"苹果": (30, 70), "香蕉": None})
            with self.assertRaisesRegex(V.VrSceneError, "只找到 1 样东西（没找到：香蕉、西瓜、老板）") as caught:
                V.make_vr_scene(box.folder("lesson-a"), box.runtime("lesson-a") / "vr",
                                {"scene": MARKET, "items": ITEMS}, generate=fake_painter(), locate=eyes)
            said = str(caught.exception)
            self.assertIn("形容词", said, "说清形容词、单个动词画不出来")
            self.assertIn("放进 sentences 或活动", said, "说清画不出来的词放哪")
            self.assertEqual(list((box.folder("lesson-a") / "游戏").glob("*.html")), [], "没交出半成品")
            some = V.make_vr_scene(box.folder("lesson-a"), box.runtime("lesson-a") / "vr", {"scene": MARKET, "items": ITEMS},
                                   generate=fake_painter(), locate=fake_eyes({"苹果": (30, 70), "香蕉": (8, 60), "西瓜": (80, 68)}))
            self.assertEqual(some["unplaced"], ["老板"], "找到 3 样就能做，没找到的说出来")
            self.assertIn("positions", some["how_to_adjust"])

    def test_ut_vr_07_verify_catches_a_broken_page(self):
        with LessonSandbox() as box:
            out = V.make_vr_scene(box.folder("lesson-a"), box.runtime("lesson-a") / "vr", {"scene": MARKET, "items": ITEMS},
                                  generate=fake_painter(), locate=fake_eyes())
            data, text = page_data(box.folder("lesson-a") / out["path"])
            wanted = [dict(i) for i in data["items"]]
            wanted[0]["pinyin"] = "píng guó"
            self.assertIn("“苹果”的拼音不对", V.verify(text, {**data, "items": wanted}))
            self.assertIn("场景图没嵌进网页", V.verify(text.replace("data:image/jpeg;base64,", "data:x,"), data))
            self.assertIn("活动没按顺序放进网页", V.verify(text, {**data, "activities": data["activities"][::-1]}))


class NameTest(unittest.TestCase):
    def test_ut_vr_10_file_name_has_no_long_dashes(self):
        with LessonSandbox() as box:
            out = V.make_vr_scene(box.folder("lesson-a"), box.runtime("lesson-a") / "vr",
                                  {"title": "买水果——露天市场", "scene": MARKET, "items": ITEMS}, generate=fake_painter(), locate=fake_eyes())
            self.assertEqual(out["path"], "游戏/VR场景_买水果_露天市场_第1版.html")
            self.assertEqual(out["title"], "买水果——露天市场", "网页里的标题照老师写的")


class LessonPackTest(unittest.TestCase):
    def test_ut_vr_08_from_the_word_list_recorded_and_refreshed(self):
        with LessonSandbox() as box, box.bound(), \
                mock.patch.object(V, "default_generate", fake_painter()) as paint, mock.patch.object(V, "default_locate", fake_eyes()):
            ids = toolbox_cli.run("words_add", {"items": [{"hanzi": h} for h in ("苹果", "香蕉", "西瓜")]})["added"]
            toolbox_cli.run("title", {"title": "买水果"})
            out = toolbox_cli.run("vr_scene", {"scene": MARKET, "word_ids": ids})
            self.assertEqual(out["path"], "游戏/VR场景_买水果_第1版.html", "不给标题用课名")
            material = out["material"]["id"]
            view = toolbox_cli.run("lesson", {})
            self.assertEqual([m["kind"] for m in view["materials"]], ["VR场景"])
            toolbox_cli.run("word_update", {"id": ids[0], "fields": {"english": "apple"}})
            self.assertIn(material, [a["id"] for a in toolbox_cli.run("lesson", {})["affected"]], "英文改了，这份课件受影响")
            again = toolbox_cli.run("refresh", {"id": material})
            self.assertEqual((again["kind"], again["version"]), ("VR场景", 2))
            self.assertEqual(len(paint.calls), 1, "按新词表重做沿用原来的图")
            apple = next(i for i in page_data(box.folder("lesson-a") / again["path"])[0]["items"] if i["hz"] == "苹果")
            self.assertEqual(apple["english"], "apple")
            continued = toolbox_cli.run("vr_scene", {"base_id": material, "positions": [{"hanzi": "西瓜", "x": 90, "y": 70}]})
            self.assertEqual((continued["version"], len(paint.calls)), (3, 1))


# ── 互动积木（弹窗等交互）──────────────
PLACED = [{"hz": "苹果", "x": 30, "y": 70, "sentences": [{"text": "苹果多少钱一斤？"}]}, {"hz": "香蕉", "x": 8, "y": 60, "sentences": []},
          {"hz": "西瓜", "x": 80, "y": 68, "sentences": []}, {"hz": "老板", "x": 50, "y": 55, "sentences": []},
          {"hz": "葡萄", "x": None, "y": None, "sentences": []}]
FULL = [
    {"type": "observe", "title": "先看看"},
    {"type": "dialogue", "at": "老板", "student": "顾客", "lines": [{"who": "老板", "text": "欢迎光临！"}, {"who": "顾客", "text": "苹果多少钱一斤？"},
                                                                {"who": "老板", "text": "三块五一斤。"}, {"who": "顾客", "text": "我要两斤苹果。"}]},
    {"type": "quiz", "questions": [{"at": "苹果", "ask": "这是什么？", "options": ["苹果", "香蕉", "西瓜"], "answer": "苹果", "explain": "红红的是苹果。"},
                                   {"ask": "苹果多少钱一斤？", "options": ["三块五", "五块"], "answer": "三块五"}]},
    {"type": "order", "sentences": ["我要两斤苹果。", "香蕉/多少钱/一/斤"]},
    {"type": "fill", "items": [{"text": "苹果多少钱一（）？", "answer": "斤", "choices": ["斤", "个", "本"]}]},
    {"type": "shopping", "budget": 20, "list": [{"at": "苹果", "qty": 2, "measure": "斤", "price": 3.5}, {"at": "西瓜", "qty": 1, "measure": "个", "price": 8}]},
    {"type": "challenge", "count": 3},
]


class ActivitiesTest(unittest.TestCase):
    def test_ut_vr_11_every_block_checks_its_content(self):
        bad = [
            ([{"type": "dance"}], "种类不对"),
            ([{"type": "dialogue", "at": "收银员", "lines": [{"who": "甲", "text": "你好"}, {"who": "乙", "text": "你好"}]}], "不在场景里放的东西里"),
            ([{"type": "dialogue", "at": "葡萄", "lines": [{"who": "甲", "text": "你好"}, {"who": "乙", "text": "你好"}]}], "在图里没找到位置"),
            ([{"type": "dialogue", "at": "老板", "student": "老师", "lines": [{"who": "甲", "text": "你好"}, {"who": "乙", "text": "你好"}]}], "不是对话里的角色"),
            ([{"type": "dialogue", "at": "老板", "lines": [{"who": "甲", "text": "你好"}]}], "对话要有 2—12 项"),
            ([{"type": "quiz", "questions": [{"ask": "这是什么？", "options": ["苹果", "香蕉"], "answer": "西瓜"}]}], "要和某个选项一模一样"),
            ([{"type": "quiz", "questions": [{"ask": "这是什么？", "options": ["苹果", "苹果"], "answer": "苹果"}]}], "重复的选项"),
            ([{"type": "order", "sentences": ["你好"]}], "要 3—10 块"),
            ([{"type": "fill", "items": [{"text": "苹果多少钱一斤？", "answer": "斤", "choices": ["个"]}]}], "正好有一个空"),
            ([{"type": "shopping", "budget": 5, "list": [{"at": "苹果", "qty": 2, "measure": "斤", "price": 3.5}]}], "带的 5块 不够"),
            ([{"type": "shopping", "list": [{"at": "苹果", "qty": 1, "price": 3}, {"at": "苹果", "qty": 2, "price": 3}]}], "写了两次"),
            ([{"type": "shopping", "list": [{"at": "苹果", "qty": 1, "price": "很便宜"}]}], "要写数字"),
            ([{"type": "explore"}], "都没挂句子"),
            ([{"type": "observe"}] * 9, "活动要有 1—8 项"),
        ]
        no_sentences = [dict(p, sentences=[]) for p in PLACED]
        for acts, message in bad:
            with self.subTest(message=message), self.assertRaisesRegex(AC.ActivityError, message):
                AC.read_activities(acts, no_sentences if acts[0]["type"] == "explore" else PLACED)
        with self.assertRaisesRegex(AC.ActivityError, "至少 3 个圆点"):
            AC.read_activities([{"type": "challenge"}], PLACED[:2])

    def test_ut_vr_12_default_steps(self):
        self.assertEqual([a["type"] for a in AC.read_activities(None, PLACED)], ["observe", "explore", "challenge"])
        quiet = [dict(p, sentences=[]) for p in PLACED[:3]]
        self.assertEqual([a["type"] for a in AC.read_activities(None, quiet)], ["observe", "challenge"], "没句子就不探索")
        self.assertEqual([a["type"] for a in AC.read_activities(None, quiet[:2])], ["observe"], "不够 3 个圆点不挑战")

    def test_ut_vr_13_full_lesson_page(self):
        with LessonSandbox() as box:
            out = V.make_vr_scene(box.folder("lesson-a"), box.runtime("lesson-a") / "vr",
                                  {"title": "买水果", "scene": MARKET, "items": ITEMS, "activities": FULL,
                                   "settings": {"timer": True, "show_english": False}}, generate=fake_painter(), locate=fake_eyes())
            data, _text = page_data(box.folder("lesson-a") / out["path"])
            self.assertEqual([a["type"] for a in data["activities"]], [a["type"] for a in FULL])
            self.assertEqual(out["activities"][0], "先看看（观察）")
            order = data["activities"][3]["sentences"]
            self.assertEqual(order[0]["tokens"], ["我", "要", "两", "斤", "苹果"], "按《等级标准》词表切词，标点不算一块")
            self.assertEqual(order[1]["tokens"], ["香蕉", "多少钱", "一", "斤"], "老师用“/”切的照原样")
            shop = data["activities"][5]
            self.assertEqual((shop["total"], shop["unit"], shop["budget"]), (15.0, "块", 20.0))
            self.assertEqual(data["settings"], {"show_pinyin": True, "show_english": False, "big_text": False, "timer": True, "guide": True, "effects": True})
            for text in AC.chinese_texts(data["activities"]):
                self.assertTrue(data["pinyin"].get(text), f"“{text}”有拼音")
            self.assertEqual(data["pinyin"]["我要两斤苹果。"], "Wǒ yào liǎng jīn píng guǒ.")
            self.assertEqual(data["pinyin"]["苹果多少钱一＿＿？"].split()[0], "Píng", "填空题的句子也有拼音")

    def test_ut_vr_14_continue_keeps_the_activities(self):
        with LessonSandbox() as box, box.bound(), \
                mock.patch.object(V, "default_generate", fake_painter()), mock.patch.object(V, "default_locate", fake_eyes()):
            first = toolbox_cli.run("vr_scene", {"title": "买水果", "scene": MARKET, "items": ITEMS, "activities": FULL})
            again = toolbox_cli.run("vr_scene", {"base_id": first["material"]["id"], "settings": {"big_text": True}})
            data = page_data(box.folder("lesson-a") / again["path"])[0]
            self.assertEqual(len(data["activities"]), len(FULL), "接着改：活动照原来的")
            self.assertTrue(data["settings"]["big_text"])
            with self.assertRaisesRegex(ValueError, "不在场景里放的东西里"):
                toolbox_cli.run("vr_scene", {"base_id": first["material"]["id"], "items": ITEMS[:3]})   # 去掉了老板，对话挂不上


def split_painter():
    """左右两边颜色对不上的图（像 AI 画的普通宽图）：左边红、右边蓝，从左到右慢慢变。"""
    calls = []

    def generate(prompt):
        from PIL import Image
        calls.append(prompt)
        im = Image.linear_gradient("L").rotate(90).resize((400, 200))   # 左白右黑
        buffer = io.BytesIO()
        Image.merge("RGB", (im, Image.new("L", im.size, 90), im.point(lambda v: 255 - v))).save(buffer, "PNG")
        return buffer.getvalue()
    generate.calls = calls
    return generate


def fake_mender():
    """假的“局部重绘”：把涂白的那条按左右两边的颜色横着渐变填上（接缝就没了），回一张小一号的图，像万相那样。"""
    calls = []

    def mend(image, mask, prompt):
        from PIL import Image
        base = Image.open(io.BytesIO(image)).convert("RGB")
        white = Image.open(io.BytesIO(mask)).convert("L")
        calls.append({"mask": white, "prompt": prompt, "size": base.size})
        cols = [x for x in range(white.width) if white.getpixel((x, 0)) == 255]
        a, b = cols[0] - 1, cols[-1] + 1
        out = base.copy()
        for y in range(base.height):
            left, right = base.getpixel((a, y)), base.getpixel((b, y))
            for x in cols:
                k = (x - a) / (b - a)
                out.putpixel((x, y), tuple(round(l * (1 - k) + r * k) for l, r in zip(left, right)))
        buffer = io.BytesIO()
        out.resize((1440, 720)).save(buffer, "PNG")
        return buffer.getvalue()
    mend.calls = calls
    return mend


class FullCircleTest(unittest.TestCase):
    """场景图补成能转一整圈（只重画接缝那一条），补不上照旧半圈。"""

    def test_ut_vr_21_seam_mended_only_in_the_strip(self):
        im = V.open_scene(split_painter()(""))
        self.assertFalse(V.joins(im), "普通宽图左右接不上")
        mend = fake_mender()
        out, note = V.make_round(im, V.mend_prompt(MARKET, "水彩"), mend)
        self.assertEqual(note, "")
        self.assertTrue(V.joins(out), "补完左右接得上")
        self.assertEqual(out.size, V.SIZE, "万相回的小图放大回来，场景图还是 2048×1024")
        mask = mend.calls[0]["mask"]
        w, h = V.SIZE
        self.assertEqual(mend.calls[0]["size"], V.SIZE)
        self.assertEqual([i for i, n in enumerate(mask.histogram()) if n], [0, 255], "涂抹图只有纯黑、纯白")
        self.assertEqual([x for x in range(w) if mask.getpixel((x, h // 2)) == 255], list(range(w // 2 - V.SEAM, w // 2 + V.SEAM)),
                         "只涂白正中间（原图的接缝）那一条")
        band = int(h * V.POLE)
        box = (V.SEAM, band, w - V.SEAM, h - band)
        self.assertEqual(out.crop(box).tobytes(), im.crop(box).tobytes(), "接缝那条和上下化开的两窄条以外，一个像素都没动")
        self.assertIn("没有文字", mend.calls[0]["prompt"])

    def test_ut_vr_22_page_turns_full_circle_and_never_redraws_when_continuing(self):
        with LessonSandbox() as box, box.bound(), mock.patch.object(V, "default_generate", split_painter()) as paint, \
                mock.patch.object(V, "default_locate", fake_eyes()), mock.patch.object(V, "default_mend", fake_mender()) as mend, \
                mock.patch.object(V, "default_depth", fake_depth_maker()):
            first = toolbox_cli.run("vr_scene", {"title": "买水果", "scene": MARKET, "items": ITEMS})
            self.assertTrue(first["full_circle"])
            self.assertNotIn("note", first)
            self.assertIn("一整圈", first["check"])
            self.assertIn("360 度全景图", paint.calls[0], "画图时就说要能接上的全景")
            data = page_data(box.folder("lesson-a") / first["path"])[0]
            self.assertIs(data["wrap"], True, "网页按一整圈放")
            again = toolbox_cli.run("vr_scene", {"base_id": first["material"]["id"], "settings": {"timer": True}})
            self.assertTrue(again["full_circle"])
            self.assertEqual((len(paint.calls), len(mend.calls)), (1, 1), "接着改不重画、也不再补")

    def test_ut_vr_23_cannot_mend_still_delivers_half_circle(self):
        def broken(image, mask, prompt):
            raise RuntimeError("额度用完了")

        def useless(image, mask, prompt):   # 回原图：缝还在
            return image
        for mend, why in ((broken, "额度用完了"), (useless, "还是看得出来")):
            with LessonSandbox() as box:
                out = V.make_vr_scene(box.folder("lesson-a"), box.runtime("lesson-a") / "vr", {"title": "买水果", "scene": MARKET, "items": ITEMS},
                                      generate=split_painter(), locate=fake_eyes(), mend=mend)
                self.assertFalse(out["full_circle"])
                self.assertIn(why, out["note"])
                self.assertIn("半圈", out["note"])
                self.assertIs(page_data(box.folder("lesson-a") / out["path"])[0]["wrap"], False, "补不上照旧半圈，课件照出")

    def test_ut_vr_24_already_round_is_not_sent_and_poles_fade(self):
        mend = fake_mender()
        im = V.open_scene(fake_painter()(""))   # 一色的图本来就接得上
        out, note = V.make_round(im, "", mend)
        self.assertEqual((mend.calls, note), ([], ""), "接得上的不送去补，不花钱")
        from PIL import Image, ImageDraw
        stripes = Image.new("RGB", V.SIZE, (0, 0, 0))
        draw = ImageDraw.Draw(stripes)
        for x in range(0, V.SIZE[0], 16):
            draw.rectangle((x, 0, x + 7, V.SIZE[1]), fill=(255, 255, 255))   # 竖条纹：一整圈时在头顶挤成放射纹
        faded = V._fade_poles(stripes)
        top = faded.crop((0, 0, V.SIZE[0], 1)).convert("L")
        self.assertLess(top.getextrema()[1] - top.getextrema()[0], 8, "最上面一行化成一个颜色")
        middle = faded.crop((0, V.SIZE[1] // 2, V.SIZE[0], V.SIZE[1] // 2 + 1)).tobytes()
        self.assertEqual(middle, stripes.crop((0, V.SIZE[1] // 2, V.SIZE[0], V.SIZE[1] // 2 + 1)).tobytes(), "中间不动")


class Model3dTest(unittest.TestCase):
    """点开圆点时，词卡上出现能用鼠标转着看的三维模型；常用名词的素材库用 Kenney 免费模型做。"""

    def test_ut_vr_27_library_and_page(self):
        import model_lib as ML
        table = ML.catalog()
        self.assertGreaterEqual(len(table), 120, "常用名词一百多个")
        for word in ("苹果", "香蕉", "桌子", "购物篮", "黑板", "书包", "铅笔", "地球仪"):
            self.assertTrue(ML.model_for(word, table), f"“{word}”有模型（Kenney 的和代码搭的都有）")
        self.assertEqual({e["kit"] for e in table.values()}, {"Kenney Food Kit", "Kenney Mini Shop", "Kenney Furniture Kit", "代码搭（照 img2threejs 的做法）"})
        for word, entry in table.items():
            m = ML.load(entry["model"])
            self.assertTrue(m["p"] and m["i"] and len(m["v"]) * 3 == len(m["p"]), f"“{word}”的模型完整")
            self.assertLess(max(m["i"]), len(m["v"]), f"“{word}”的三角形下标不越界")
            self.assertEqual(min(m["p"][1::3]), 0, "底面在 0")
        self.assertEqual(ML.model_for("西红柿"), ML.model_for("番茄"), "同义词同一个模型")
        self.assertIsNone(ML.model_for("苹果汁"), "只认整词，不猜")
        with self.assertRaises(ValueError):
            ML.load("../secrets")
        with LessonSandbox() as box:
            out = V.make_vr_scene(box.folder("lesson-a"), box.runtime("lesson-a") / "vr",
                                  {"title": "买水果", "scene": MARKET, "items": ITEMS}, generate=fake_painter(), locate=fake_eyes())
            self.assertEqual({i["hanzi"]: i["model3d"] for i in out["items"]}, {"苹果": True, "香蕉": True, "西瓜": True, "老板": False})
            data, text = page_data(box.folder("lesson-a") / out["path"])
            self.assertEqual(sorted(data["models"]), ["apple", "banana", "watermelon"], "只嵌用到的模型")
            self.assertEqual(data["items"][1]["english"], "banana", "老师没写英文：用素材库里的")
            broken = text.replace('"apple": {"p"', '"apple_x": {"p"', 1)
            self.assertNotEqual(broken, text)
            self.assertTrue(any("三维模型" in p for p in V.verify(broken, data)), "模型丢了核对查得出")


class DepthTest(unittest.TestCase):
    """转动视角时近处的东西移动得比远处快，有纵深感——wan2.7-image 把全景画成深度图，网页按它推近拉远。"""

    def test_ut_vr_28_depth_made_once_embedded_and_reused(self):
        with LessonSandbox() as box, box.bound(), mock.patch.object(V, "default_generate", fake_painter()), \
                mock.patch.object(V, "default_locate", fake_eyes()), mock.patch.object(V, "default_depth", fake_depth_maker()) as depth:
            first = toolbox_cli.run("vr_scene", {"title": "买水果", "scene": MARKET, "items": ITEMS})
            self.assertTrue(first["depth"])
            self.assertNotIn("note", first)
            data, text = page_data(box.folder("lesson-a") / first["path"])
            self.assertIs(data["depth"], True)
            self.assertRegex(text, r'window\.SCENE_DEPTH = "data:image/jpeg;base64,')
            stored = list((box.runtime("lesson-a") / "vr" / "store").glob("*.depth.jpg"))
            self.assertEqual(len(stored), 1, "深度图跟着场景图存一份")
            from PIL import Image
            self.assertEqual(Image.open(stored[0]).size, V.DEPTH_SIZE)
            again = toolbox_cli.run("vr_scene", {"base_id": first["material"]["id"], "settings": {"timer": True}})
            self.assertTrue(again["depth"])
            self.assertEqual(len(depth.calls), 1, "接着改用存的深度图，不再花钱")
            broken = text.replace('window.SCENE_DEPTH = "data:image/jpeg;base64,', 'window.SCENE_DEPTH = "', 1)
            self.assertIn("深度图没嵌进网页", V.verify(broken, data))

    def test_ut_vr_29_bad_depth_is_dropped_page_still_made(self):
        for kind, why in (("color", "不像样"), ("flat", "不像样"), ("upside", "不像样"), ("boom", "网络断了")):
            with LessonSandbox() as box:
                out = V.make_vr_scene(box.folder("lesson-a"), box.runtime("lesson-a") / "vr", {"title": "买水果", "scene": MARKET, "items": ITEMS},
                                      generate=fake_painter(), locate=fake_eyes(), depth=fake_depth_maker(kind))
                self.assertFalse(out["depth"], kind)
                self.assertIn(why, out["note"])
                self.assertIn("平的", out["note"])
                data, text = page_data(box.folder("lesson-a") / out["path"])
                self.assertIs(data["depth"], False)
                self.assertIn('window.SCENE_DEPTH = "";', text, "没有深度图：网页照旧平的")
                self.assertEqual(list((box.runtime("lesson-a") / "vr" / "store").glob("*.depth.jpg")), [], "不像样的不存，下次再试")


class RetryTest(unittest.TestCase):
    def test_ut_vr_32_scene_drawing_retries_once(self):
        """百炼偶尔回 400，同样的请求再发就好：自动再试一次；两次都不行才说没画出来，带上百炼的说明。"""
        import urllib.error
        from types import SimpleNamespace
        answer = json.dumps({"output": {"choices": [{"message": {"content": [{"image": "https://example.invalid/a.png"}]}}]}}).encode()

        class Reply(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def bad(*a, **k):
            raise urllib.error.HTTPError("u", 400, "Bad Request", {}, io.BytesIO(b'{"message": "InternalError, please retry"}'))
        cfg = SimpleNamespace(base_url="https://relay.invalid/dashscope", api_key="relay", timeout=5)
        with mock.patch("pptkit.image_agent.load_image_config", return_value=cfg), mock.patch("time.sleep"), \
                mock.patch("media_profile.apply_media_profile"):
            first_400 = urllib.error.HTTPError("u", 400, "Bad Request", {}, io.BytesIO(b"{}"))
            with mock.patch("urllib.request.urlopen", side_effect=[first_400, Reply(answer), Reply(b"PNG")]) as urlopen:
                self.assertEqual(V.default_generate("一张图"), b"PNG")
                self.assertEqual(urlopen.call_count, 3, "第一次 400，再发一次成功，再下载图")
            with mock.patch("urllib.request.urlopen", side_effect=bad) as urlopen:
                with self.assertRaisesRegex(V.VrSceneError, "没画出来.*InternalError"):
                    V.default_generate("一张图")
                self.assertEqual(urlopen.call_count, 2, "只多试一次")


class StyleModeTest(unittest.TestCase):
    """两种画风模式：二次元卡通、三次元。"""

    def test_ut_vr_33_two_modes(self):
        self.assertEqual(V.read_style(None), "二次元", "不说就是二次元")
        for old, new in (("水彩", "二次元"), ("卡通", "二次元"), ("写实", "三次元"), ("照片", "三次元"), ("三次元", "三次元")):
            self.assertEqual(V.read_style(old), new, f"旧课包里的“{old}”照样认")
        with self.assertRaisesRegex(V.VrSceneError, "二次元.*三次元"):
            V.read_style("油画")
        self.assertIn("写实摄影", V.scene_prompt(MARKET, "三次元", [{"hanzi": "苹果", "find": "苹果"}]))
        self.assertIn("卡通插画", V.scene_prompt(MARKET, "二次元", [{"hanzi": "苹果", "find": "苹果"}]))
        with LessonSandbox() as box, box.bound(), mock.patch.object(V, "default_generate", fake_painter()) as paint, \
                mock.patch.object(V, "default_locate", fake_eyes()):
            out = toolbox_cli.run("vr_scene", {"title": "买水果", "scene": MARKET, "items": ITEMS, "style": "写实"})
            data = page_data(box.folder("lesson-a") / out["path"])[0]
            self.assertEqual(data["style"], "三次元", "网页按三次元调动效")
            self.assertIn("写实摄影", paint.calls[0])
            again = toolbox_cli.run("vr_scene", {"base_id": out["material"]["id"], "settings": {"timer": True}})
            self.assertEqual(page_data(box.folder("lesson-a") / again["path"])[0]["style"], "三次元", "接着改沿用原来的模式")


class McpTest(unittest.TestCase):
    def test_ut_vr_09_only_game_mode_has_it(self):
        with LessonSandbox() as box:
            with Mcp(box.env(toolset="game")) as mcp:
                tool = next(t for t in mcp.tools() if t["name"] == "vr_scene_make")
                self.assertIn("task_id", tool["inputSchema"]["required"])
                error, text = mcp.call("vr_scene_make", task_id="lesson-a", items=[{"hanzi": "苹果"}])
                self.assertTrue(error)
                self.assertIn("要放 3—8 样东西", text, "错误原文透给智能体")
            for toolset in ("simple", "chain", "ppt", "lookup"):
                with self.subTest(toolset=toolset), Mcp(box.env(toolset=toolset)) as mcp:
                    self.assertNotIn("vr_scene_make", mcp.names())


if __name__ == "__main__":
    unittest.main()
