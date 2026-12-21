#!/usr/bin/env python3
"""网页上点书看原文（书页预览）：给网页插件 dsh-plugins/beike-reader 用的只读查询，一次一问，JSON 进 JSON 出。

    python3 kb_preview.py '{"hit": "496f93d1c6"}'           这一段所在的那一页，引的那段标出来
    python3 kb_preview.py '{"book": "书名或编号", "page": 106}'   书上第几页（这页没正文就给最近的一页）
    python3 kb_preview.py '{"book": "书名或编号", "pdf": 57}'     按 PDF 页（前后翻页用）
    python3 kb_preview.py '{"book": "书名或编号"}'                这本书的目录（带模型所写的摘要）
    python3 kb_preview.py '{"resolve": ["书名", …]}'            这些书名是不是书库里的书（网页据此把回答里的书名标成能点）

只读书库；学生在网页上看书不算智能体读过，不登记读取记录。原话照书库原样给。
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from kb_library_store import Library, squash, title_key

MAX_TITLES, MAX_TITLE_LEN = 50, 60


def book_view(book: dict) -> dict:
    return {"book_id": book["book_id"], "title": book["title"], "label": book["label"], "author": book.get("author"),
            "verification": book.get("verification"), "excerpt": book.get("excerpt")}


def page_view(lib: Library, book: dict, pdf_page: int, target: str | None = None, note: str | None = None) -> dict:
    rows = lib.page(book["book_id"], pdf_page=pdf_page)
    prev, after = lib.neighbours(book["book_id"], pdf_page)
    printed = next((r["printed_page"] for r in rows if r["printed_page"]), None)
    return {"ok": True, "kind": "page", "book": book_view(book), "pdf_page": pdf_page, "page": printed,
            "prev": prev, "next": after, "note": note,
            "passages": [{"hit_id": r["hit_id"], "heading": r["heading"], "kind": r["kind"],
                          "label": r["label"] if r["label"] != book["label"] else None,
                          "quote": r["quote"], "target": r["hit_id"] == target} for r in rows]}


def toc_view(lib: Library, book: dict) -> dict:
    """和 kb_toc 同一个起点：从这本书最上面一级看起，那一级不到 5 条就多看一级。"""
    nodes = lib.toc(book["book_id"], depth=9)
    if nodes:
        top = min(n["level"] for n in nodes)
        depth = 1 if sum(n["level"] == top for n in nodes) >= 5 else 2
        nodes = [n for n in nodes if n["level"] < top + depth][:200]
    return {"ok": True, "kind": "toc", "book": book_view(book),
            "toc": [{"title": n["title"], "level": n["level"] - (nodes[0]["level"] if nodes else 0),
                     "page": n["printed_start"], "page_end": n["printed_end"], "pdf": n["pdf_start"],
                     "summary": n.get("summary")} for n in nodes]}


def resolve(lib: Library, titles: list) -> dict:
    """回答里的书名对到书库。比查书工具更严：对到几本拿不准的（如只写《发展汉语》）不标，免得点开是另一本。"""
    out = {}
    names = {b["book_id"]: [n for n in (squash(b["title"]), title_key(b["title"]), squash(b["series"] or ""),
                                         title_key(b["series"] or "")) if n] for b in lib.books()}
    for raw in titles[:MAX_TITLES]:
        title = str(raw or "").strip()[:MAX_TITLE_LEN]
        if not title or title in out:
            continue
        book = lib.book(title)
        key = title_key(title) or squash(title)
        if book and not book["lesson_book"]:   # 配套教案按“册＋课”精确对，不用再核
            exact = key in names[book["book_id"]]
            holders = [bid for bid, ns in names.items() if any(key in n for n in ns)]
            if len(key) < 4 or (not exact and len(holders) > 1):
                book = None
        out[title] = book_view(book) if book else None
    return {"ok": True, "kind": "resolve", "books": out}


def answer(query: dict, lib: Library | None = None) -> dict:
    lib = lib or Library()
    if not lib.available:
        return {"ok": False, "error": "书库还没装上"}
    if "resolve" in query:
        return resolve(lib, query["resolve"] if isinstance(query["resolve"], list) else [])
    if query.get("hit"):
        hit = str(query["hit"])
        if not re.fullmatch(r"[0-9a-f]{10}", hit):
            return {"ok": False, "error": "段落编号不对"}
        row = lib.get(hit)
        if not row:
            return {"ok": False, "error": "书库里没有这一段（可能是旧版书库的编号）"}
        book = next(b for b in lib.books() if b["book_id"] == row["book_id"])
        return page_view(lib, book, row["pdf_page"], target=hit)
    book = lib.book(str(query.get("book") or "")[:MAX_TITLE_LEN * 2])
    if not book:
        return {"ok": False, "error": f"书库里没找到《{query.get('book')}》"}
    if isinstance(query.get("pdf"), int):
        return page_view(lib, book, query["pdf"])
    if isinstance(query.get("page"), int):
        rows = lib.page(book["book_id"], printed_page=query["page"])
        if rows:
            return page_view(lib, book, rows[0]["pdf_page"])
        near = lib.nearest_page(book["book_id"], query["page"])
        if near:
            return page_view(lib, book, near["pdf_page"],
                             note=f"书上第 {query['page']} 页没有正文（可能是图、空白页或不在手的页），这是离它最近的第 {near['printed_page']} 页。")
        return toc_view(lib, book)
    return toc_view(lib, book)


def main(argv: list[str]) -> int:
    try:
        query = json.loads(argv[1]) if len(argv) > 1 else {}
        result = answer(query if isinstance(query, dict) else {})
    except Exception as error:   # 给网页的永远是一段 JSON
        result = {"ok": False, "error": f"查书页出错：{error}"}
    sys.stdout.write(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
