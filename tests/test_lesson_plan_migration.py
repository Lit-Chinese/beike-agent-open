"""Versioned fifteen-section lesson drafts from the legacy workspace."""
import sys
import tempfile
import unittest
import json
import os
from pathlib import Path
from unittest.mock import patch

from docx import Document

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from lesson_plan_workbench import SECTION_SPECS, lesson_versions, save_lesson
from chain_mcp import call_tool
from chain_step import ChainError
from task_runtime import RevisionConflict, TaskRuntime


class LessonPlanMigrationTest(unittest.TestCase):
    def test_named_edit_preserves_other_sections_and_restores_as_new_version(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime = TaskRuntime(Path(directory) / "teacher_a" / "task_a")
            first = save_lesson(runtime, {"title": "《你好》教案", "sections": {
                "learner_analysis": "学生已经学过拼音。",
                "objectives": "能够完成问候。",
                "teaching_steps": "导入 5 分钟：图片问候。"}}, 0)
            self.assertEqual(first["version"], 1)
            draft = lesson_versions(runtime)
            self.assertEqual(len(draft["section_specs"]), 15)
            self.assertEqual(draft["selected"]["sections"]["objectives"], "能够完成问候。")
            second = save_lesson(runtime, {"base_artifact_id": first["artifact_id"],
                "title": "《你好》教案", "sections": {"objectives": "能够互相问候并回应。"}}, 2)
            self.assertEqual(second["version"], 2)
            latest = lesson_versions(runtime)["selected"]
            self.assertEqual(latest["sections"]["learner_analysis"], "学生已经学过拼音。")
            self.assertEqual(latest["sections"]["teaching_steps"], "导入 5 分钟：图片问候。")
            self.assertEqual(latest["sections"]["objectives"], "能够互相问候并回应。")
            visible = "\n".join(p.text for p in Document(second["path"]).paragraphs)
            self.assertTrue(all(title in visible for _, title in SECTION_SPECS))
            self.assertIn("学生已经学过拼音。", visible)
            self.assertIn("能够互相问候并回应。", visible)
            self.assertIn("（本栏由教师课后填写）", visible)
            restored = save_lesson(runtime, {"base_artifact_id": first["artifact_id"],
                                             "mode": "restore"}, 4)
            self.assertEqual(restored["version"], 3)
            self.assertEqual(lesson_versions(runtime)["selected"]["sections"]["objectives"], "能够完成问候。")
            self.assertEqual(len(lesson_versions(runtime)["versions"]), 3)

    def test_reject_unknown_section_old_base_stale_revision_and_other_task(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            runtime = TaskRuntime(root / "teacher_a" / "task_a")
            other = TaskRuntime(root / "teacher_a" / "task_b")
            first = save_lesson(runtime, {"title": "版本检查", "sections": {"objectives": "目标一"}}, 0)
            with self.assertRaisesRegex(ValueError, "栏目编号"):
                save_lesson(runtime, {"base_artifact_id": first["artifact_id"], "title": "版本检查",
                                      "sections": {"unknown": "不能写"}}, 2)
            with self.assertRaises(RevisionConflict):
                save_lesson(runtime, {"base_artifact_id": first["artifact_id"], "title": "版本检查",
                                      "sections": {"objectives": "目标二"}}, 0)
            with self.assertRaisesRegex(ValueError, "不属于当前任务"):
                lesson_versions(other, first["artifact_id"])
            second = save_lesson(runtime, {"base_artifact_id": first["artifact_id"],
                                           "title": "版本检查", "sections": {"objectives": "目标二"}}, 2)
            with self.assertRaisesRegex(ValueError, "基准已变化"):
                save_lesson(runtime, {"base_artifact_id": first["artifact_id"],
                                      "title": "版本检查", "sections": {"objectives": "误覆盖"}}, 4)
            self.assertEqual(lesson_versions(runtime)["selected"]["id"], second["artifact_id"])

    def test_mcp_reads_named_sections_and_rejects_other_task(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            TaskRuntime(root / "teacher_a" / "task_a")
            env = {"BEIKE_OWNER_ID": "teacher_a", "BEIKE_TASK_ID": "task_a",
                   "BEIKE_TASK_ROOT": str(root)}
            with patch.dict(os.environ, env):
                with self.assertRaisesRegex(ChainError, "只允许读写"):
                    call_tool("lesson_plan_get", {"task_id": "task_b"})
                saved = json.loads(call_tool("lesson_plan_save", {"task_id": "task_a",
                    "expected_revision": 0, "title": "《你好》教案",
                    "sections": {"objectives": "会问候", "teaching_steps": "导入 5 分钟"}}))
                found = json.loads(call_tool("lesson_plan_get", {"task_id": "task_a",
                    "artifact_id": saved["artifact_id"], "section_keys": ["objectives"]}))
                self.assertEqual(found["selected"]["sections"], {"objectives": "会问候"})
                with self.assertRaisesRegex(ChainError, "栏目键无效"):
                    call_tool("lesson_plan_get", {"task_id": "task_a", "section_keys": ["bad_key"]})


if __name__ == "__main__":
    unittest.main()
