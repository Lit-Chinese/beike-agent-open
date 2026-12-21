"""P0：MCP 接口层的隔离和不丢数据（docs/spec/09_单元测试计划.md 4.1—4.5）。

全部走真的 chain_mcp.py 子进程、JSON-RPC 收发；数据是 helpers 里的假课“买水果”，放在临时目录。
"""
from __future__ import annotations

import json
import re
import threading
import unittest

from helpers import LessonSandbox, Mcp, WORDS, has_library

# docs/spec/02_MCP工具.md 第三节：每个工具组的工具，逐个相等
KB7 = {"kb_search", "kb_get", "kb_lesson", "kb_level", "kb_books", "kb_toc", "kb_read"}
EXPECTED = {
    "chain": KB7 | {"chain_open", "chain_note", "chain_wonder", "chain_lookup", "chain_weigh", "chain_settle",
                    "chain_rule_out", "chain_revise", "chain_flag", "chain_render", "lesson_word", "lesson_get", "lesson_edit"},
    "ppt": KB7 | {"ppt_catalog", "ppt_outline", "ppt_page", "ppt_export", "ppt_status", "lesson_get", "lesson_edit"},
    "simple": KB7 | {"media_image", "pinyin", "print_cards", "exercise_make", "copybook_make", "uno_make",
                     "radical_cards_make", "game_cards_make", "material_refresh", "lesson_get", "lesson_edit"},
    "game": KB7 | {"lesson_get", "media_image", "pinyin", "print_cards", "exercise_make", "copybook_make", "uno_make",
                   "radical_cards_make", "game_cards_make", "vr_scene_make", "material_refresh"},
    "lookup": KB7 | {"lesson_get"},
    # 朗读插件：四个模式都挂，只有朗读
    "voice": {"media_voice"},
    # 看 PDF 插件：四个模式都挂，只有 pdf_view
    "pdf": {"pdf_view"},
}
SIZES = {"chain": 20, "ppt": 14, "simple": 18, "game": 18, "lookup": 8, "voice": 1, "pdf": 1}


class ToolsetTest(unittest.TestCase):
    def test_ut_set_01_each_toolset_is_exactly_the_documented_list(self):
        with LessonSandbox() as box:
            for toolset, expected in EXPECTED.items():
                with self.subTest(toolset=toolset), Mcp(box.env(toolset=toolset)) as mcp:
                    names = mcp.names()
                    self.assertEqual(names, expected)
                    self.assertEqual(len(names), SIZES[toolset])

    def test_ut_set_03_unknown_toolset_shows_everything_known_issue(self):
        """已知问题（08 第六节）：工具组写错时露出全部工具。1.0.x 把现状钉住；修好后改成“拒绝或空组”。"""
        with LessonSandbox() as box:
            with Mcp(box.env(toolset="pptt")) as mcp:
                self.assertEqual(len(mcp.names()), 54)
            with Mcp(box.env()) as mcp:
                self.assertEqual(len(mcp.names()), 54, "不设工具组：全部 54 个")

    def test_ut_mcp_03_tool_outside_the_toolset_is_refused(self):
        with LessonSandbox() as box, Mcp(box.env(toolset="ppt")) as mcp:
            error, text = mcp.call("media_voice", task_id="lesson-a", text="你好")
            self.assertTrue(error)
            self.assertIn("这个工具不在当前工作区", text)
            self.assertEqual(box.materials(), [], "什么都没生成")


class LessonBindingTest(unittest.TestCase):
    def test_ut_mcp_07_bad_teacher_id(self):
        with LessonSandbox() as box:
            env = box.env(toolset="simple")
            env["BEIKE_OWNER_ID"] = "../evil"
            with Mcp(env) as mcp:
                error, text = mcp.call("lesson_get", task_id="lesson-a")
                self.assertTrue(error)
                self.assertIn("服务端尚未绑定教师与任务", text)

    def test_ut_mcp_08_bad_task_id_in_web_mode(self):
        with LessonSandbox() as box, Mcp(box.env(toolset="simple")) as mcp:
            for bad in ("../lesson-a", "a/b", "", "-x", "x" * 65):
                with self.subTest(task_id=bad):
                    error, text = mcp.call("lesson_get", task_id=bad)
                    self.assertTrue(error)
                    self.assertIn("task_id 要填这节课的编号", text)

    def test_ut_mcp_09_lesson_that_does_not_exist(self):
        with LessonSandbox() as box, Mcp(box.env(toolset="simple")) as mcp:
            error, text = mcp.call("lesson_get", task_id="lesson-zzz")
            self.assertTrue(error)
            self.assertIn("没有编号是“lesson-zzz”的课", text)
            self.assertFalse((box.task_root / box.owner / "lesson-zzz").exists(), "没有顺手建出运行记录")

    def test_ut_mcp_10_two_lessons_never_mix_through_mcp(self):
        with LessonSandbox("lesson-a", "lesson-b") as box, Mcp(box.env(toolset="simple")) as mcp:
            mcp.ok("lesson_edit", task_id="lesson-a", title="买水果", add=WORDS[:2])
            mcp.ok("lesson_edit", task_id="lesson-b", title="问路", add=[{"hanzi": "左边"}])
            a = json.loads(mcp.ok("lesson_get", task_id="lesson-a"))
            b = json.loads(mcp.ok("lesson_get", task_id="lesson-b"))
            self.assertEqual([w["hanzi"] for w in a["words"]], ["苹果", "香蕉"])
            self.assertEqual([w["hanzi"] for w in b["words"]], ["左边"])
            self.assertEqual((a["title"], b["title"]), ("买水果", "问路"))
            self.assertTrue((box.runtime("lesson-a") / "lesson" / "words.json").is_file())
            self.assertTrue((box.runtime("lesson-b") / "lesson" / "words.json").is_file())


@unittest.skipUnless(has_library(), "没有书库（data/kb/library）")
class ReadsAndCitationsTest(unittest.TestCase):
    def _reads(self, box, lesson):
        path = box.runtime(lesson) / "trace" / "reads.jsonl"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def test_ut_kb_16_every_reading_tool_writes_one_read_record(self):
        with LessonSandbox() as box, Mcp(box.env(toolset="chain")) as mcp:
            hit = re.search(r"\[([0-9a-f]{10})\]", mcp.ok("kb_search", task_id="lesson-a", query="生词 教学 方法", source="library")).group(1)
            steps = [("kb_search", {"query": "课堂 导入"}), ("kb_get", {"hit_id": hit}),
                     ("kb_lesson", {"lesson_id": "dc_ec1_l029"}), ("kb_read", {"hit_id": hit}), ("chain_open", {"node": "DC1"})]
            before = len(self._reads(box, "lesson-a"))
            for name, args in steps:
                with self.subTest(tool=name):
                    mcp.ok(name, task_id="lesson-a", **args)
                    after = len(self._reads(box, "lesson-a"))
                    self.assertEqual(after, before + 1, f"{name} 记一行读取")
                    before = after
            for record in self._reads(box, "lesson-a"):
                self.assertRegex(record["read_id"], r"^[0-9a-f]{32}$")
                if record["method"] != "chain_open":   # 节点这一页没带书页时，chain_open 记的是空列表
                    self.assertTrue(record["hit_ids"], f"{record['method']} 记下了读到的段落")

    def test_ut_ch_07_cannot_cite_what_another_lesson_read(self):
        with LessonSandbox("lesson-a", "lesson-b") as box, Mcp(box.env(toolset="chain")) as mcp:
            hit = re.search(r"\[([0-9a-f]{10})\]", mcp.ok("kb_search", task_id="lesson-a", query="生词 教学")).group(1)
            error, text = mcp.call("chain_lookup", task_id="lesson-b", topic="生词怎么教", finding="先听后说", cite=[hit])
            self.assertTrue(error)
            self.assertIn("未在本任务实际读取", text)
            self.assertFalse((box.runtime("lesson-b") / "trace" / "trace.json").exists(), "没记下")
            ok = mcp.ok("chain_lookup", task_id="lesson-a", topic="生词怎么教", finding="先听后说", cite=[hit])
            self.assertIn("已记第 1 个动作：lookup", ok, "在读过的那节课里能引")


class TraceTest(unittest.TestCase):
    def _trace(self, box):
        path = box.runtime("lesson-a") / "trace" / "trace.json"
        return json.loads(path.read_text()) if path.exists() else []

    def test_ut_ch_17_two_sessions_writing_at_once_lose_nothing(self):
        """同一节课开着两个对话，同时记步：一条不丢，文件始终是合法 JSON。"""
        with LessonSandbox() as box:
            errors = []

            def writer(tag):
                try:
                    with Mcp(box.env(toolset="chain")) as mcp:
                        for i in range(20):
                            mcp.ok("chain_note", task_id="lesson-a", topic=f"{tag}{i}", items=[f"事实{tag}{i}"])
                except Exception as exc:   # 线程里的错带回主线程
                    errors.append(exc)

            threads = [threading.Thread(target=writer, args=(tag,)) for tag in "AB"]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            self.assertEqual(errors, [])
            topics = sorted(record["topic"] for record in self._trace(box))
            self.assertEqual(len(topics), 40)
            self.assertEqual(topics, sorted([f"A{i}" for i in range(20)] + [f"B{i}" for i in range(20)]))

    def test_ut_ren_03_reset_archives_the_old_round(self):
        with LessonSandbox() as box, Mcp(box.env(toolset="chain")) as mcp:
            mcp.ok("chain_note", task_id="lesson-a", topic="学生情况", items=["零起点", "4 人小班"])
            mcp.ok("chain_wonder", task_id="lesson-a", topic="要不要用图片", finding="先看词")
            old = self._trace(box)
            self.assertEqual(len(old), 2)
            text = mcp.ok("chain_render", task_id="lesson-a", reset=True)
            self.assertIn("已开始新一轮", text)
            self.assertEqual(self._trace(box), [], "当前这一轮清空了")
            archived = list((box.runtime("lesson-a") / "trace" / "history").glob("trace-*.json"))
            self.assertEqual(len(archived), 1)
            self.assertRegex(archived[0].name, r"^trace-\d+-[0-9a-f]{8}\.json$")
            self.assertEqual(json.loads(archived[0].read_text()), old, "旧的一轮原样归档，一条不丢")


if __name__ == "__main__":
    unittest.main()
