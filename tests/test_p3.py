"""P3 scenarios: backtrack, provisional proposal, teacher question/veto and revisions."""
import sys
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from task_runtime import TaskRuntime, RevisionConflict
from chain_step import ChainError
import chain_mcp


# 开源版不带书库正文，思维链只带骨架（见 README）；要用到它们的用例在数据缺席时跳过。
import pathlib as _pl, unittest as _ut
_DATA = _pl.Path(__file__).resolve().parents[1] / "data"
_FULL = (_DATA / "chain/canonical/nested/G3.json").exists() and (_DATA / "kb/library/current.json").exists()
_need_full = _ut.skipUnless(_FULL, "开源版不带书库和全量思维链")


class RuntimeScenarios(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.rt = TaskRuntime(Path(self.temp.name) / "teacher" / "lesson")

    @_need_full
    def test_leaf_backtrack_proposal_and_veto(self):
        self.rt.update_profile({"room": "固定桌椅", "duration_min": 40}, 0)
        first = self.rt.decide("G3", "G3.Q1.recall.cue", "（做法甲的原文）",
                               "先用语素提示", ["room"], [], 1)
        back = self.rt.backtrack(first["decision_id"], "此班不适合这个提示", 2)
        self.assertEqual(back["to"]["level"], "G3.Q1.recall.type")
        self.assertEqual(back["retained_facts"]["room"], "固定桌椅")
        proposal = self.rt.propose("G3", "G3.Q1.recall.type", "同桌口头线索卡",
                                   "原候选不适合；维持旧知唤回目的", [], 3)
        self.assertEqual(proposal["status"], "provisional")
        self.rt.veto(proposal["decision_id"], "不要线索卡", 4)
        with self.assertRaisesRegex(ChainError, "教师已否决"):
            self.rt.propose("G3", "G3.Q1.recall.type", "同桌口头线索卡",
                            "重试", [], 5)
        self.assertEqual(self.rt.snapshot()["revision"], 5)

    @_need_full
    def test_ask_answer_and_goal_change_propagate(self):
        first = self.rt.decide("G3", "G3.Q1.recall.cue", "（做法甲的原文）",
                               "已有线索", ["duration_min", "goals"], [], 0)
        question = self.rt.ask("还有几分钟？", [first["decision_id"]], 1)
        self.assertEqual(self.rt.snapshot()["decisions"][0]["status"], "paused")
        reply = self.rt.answer(question["question_id"], "只剩 20 分钟", 2)
        self.assertEqual(reply["status"], "needs_review")
        changed = self.rt.update_profile({"duration_min": 20, "goals": ["能询价"]}, 3)
        self.assertEqual(changed["affected"], [])  # already awaiting review
        newer = self.rt.decide("G3", "G3.Q1.recall.cue", "（做法乙的原文）",
                               "按新目标调整", ["goals"], [], 4)
        self.assertEqual(newer["replaces"], [first["decision_id"]])
        with self.assertRaises(RevisionConflict):
            self.rt.update_profile({"duration_min": 30}, 4)
        self.assertEqual(self.rt.snapshot()["revision"], 5)

    @_need_full
    def test_hard_unmet_rejected_without_revision(self):
        self.rt.update_profile({"guards": {"scope_load": "unmet"}}, 0)
        # A bad label never gets silently treated as a novel candidate.
        with self.assertRaises(ChainError):
            self.rt.decide("G3", "G3.Q1", "不存在", "理由", [], [], 1)
        self.assertEqual(self.rt.snapshot()["revision"], 1)

    @_need_full
    def test_multi_axis_goes_to_node_and_proposal_requires_review(self):
        # 跑这条要有全量思维链，把这里换成 G4.Q.hanzi 下任一做法的原文
        chosen = self.rt.decide("G4", "G4.Q.hanzi", "（某一条做法的原文）",
                                "规范示范", [], [], 0)
        back = self.rt.backtrack(chosen["decision_id"], "此法不适合", 1)
        self.assertEqual(back["to"]["level"], "G4")
        proposed = self.rt.propose("G4", "G4.Q.hanzi", "分组观察字形卡",
                                   "受节点目的约束的临时补充", [], 2)
        self.assertEqual(proposed["status"], "provisional")
        accepted = self.rt.confirm_proposal(proposed["decision_id"],
                                             "确保汉字结构目标与时间可控", 3)
        self.assertEqual(accepted["status"], "current")

    @_need_full
    def test_mcp_question_uses_trusted_teacher_inbox(self):
        root = Path(self.temp.name) / "mcp"
        inbox = Path(self.temp.name) / "host-inbox"
        env = {"BEIKE_OWNER_ID": "teacher_a", "BEIKE_TASK_ID": "task_a",
               "BEIKE_TASK_ROOT": str(root), "BEIKE_TEACHER_EVENT_ROOT": str(inbox)}
        def call(name, **args):
            return json.loads(chain_mcp.call_tool(name, {"task_id": "task_a", **args}))
        with patch.dict(os.environ, env):
            self.assertEqual(call("chain_state")["revision"], 0)
            decided = call("chain_decide", node="G3", q="G3.Q1.recall.cue",
                           label="（做法甲的原文）", reason="已有基础", depends=[],
                           expected_revision=0)
            asked = call("chain_ask", items=["还剩几分钟？"],
                         affects=[decided["decision_id"]], expected_revision=1)
            with self.assertRaisesRegex(ChainError, "尚未收到"):
                call("chain_answer", question_id=asked["question_id"],
                     expected_revision=2)
            destination = inbox / "teacher_a" / "task_a"
            destination.mkdir(parents=True)
            (destination / f"chain_answer-{asked['question_id']}.json").write_text(
                json.dumps({"answer": "20 分钟"}, ensure_ascii=False))
            reply = call("chain_answer", question_id=asked["question_id"],
                         expected_revision=2)
            self.assertEqual(reply["status"], "needs_review")
            self.assertEqual(call("chain_state")["questions"][0]["answer"], "20 分钟")


if __name__ == "__main__":
    unittest.main()
