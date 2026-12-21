"""助理接得上：网页“小工具”做的东西，助理看得到、能接着改；助理改的，网页也看得到。

网页那头照真的走法跑 toolbox_cli.py（/api/beike.toolbox 就是这样调的）；助理这头走 chain_mcp.call_tool（简单任务那一套工具）。
两头背后是同一个程序、同一份课包。“接着改”（base_id）出来的是那一份的新一版，旧版留着。
不配图，不联网；要 fpdf2、pypdfium2 和字体，缺了就跳过。
"""
import importlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
LOCAL_FONTS = ROOT / "third_party" / "fonts"
if not os.environ.get("BEIKE_FONT_DIR") and LOCAL_FONTS.is_dir():
    os.environ["BEIKE_FONT_DIR"] = str(LOCAL_FONTS)

import chain_step as C  # noqa: E402

try:
    import fpdf  # noqa: F401
    import pypdfium2  # noqa: F401
    import print_cards as P
    P.font_file("kai"), P.font_file("sans")
    READY = ""
except Exception as exc:   # 没装排版组件或字体
    READY = f"排不了版：{exc}"

DIALOGUE = "A：苹果多少钱一斤？\nB：五块。\nA：香蕉呢？\nB：香蕉三块。"


@unittest.skipIf(READY, READY)
class AssistantPicksUpTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name)
        self.folder = base / "任务"
        self.folder.mkdir()
        env = {"BEIKE_TOOLSET": "simple", "BEIKE_OWNER_ID": "teacher1", "BEIKE_TASK_ID": "task1",
               "BEIKE_TASK_ROOT": str(base / "runtime"), "BEIKE_TASK_DIR": str(self.folder)}
        saved = {k: os.environ.get(k) for k in env}
        os.environ.update(env)

        def restore():
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        self.addCleanup(restore)
        import chain_mcp
        self.mcp = importlib.reload(chain_mcp)

    def web(self, action, **args):
        out = subprocess.run([sys.executable, str(ROOT / "scripts/toolbox_cli.py"), action], input=json.dumps(args),
                             capture_output=True, text=True, env=os.environ, timeout=180)
        result = json.loads(out.stdout or "{}")
        self.assertTrue(result.get("ok"), out.stdout + out.stderr[-1500:])
        return result

    def assistant(self, name, **args):
        return json.loads(self.mcp.call_tool(name, {"task_id": "task1", **args}))

    def lesson_with_a_cloze(self):
        self.web("title", title="买水果")
        self.web("words_add", items=[{"hanzi": "苹果", "english": "apple"}, {"hanzi": "香蕉", "english": "banana"},
                                     {"hanzi": "多少钱"}])
        made = self.web("exercise", text=DIALOGUE, type="挖空", target_ids=["w1", "w2", "w3"])
        self.assertEqual(made["material"], {"id": "练习:买水果:挖空", "v": 1})
        return made

    def test_assistant_sees_what_the_buttons_made_and_continues_it(self):
        first = self.lesson_with_a_cloze()
        seen = self.assistant("lesson_get")
        self.assertEqual(seen["title"], "买水果")
        self.assertEqual([(w["id"], w["hanzi"], w["pinyin"]) for w in seen["words"]],
                         [("w1", "苹果", "píng guǒ"), ("w2", "香蕉", "xiāng jiāo"), ("w3", "多少钱", "duō shao qián")])
        self.assertNotIn("revs", seen["words"][0], "给模型看的词表不带内部记账")
        [material] = seen["materials"]
        self.assertEqual((material["id"], material["title"], material["version"]), ("练习:买水果:挖空", "买水果（挖空）", 1))
        self.assertEqual(material["params"]["text"], DIALOGUE, "当初怎么做的都在，接着改照它")

        # 老师在网页上点“让助理接着改”：“把它改简单一点”——只挖一个空。
        again = self.assistant("exercise_make", base_id="练习:买水果:挖空", target_ids=["w1"])
        self.assertEqual(again["material"], {"id": "练习:买水果:挖空", "v": 2}, "是这一份的第 2 版，不是另起一份")
        self.assertEqual(again["content"]["answers"], ["苹果"])
        self.assertNotIn("student_abs", again, "给模型的是任务文件夹里的相对路径")
        self.assertTrue((self.folder / again["student"]).is_file())
        self.assertTrue((self.folder / first["student"]).is_file(), "旧版留着")
        self.assertNotEqual(again["student"], first["student"])

        # 网页上也看得到助理做的新一版
        [on_web] = self.web("lesson")["materials"]
        self.assertEqual((on_web["id"], on_web["version"]), ("练习:买水果:挖空", 2))

    def test_word_edits_flow_both_ways(self):
        self.lesson_with_a_cloze()
        self.web("exercise", type="配对", target_ids=["w1", "w2"])
        # 助理改英文（只写了汉字，没写编号也认）
        edited = self.assistant("lesson_edit", update=[{"hanzi": "香蕉", "english": "banana (fruit)"}])
        self.assertEqual(edited["done"], ["“香蕉”：英文改了"], "说的是哪个词，不是编号")
        stale = {a["id"]: a["words"] for a in edited["affected"]}
        self.assertEqual(list(stale), ["练习:买水果:配对"], "挖空只用汉字，改英文不影响；配对用英文，受影响")
        # 网页那头看到的也是改过的英文、受影响的成品
        on_web = self.web("lesson")
        self.assertEqual(on_web["words"][1]["english"], "banana (fruit)")
        self.assertEqual([a["id"] for a in on_web["affected"]], ["练习:买水果:配对"])
        # 助理按新词表重做一版
        redone = self.assistant("material_refresh", id="练习:买水果:配对")
        self.assertEqual((redone["kind"], redone["material"]["v"]), ("练习", 2))
        self.assertIn("banana (fruit)", json.dumps(redone["content"], ensure_ascii=False))
        self.assertEqual(self.web("lesson")["affected"], [])

    def test_cards_from_either_side_are_the_same_material(self):
        self.lesson_with_a_cloze()
        made = self.assistant("print_cards", word_ids=["w1", "w2"], version="认读")
        self.assertEqual(made["title"], "买水果", "标题默认用这节课的名字，和网页上做的一样")
        again = self.assistant("print_cards", base_id="词卡:买水果:认读", layout="一页一张")
        self.assertEqual((again["version"], again["card_version"], again["layout"]), (2, "认读", "一页一张"))
        self.assertIn("版式：一页三张 → 一页一张", again["changes"])
        materials = {m["id"]: m["version"] for m in self.web("lesson")["materials"]}
        self.assertEqual(materials["词卡:买水果:认读"], 2)
        # 网页再做一版同样的词卡，接着往下数
        on_web = self.web("cards", word_ids=["w1", "w2"], version="认读", layout="一页一张")
        self.assertEqual(on_web["version"], 3)

    def test_copybook_from_the_word_list_and_continued(self):
        """字帖：助理从词表选词做，标题默认课名；接着改换格子、换大小，出来是同一份的新一版；网页上看得到。"""
        self.lesson_with_a_cloze()
        made = self.assistant("copybook_make", word_ids=["w1", "w2"], grid="米字格")
        self.assertEqual((made["material"], made["title"], made["path"]),
                         ({"id": "字帖:买水果", "v": 1}, "买水果", "素材/字帖_买水果_米字格_第1版.pdf"))
        self.assertEqual([c["char"] for c in made["chars"]], ["苹", "果", "香", "蕉"])
        self.assertNotIn("pdf_abs", made)
        again = self.assistant("copybook_make", base_id="字帖:买水果", grid="田字格", size="大")
        self.assertEqual((again["material"]["v"], again["grid"], again["size"], len(again["chars"])), (2, "田字格", "大", 4))
        on_web = {m["id"]: (m["title"], m["version"]) for m in self.web("lesson")["materials"]}
        self.assertEqual(on_web["字帖:买水果"], ("买水果（字帖）", 2))
        with self.assertRaisesRegex(C.ChainError, "是一份字帖，不是练习"):
            self.assistant("exercise_make", base_id="字帖:买水果")

    def test_uno_deck_from_the_word_list_and_continued(self):
        """中文 UNO：助理从词表选词做一副，接着改换牌面、去掉 +2，出来是同一副的新一版。"""
        self.lesson_with_a_cloze()
        made = self.assistant("uno_make", word_ids=["w1", "w2", "w3"])
        self.assertEqual((made["material"], made["cards"]), ({"id": "UNO:买水果", "v": 1}, 3 * 4 + 12 + 4))
        again = self.assistant("uno_make", base_id="UNO:买水果", face="只有汉字", draw2=False)
        self.assertEqual((again["material"]["v"], again["face"], again["cards"]), (2, "只有汉字", 12 + 8 + 4))
        on_web = {m["id"]: (m["title"], m["version"]) for m in self.web("lesson")["materials"]}
        self.assertEqual(on_web["UNO:买水果"], ("买水果（中文 UNO）", 2))

    def test_radical_cards_from_the_word_list_and_continued(self):
        """部首卡：助理从词表选词做，接着改换成一页 4 张、去掉一个字，出来是同一份的新一版。"""
        self.lesson_with_a_cloze()
        made = self.assistant("radical_cards_make", word_ids=["w1", "w2"])
        self.assertEqual((made["material"], [c["char"] for c in made["cards"]]), ({"id": "部首卡:买水果", "v": 1}, ["苹", "果", "香", "蕉"]))
        again = self.assistant("radical_cards_make", base_id="部首卡:买水果", per_page=4, exclude="果")
        self.assertEqual((again["material"]["v"], again["per_page"], [c["char"] for c in again["cards"]]), (2, 4, ["苹", "香", "蕉"]))

    def test_continuing_keeps_the_original_title_and_drops_deleted_words(self):
        self.web("words_add", items=[{"hanzi": "苹果"}, {"hanzi": "香蕉"}, {"hanzi": "多少钱"}])
        first = self.assistant("exercise_make", text=DIALOGUE, type="挖空", target_ids=["w1", "w2", "w3"])
        self.assertEqual(first["material"]["id"], "练习::挖空")
        edited = self.assistant("lesson_edit", title="买水果", remove=["香蕉"])   # 后来才起名字，又删了一个词
        self.assertEqual(edited["done"], ["这节课叫“买水果”", "删了“香蕉”"])
        again = self.assistant("exercise_make", base_id="练习::挖空", word_bank=False)
        self.assertEqual(again["material"], {"id": "练习::挖空", "v": 2}, "后起的名字不把它变成另一份")
        self.assertEqual(sorted(again["content"]["answers"]), ["多少钱", "苹果"])
        self.assertEqual(again["content"]["bank"], [], "这次不要选词框")

    def test_assistant_rewrites_one_question(self):
        """老师在对话里说“第二题挖‘五块’”，助理按 items_text 改那一行，出来是这一份的新一版；网页上看得到。"""
        first = self.lesson_with_a_cloze()
        seen = self.assistant("lesson_get")
        made = next(m for m in seen["materials"] if m["id"] == "练习:买水果:挖空")
        self.assertNotIn("word_text", made["params"], "给模型看的不带内部记账")
        lines = first["items_text"].split("\n")
        lines[1] = "B：【五块】。"
        again = self.assistant("exercise_make", base_id="练习:买水果:挖空", items_text="\n".join(lines))
        self.assertEqual((again["material"], again["edited"]), ({"id": "练习:买水果:挖空", "v": 2}, True))
        self.assertIn("五块", again["content"]["answers"])
        web = self.web("lesson")
        self.assertEqual([m["version"] for m in web["materials"] if m["id"] == "练习:买水果:挖空"], [2])

    def test_plain_errors(self):
        self.lesson_with_a_cloze()
        with self.assertRaisesRegex(C.ChainError, "是一份练习，不是词卡"):
            self.assistant("print_cards", base_id="练习:买水果:挖空")
        with self.assertRaisesRegex(C.ChainError, "课包里没有“练习:别的:挖空”"):
            self.assistant("exercise_make", base_id="练习:别的:挖空")
        with self.assertRaisesRegex(C.ChainError, "要说明改什么"):
            self.assistant("lesson_edit")
        with self.assertRaisesRegex(C.ChainError, "词表里没有“西瓜”，要先加进来"):
            self.assistant("lesson_edit", update=[{"hanzi": "西瓜", "english": "watermelon"}])
        with self.assertRaisesRegex(C.ChainError, "要说明改哪一处"):
            self.assistant("lesson_edit", update=[{"id": "w1", "english": ""}])   # 空的项不算改（不会把英文清掉）
        self.assertEqual(self.web("lesson")["words"][0]["english"], "apple")
        with self.assertRaisesRegex(C.ChainError, "只允许读写已绑定的备课任务"):
            self.mcp.call_tool("lesson_get", {"task_id": "someone-else"})


@unittest.skipIf(READY, READY)
class PerLessonTest(unittest.TestCase):
    """每课一个课包：设了 BEIKE_TASKS_DIR（网页版）时，task_id 是这位老师建过的哪一节课——
    网页服务端在工具执行前核对过它就是对话所在的那节（dsh-plugins/beike-lessons）。词表、PDF 各进各的课。"""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name).resolve()
        self.tasks = base / "tasks"
        for lesson in ("lesson-a", "lesson-b"):
            (self.tasks / "teacher1" / lesson).mkdir(parents=True)
        (self.tasks / "teacher2" / "lesson-c").mkdir(parents=True)
        env = {"BEIKE_TOOLSET": "simple", "BEIKE_OWNER_ID": "teacher1", "BEIKE_TASKS_DIR": str(self.tasks),
               "BEIKE_TASK_ROOT": str(base / "runtime"), "BEIKE_TASK_ID": None, "BEIKE_TASK_DIR": None}
        saved = {k: os.environ.get(k) for k in env}
        for k, v in env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

        def restore():
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        self.addCleanup(restore)
        import chain_mcp
        self.mcp = importlib.reload(chain_mcp)

    def call(self, lesson, name, **args):
        return json.loads(self.mcp.call_tool(name, {"task_id": lesson, **args}))

    def test_two_lessons_do_not_mix(self):
        self.call("lesson-a", "lesson_edit", title="买水果", add=[{"hanzi": "苹果"}, {"hanzi": "香蕉"}])
        self.call("lesson-b", "lesson_edit", title="问路", add=[{"hanzi": "左边"}])
        a, b = self.call("lesson-a", "lesson_get"), self.call("lesson-b", "lesson_get")
        self.assertEqual((a["title"], [w["hanzi"] for w in a["words"]]), ("买水果", ["苹果", "香蕉"]))
        self.assertEqual((b["title"], [w["hanzi"] for w in b["words"]]), ("问路", ["左边"]))
        made = self.call("lesson-b", "print_cards", word_ids=["w1"], no_pictures=True)
        self.assertTrue((self.tasks / "teacher1" / "lesson-b" / made["path"]).is_file(), made["path"])
        self.assertFalse(any((self.tasks / "teacher1" / "lesson-a").rglob("*.pdf")), "PDF 只进做它的那节课")
        self.assertEqual([m["kind"] for m in self.call("lesson-b", "lesson_get")["materials"]], ["词卡"])
        self.assertEqual(self.call("lesson-a", "lesson_get")["materials"], [])

    def test_lesson_and_ppt_modes_read_the_pack(self):
        """教案、PPT 模式也要读得到课包，不只是简单任务和小工具。
        教案、PPT 模式都能看、能改这节课的词表，游戏模式能看；教案做成 Word 时用到的词记进课包，词表改了列为受影响。"""
        import chain_mcp
        for toolset, tools in (("chain", {"lesson_get", "lesson_edit"}), ("ppt", {"lesson_get", "lesson_edit"}),
                               ("lookup", {"lesson_get"})):
            self.assertTrue(tools <= chain_mcp.TOOLSETS[toolset], toolset)
        self.assertNotIn("lesson_edit", chain_mcp.TOOLSETS["lookup"])
        os.environ["BEIKE_TOOLSET"] = "chain"
        self.call("lesson-a", "lesson_edit", add=[{"hanzi": "苹果", "english": "apple"}, {"hanzi": "香蕉"}])
        try:
            import docx  # noqa: F401
        except ImportError:
            self.skipTest("没装 python-docx")
        plan = self.tasks / "teacher1" / "lesson-a" / "教案"
        plan.mkdir()
        (plan / "教案.md").write_text("# 买水果\n\n## 生词\n\n苹果 píng guǒ apple\n", encoding="utf-8")
        word = self.call("lesson-a", "lesson_word")
        self.assertTrue((self.tasks / "teacher1" / "lesson-a" / word["path"]).is_file())
        pack = self.call("lesson-a", "lesson_get")
        self.assertEqual([(m["kind"], m["title"]) for m in pack["materials"]], [("教案", "教案")])
        self.call("lesson-a", "lesson_edit", update=[{"hanzi": "香蕉", "english": "banana"}])
        self.assertEqual(self.call("lesson-a", "lesson_get")["affected"], [], "教案里没有香蕉：不算受影响")
        edited = self.call("lesson-a", "lesson_edit", update=[{"hanzi": "苹果", "english": "an apple"}])
        self.assertEqual([(a["kind"], a["words"][0]["what"]) for a in edited["affected"]], [("教案", "英文改了")])
        with self.assertRaisesRegex(C.ChainError, "教案里的字程序不替你改"):
            os.environ["BEIKE_TOOLSET"] = "simple"
            self.call("lesson-a", "material_refresh", id="教案:教案")

    def test_only_this_teachers_existing_lessons(self):
        with self.assertRaisesRegex(C.ChainError, "没有编号是“lesson-zz”的课"):
            self.call("lesson-zz", "lesson_get")
        with self.assertRaisesRegex(C.ChainError, "没有编号是“lesson-c”的课"):   # 别的老师的课
            self.call("lesson-c", "lesson_get")
        for bad in ("../teacher2/lesson-c", "", None, ".."):
            with self.assertRaisesRegex(C.ChainError, "task_id 要填这节课的编号"):
                self.mcp.call_tool("lesson_get", {"task_id": bad})


if __name__ == "__main__":
    unittest.main()


@unittest.skipIf(READY, READY)
class SlimTest(unittest.TestCase):
    def test_ut_mcp_slim_heavy_work_runs_in_a_child(self):
        """做 PDF、改词表、注拼音都另起进程，常驻的助理进程不加载排版、注音的大块头
        （不然做一次词卡内存就从 30 MB 涨到 260 MB，一直不还）。"""
        script = r'''
import json, os, sys, tempfile
from pathlib import Path
sys.path.insert(0, sys.argv[1])
base = Path(tempfile.mkdtemp()); folder = base / "任务"; folder.mkdir()
os.environ.update({"BEIKE_TOOLSET": "simple", "BEIKE_OWNER_ID": "teacher1", "BEIKE_TASK_ID": "task1",
                   "BEIKE_TASK_ROOT": str(base / "runtime"), "BEIKE_TASK_DIR": str(folder)})
import chain_mcp as M
call = lambda n, **a: json.loads(M.call_tool(n, {"task_id": "task1", **a}))
call("lesson_edit", title="买水果", add=[{"hanzi": "苹果"}, {"hanzi": "香蕉"}])
ids = [w["id"] for w in call("lesson_get")["words"]]
py = call("pinyin", text="苹果")["pinyin"]
card = call("print_cards", word_ids=ids, no_pictures=True)["name"]
heavy = sorted(m for m in ("fpdf", "pypdfium2", "pypinyin", "print_cards", "copybook") if m in sys.modules)
print(json.dumps({"py": py, "card": card, "heavy": heavy, "made": sorted(p.name for p in (folder / "素材").rglob("*.pdf"))}, ensure_ascii=False))
'''
        out = subprocess.run([sys.executable, "-c", script, str(ROOT / "scripts")], capture_output=True, text=True,
                             env={k: v for k, v in os.environ.items() if not k.startswith("BEIKE_") or k == "BEIKE_FONT_DIR"}, timeout=300)
        self.assertEqual(out.returncode, 0, out.stderr[-1500:])
        got = json.loads(out.stdout.strip().splitlines()[-1])
        self.assertEqual(got["py"], "píng guǒ", "拼音照样按《等级标准》注")
        self.assertIn(got["card"], got["made"], "词卡照样做出来、在这节课的素材里")
        self.assertEqual(got["heavy"], [], "排版、注音的模块没进常驻的助理进程")
