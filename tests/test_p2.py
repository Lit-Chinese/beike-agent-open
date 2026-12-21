"""P2: immutable publication, exact lookups, strict remote mapping and errors."""
import io
import json
import socket
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from kb_publication import PublicationStore, publish_lesson
from kb_weknora import KBAuthError, KBTimeout, WeKnoraSearch
from kb_exact import lesson, level


class PublicationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.pdf = self.root / "source.pdf"
        self.pdf.write_bytes(b"controlled sample")
        self.ocr = self.root / "corrected.json"
        self.ocr.write_text(json.dumps([{"prunedResult": {"parsing_res_list": [
            {"block_id": 1, "block_content": "你好"}]}}]), encoding="utf-8")
        self.source = self.root / "structured.json"
        self.write_source("你好")

    def write_source(self, text):
        self.source.write_text(json.dumps({"book_title_zh": "测试教材", "edition": "二版",
            "lessons": [{"lesson_no": 1, "lesson_id": "test_l001", "title_zh": "你好",
                         "source": {"pdf_pages": [1], "book_pages": [1]},
                         "content_blocks": [{"block_id": "test_p001_b001", "type": "paragraph",
                             "source": {"pdf_pages": [1], "book_pages": [1],
                                        "source_text": text}}]}]}, ensure_ascii=False), encoding="utf-8")

    def test_complete_release_stable_id_and_old_get(self):
        first = publish_lesson(self.source, self.pdf, self.ocr, self.root / "kb", 1)
        store = PublicationStore(self.root / "kb")
        row = lesson(self.root / "kb", "test_l001")["blocks"][0]
        self.assertEqual(row["text"], "你好")
        self.assertEqual(row["pdf_page"], 1)
        self.assertEqual(row["book_page"], 1)
        self.assertEqual(first["corrected_exact_blocks"], 1)
        same = publish_lesson(self.source, self.pdf, self.ocr, self.root / "kb", 1)
        self.assertEqual(same["release_id"], first["release_id"])
        self.write_source("您好")
        second = publish_lesson(self.source, self.pdf, self.ocr, self.root / "kb", 1)
        self.assertNotEqual(second["release_id"], first["release_id"])
        self.assertEqual(second["corrected_exact_blocks"], 0)
        self.assertEqual(store.get(row["hit_id"])["text"], "你好")
        self.assertEqual(lesson(self.root / "kb", "test_l001")["blocks"][0]["text"], "您好")
        self.assertFalse(lesson(self.root / "kb", "absent")["found"])

    def test_missing_and_duplicate_blocks_rejected(self):
        with self.assertRaises(FileNotFoundError):
            publish_lesson(self.source, self.root / "missing.pdf", self.ocr,
                           self.root / "kb", 1)
        data = json.loads(self.source.read_text())
        data["lessons"][0]["content_blocks"] *= 2
        self.source.write_text(json.dumps(data, ensure_ascii=False))
        with self.assertRaisesRegex(ValueError, "duplicate block"):
            publish_lesson(self.source, self.pdf, self.ocr, self.root / "kb", 1)

    def test_exact_hsk_query(self):
        matches = level("爱", "word")
        self.assertTrue(any(row["level"] == "1" and row["pdf_page"] == 42
                            for row in matches))
        self.assertEqual(level("不存在的词项xyz", "word"), [])
        self.assertTrue(level("能愿动词：会、能", "grammar"))

    def test_exact_hsk_query_reads_variant_forms(self):
        """防这种情况：词表写成“哥哥｜哥”“有（一）点儿”的，助理查等级一律回“没有”，一级词被当成超纲。"""
        for term, want in [("哥哥", "1"), ("哥", "1"), ("姐姐", "1"), ("爸爸", "1"), ("妈妈", "1"),
                           ("有点儿", "2"), ("有一点儿", "2"), ("第二", "1"), ("那时", "2")]:
            self.assertIn(want, [row["level"] for row in level(term, "word")], term)
        self.assertEqual(level("哥姐", "word"), [])


class RemoteTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "map.jsonl").write_text(json.dumps({
            "knowledge_id": "doc", "chunk_id": "chunk", "hit_id": "kb_1",
            "source_revision": "v1"}) + "\n")
        self.client = WeKnoraSearch("http://127.0.0.1:8080/api/v1", "secret", ["base"],
                                    self.root / "map.jsonl")

    def test_mapped_only_and_no_padding(self):
        class Response(io.BytesIO):
            def __enter__(self): return self
            def __exit__(self, *_): self.close()
        payload = {"success": True, "data": [
            {"knowledge_id": "doc", "id": "chunk", "content": "model summary"},
            {"knowledge_id": "doc", "id": "unmapped", "content": "fabricated"}]}
        with patch("urllib.request.urlopen", return_value=Response(json.dumps(payload).encode())):
            self.assertEqual(self.client.search_ids("你好", 5), ["kb_1"])
        with patch("urllib.request.urlopen", return_value=Response(b'{"success":true,"data":[]}')):
            self.assertEqual(self.client.search_ids("absent", 5), [])

    def test_auth_and_timeout_are_not_empty_results(self):
        error = urllib.error.HTTPError(self.client.url, 403, "forbidden", {}, None)
        self.addCleanup(error.close)
        with patch("urllib.request.urlopen", side_effect=error):
            with self.assertRaises(KBAuthError):
                self.client.search_ids("q", 5)
        with patch("urllib.request.urlopen", side_effect=socket.timeout()):
            with self.assertRaises(KBTimeout):
                self.client.search_ids("q", 5)


if __name__ == "__main__":
    unittest.main()
