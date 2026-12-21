"""PPT approval gate, exact page edits, history and task isolation."""
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from ppt_workbench import confirm_outline, ppt_versions, save_deck, save_outline
from task_runtime import RevisionConflict, TaskRuntime


class PptWorkbenchTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.runtime = TaskRuntime(Path(self.temp.name) / "teacher_a" / "task_a")
        self.other = TaskRuntime(Path(self.temp.name) / "teacher_b" / "task_b")
        self.contract = {"title": "《你好》课件", "theme_id": "daishan", "slides": [
            {"page_type": "cover", "title": "你好", "objective": "认识问候语", "bullets": ["你好！"], "teacher_note": "先观察学生反应"},
            {"page_type": "role_play", "title": "两人对话", "objective": "能互相问候", "bullets": ["A：你好", "B：你好"], "teacher_note": "两人一组"},
        ]}

    def test_confirmation_and_exact_page_versioning(self):
        saved = save_outline(self.runtime, self.contract, 0)
        with self.assertRaisesRegex(ValueError, "先确认"):
            save_deck(self.runtime, {"mode": "generate", "outline_id": saved["outline_id"], "sha256": saved["sha256"]}, 1)
        with self.assertRaisesRegex(ValueError, "已变化"):
            confirm_outline(self.runtime, {"outline_id": saved["outline_id"], "sha256": "0" * 64}, 1)
        confirmed = confirm_outline(self.runtime, {"outline_id": saved["outline_id"], "sha256": saved["sha256"]}, 1)
        self.assertEqual(confirmed["status"], "confirmed")
        first = save_deck(self.runtime, {"mode": "generate", "outline_id": saved["outline_id"], "sha256": saved["sha256"]}, 2)
        with self.assertRaisesRegex(ValueError, "已生成课件"):
            save_deck(self.runtime, {"mode": "generate", "outline_id": saved["outline_id"], "sha256": saved["sha256"],
                                     "base_artifact_id": first["artifact_id"]}, 4)
        from pptx import Presentation
        prs = Presentation(first["path"])
        self.assertEqual(len(prs.slides), 2)
        self.assertIn("两人对话", " ".join(shape.text for shape in prs.slides[1].shapes if shape.has_text_frame))
        self.assertIn("两人一组", prs.slides[1].notes_slide.notes_text_frame.text)
        edited = save_deck(self.runtime, {"mode": "edit", "base_artifact_id": first["artifact_id"],
                                          "slides": {"2": {"title": "三人对话", "bullets": ["轮流问候"]}}}, 4)
        self.assertEqual(edited["version"], 2)
        latest = ppt_versions(self.runtime)["selected"]["payload"]
        self.assertEqual(latest["slides"][0], self.contract["slides"][0])
        self.assertEqual(latest["slides"][1]["teacher_note"], "两人一组")
        self.assertEqual(latest["slides"][1]["title"], "三人对话")
        with self.assertRaisesRegex(ValueError, "只能编辑当前"):
            save_deck(self.runtime, {"mode": "edit", "base_artifact_id": first["artifact_id"], "slides": {"1": {"title": "过时"}}}, 6)
        restored = save_deck(self.runtime, {"mode": "restore", "base_artifact_id": first["artifact_id"]}, 6)
        self.assertEqual(restored["version"], 3)
        self.assertEqual(ppt_versions(self.runtime)["selected"]["payload"]["slides"][1]["title"], "两人对话")
        self.assertEqual(ppt_versions(self.runtime, first["artifact_id"])["selected"]["version"], 1)
        with self.assertRaisesRegex(ValueError, "不属于当前任务"):
            ppt_versions(self.other, first["artifact_id"])

    def test_changed_outline_requires_new_confirmation_and_rejects_bad_inputs(self):
        first = save_outline(self.runtime, self.contract, 0)
        confirm_outline(self.runtime, {"outline_id": first["outline_id"], "sha256": first["sha256"]}, 1)
        changed = {**self.contract, "slides": [*self.contract["slides"],
            {"page_type": "summary", "title": "回顾", "bullets": ["会说你好"]}]}
        second = save_outline(self.runtime, {**changed, "base_outline_id": first["outline_id"]}, 2)
        with self.assertRaisesRegex(ValueError, "先确认"):
            save_deck(self.runtime, {"mode": "generate", "outline_id": first["outline_id"], "sha256": first["sha256"]}, 3)
        with self.assertRaises(RevisionConflict):
            confirm_outline(self.runtime, {"outline_id": second["outline_id"], "sha256": second["sha256"]}, 2)
        with self.assertRaisesRegex(ValueError, "页型"):
            save_outline(self.runtime, {**self.contract, "base_outline_id": second["outline_id"],
                                        "slides": [{"page_type": "invented", "title": "错误"}]}, 3)

    def test_mcp_cannot_confirm_for_teacher_or_cross_task(self):
        import json
        from chain_mcp import TOOLS, call_tool
        self.assertNotIn("ppt_outline_confirm", [tool["name"] for tool in TOOLS])
        env = {"BEIKE_OWNER_ID": "teacher_a", "BEIKE_TASK_ID": "task_a",
               "BEIKE_TASK_ROOT": self.temp.name}
        with patch.dict("os.environ", env):
            with self.assertRaisesRegex(Exception, "已绑定"):
                call_tool("ppt_get", {"task_id": "task_b"})
            saved = json.loads(call_tool("ppt_outline_save", {"task_id": "task_a",
                "expected_revision": 0, **self.contract}))
            self.assertEqual(saved["status"], "awaiting_confirmation")
            result = json.loads(call_tool("ppt_get", {"task_id": "task_a"}))
            self.assertEqual(result["current_outline"]["contract"]["slides"], [])
            detail = json.loads(call_tool("ppt_get", {"task_id": "task_a", "outline_page_numbers": [2]}))
            self.assertEqual(detail["current_outline"]["contract"]["slides"][0]["title"], "两人对话")
            with self.assertRaisesRegex(ValueError, "先确认"):
                call_tool("ppt_deck_save", {"task_id": "task_a", "expected_revision": 1,
                    "mode": "generate", "outline_id": saved["outline_id"], "sha256": saved["sha256"]})


if __name__ == "__main__":
    unittest.main()
