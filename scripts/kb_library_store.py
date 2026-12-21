"""书库（A、B 两库 133 份）的只读查询：书架、目录、按页读、按课次读、关键词检索。

产物由 kb_library.py 离线生成（data/kb/library/<版本>/library.sqlite3），这里只读不写。
每段原话都带书名、印刷页、所在标题和身份标签（如【教材原文】【编者荣继华这么安排】【崔永华主张】）；
身份标签来自材料清单，让模型每次都知道手里这段是什么性质。选不选、怎么用，仍是模型的判断。
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
from contextlib import closing
from pathlib import Path

DEFAULT_ROOT = Path(__file__).resolve().parents[1] / "data/kb"
CJK = "一-鿿㐀-䶿"
VERIFICATION = "人工校正版正文；原件页图未逐页核验"


def query_tokens(text: str, limit: int = 40) -> list[str]:
    """和入库时同一种切法：中文相邻两字，英文拼音按词。去重，保序。"""
    tokens = []
    for run in re.findall(f"[{CJK}]+|[A-Za-z0-9À-ɏ]+", text or ""):
        if re.match(f"[{CJK}]", run):
            tokens += [run] if len(run) == 1 else [run[i:i + 2] for i in range(len(run) - 1)]
        else:
            tokens.append(run.lower())
    return list(dict.fromkeys(tokens))[:limit]


def squash(text: str) -> str:
    return re.sub(r"[\s（）()《》：:·・\-—_，,.。]|第[一二三]版|修订版", "", text or "").lower()


def title_key(text: str) -> str:
    """比书名用：去掉括号里的编者、版次这些，再去标点空白。"""
    return squash(re.sub(r"（[^）]*）|\([^)]*\)", "", text or ""))


LESSON_PLAN = re.compile(r"初级综合\s*[（(]?\s*(Ⅰ|Ⅱ|II|I|1|2)\s*[）)]?\s*》?\s*第\s*(\d+)\s*课\s*教案")


class Library:
    def __init__(self, root: Path | None = None):
        self.root = Path(root or os.environ.get("BEIKE_KB_ROOT") or DEFAULT_ROOT)
        pointer = self.root / "library" / "current.json"
        self.version = json.loads(pointer.read_text(encoding="utf-8"))["version"] if pointer.exists() else None
        self.path = self.root / "library" / self.version / "library.sqlite3" if self.version else None
        self._books = None

    @property
    def available(self) -> bool:
        return bool(self.path and self.path.exists())

    def _db(self):
        return closing(sqlite3.connect(f"file:{self.path}?mode=ro", uri=True))

    # ── 书 ──────────────────────────────────────────────────
    def books(self) -> list[dict]:
        if self._books is None:
            with self._db() as db:
                db.row_factory = sqlite3.Row
                self._books = [dict(r) for r in db.execute(
                    "SELECT book_id, title, series, class_label, epistemic, label, author, library, pages, "
                    "lesson_book, lesson_no, meta FROM books ORDER BY class_label, title")]
            for b in self._books:
                meta = json.loads(b.pop("meta") or "{}")
                b["pdf_sha256"] = (meta.get("files") or {}).get("pdf_sha256")
                b["verification"] = meta.get("verification") or VERIFICATION   # 补录的书各自写明校到什么程度
                b["excerpt"] = meta.get("excerpt")                             # 只有节选的书：手里有哪几页
        return self._books

    def book(self, ref: str) -> dict | None:
        """按编号或书名找书。
        配套教案按“第几册、第几课”精确对（“初级综合Ⅰ 第26课 教案”只会对到 I 册第 26 课那份）；
        其余先看书名包含（取最短的，免得“初级综合 I”撞上分课教案），再看去掉编者括号后开头最像的那本。"""
        books = self.books()
        exact = next((b for b in books if b["book_id"] == ref), None)
        if exact or not ref:
            return exact
        m = LESSON_PLAN.search((ref or "").replace("·", " "))
        if m:
            series = "dc_ec1" if m.group(1) in ("Ⅰ", "I", "1") else "dc_ec2"
            return next((b for b in books if b["lesson_book"] == series and b["lesson_no"] == int(m.group(2))), None)
        key, loose = squash(ref), title_key(ref)
        names = lambda b: [n for n in (squash(b["title"]), squash(b["series"] or ""), title_key(b["title"]),
                                       title_key(b["series"] or "")) if n]
        whole = [b for b in books if not b["lesson_book"]]
        hits = [b for b in whole if any(key in n or (loose and loose in n) for n in names(b))]
        if hits:
            return min(hits, key=lambda b: len(b["title"]))
        # 书库的书名是地图全称的一部分（“综合课教学方法与技巧”在“国际汉语教学·综合课教学方法与技巧”里）：取最具体的
        inside = [(max(len(n) for n in names(b) if len(n) >= 6 and n in key + loose), b)
                  for b in whole if any(len(n) >= 6 and n in key + loose for n in names(b))]
        if inside:
            return max(inside, key=lambda x: x[0])[1]
        # 再不行，比开头，至少 8 个字相同（“国际汉语教学”这种丛书名的 6 个字不算）
        best = max(((max(len(os.path.commonprefix([loose, n])) for n in names(b)), b) for b in whole),
                   key=lambda x: x[0], default=(0, None))
        return best[1] if best[0] >= 8 else None

    def label_for(self, title: str) -> str | None:
        """地图引文只记了书名，按书名借书库里同一本书的身份标签；对不上就不标。"""
        book = self.book(title) if title else None
        return book["label"] if book else None

    # ── 段 ──────────────────────────────────────────────────
    def _rows(self, sql: str, args: tuple) -> list[dict]:
        with self._db() as db:
            db.row_factory = sqlite3.Row
            return [dict(r) for r in db.execute(sql, args)]

    def get(self, hit_id: str) -> dict | None:
        rows = self._rows("SELECT * FROM passages WHERE hit_id=?", (hit_id,))
        return self._decorate(rows)[0] if rows else None

    def _decorate(self, rows: list[dict]) -> list[dict]:
        by_id = {b["book_id"]: b for b in self.books()}
        for r in rows:
            b = by_id.get(r["book_id"]) or {}
            # 身份标签：段上有的（案例书按板块：老师自陈、专家点评）用段的，否则用整本书的
            r.update({"book": b.get("title"), "label": r.get("label") or b.get("label"), "author": b.get("author"),
                      "pdf_sha256": b.get("pdf_sha256"), "verification": b.get("verification") or VERIFICATION,
                      "source_revision": self.version})
        return rows

    def search(self, query: str, k: int = 5, book_ids: list[str] | None = None) -> list[tuple[float, dict]]:
        tokens = query_tokens(query)
        if not tokens:
            return []
        match = " OR ".join('"' + t.replace('"', "") + '"' for t in tokens)
        where, args = "passages_fts MATCH ?", [match]
        if book_ids:
            where += f" AND rowid IN (SELECT id FROM passages WHERE book_id IN ({','.join('?' * len(book_ids))}))"
            args += book_ids
        with self._db() as db:
            ranked = db.execute(f"SELECT rowid, bm25(passages_fts) FROM passages_fts WHERE {where} "
                                f"ORDER BY 2 LIMIT ?", (*args, k)).fetchall()
            if not ranked:
                return []
            db.row_factory = sqlite3.Row
            ids = [r[0] for r in ranked]
            rows = {r["id"]: dict(r) for r in db.execute(
                f"SELECT * FROM passages WHERE id IN ({','.join('?' * len(ids))})", ids)}
        decorated = self._decorate([rows[i] for i in ids if i in rows])
        return [(-score, row) for (_, score), row in zip(ranked, decorated)]

    def page(self, book_id: str, printed_page: int | None = None, pdf_page: int | None = None,
             span: int = 1) -> list[dict]:
        """按页读：印刷页优先；同一印刷页在书里出现不止一次时（前言另编页码）取第一处。"""
        if printed_page is not None:
            first = self._rows("SELECT pdf_page FROM passages WHERE book_id=? AND printed_page=? "
                               "ORDER BY pdf_page LIMIT 1", (book_id, printed_page))
            if not first:
                return []
            pdf_page = first[0]["pdf_page"]
        if pdf_page is None:
            return []
        return self._decorate(self._rows(
            "SELECT * FROM passages WHERE book_id=? AND pdf_page BETWEEN ? AND ? ORDER BY pdf_page, seq",
            (book_id, pdf_page, pdf_page + max(1, min(span, 3)) - 1)))

    def neighbours(self, book_id: str, pdf_page: int) -> tuple[dict | None, dict | None]:
        """这一页前后最近的、有正文的页（翻页用）。"""
        prev = self._rows("SELECT pdf_page, printed_page FROM passages WHERE book_id=? AND pdf_page<? "
                          "ORDER BY pdf_page DESC LIMIT 1", (book_id, pdf_page))
        after = self._rows("SELECT pdf_page, printed_page FROM passages WHERE book_id=? AND pdf_page>? "
                           "ORDER BY pdf_page LIMIT 1", (book_id, pdf_page))
        return (prev[0] if prev else None), (after[0] if after else None)

    def nearest_page(self, book_id: str, printed_page: int) -> dict | None:
        """书上这一页没有正文（图、空白页、不在手的页）时，离它最近的有正文的页。"""
        rows = self._rows("SELECT pdf_page, printed_page FROM passages WHERE book_id=? AND printed_page IS NOT NULL "
                          "ORDER BY ABS(printed_page-?), pdf_page LIMIT 1", (book_id, printed_page))
        return rows[0] if rows else None

    def lesson(self, book_id: str, lesson_no: int) -> list[dict]:
        return self._decorate(self._rows(
            "SELECT * FROM passages WHERE book_id=? AND lesson_no=? ORDER BY pdf_page, seq", (book_id, lesson_no)))

    def companions(self, book_id: str, lesson_no: int) -> list[dict]:
        """教材某一课配套的教案等（按课挂在教材上的书）。"""
        return [b for b in self.books() if b["lesson_book"] == book_id and b["lesson_no"] == lesson_no]

    def page_quotes(self, title: str, printed_page: int) -> list[str]:
        b = self.book(title)
        if not b:
            return []
        return [r["quote"] for r in self._rows("SELECT quote FROM passages WHERE book_id=? AND printed_page=?",
                                                 (b["book_id"], printed_page))]

    # ── 目录 ──────────────────────────────────────────────────
    def toc(self, book_id: str, depth: int = 2, lesson_no: int | None = None) -> list[dict]:
        sql, args = "SELECT * FROM toc WHERE book_id=? AND level<=?", [book_id, depth]
        if lesson_no is not None:
            sql, args = "SELECT * FROM toc WHERE book_id=? AND lesson_no=?", [book_id, lesson_no]
        rows = self._rows(sql + " ORDER BY node", tuple(args))
        for r in rows:
            r["extra"] = json.loads(r["extra"]) if r["extra"] else {}
        return rows
