"""Exact textbook and HSK lookups; no top-k semantic substitution."""
from __future__ import annotations

import json
import re
from pathlib import Path

from kb_publication import PublicationStore

STANDARD = Path(__file__).resolve().parents[1] / "data" / "standard"   # 《等级标准》词汇表、语法点表（pinyin_std 读同一份）


def lesson(root: Path, lesson_id: str) -> dict:
    rows = PublicationStore(root).lesson(lesson_id)
    if not rows:
        return {"lesson_id": lesson_id, "found": False, "blocks": []}
    return {"lesson_id": lesson_id, "found": True, "blocks": rows,
            "pdf_pages": sorted({row["pdf_page"] for row in rows}),
            "book_pages": sorted({row["book_page"] for row in rows
                                  if row["book_page"] is not None})}


def word_forms(word: str) -> set[str]:
    """词表一条的各种写法都算这个词（同 pinyin_std 的认法）：爸爸|爸 → 爸爸、爸；有（一）点儿 → 有点儿、有一点儿；
    第（第二）→ 第、第二；茅台（酒）→ 茅台、茅台酒；称1 → 称；…极了 → 极了。
    只认整串的话，查“哥哥、姐姐、爸爸、妈妈”一律回“没有”，会把一级词当成超纲。"""
    word = re.sub(r"[0-9¹²³⁴]+$", "", (word or "").strip()).replace("…", "")
    if "|" in word:
        return {form for part in word.split("|") for form in word_forms(part)}
    optional = re.fullmatch(r"(.+?)（(.+?)）(.+)", word)
    if optional:
        head, mid, tail = optional.groups()
        return {head + tail, head + mid + tail}
    trailing = re.fullmatch(r"(.+?)（(.+?)）", word)
    if trailing:
        head, extra = trailing.groups()
        return {head, extra if head in extra else head + extra}
    return {word} if word else set()


def level(term: str, category: str, data_root: Path = STANDARD) -> list[dict]:
    if category not in {"word", "grammar"}:
        raise ValueError("category must be word or grammar")
    names = ([f"6.{i}{'七—九级' if i == 7 else '一二三四五六'[i-1]+'级'}词汇表.json"
              for i in range(1, 8)] if category == "word" else
             [f"A.{i}{'七—九级' if i == 7 else '一二三四五六'[i-1]+'级'}语法点.json"
              for i in range(1, 8)])
    matches = []
    for name in names:
        path = data_root / name
        if not path.exists():
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        section = data.get("section")
        level_value = section.get("level_code") if isinstance(section, dict) else data.get("level")
        for entry in data.get("entries" if category == "word" else "items", []):
            values = [entry.get("word"), entry.get("normalized_word"),
                      entry.get("name"), entry.get("grammar_point")]
            if category == "word":
                values += word_forms(entry.get("normalized_word") or entry.get("word") or "")
            if term in values:
                matches.append({"term": term, "category": category,
                                "level": level_value,
                                "pdf_page": entry.get("source_pdf_page")
                                or (entry.get("source", {}).get("pdf_pages") or [None])[0],
                                "book_page": entry.get("source_printed_page")
                                or (entry.get("source", {}).get("book_pages") or [None])[0],
                                "source_file": str(path), "entry": entry})
    return matches
