#!/usr/bin/env python3
"""地图挂书页表（《知识库建设方案》第十七节）：思维链地图每个决策问题挂着哪些书的哪几页。

    python3 kb_decision_pages.py [--out data/kb/derived/decision_pages.jsonl]

来源是地图图纸（data/chain/canonical/nested）里每条原话记下的书名和印刷页；
逐条对回书库：书名对到书库里的书，原话在那一页找到对应的段就填 hit_id，找不到只留书页（page_only）。
地图里没记来源的决策问题如实为空，不补。这里不写任何自己的话，只有书、页和地图原有的选项名。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from kb_library_store import Library

PROJECT = Path(__file__).resolve().parents[1]
NESTED = PROJECT / "data/chain/canonical/nested"


def walk(obj, node: str, q: str | None = None, option: str | None = None, out: list | None = None) -> list:
    """收集每条原话：属于哪个决策问题、哪个选项。"""
    out = [] if out is None else out
    if isinstance(obj, dict):
        q = obj.get("q_id") or q
        if obj.get("label") and not obj.get("quote"):
            option = obj["label"]
        if obj.get("quote") and q:
            out.append({"node": node, "q_id": q, "option": option, "book": obj.get("book"),
                        "printed_page": obj.get("book_page"), "quote": obj["quote"],
                        "contributes": obj.get("contributes")})
        for value in obj.values():
            walk(value, node, q, option, out)
    elif isinstance(obj, list):
        for value in obj:
            walk(value, node, q, option, out)
    return out


def find_book(lib: Library, title: str | None) -> dict | None:
    """地图里的书名对到书库（配套教案按册和课精确对，其余按书名），和查书工具用同一套找法。"""
    return lib.book(title) if title else None


def volumes(lib: Library, title: str, first: dict) -> list[dict]:
    """地图写“（上下册）”的，原话可能在上册也可能在下册，两册都找。"""
    if "上下册" not in (title or ""):
        return [first]
    base = re.sub(r"（上下册）|\(上下册\)", "", title).strip()
    both = [b for b in (lib.book(base + "上册"), lib.book(base + "下册")) if b]
    return both or [first]


def locate(lib: Library, book: dict, page: int, quote: str) -> str | None:
    """原话在书库那一页（前后各一页也看）找对应的段；比对去掉空白和标点，用原话开头的 12 个字。"""
    key = re.sub(r"[\s，。；：、“”‘’（）()…—\-·！？!?,.]", "", quote)[:12]
    if len(key) < 4:
        return None
    for p in (page, page - 1, page + 1):
        for row in lib.page(book["book_id"], printed_page=p):
            if key in re.sub(r"[\s，。；：、“”‘’（）()…—\-·！？!?,.]", "", row["quote"]):
                return row["hit_id"]
    return None


def build(out_path: Path) -> dict:
    lib = Library()
    if not lib.available:
        raise SystemExit("书库还没建：先跑 kb_library.py")
    quotes = []
    for f in sorted(NESTED.glob("*.json")):
        data = json.loads(f.read_text(encoding="utf-8"))
        quotes += walk(data, data.get("node_id", f.stem))
    rows: dict[tuple, dict] = {}
    labelled: set[tuple] = set()
    stats = Counter()
    for q in quotes:
        book = find_book(lib, q["book"])
        if not book:
            stats["书库里没有这本书" if q["book"] else "地图没记来源"] += 1
            continue
        page = q["printed_page"] if isinstance(q["printed_page"], int) else None
        hit = None
        if page:
            for candidate in volumes(lib, q["book"], book):
                hit = locate(lib, candidate, page, q["quote"])
                if hit:
                    book = candidate
                    break
        stats["对到段" if hit else "只对到页" if page else "只对到书（地图没记页码）"] += 1
        key = (q["q_id"], book["book_id"], page)
        row = rows.setdefault(key, {"q_id": q["q_id"], "node": q["node"], "kind": "static",
                                    "book_id": book["book_id"], "book": book["title"], "label": book["label"],
                                    "printed_pages": [page] if page else [], "hit_ids": [], "options": [],
                                    "contributes": [], "from": "auto:nested", "verified": False})
        if hit and hit not in row["hit_ids"]:
            row["hit_ids"].append(hit)
            if key not in labelled:   # 案例书按板块标：对到了段，就用那一段的身份标签
                row["label"] = (lib.get(hit) or {}).get("label") or row["label"]
                labelled.add(key)
        if q["option"] and q["option"] not in row["options"]:
            row["options"].append(q["option"])
        if q["contributes"] and q["contributes"] not in row["contributes"]:
            row["contributes"].append(q["contributes"])
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8") as f:
        for row in rows.values():   # 按地图原序，不排序
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    questions = {q["q_id"] for q in quotes}
    covered = {r["q_id"] for r in rows.values()}
    return {"地图原话": len(quotes), **stats, "挂页行": len(rows), "有原话的决策问题": len(questions),
            "挂上书页的决策问题": len(covered), "库版本": lib.version}


def load(path: Path) -> dict[str, list[dict]]:
    by_q = defaultdict(list)
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            by_q[row["q_id"]].append(row)
    return by_q


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=PROJECT / "data/kb/derived/decision_pages.jsonl")
    print(json.dumps(build(ap.parse_args().out), ensure_ascii=False, indent=1))
