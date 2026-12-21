"""P0：成品不覆盖、核对不过不交、大纲只有老师能确认、上传图不越界、命令行不绑定课不干活
（docs/spec/09_单元测试计划.md 4.7、4.9、4.11、4.12）。

假数据：helpers 里的“买水果”课（4 个词、一段对话）；生图一律不调（词卡 no_pictures）。
"""
from __future__ import annotations

import base64
import json
import os
import unittest
from pathlib import Path
from unittest import mock

from helpers import LessonSandbox, Mcp, WORDS, TEXT, cli

import toolbox_cli
import ppt_tools

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")


def prepared(box):
    """开课：起课名、加 4 个词，回词编号。"""
    with box.bound():
        out = toolbox_cli.run("title", {"title": "买水果"})
        out = toolbox_cli.run("words_add", {"items": WORDS})
    return out["added"]


def makers(ids):
    """六种打印材料：（动作, 参数, 核对函数所在模块）。参数都是老师在小工具里会点的那种。"""
    return [
        ("cards", {"word_ids": ids, "no_pictures": True}, "print_cards"),
        ("exercise", {"text": TEXT, "type": "挖空", "target_ids": ids[:2]}, "exercises"),
        ("copybook", {"word_ids": ids[:2]}, "copybook"),
        ("uno", {"word_ids": ids}, "uno_cards"),
        ("radical", {"word_ids": ids[:2]}, "radical_cards"),
        ("game_cards", {"cards": [{"heading": "苹果", "lines": ["五块钱一斤"]}, {"heading": "香蕉", "lines": ["三块钱一斤"]}]},
         "game_cards"),
    ]


def versioned(box):
    return {name: (box.folder("lesson-a") / "素材" / name).read_bytes()
            for name in box.materials() if "_第" in name and name.endswith(".pdf")}


class OutputsTest(unittest.TestCase):
    def test_ut_pr_common_2_second_run_is_a_new_version_and_the_old_file_is_untouched(self):
        with LessonSandbox() as box:
            ids = prepared(box)
            for action, args, _module in makers(ids):
                with self.subTest(action=action), box.bound():
                    before = versioned(box)
                    first = toolbox_cli.run(action, dict(args))
                    after_first = versioned(box)
                    new_first = set(after_first) - set(before)
                    self.assertTrue(new_first, f"{action} 第一次出了文件")
                    self.assertTrue(all("_第1版" in n for n in new_first), new_first)
                    second = toolbox_cli.run(action, dict(args))
                    after_second = versioned(box)
                    new_second = set(after_second) - set(after_first)
                    self.assertTrue(new_second and all("_第2版" in n for n in new_second), new_second)
                    for name in new_first:
                        self.assertEqual(after_second[name], after_first[name], f"{name} 第一版一个字节都没变")
                    material = (first.get("material") or {}).get("id")
                    self.assertTrue(material, "登记进了课包")
                    self.assertEqual((second.get("material") or {}).get("v"), 2)
            leftovers = [n for n in box.materials() if n.endswith(".part.pdf") or n.startswith(".")]
            self.assertEqual(leftovers, [], "没有留下半成品")

    def test_ut_pr_common_7_failed_check_delivers_nothing(self):
        with LessonSandbox() as box:
            ids = prepared(box)
            for action, args, module in makers(ids):
                with self.subTest(action=action), box.bound():
                    before = versioned(box)
                    materials_before = (box.runtime("lesson-a") / "lesson" / "materials.json").read_bytes() \
                        if (box.runtime("lesson-a") / "lesson" / "materials.json").exists() else b""
                    with mock.patch(f"{module}.verify", return_value=["（测试）读回来的字不对"]):
                        with self.assertRaisesRegex(ValueError, "核对没通过"):
                            toolbox_cli.run(action, dict(args))
                    self.assertEqual(versioned(box), before, f"{action}：没有交出第 N 版")
                    materials_after = (box.runtime("lesson-a") / "lesson" / "materials.json").read_bytes() \
                        if (box.runtime("lesson-a") / "lesson" / "materials.json").exists() else b""
                    self.assertEqual(materials_after, materials_before, f"{action}：课包里没登记")
            self.assertEqual([n for n in box.materials() if ".part" in n or n.startswith(".")], [], "没有留下半成品")


class PptConfirmTest(unittest.TestCase):
    def test_ut_ppt_05_and_ut_cli_02_only_the_confirm_command_can_confirm(self):
        with LessonSandbox() as box, Mcp(box.env(toolset="ppt")) as mcp:
            self.assertFalse([n for n in mcp.names() if "confirm" in n], "智能体手里没有能确认大纲的工具")
            catalog = json.loads(mcp.ok("ppt_catalog", task_id="lesson-a"))
            page_type = catalog["page_types"][0]["id"]
            outline = json.loads(mcp.ok("ppt_outline", task_id="lesson-a", title="买水果", pages=[
                {"page_type": page_type, "title": "今天学什么", "teaching_purpose": "导入", "content_brief": "买水果的对话"}]))
            self.assertEqual(outline["status"], "awaiting_confirmation")
            error, text = mcp.call("ppt_page", task_id="lesson-a", page=1, slots={"title": "今天学什么"})
            self.assertTrue(error)
            self.assertIn("大纲还没确认", text)

            env = box.env("lesson-a")
            code, out = cli("ppt_tools.py", ["confirm", outline["outline_id"], "0" * 64], env)
            self.assertEqual((code, out["ok"]), (0, False), "校验值不对：不确认")
            code, out = cli("ppt_tools.py", ["confirm", "not-an-id", outline["sha256"]], env)
            self.assertEqual(out["ok"], False)
            self.assertIn("用法", out["error"], "编号格式不对：给用法")
            status = json.loads(mcp.ok("ppt_status", task_id="lesson-a"))
            self.assertEqual(status["outline"]["status"], "awaiting_confirmation", "上面两次都没确认成")

            code, out = cli("ppt_tools.py", ["confirm", outline["outline_id"], outline["sha256"]], env)
            self.assertEqual((code, out["ok"]), (0, True), out)
            status = json.loads(mcp.ok("ppt_status", task_id="lesson-a"))
            self.assertEqual(status["outline"]["status"], "confirmed")

            other = box.env("lesson-a")
            other["BEIKE_TASK_ID"] = "lesson-b"
            code, out = cli("ppt_tools.py", ["confirm", outline["outline_id"], outline["sha256"]], other)
            self.assertEqual(out["ok"], False, "别的课确认不了这一份大纲")


class UploadedImageTest(unittest.TestCase):
    def test_ut_ppt_11_image_paths_cannot_leave_the_lesson_or_the_attachment_store(self):
        with LessonSandbox() as box:
            folder = box.folder("lesson-a")
            ws = ppt_tools.Workspace(box.runtime("lesson-a") / "ppt", folder, "lesson-a")
            outside = box.root / "outside"
            outside.mkdir()
            (outside / "secret.png").write_bytes(PNG)
            (folder / "素材" / "link.png").symlink_to(outside / "secret.png")
            (folder / "素材" / "ok.png").write_bytes(PNG)
            store = box.root / "attachments"
            store.mkdir()
            (store / "a1b2c3d4e5f6").write_bytes(PNG)
            (store / "notimage").write_bytes(b"hello, not a picture")
            with mock.patch.dict(os.environ, {"BEIKE_ATTACHMENTS": str(store)}):
                for bad in ("../../outside/secret.png", str(outside / "secret.png"), "素材/link.png", "/etc/hosts", "素材/没有这张.png"):
                    with self.subTest(path=bad):
                        with self.assertRaisesRegex(ppt_tools.PptToolError, "任务文件夹里没有这张图"):
                            ppt_tools._task_image(ws, bad)
                with self.assertRaisesRegex(ppt_tools.PptToolError, "不是 png、jpg、webp"):
                    ppt_tools._task_image(ws, str(store / "notimage"))
                self.assertEqual(ppt_tools._task_image(ws, "素材/ok.png"), (folder / "素材" / "ok.png").resolve())
                copied = ppt_tools._task_image(ws, str(store / "a1b2c3d4e5f6"))
                self.assertEqual(copied.parent, (folder / "素材").resolve())
                self.assertTrue(copied.name.startswith("上传图片_") and copied.suffix == ".png")
                self.assertEqual(copied.read_bytes(), PNG)
            self.assertEqual((outside / "secret.png").read_bytes(), PNG, "外面的文件没被动过")


class UnboundCliTest(unittest.TestCase):
    def test_ut_tb_02_toolbox_cli_refuses_without_a_bound_lesson(self):
        with LessonSandbox() as box:
            for owner, task in (("", "lesson-a"), ("../x", "lesson-a"), (box.owner, ""), (box.owner, "a/b")):
                with self.subTest(owner=owner, task=task):
                    env = box.env("lesson-a")
                    env["BEIKE_OWNER_ID"], env["BEIKE_TASK_ID"] = owner, task
                    code, out = cli("toolbox_cli.py", ["words_add"], env, {"items": [{"hanzi": "苹果"}]})
                    self.assertEqual(code, 0)
                    self.assertEqual(out, {"ok": False, "error": "服务端没有绑定教师和任务。"})
            self.assertEqual(list(box.task_root.rglob("words.json")), [], "一个词也没写进去")


if __name__ == "__main__":
    unittest.main()
