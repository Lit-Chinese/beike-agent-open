"""P0/P1 回归：结构负例、来源核对、任务边界、分层读取。"""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import chain_mcp as mcp
import chain_step as chain
import kb_retriever as kb
import validate_nested as validator


# 开源版不带书库正文，思维链只带骨架（见 README）；要用到它们的用例在数据缺席时跳过。
import pathlib as _pl, unittest as _ut
_DATA = _pl.Path(__file__).resolve().parents[1] / "data"
_FULL = (_DATA / "chain/canonical/nested/G3.json").exists() and (_DATA / "kb/library/current.json").exists()
_need_full = _ut.skipUnless(_FULL, "开源版不带书库和全量思维链")


class ValidatorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.nested = Path(self.temp.name)
        for source in validator.NESTED.glob("*.json"):
            shutil.copy2(source, self.nested / source.name)
        self.original = validator.NESTED
        validator.NESTED = self.nested
        self.addCleanup(setattr, validator, "NESTED", self.original)

    def check(self):
        with contextlib.redirect_stdout(io.StringIO()):
            return validator.main()

    def cli_status(self):
        return subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "validate_nested.py"),
             "--nested-dir", str(self.nested)],
            capture_output=True, text=True, check=False).returncode

    @_need_full
    def test_valid_map(self):
        self.assertEqual(self.check(), [])
        self.assertEqual(self.cli_status(), 0)

    @_need_full
    def test_missing_node_fails(self):
        (self.nested / "G3.json").unlink()
        self.assertIn("缺少节点文件", " ".join(self.check()))
        self.assertNotEqual(self.cli_status(), 0)

    @_need_full
    def test_invalid_parent_self_loop_and_level_fail(self):
        path = self.nested / "G3.json"
        doc = json.loads(path.read_text())
        child = next(q for q in doc["sub_questions"] if q.get("parent_q"))
        child["parent_q"] = "G3.no-such-question"
        path.write_text(json.dumps(doc, ensure_ascii=False))
        self.assertIn("父问题", " ".join(self.check()))
        self.assertNotEqual(self.cli_status(), 0)
        child["parent_q"] = child["q_id"]
        path.write_text(json.dumps(doc, ensure_ascii=False))
        self.assertIn("自环", " ".join(self.check()))
        self.assertNotEqual(self.cli_status(), 0)
        child["parent_q"] = doc["questions"][0]["q_id"]
        child["level"] = 5
        path.write_text(json.dumps(doc, ensure_ascii=False))
        self.assertIn("层级", " ".join(self.check()))
        self.assertNotEqual(self.cli_status(), 0)
        child["level"] = 3
        doc["questions"][0]["level"] = 3
        path.write_text(json.dumps(doc, ensure_ascii=False))
        self.assertIn("主问题", " ".join(self.check()))


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def call(self, task_id, name, **arguments):
        with patch.dict(os.environ, {
            "BEIKE_OWNER_ID": "teacher_a", "BEIKE_TASK_ID": task_id,
            "BEIKE_TASK_ROOT": str(self.root),
        }):
            return mcp.call_tool(name, {"task_id": task_id, **arguments})

    @_need_full
    def test_citation_requires_same_book_page_and_text(self):
        passage = next(p for p in kb.ChainEvidenceStore().passages
                       if p.book and p.page is not None and p.quote)
        exact = {"book": passage.book, "page": passage.page, "quote": passage.quote}
        self.assertEqual(kb.verify(exact), "verbatim")
        self.assertNotEqual(kb.verify(exact | {"book": "错误书名"}), "verbatim")
        self.assertNotEqual(kb.verify(exact | {"page": passage.page + 10000}), "verbatim")
        self.assertIn("原件未核验", passage.cite()["source_verification"])
        self.assertEqual(passage.cite()["hit_id"], passage.hit_id)
        self.call("one", "chain_lookup", topic="出处", finding="待核",
                  sources=[exact | {"book": "错误书名"}])
        saved = json.loads((self.root / "teacher_a" / "one" / "trace" / "trace.json").read_text())
        self.assertEqual(saved[0]["sources"][0]["verified"], "unknown")
        self.assertIn("待查", saved[0]["sources"][0]["source_verification"])

    @_need_full
    def test_task_isolation_read_link_and_recovery(self):
        self.call("one", "chain_note", items=["40 分钟"], topic="课时")
        self.call("two", "chain_note", items=["30 分钟"], topic="课时")
        with patch.dict(os.environ, {"BEIKE_OWNER_ID": "teacher_b",
                                      "BEIKE_TASK_ID": "one",
                                      "BEIKE_TASK_ROOT": str(self.root)}):
            mcp.call_tool("chain_note", {"task_id": "one", "items": ["另一个账号"],
                                         "topic": "课时"})
        one = self.root / "teacher_a" / "one" / "trace" / "trace.json"
        two = self.root / "teacher_a" / "two" / "trace" / "trace.json"
        self.assertEqual(json.loads(one.read_text())[0]["items"], ["40 分钟"])
        self.assertEqual(json.loads(two.read_text())[0]["items"], ["30 分钟"])
        other = self.root / "teacher_b" / "one" / "trace" / "trace.json"
        self.assertEqual(json.loads(other.read_text())[0]["items"], ["另一个账号"])
        with patch.dict(os.environ, {"BEIKE_OWNER_ID": "teacher_a",
                                  "BEIKE_TASK_ID": "one", "BEIKE_TASK_ROOT": str(self.root)}):
            with self.assertRaises(chain.ChainError):
                mcp.call_tool("chain_note", {"task_id": "two", "items": ["越界"]})
        self.assertEqual(len(json.loads(two.read_text())), 1)
        passage = next(p for p in kb.ChainEvidenceStore().passages if p.quote)
        with self.assertRaisesRegex(chain.ChainError, "未在本任务实际读取"):
            self.call("one", "chain_lookup", topic="依据", finding="已看", cite=[passage.hit_id])
        self.call("one", "kb_search", query=passage.quote, k=5)
        # 搜索结果不保证指定的段落排第一，只用确实返回给本任务的编号。
        reads = [json.loads(line) for line in
                 (one.parent / "reads.jsonl").read_text().splitlines()]
        hit_id = reads[-1]["hit_ids"][0]
        self.assertTrue(reads[-1]["source_revisions"][hit_id])
        with chain.task_scope(self.root / "teacher_a" / "one"):
            self.assertIsNone(chain.find_read(hit_id, "wrong-revision"))
        self.call("one", "chain_lookup", topic="依据", finding="已看", cite=[hit_id])
        saved = json.loads(one.read_text())[-1]["sources"][0]
        self.assertEqual(saved["hit_id"], hit_id)
        self.assertEqual(saved["read_id"], reads[-1]["read_id"])
        self.assertTrue(saved["source_revision"])
        with chain.task_scope(self.root / "teacher_a" / "one"):
            self.assertEqual(len(chain.load_trace()), 2)
        self.call("one", "chain_render", reset=True)
        self.assertEqual(json.loads(one.read_text()), [])
        archived = list((one.parent / "history").glob("trace-*.json"))
        self.assertEqual(len(archived), 1)
        self.assertEqual(len(json.loads(archived[0].read_text())), 2)

    @_need_full
    def test_layers_unknown_and_precise_option(self):
        task_dir = self.root / "teacher_a" / "one"
        task_dir.mkdir(parents=True)
        (task_dir / "profile.json").write_text('{"duration_min": 30}', encoding="utf-8")
        known = json.loads(self.call("one", "chain_open", node="G6", q="G6.Q1",
                                     option_page=5))
        unknown = json.loads(self.call("two", "chain_open", node="G6", q="G6.Q1",
                                       option_page=5))
        opened = json.loads(self.call("one", "chain_open", node="G3", page_size=1))
        self.assertEqual(opened["question_pagination"]["total"], 13)
        self.assertTrue(opened["question_pagination"]["has_more"])
        self.assertIn("if_none_fit", opened["decisions"][0])
        qid = next(q["q_id"] for q in opened["question_index"] if q["level"] == 5)
        detail = json.loads(self.call("one", "chain_open", node="G3", q=qid))
        self.assertEqual(detail["decisions"][0]["level"], 5)
        self.assertIn("parent_q", detail["decisions"][0])
        map_g3 = json.loads((chain.NESTED / "G3.json").read_text())
        for original in map_g3["questions"] + map_g3["sub_questions"]:
            labels = []
            for page in range(1, len(original.get("options", [])) + 1):
                part = json.loads(self.call("one", "chain_open", node="G3",
                                            q=original["q_id"], option_page=page))
                labels.extend(option["label"] for option in part["decisions"][0]["options"])
            self.assertEqual(labels, [option["label"] for option in original.get("options", [])])
        direct = json.loads(self.call("one", "chain_open", node="G4", q="G4.Q.hanzi"))
        self.assertEqual([step["level"] for step in
                          direct["decisions"][0]["if_none_fit"]["ladder"]], ["G4"])
        self.assertIsNone(chain.lookup_option("DC8", "DC8.Q2", "面谈"))
        self.assertEqual(len(chain.lookup_option("DC8", "DC8.Q1.f13", "面谈").get("contributed_by", [])), 0)
        self.assertEqual(len(chain.lookup_option("DC8", "DC8.Q.evidence.channel", "面谈").get("contributed_by", [])), 1)
        with self.assertRaises(chain.ChainError):
            self.call("one", "chain_settle", topic="取证", finding="适用", not_chosen="问卷", why_not="人少，面谈更准",
                      node="DC8", chose="面谈")
        self.call("one", "chain_settle", topic="取证", finding="适用", not_chosen="问卷", why_not="人少，面谈更准",
                  node="DC8", q="DC8.Q.evidence.channel", chose="面谈")
        trace = json.loads((self.root / "teacher_a" / "one" / "trace" / "trace.json").read_text())
        self.assertEqual(trace[-1]["q"], "DC8.Q.evidence.channel")
        self.assertEqual(len(trace[-1]["sources"]), 1)


if __name__ == "__main__":
    unittest.main()
