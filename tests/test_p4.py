"""P4 editable files, current decision links and late-result protection."""
import sys
import tempfile
import unittest
from pathlib import Path

from docx import Document
from pptx import Presentation

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from task_runtime import TaskRuntime
from output_service import OutputService
from complete_media_job import save_media
from PIL import Image
import wave


# 开源版不带书库正文，思维链只带骨架（见 README）；要用到它们的用例在数据缺席时跳过。
import pathlib as _pl, unittest as _ut
_DATA = _pl.Path(__file__).resolve().parents[1] / "data"
_FULL = (_DATA / "chain/canonical/nested/G3.json").exists() and (_DATA / "kb/library/current.json").exists()
_need_full = _ut.skipUnless(_FULL, "开源版不带书库和全量思维链")


class ArtifactTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.rt = TaskRuntime(Path(self.temp.name) / "teacher" / "task")
        self.out = OutputService(self.rt)
        self.choice = self.rt.decide("G3", "G3.Q1.recall.cue", "（做法甲的原文）",
                                     "学生已学过相关语素", ["goals"], [], 0)
        self.decision_id = self.choice["decision_id"]

    @_need_full
    def test_editable_docx_pptx_game_and_stale_propagation(self):
        base = {"title": "你好", "goals": ["能问候同学"],
                "decision_ids": [self.decision_id]}
        lesson = self.rt.start_job("lesson_plan", base | {"steps": [{
            "phase": "问候练习", "minutes": 10, "teacher": "示范问候",
            "learners": "同桌练习"}]}, 1)
        slides = self.rt.start_job("ppt", base | {"slides": [{
            "title": "请开口", "bullets": ["你好！"]}]}, 2)
        game = self.rt.start_job("game", base | {"rules": ["轮流问候"],
                                             "prompts": ["向同桌说你好"]}, 3)
        doc_result = self.out.build(lesson["job_id"], 4)
        ppt_result = self.out.build(slides["job_id"], 5)
        game_result = self.out.build(game["job_id"], 6)
        self.assertEqual([doc_result["status"], ppt_result["status"], game_result["status"]],
                         ["completed"] * 3)
        doc = Document(doc_result["path"])
        text = "\n".join(p.text for p in doc.paragraphs)
        self.assertIn("示范问候", text)
        self.assertIn("（做法甲的原文）", text)
        prs = Presentation(ppt_result["path"])
        slide_text = "\n".join(shape.text for slide in prs.slides
                               for shape in slide.shapes if shape.has_text_frame)
        self.assertIn("你好！", slide_text)
        self.assertIn("（做法甲的原文）", slide_text)
        self.assertIn("轮流问候", Path(game_result["path"]).read_text())
        changed = self.rt.update_profile({"goals": ["能自我介绍"]}, 7)
        self.assertEqual(changed["affected"], [self.decision_id])
        self.assertEqual([x["status"] for x in self.rt.snapshot()["artifacts"]],
                         ["stale"] * 3)
        self.assertTrue(Path(doc_result["path"]).exists())  # old versions remain

    @_need_full
    def test_late_result_never_overwrites_newer_submission(self):
        base = {"title": "你好", "decision_ids": [self.decision_id]}
        old = self.rt.start_job("ppt", base | {"slides": [{"title": "旧版"}]}, 1)
        latest = self.rt.start_job("ppt", base | {"slides": [{"title": "新版"}]}, 2)
        newer = self.out.build(latest["job_id"], 3)
        discarded = self.out.build(old["job_id"], 4)
        self.assertEqual(newer["status"], "completed")
        self.assertEqual(discarded["status"], "discarded")
        self.assertEqual(len(list((self.rt.path.parent / "outputs/ppt").glob("*.pptx"))), 1)
        self.assertEqual(self.rt.snapshot()["artifacts"][0]["status"], "current")

    @_need_full
    def test_profile_change_discards_running_result(self):
        job = self.rt.start_job("lesson_plan", {"title": "原目标",
            "decision_ids": [self.decision_id]}, 1)
        self.rt.update_profile({"goals": ["新目标"]}, 2)
        result = self.out.build(job["job_id"], 3)
        self.assertEqual(result["status"], "discarded")
        self.assertEqual(self.rt.snapshot()["artifacts"], [])

    @_need_full
    def test_trusted_media_callback_and_late_result(self):
        scratch = Path(self.temp.name)
        picture = scratch / "test.png"
        Image.new("RGB", (16, 16), "white").save(picture)
        sound = scratch / "test.wav"
        with wave.open(str(sound), "wb") as stream:
            stream.setnchannels(1)
            stream.setsampwidth(2)
            stream.setframerate(16000)
            stream.writeframes(b"\x00\x00" * 160)
        image_job = self.rt.start_job("image", {"decision_ids": [self.decision_id]}, 1)
        audio_job = self.rt.start_job("audio", {"decision_ids": [self.decision_id]}, 2)
        self.assertEqual(save_media(self.rt, image_job["job_id"], picture, 3)["status"],
                         "completed")
        self.rt.update_profile({"goals": ["新目标"]}, 4)
        self.assertEqual(save_media(self.rt, audio_job["job_id"], sound, 5)["status"],
                         "discarded")
        self.assertEqual(self.rt.snapshot()["artifacts"][0]["status"], "stale")


if __name__ == "__main__":
    unittest.main()
