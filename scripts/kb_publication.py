"""Immutable evidence releases. Runtime reads only published JSONL and SQLite indexes."""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import tempfile
import uuid
from contextlib import closing
from pathlib import Path


def digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def _atomic_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent,
                                     delete=False) as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)
        stream.flush()
        os.fsync(stream.fileno())
        temporary = Path(stream.name)
    os.replace(temporary, path)


def publish_lesson(structured: Path, pdf: Path, corrected_json: Path,
                   out: Path, lesson_no: int) -> dict:
    """Publish every textual block of one lesson, retaining page and block identity.

    The structured source and corrected OCR are both inputs. Their hashes are
    pinned; source verification remains 'structured/corrected pair' until each
    printed page has been checked against the PDF image by a human.
    """
    source = json.loads(structured.read_text(encoding="utf-8"))
    lesson = next((item for item in source["lessons"]
                   if item["lesson_no"] == lesson_no), None)
    if lesson is None:
        raise ValueError(f"lesson {lesson_no} is absent")
    if not pdf.is_file() or not corrected_json.is_file():
        raise FileNotFoundError("PDF and corrected OCR JSON are both required")
    corrected = json.loads(corrected_json.read_text(encoding="utf-8"))
    if len(corrected) < max(lesson["source"]["pdf_pages"]):
        raise ValueError("corrected OCR does not cover the complete lesson")
    checked = set()
    for block in lesson["content_blocks"]:
        ident = block["block_id"]
        if ident in checked:
            raise ValueError(f"duplicate block: {ident}")
        checked.add(ident)
        pages = block["source"]["pdf_pages"]
        if len(pages) != 1 or pages[0] not in lesson["source"]["pdf_pages"]:
            raise ValueError(f"block {ident} has an invalid page")
    file_id = digest(pdf)
    source_hash = digest(structured)
    corrected_hash = digest(corrected_json)
    release_id = hashlib.sha256(
        f"v2|{file_id}|{source_hash}|{corrected_hash}|{lesson['lesson_id']}".encode()
    ).hexdigest()[:20]
    final = out / "releases" / release_id
    manifest = final / "manifest.json"
    if manifest.exists():
        known = json.loads(manifest.read_text(encoding="utf-8"))
        if digest(final / "evidence.jsonl") != known["evidence_sha256"]:
            raise ValueError("existing release was modified")
        _atomic_json(out / "current.json", {"release_id": release_id})
        return known
    root = out / "releases" / f".staging-{uuid.uuid4().hex}"
    root.mkdir(parents=True, exist_ok=False)
    counts = {"text": 0, "image": 0, "other": 0}
    page_set = set(lesson["source"]["pdf_pages"])
    seen_blocks = set()
    exact_count = 0
    corrected_blocks = {
        page: {block["block_id"]: block.get("block_content", "")
               for block in corrected[page - 1]["prunedResult"]["parsing_res_list"]}
        for page in page_set
    }
    with (root / "evidence.jsonl").open("wb") as stream, closing(sqlite3.connect(root / "index.sqlite3")) as db:
        db.execute("CREATE TABLE evidence (hit_id TEXT PRIMARY KEY, byte_offset INTEGER NOT NULL, "
                   "book TEXT NOT NULL, lesson_id TEXT NOT NULL, kind TEXT NOT NULL, "
                   "pdf_page INTEGER NOT NULL, book_page INTEGER)")
        db.execute("CREATE INDEX lesson_lookup ON evidence(lesson_id, pdf_page, byte_offset)")
        for block in lesson["content_blocks"]:
            block_id = block["block_id"]
            if block_id in seen_blocks:
                raise ValueError(f"duplicate block: {block_id}")
            seen_blocks.add(block_id)
            pages = block["source"]["pdf_pages"]
            if len(pages) != 1 or pages[0] not in page_set:
                raise ValueError(f"block {block_id} has an invalid page")
            pdf_page = pages[0]
            book_pages = block["source"].get("book_pages") or []
            book_page = book_pages[0] if book_pages else None
            text = block["source"].get("source_text") or ""
            exact = text in corrected_blocks[pdf_page].values()
            exact_count += bool(exact)
            kind = block["type"]
            counts["image" if kind == "image" else "text" if text.strip() else "other"] += 1
            hit_id = "kb_" + hashlib.sha256(
                f"{file_id}|{block_id}|{pdf_page}|{book_page}|{text}".encode()
            ).hexdigest()[:24]
            record = {"hit_id": hit_id, "book": source["book_title_zh"],
                      "edition": source.get("edition"), "author": "荣继华",
                      "file_id": file_id, "source_revision": release_id,
                      "lesson_id": lesson["lesson_id"], "lesson_no": lesson_no,
                      "block_id": block_id, "kind": kind, "pdf_page": pdf_page,
                      "book_page": book_page, "text": text,
                      "asset": block.get("asset"),
                      "source_verification": ("校正 JSON 同页逐字匹配；原件页图待核验"
                                              if exact else
                                              "结构化正文已锁定；校正 JSON 同页未逐字匹配，原件页图待核验")}
            offset = stream.tell()
            stream.write((json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n").encode())
            db.execute("INSERT INTO evidence VALUES (?,?,?,?,?,?,?)",
                       (hit_id, offset, record["book"], lesson["lesson_id"],
                        kind, pdf_page, book_page))
        db.commit()
    if not counts["text"]:
        raise ValueError("lesson contains no textual blocks")
    details = {"release_id": release_id, "lesson_id": lesson["lesson_id"],
               "lesson_no": lesson_no, "title": lesson["title_zh"],
               "pdf_pages": lesson["source"]["pdf_pages"],
               "book_pages": lesson["source"]["book_pages"],
               "block_counts": counts, "pdf_sha256": file_id,
               "corrected_exact_blocks": exact_count,
               "structured_sha256": source_hash, "corrected_sha256": corrected_hash,
               "evidence_sha256": digest(root / "evidence.jsonl"),
               "verification": "原件页图待逐页人工核验；未逐字匹配的块需人工复核"}
    _atomic_json(root / "manifest.json", details)
    os.replace(root, final)
    _atomic_json(out / "current.json", {"release_id": release_id})
    return details


class PublicationStore:
    def __init__(self, root: Path):
        self.root = Path(root)

    def releases(self) -> list[Path]:
        pointer = self.root / "current.json"
        if not pointer.exists():
            return []
        current = json.loads(pointer.read_text(encoding="utf-8"))["release_id"]
        paths = sorted((self.root / "releases").glob("*/manifest.json"))
        return [self.root / "releases" / current] + [p.parent for p in paths if p.parent.name != current]

    def get(self, hit_id: str) -> dict | None:
        for release in self.releases():
            uri = f"file:{(release / 'index.sqlite3').resolve()}?mode=ro"
            with closing(sqlite3.connect(uri, uri=True)) as db:
                row = db.execute("SELECT byte_offset FROM evidence WHERE hit_id=?", (hit_id,)).fetchone()
            if row:
                with (release / "evidence.jsonl").open("rb") as stream:
                    stream.seek(row[0])
                    record = json.loads(stream.readline())
                if record["hit_id"] != hit_id:
                    raise ValueError("evidence index points to a different record")
                return record
        return None

    def lesson(self, lesson_id: str) -> list[dict]:
        releases = self.releases()
        if not releases:
            return []
        release = releases[0]
        uri = f"file:{(release / 'index.sqlite3').resolve()}?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as db:
            ids = [row[0] for row in db.execute(
                "SELECT hit_id FROM evidence WHERE lesson_id=? ORDER BY pdf_page, byte_offset",
                (lesson_id,))]
        return [self.get(hit_id) for hit_id in ids]

    def page(self, book: str, book_page: int) -> list[dict]:
        releases = self.releases()
        if not releases:
            return []
        release = releases[0]
        uri = f"file:{(release / 'index.sqlite3').resolve()}?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as db:
            ids = [row[0] for row in db.execute(
                "SELECT hit_id FROM evidence WHERE book=? AND book_page=? ORDER BY byte_offset",
                (book, book_page))]
        return [self.get(hit_id) for hit_id in ids]
