"""网页上点书看原文（kb_preview.py）和书页预览与文件下载插件（dsh-plugins/beike-reader）的服务器接口。

回答里的书点了要能预览；生成的文件要能下载。书库没建时跳过查书的几项。
"""
import json
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import kb_preview as KP
from kb_library_store import Library

LIB = Library()
REF_CASES = "国际汉语课堂教学参考案例·初级综合课"


@unittest.skipUnless(LIB.available, "书库还没建：先跑 scripts/kb_library.py")
class PreviewTest(unittest.TestCase):
    def test_hit_opens_its_page_with_the_passage_marked(self):
        _, row = LIB.search("情态补语", k=1)[0]
        page = KP.answer({"hit": row["hit_id"]}, LIB)
        self.assertEqual(page["kind"], "page")
        self.assertEqual([p["hit_id"] for p in page["passages"] if p["target"]], [row["hit_id"]])
        self.assertEqual(page["book"]["book_id"], row["book_id"])
        self.assertTrue(page["book"]["verification"])

    def test_book_and_page_with_turning(self):
        page = KP.answer({"book": "发展汉语初级综合 I", "page": 318}, LIB)
        self.assertEqual(page["page"], 318)
        self.assertEqual(page["prev"]["printed_page"], 317)
        self.assertEqual(page["next"]["printed_page"], 319)
        after = KP.answer({"book": page["book"]["book_id"], "pdf": page["next"]["pdf_page"]}, LIB)
        self.assertEqual(after["page"], 319)

    def test_page_not_in_hand_says_so(self):
        page = KP.answer({"book": REF_CASES, "page": 40}, LIB)
        self.assertIn("没有正文", page["note"])
        self.assertIn("书 25—56 页不在手", page["book"]["excerpt"])

    def test_section_labels_show_when_different_from_the_book(self):
        page = KP.answer({"book": REF_CASES, "page": 106}, LIB)
        self.assertEqual({p["label"] for p in page["passages"]}, {"【刘长征等主张】"})

    def test_book_alone_gives_its_contents(self):
        toc = KP.answer({"book": "对外汉语教学设计导论"}, LIB)
        self.assertEqual(toc["kind"], "toc")
        self.assertTrue(any(n["summary"] for n in toc["toc"]))

    def test_only_sure_titles_become_clickable(self):
        """回答里的书名：书库里对得准的才标；只写丛书名、课文名的不标，免得点开是另一本。"""
        books = KP.answer({"resolve": ["发展汉语", "你好", "综合课教学方法与技巧", "国际汉语教学·综合课教学方法与技巧",
                                       "发展汉语·初级综合Ⅰ", "追求理解的教学设计"]}, LIB)["books"]
        self.assertIsNone(books["发展汉语"])
        self.assertIsNone(books["你好"])
        self.assertIsNone(books["追求理解的教学设计"])
        self.assertEqual(books["综合课教学方法与技巧"]["title"], "综合课教学方法与技巧")
        self.assertEqual(books["国际汉语教学·综合课教学方法与技巧"]["title"], "综合课教学方法与技巧")
        self.assertEqual(books["发展汉语·初级综合Ⅰ"]["book_id"], "dc_ec1")

    def test_bad_input_answers_json(self):
        self.assertFalse(KP.answer({"hit": "../../etc"}, LIB)["ok"])
        self.assertFalse(KP.answer({"book": "没有这本书的书名"}, LIB)["ok"])
        out = subprocess.run([sys.executable, str(ROOT / "scripts/kb_preview.py"), "not json"],
                             capture_output=True, text=True, timeout=60)
        self.assertFalse(json.loads(out.stdout)["ok"])


@unittest.skipUnless(shutil.which("node"), "没有 node")
class PluginRoutesTest(unittest.TestCase):
    def test_node_route_tests_pass(self):
        """插件服务器接口的测试（node:test）：参数过滤、下载只认交付过的文件、中文文件名。"""
        test_file = ROOT / "dsh-plugins/beike-reader/test/routes.test.mjs"
        out = subprocess.run(["node", "--test", str(test_file)], capture_output=True, text=True, timeout=120)
        self.assertEqual(out.returncode, 0, out.stdout[-2000:] + out.stderr[-2000:])

    def test_typing_is_not_disturbed(self):
        """防打字时出乱码：输入框里打字、输入法拼字时，插件不许扫页面、重画书名标记（jsdom 模拟；没有 jsdom 跳过）。"""
        test_file = ROOT / "dsh-plugins/beike-reader/test/typing.test.mjs"
        out = subprocess.run(["node", "--test", str(test_file)], capture_output=True, text=True, timeout=120)
        self.assertEqual(out.returncode, 0, out.stdout[-2000:] + out.stderr[-2000:])

    def test_ppt_status_bar_and_drawer(self):
        """课件状态：输入框上方一行小标签（大纲待确认、本轮改了几页、缺几处图和朗读），详细的在右侧抽屉（jsdom＋React；没有就跳过）。
        状态要看得见、改没改说得清，又不能在输入框上方占一长条。"""
        test_file = ROOT / "dsh-plugins/beike-reader/test/ppt-bar.test.mjs"
        out = subprocess.run(["node", "--test", str(test_file)], capture_output=True, text=True, timeout=180)
        self.assertEqual(out.returncode, 0, out.stdout[-2000:] + out.stderr[-2000:])

    def test_print_bar_and_drawer(self):
        """简单任务的打印素材（词卡 PDF）：输入框上方一行小标签（第几版、核对通过、缺几张插图），抽屉里是程序读回 PDF 的核对单、
        每页小图、和上一版比改了什么（靠智能体自己看图核对拼音不可靠）。jsdom＋React；没有就跳过。"""
        test_file = ROOT / "dsh-plugins/beike-reader/test/print-bar.test.mjs"
        out = subprocess.run(["node", "--test", str(test_file)], capture_output=True, text=True, timeout=180)
        self.assertEqual(out.returncode, 0, out.stdout[-2000:] + out.stderr[-2000:])

    def test_plugin_is_mounted(self):
        patch = (ROOT / "config/dsh-beike-workspaces.patch.yml").read_text(encoding="utf-8")
        self.assertIn("@BEIKE_DSH@/dsh-plugins/beike-reader/lib/index.js", patch)


if __name__ == "__main__":
    unittest.main()
