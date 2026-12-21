#!/usr/bin/env python3
"""书库入库：A、B 两库的人工校正版正文 JSON → 目录、切片、关键词索引。离线跑，运行时只读产物。

    python3 kb_library.py [--src 校正稿目录] [--only 书名片段 ...] [--out data/kb]

读（都只读，不改）：
  <src>/A_已校正、<src>/B_已校正           PDF + 校正版 JSON + _校正版替换记录.json
                                            （<src> 用 --src 或环境变量 BEIKE_KB_SOURCE 给，默认 data/kb/source）
  docs/知识库材料清单_2026-09-10.xlsx       每个文件的分类、系列；材料清单的性质标签、署名标签、作者
  data/processed/textbooks/derived_index    发展汉语初级综合两册 55 课的课次、页码、生词、语法点（已整理好的成果）
  data/kb/extra/<书>/                       不在 A、B 库、在仓库里补录的书：meta.json（书目、标签、核验说明）
                                            + pages.json（逐页正文，印刷页逐页给定，标题可带本板块的身份标签）
写（《知识库建设方案》第四、五、六、二十一节）：
  <out>/catalog/kb_catalog.json             每本书一条：分类、性质、身份标签、页码映射、结构（章节或课次）
  <out>/passages/<book_id>.jsonl            切片：原话逐字取自校正版，带印刷页、所在标题、身份标签
  <out>/library/<版本>/library.sqlite3      书目、切片、目录树、字二元组全文索引（FTS5，BM25）
  <out>/library/current.json                指向当前版本

原话一律取自 A、B 库的人工校正版（块文字与整页 Markdown 已核对逐字一致）；补录的书取自 data/kb/extra，
怎么来的、校到什么程度写在它的 meta.json（verification），查书时随原话一起给出。
data/processed 里只借结构（课次、页码），不借文字。
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import re
import sqlite3
import sys
import time
from collections import Counter
from contextlib import closing
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]            # beike-dsh
ROOT = PROJECT.parent                                    # 项目根
def _libraries(src: Path) -> dict:
    return {"A": Path(src) / "A_已校正", "B": Path(src) / "B_已校正"}


SOURCE = Path(os.environ.get("BEIKE_KB_SOURCE") or PROJECT / "data/kb/source")   # 书的校正稿放哪：--src 或 BEIKE_KB_SOURCE
LIBRARIES = _libraries(SOURCE)
EXTRA = PROJECT / "data/kb/extra"
INVENTORY = PROJECT / "docs/知识库材料清单_2026-09-10.xlsx"
DERIVED = ROOT / "data/processed/textbooks/derived_index/发展汉语初级综合_derived_index.json"

# ── 身份标签：材料清单的“显示署名标签”；清单里没写的按性质标签补 ──────────────────
SERIES_ALIAS = {  # 文件表里的系列名 → 材料清单序号（名字写法不同，自动对不上的 12 个）
    "中国文化和国情教学参考框架（汉英对照）": 8, "体验汉语短期教程": 46, "对外汉语教学示范教案（张和生、马燕华主编）": None,
    "新 HSK 教程 练习册": 37, "汉语教程（第三版；第一册下为修订本）": 39, "综合课教学方法与技巧（迟兰英等）": 93,
    "语法教学手册初等上册": 100, "语法教学手册初等下册": 100, "轻松学中文 青少版": 140,
    "通用课程大纲 中小学版（少儿标准）": 7, "通用课程大纲 成人版": 6,
}
LABEL_BY_EPISTEMIC = [  # 性质标签前缀 → 身份标签（材料清单“显示署名标签”为空时用）
    ("教材内容", "【教材原文】"), ("规定", "【标准规定】"), ("教参（编者做法）", "【编者这么安排】"),
    ("教参", "【教参建议】"), ("资源", "【配套资源】"), ("做过", "【别的老师这么做过】"), ("主张", "【{author}主张】"),
    ("争鸣", "【争鸣：各方说法】"), ("理论", "【理论】"), ("统计", "【统计资料】"), ("工具书", "【工具书】"),
]
TEXTBOOKS = {"发展汉语·初级综合1 第二版.pdf": "dc_ec1", "发展汉语·初级综合2 第二版.pdf": "dc_ec2"}
# 清单按“方法与技巧”几个字归系列，把苏英霞主编的词汇分册并进了迟兰英等的综合课分册；按文件更正
FILE_OVERRIDE = {  # 文件名里含这些字的按这里更正
    "词汇教学方法与技巧": {"series": "国际汉语教学：词汇教学方法与技巧", "author": "苏英霞 主编", "epistemic": "主张"},
}

SKIP = {"header", "footer", "number", "header_image", "footer_image", "image", "seal", "chart"}
HEAD = {"paragraph_title", "doc_title"}
TERMINAL = tuple("。！？…”」』）)】.!?；;：:")
CJK = "一-鿿㐀-䶿"


def nz(text: str) -> str:
    """比对用：去空白、#、HTML 标签、$。"""
    return re.sub(r"\s+|#|<[^>]+>|\$", "", text or "")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


TITLE_OVERRIDE = {  # 文件名看不出书名的，按书上的名字写（地图里也是这么叫的）
    "A课堂游戏100例1.pdf": "中文游戏大本营——课堂游戏100例（上册）",
    "A课堂游戏100例2.pdf": "中文游戏大本营——课堂游戏100例（下册）",
}


def clean_title(name: str) -> str:
    """文件名 → 书名：去掉库前缀、编号、ok、括号里的网站名和编者、英文副题这些尾巴。"""
    if name in TITLE_OVERRIDE:
        return TITLE_OVERRIDE[name]
    t = re.sub(r"\.pdf$", "", name)
    t = t[1:] if t[:1] in "AB" else t
    t = re.sub(r"^\d+\s+", "", t)
    t = re.sub(r"\s*\([^)]*(?:[\w-]+\.(?:sk|org|com|net|cn)\b|FreePic2Pdf|主编|编著|编者|编)[^)]*\)?", "", t)
    t = re.sub(r"\s+--\s.*$", "", t)
    t = re.sub(r"\s*=\s*[A-Za-z].*$", "", t)                   # “=INTERNATIONAL CHINESE …”
    t = re.sub(r",\s*[A-Za-z][A-Za-z ,.'-]*$", "", t)          # “, Methods and tecniques …”
    t = t.replace(",", " ").replace("_", " ")
    t = re.sub(r"ok$", "", t).strip()
    return re.sub(r"\s{2,}", " ", t)


# ── 读清单 ──────────────────────────────────────────────────

def load_inventory() -> dict:
    """文件名 → 分类、系列、性质标签、身份标签、作者、清单序号。"""
    import openpyxl
    wb = openpyxl.load_workbook(INVENTORY, read_only=True)
    files = [r for r in list(wb["知识库PDF文件表"].iter_rows(values_only=True))[1:]
             if r[2] and str(r[2]).startswith(("A", "B"))]
    rows = list(wb["材料清单"].iter_rows(values_only=True))
    items = [dict(zip(rows[0], r)) for r in rows[1:] if r[0]]
    by_no = {int(it["序号"]): it for it in items if str(it["序号"]).isdigit()}
    squash = lambda s: re.sub(r"[\s（）()《》：:·・\-—_，,]|第[一二三]版|修订版", "", str(s or ""))
    out = {}
    for r in files:
        name, klass, series = r[1], r[3], r[4]
        item = None
        if "配套教案" in series:
            item = by_no.get(17 if "（Ⅱ）" in name or "(Ⅱ)" in name else 16)
        elif series in SERIES_ALIAS:
            item = by_no.get(SERIES_ALIAS[series]) if SERIES_ALIAS[series] else None
        else:
            s = squash(series)
            item = next((it for it in items if s and (s in squash(it["材料名称"]) or squash(it["材料名称"]) in s)), None)
        epistemic = (item or {}).get("性质标签") or ("做过" if klass.startswith("3") else None)
        author = str((item or {}).get("作者/编者/发言人") or "").strip() or None
        label = resolve_label((item or {}).get("显示署名标签"), epistemic, series, author)
        fix = next((v for key, v in FILE_OVERRIDE.items() if key in name), None)
        if fix:
            series, author, epistemic = fix["series"], fix["author"], fix["epistemic"]
            label = resolve_label(None, epistemic, series, author)
        out[name] = {"class_label": klass, "series": series, "epistemic": epistemic, "label": label,
                     "author": author, "inventory_no": (item or {}).get("序号")}
    return out


def resolve_label(label, epistemic, series: str, author: str | None) -> str | None:
    """清单写好的署名标签直接用；写成“同上”或带“某某”的是按案例逐段署名的模板，
    逐段认发言人之前先给整本书一个如实的标签。"""
    if label and str(label).startswith("【") and "某" not in str(label):
        return str(label)
    e = str(epistemic or "")
    if e.startswith("争鸣"):
        return "【争鸣：老师做过＋各方评议】" if "争鸣" in series else "【案例：老师做过＋编者分析】"
    label = next((l for key, l in LABEL_BY_EPISTEMIC if e.startswith(key)), None)
    if label and "{author}" in label:
        name = re.split(r"[；;，,（(\s]", author or "作者")[0].replace("总主编", "").replace("主编", "").replace("编著", "")
        label = label.format(author=name.strip() or "作者")
    return label


def load_textbook_lessons() -> dict:
    """book_id → [{lesson_no, title, pdf_pages, book_pages, vocabulary, grammar}]，来自已整理好的派生索引。"""
    if not DERIVED.exists():
        return {}
    data = json.loads(DERIVED.read_text(encoding="utf-8"))
    out = {}
    for book in data["books"]:
        lessons = []
        for l in book["lessons"]:
            span = (l.get("lesson_topic") or {}).get("derived_from") or [{}]
            pdf_pages = span[0].get("pdf_pages") or l.get("pdf_pages") or []
            book_pages = span[0].get("book_pages") or l.get("book_pages") or []
            lessons.append({"lesson_no": l["lesson_no"], "title": l["title_zh"], "title_en": l.get("title_en"),
                            "pdf_pages": pdf_pages, "book_pages": book_pages,
                            "vocabulary": [v.get("word") for v in l.get("vocabulary_items") or [] if v.get("word")],
                            "grammar": [g["pattern"] for g in l.get("grammar_points") or []
                                        if isinstance(g, dict) and g.get("pattern")]})
        out[book["book_id"]] = lessons
    return out


# ── 一页的块 ──────────────────────────────────────────────────

def page_blocks(page: dict) -> list[dict]:
    """正文块按阅读顺序排好。没标顺序的块（有些表格、标题）按它在整页 Markdown 里出现的位置排进去。"""
    blocks = [b for b in page["prunedResult"]["parsing_res_list"]
              if b.get("block_label") not in SKIP and (b.get("block_content") or "").strip()]
    if page.get("_ordered"):   # 补录的书：块已按阅读顺序排好（同页常有重复的短句，按 Markdown 找位置会排乱）
        return blocks
    md = nz(page.get("markdown", {}).get("text", ""))
    found, missing = [], []
    for b in blocks:
        key = nz(b["block_content"])[:24]
        pos = md.find(key) if key else -1
        (found if pos >= 0 else missing).append((pos, b))
    found.sort(key=lambda x: x[0])
    ordered = [b for _, b in found]
    for _, b in missing:  # 找不到位置的，按版面纵坐标插到最近的上方块后面
        y = (b.get("block_bbox") or [0, 0])[1]
        at = next((i for i, o in enumerate(ordered) if (o.get("block_bbox") or [0, 0])[1] > y), len(ordered))
        ordered.insert(at, b)
    return ordered


def heading_of(block: dict) -> tuple[int, str]:
    raw = block["block_content"].strip()
    level = len(raw) - len(raw.lstrip("#"))
    title = re.sub(r"\s+", " ", raw.lstrip("#").strip())
    title = re.sub(r"\$\s*\\boxed\{[^}]*\}\s*\$", "", title).strip()
    if not level:
        level = 1 if block.get("block_label") == "doc_title" else 3
    return level, title


def page_numbers(page: dict) -> list[int]:
    nums = []
    corr = (page.get("_correction") or {}).get("printed_page")
    if isinstance(corr, int) and corr > 0:
        return [corr]
    for b in page["prunedResult"]["parsing_res_list"]:
        if b.get("block_label") == "number":
            m = re.fullmatch(r"\D{0,3}(\d{1,4})\D{0,3}", (b.get("block_content") or "").strip())
            if m and int(m.group(1)) > 0:
                nums.append(int(m.group(1)))
    return nums


def fit_page_map(candidates: list[list[int]], known: dict[int, int] | None = None) -> tuple[list, list]:
    """PDF 页 → 印刷页。页码块会混进课号角标之类的数字，按前后连贯挑：
    每页取在前后 8 页里支持最多的“印刷页 − PDF 页”差值；支持不到 3 页的不认，宁缺不猜。"""
    n = len(candidates)
    offsets = [{c - (i + 1) for c in cands} for i, cands in enumerate(candidates)]
    printed, source = [None] * n, [None] * n
    for i in range(n):
        if known and (i + 1) in known:
            printed[i], source[i] = known[i + 1], "教材课次表"
            continue
        support = Counter(o for j in range(max(0, i - 8), min(n, i + 9)) for o in offsets[j])
        if not support:
            continue
        best, count = support.most_common(1)[0]
        if count < 3 or i + 1 + best <= 0:
            continue
        if best in offsets[i]:
            printed[i], source[i] = i + 1 + best, "页码块"
        elif (any(best in offsets[j] for j in range(max(0, i - 8), i))
              and any(best in offsets[j] for j in range(i + 1, min(n, i + 9)))):
            printed[i], source[i] = i + 1 + best, "前后推定"   # 只补夹在两个认出页之间的页，不往两头外推
    return printed, source


# ── 表格 ──────────────────────────────────────────────────

def table_markdown(content: str) -> str:
    """HTML 表格 → Markdown 表格（合并单元格按跨列补空格子）。不是表格的原样返回。"""
    if "<tr" not in content:
        return re.sub(r"<[^>]+>", "", content).strip()
    rows = []
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", content, flags=re.S):
        cells = []
        for attrs, cell in re.findall(r"<t[dh]([^>]*)>(.*?)</t[dh]>", tr, flags=re.S):
            text = html.unescape(re.sub(r"<[^>]+>", "", re.sub(r"<br\s*/?>", " ", cell))).strip().replace("|", "／")
            cells.append(re.sub(r"\s+", " ", text))
            span = re.search(r'colspan="?(\d+)', attrs)
            cells += [""] * (int(span.group(1)) - 1 if span else 0)
        rows.append(cells)
    if not rows:
        return re.sub(r"<[^>]+>", "", content).strip()
    width = max(len(r) for r in rows)
    lines = ["| " + " | ".join(r + [""] * (width - len(r))) + " |" for r in rows]
    lines.insert(1, "|" + " --- |" * width)
    return "\n".join(lines)


def split_table(md: str, limit: int = 3000) -> list[str]:
    if len(md) <= limit:
        return [md]
    lines = md.split("\n")
    head, body, parts, cur = lines[:2], lines[2:], [], []
    for line in body:
        if cur and len("\n".join(head + cur + [line])) > limit:
            parts.append("\n".join(head + cur))
            cur = []
        cur.append(line)
    if cur:
        parts.append("\n".join(head + cur))
    return parts


def split_long(text: str, limit: int = 800, target: int = 600) -> list[str]:
    """超过 800 字的段在句号处再切，每份不超过 600 字左右。"""
    if len(text) <= limit:
        return [text]
    sentences = re.split(r"(?<=[。！？；!?])", text)
    parts, cur = [], ""
    for s in sentences:
        if cur and len(cur) + len(s) > target:
            parts.append(cur)
            cur = ""
        cur += s
    if cur:
        parts.append(cur)
    return [p for p in parts if p.strip()]


# ── 一本书 ──────────────────────────────────────────────────

def build_book(pages: list, meta: dict, lessons: list | None) -> tuple[dict, list[dict], list[dict]]:
    """一本书：pages 是逐页 JSON（分拆的书已按顺序接好，PDF 页号连着数）。"""
    book_id = meta["book_id"]
    known = {}
    for l in lessons or []:
        known.update(dict(zip(l["pdf_pages"], l["book_pages"])))
    if pages and all("_printed" in p for p in pages):   # 补录的书：印刷页逐页给定（扫描跳页，不能按连贯推）
        printed = [p["_printed"]["page"] for p in pages]
        pm_source = [p["_printed"]["how"] if p["_printed"]["page"] else None for p in pages]
    else:
        printed, pm_source = fit_page_map([page_numbers(p) for p in pages], known)
    lesson_of_page = {p: l for l in lessons or [] for p in l["pdf_pages"]}

    passages, headings = [], []
    stack: list[tuple[int, str]] = []
    section = {"label": None}   # 一本书里不同板块性质不同的（案例书：老师讲、专家评），标题上带本板块的身份标签
    for index, page in enumerate(pages):
        pdf_page = index + 1
        units = []            # (kind, text, block_ids, heading, label)
        buffer, ids = [], []

        def flush():
            if buffer:
                units.append(("text", "\n".join(buffer), list(ids), " > ".join(t for _, t in stack[-3:]),
                              section["label"]))
                buffer.clear(); ids.clear()

        for b in page_blocks(page):
            label, content = b.get("block_label"), b["block_content"].strip()
            if label in HEAD:
                flush()
                level, title = heading_of(b)
                if not title:
                    continue
                while stack and stack[-1][0] >= level:
                    stack.pop()
                stack.append((level, title))
                headings.append((pdf_page, level, title))
                section["label"] = b.get("section_label") or section["label"]
            elif label == "table":
                flush()
                for part in split_table(table_markdown(content)):
                    if part.strip():
                        units.append(("table", part, [b.get("block_id")], " > ".join(t for _, t in stack[-3:]),
                                      section["label"]))
            else:
                text = re.sub(r"<[^>]+>", "", html.unescape(content)).strip()
                if not text:
                    continue
                buffer.append(text); ids.append(b.get("block_id"))
                if sum(len(x) for x in buffer) >= 600:
                    flush()
        flush()

        # 过长的切开，过短的并进同页同标题的前一段（表格不并）
        merged = []
        for kind, text, bids, heading, part_label in units:
            pieces = split_long(text) if kind == "text" else [text]
            for piece in pieces:
                if (kind == "text" and len(piece) < 100 and merged and merged[-1][0] == "text"
                        and merged[-1][3] == heading and merged[-1][4] == part_label
                        and len(merged[-1][1]) + len(piece) <= 800):
                    merged[-1] = ("text", merged[-1][1] + "\n" + piece, merged[-1][2] + bids, heading, part_label)
                else:
                    merged.append((kind, piece, bids, heading, part_label))
        lesson = lesson_of_page.get(pdf_page) or meta.get("lesson")
        for seq, (kind, text, bids, heading, part_label) in enumerate(merged, 1):
            passages.append({"book_id": book_id, "pdf_page": pdf_page, "printed_page": printed[index],
                             "seq": seq, "kind": kind, "block_ids": bids, "heading": heading or None,
                             "quote": text, "epistemic": meta["epistemic"], "label": part_label or meta["label"],
                             "lesson_no": lesson["lesson_no"] if lesson else None})

    # 编号、前后指针、跨页续接
    seen = set()
    for p in passages:
        hit = hashlib.sha1(f"{book_id}|{p['pdf_page']}|{p['quote']}".encode()).hexdigest()[:10]
        if hit in seen:
            hit = hashlib.sha1(f"{book_id}|{p['pdf_page']}|{p['seq']}|{p['quote']}".encode()).hexdigest()[:10]
        seen.add(hit)
        p["hit_id"] = hit
    for a, b in zip(passages, passages[1:]):
        a["next"], b["prev"] = b["hit_id"], a["hit_id"]
        if (b["pdf_page"] == a["pdf_page"] + 1 and b["seq"] == 1 and a["kind"] == b["kind"] == "text"
                and a["heading"] == b["heading"] and not a["quote"].rstrip().endswith(TERMINAL)):
            a["continues_to"], b["continues_from"] = b["hit_id"], a["hit_id"]
    for p in passages:
        for key in ("prev", "next", "continues_from", "continues_to"):
            p.setdefault(key, None)

    toc = build_toc(headings, printed, len(pages), lessons)
    runs = page_map_runs(printed)
    entry = dict(meta)
    entry.update({"pages": len(pages), "passages": len(passages),
                  "page_map": {"runs": runs, "printed_pages_found": sum(x is not None for x in printed),
                               "source": dict(Counter(s for s in pm_source if s)),
                               "note": meta.get("page_note") or "页码块自动识别、按前后连贯挑选；支持不足的页不猜，印刷页为空"},
                  "structure": [n for n in toc if n["level"] <= (1 if lessons else 2)][:400]})
    return entry, passages, toc


def page_map_runs(printed: list) -> list[dict]:
    runs, start = [], None
    for i in range(len(printed) + 1):
        offset = printed[i] - (i + 1) if i < len(printed) and printed[i] is not None else None
        if start is not None and (offset != runs[-1]["offset"] or i == len(printed)):
            runs[-1]["pdf"][1] = i
            start = None
        if offset is not None and start is None:
            start = i
            runs.append({"pdf": [i + 1, i + 1], "offset": offset})
    for r in runs:
        r["printed"] = [r["pdf"][0] + r["offset"], r["pdf"][1] + r["offset"]]
    return runs


def build_toc(headings: list, printed: list, pages: int, lessons: list | None) -> list[dict]:
    """目录树：教材按课次（来自已整理的课次表），课下挂页上的板块标题；其余书按标题层级。"""
    nodes = []
    if lessons:
        for l in lessons:
            nodes.append({"level": 1, "kind": "课", "title": f"第{l['lesson_no']}课 {l['title']}",
                          "lesson_no": l["lesson_no"], "pdf_start": min(l["pdf_pages"]), "pdf_end": max(l["pdf_pages"]),
                          "vocabulary": l["vocabulary"], "grammar": l["grammar"]})
        for pdf_page, level, title in headings:
            owner = next((n for n in nodes if n.get("lesson_no") and n["pdf_start"] <= pdf_page <= n["pdf_end"]), None)
            if owner and level <= 4 and len(title) <= 40:
                nodes.append({"level": 2, "kind": "板块", "title": title, "lesson_no": owner["lesson_no"],
                              "pdf_start": pdf_page, "pdf_end": pdf_page})
        nodes.sort(key=lambda n: (n["pdf_start"], n["level"]))
    else:
        for i, (pdf_page, level, title) in enumerate(headings):
            end = next((p - 1 if p > pdf_page else p for p, lv, _ in headings[i + 1:] if lv <= level), pages)
            nodes.append({"level": level, "kind": "章节", "title": title, "pdf_start": pdf_page,
                          "pdf_end": max(pdf_page, end)})
    for i, n in enumerate(nodes):
        n["node"] = i
        n["printed_start"] = printed[n["pdf_start"] - 1] if 0 < n["pdf_start"] <= len(printed) else None
        n["printed_end"] = printed[n["pdf_end"] - 1] if 0 < n["pdf_end"] <= len(printed) else None
    return nodes


# ── 字二元组全文索引 ──────────────────────────────────────────────────

def bigrams(text: str) -> str:
    """中文按相邻两字切（单字也留），英文拼音按词。给 FTS5 的空格分隔词串。"""
    tokens = []
    for run in re.findall(f"[{CJK}]+|[A-Za-z0-9À-ɏ]+", text or ""):
        if re.match(f"[{CJK}]", run):
            tokens += [run] if len(run) == 1 else [run[i:i + 2] for i in range(len(run) - 1)]
        else:
            tokens.append(run.lower())
    return " ".join(tokens)


def write_index(path: Path, catalog: list[dict], passages: list[dict], tocs: dict) -> None:
    if path.exists():
        path.unlink()
    with closing(sqlite3.connect(path)) as db:
        db.executescript("""
            CREATE TABLE books (book_id TEXT PRIMARY KEY, title TEXT, series TEXT, class_label TEXT, epistemic TEXT,
                label TEXT, author TEXT, library TEXT, pages INTEGER, lesson_book TEXT, lesson_no INTEGER,
                meta TEXT);
            CREATE TABLE passages (id INTEGER PRIMARY KEY, hit_id TEXT UNIQUE, book_id TEXT, pdf_page INTEGER,
                printed_page INTEGER, seq INTEGER, kind TEXT, heading TEXT, quote TEXT, lesson_no INTEGER,
                prev TEXT, next TEXT, continues_from TEXT, continues_to TEXT, label TEXT);
            CREATE INDEX passages_page ON passages(book_id, pdf_page, seq);
            CREATE INDEX passages_printed ON passages(book_id, printed_page);
            CREATE INDEX passages_lesson ON passages(book_id, lesson_no);
            CREATE TABLE toc (book_id TEXT, node INTEGER, level INTEGER, kind TEXT, title TEXT, pdf_start INTEGER,
                pdf_end INTEGER, printed_start INTEGER, printed_end INTEGER, lesson_no INTEGER, extra TEXT, summary TEXT);
            CREATE INDEX toc_book ON toc(book_id, node);
            CREATE VIRTUAL TABLE passages_fts USING fts5(tokens, content='', tokenize='unicode61 remove_diacritics 0');
        """)
        for b in catalog:
            db.execute("INSERT INTO books VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                       (b["book_id"], b["title"], b.get("series"), b.get("class_label"), b.get("epistemic"),
                        b.get("label"), b.get("author"), b.get("library"), b.get("pages"),
                        (b.get("lesson") or {}).get("book"), (b.get("lesson") or {}).get("lesson_no"),
                        json.dumps({k: v for k, v in b.items() if k not in ("structure",)}, ensure_ascii=False)))
        book_label = {b["book_id"]: b.get("label") for b in catalog}
        for i, p in enumerate(passages, 1):   # 段的身份标签只在和整本书不同时存（案例书按板块标）
            db.execute("INSERT INTO passages VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (i, p["hit_id"], p["book_id"], p["pdf_page"], p["printed_page"], p["seq"], p["kind"],
                        p["heading"], p["quote"], p["lesson_no"], p["prev"], p["next"],
                        p["continues_from"], p["continues_to"],
                        p["label"] if p["label"] != book_label.get(p["book_id"]) else None))
            db.execute("INSERT INTO passages_fts(rowid, tokens) VALUES (?,?)",
                       (i, bigrams(f"{p['heading'] or ''} {p['quote']}")))
        for book_id, nodes in tocs.items():
            for n in nodes:
                extra = {k: n[k] for k in ("vocabulary", "grammar") if n.get(k)}
                db.execute("INSERT INTO toc VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                           (book_id, n["node"], n["level"], n["kind"], n["title"], n["pdf_start"], n["pdf_end"],
                            n["printed_start"], n["printed_end"], n.get("lesson_no"),
                            json.dumps(extra, ensure_ascii=False) if extra else None, n.get("summary")))
        db.execute("INSERT INTO passages_fts(passages_fts) VALUES ('optimize')")
        db.commit()


# ── 主流程 ──────────────────────────────────────────────────

VOCAB_PARTS = ["chapter00", "chapter01", "chapter02", "chapter03", "chapter04", "appendix01", "index"]
PART_GROUPS = [  # 一本书被拆成几个文件的：按顺序接成一本，页码照书上的算
    (re.compile(r"语法教学手册初等(上|下)册-第(\d+)份"), lambda m: f"语法教学手册初等{m.group(1)}册",
     lambda m: int(m.group(2)), lambda m: f"国际汉语教师语法教学手册·初等{m.group(1)}册"),
    (re.compile(r"词汇教学手册_(chapter\d+|appendix\d+|index)"), lambda m: "词汇教学手册",
     lambda m: VOCAB_PARTS.index(m.group(1)) if m.group(1) in VOCAB_PARTS else 99, lambda m: "国际汉语教师词汇教学手册"),
]


def sources() -> list[dict]:
    """入库单位：一般一个文件一本书；分拆成几个文件的书按顺序合成一本。"""
    units, groups = [], {}
    for lib, folder in LIBRARIES.items():
        manifest = json.loads((folder / "_校正版替换记录.json").read_text(encoding="utf-8"))
        for e in manifest["replacements"]:
            pdf, js = folder / e["pdf"], folder / e["json_now"]
            if not pdf.is_file() or not js.is_file():
                raise FileNotFoundError(f"{lib} 库缺文件：{e['pdf']}")
            for pattern, key, order, title in PART_GROUPS:
                m = pattern.search(pdf.name)
                if m:
                    unit = groups.setdefault(key(m), {"lib": lib, "parts": [], "title": title(m)})
                    unit["parts"].append((order(m), pdf, js))
                    break
            else:
                units.append({"lib": lib, "parts": [(0, pdf, js)], "title": None})
    for unit in groups.values():
        unit["parts"].sort(key=lambda x: x[0])
        units.append(unit)
    for folder in sorted(EXTRA.glob("*/meta.json")):   # 仓库里补录的书（不在 A、B 库）
        meta = json.loads(folder.read_text(encoding="utf-8"))
        units.append({"lib": "补录", "parts": [(0, None, folder.parent / "pages.json")], "title": meta["title"],
                      "extra": meta})
    return units


def nice_title(series: str, author: str | None) -> str:
    """清单系列名末尾括号里是编者名字的去掉（“对外汉语教学设计导论（崔永华）”），“（修订版）”这类保留。"""
    m = re.search(r"（([^）]*)）$", series or "")
    if m and author and m.group(1).replace("等", "").strip() and m.group(1).replace("等", "").strip() in author:
        return series[:m.start()].strip()
    return series


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="A、B 两库入库：目录、切片、关键词索引")
    ap.add_argument("--out", type=Path, default=PROJECT / "data/kb")
    ap.add_argument("--only", nargs="*", help="只做书名里含这些字的书（调试用）")
    ap.add_argument("--src", type=Path, default=SOURCE, help="书的校正稿目录（里面是 A_已校正、B_已校正）；也可以用环境变量 BEIKE_KB_SOURCE")
    args = ap.parse_args(argv)
    LIBRARIES.clear()
    LIBRARIES.update(_libraries(args.src))
    t0 = time.time()
    inventory = load_inventory()
    series_files = Counter(v["series"] for v in inventory.values())
    lessons_by_book = load_textbook_lessons()
    summaries = {}
    summary_file = args.out / "derived" / "toc_summaries.jsonl"
    if summary_file.exists():
        for line in summary_file.read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            summaries[(row["book_id"], row["title"], row["pdf_start"])] = row
    catalog, all_passages, tocs = [], [], {}
    (args.out / "passages").mkdir(parents=True, exist_ok=True)
    for unit in sources():
        lib, parts = unit["lib"], unit["parts"]
        pdf, js = parts[0][1], parts[0][2]
        if args.only and not any(k in (p.name if p else unit["title"]) for k in args.only for _, p, _ in parts):
            continue
        if unit.get("extra"):   # 补录的书：书目、标签、核验说明都写在 meta.json 里（材料清单里的条目号一并记下）
            x = unit["extra"]
            meta = {"book_id": "bk" + x["source_pdf"]["sha256"][:10], "title": x["title"], "library": lib,
                    **{k: x.get(k) for k in ("class_label", "series", "epistemic", "label", "author",
                                             "inventory_no", "excerpt", "verification", "page_note")},
                    "files": {"pdf": x["source_pdf"]["name"], "json": f"{js.parent.name}/{js.name}",
                              "pdf_sha256": x["source_pdf"]["sha256"], "json_sha256": sha256_file(js),
                              "json_format": x["json_format"]},
                    "admission": x["admission"], "source_location": x["source_location"]}
            pages, lessons = json.loads(js.read_text(encoding="utf-8")), None
        else:
            inv = inventory.get(pdf.name)
            if inv is None:
                raise ValueError(f"材料清单里没有这个文件：{pdf.name}")
            shas = [sha256_file(p) for _, p, _ in parts]
            pdf_sha = shas[0] if len(parts) == 1 else hashlib.sha256("".join(shas).encode()).hexdigest()
            book_id = TEXTBOOKS.get(pdf.name[1:]) or "bk" + pdf_sha[:10]
            # 书名：分拆合成的用书上的名字；清单里一个系列只对一个文件的用清单的规范名（去掉编者括号）；
            # 一个系列多个文件的（分册、分课）用文件名
            title = (unit["title"] or (nice_title(inv["series"], inv["author"]) if series_files[inv["series"]] == 1
                                       else clean_title(pdf.name)))
            files = [{"pdf": p.name, "json": j.name, "pdf_sha256": s, "json_sha256": sha256_file(j)}
                     for (_, p, j), s in zip(parts, shas)]
            meta = {"book_id": book_id, "title": title, "library": lib, **inv,
                    "files": {**files[0], "json_format": "paddleocr_vl_pages", "pdf_sha256": pdf_sha,
                              **({"parts": files} if len(files) > 1 else {})},
                    "admission": "已采纳", "source_location": f"{lib}_已校正"}
            m = re.search(r"初级综合（(Ⅰ|Ⅱ)\s*[）)]》?\s*第(\d+)课\s*教案", pdf.name)
            if m:  # 配套教案：一份一课，挂到教材对应的课
                meta["lesson"] = {"book": "dc_ec1" if m.group(1) == "Ⅰ" else "dc_ec2", "lesson_no": int(m.group(2))}
            pages = [page for _, _, j in parts for page in json.loads(j.read_text(encoding="utf-8"))]
            lessons = lessons_by_book.get(book_id)
        book_id = meta["book_id"]
        entry, passages, toc = build_book(pages, meta, lessons)
        for n in toc:   # 目录摘要（模型所写，只描述这一节讲什么；kb_toc_summaries.py 离线生成）
            summary = summaries.get((book_id, n["title"], n["pdf_start"]))
            if summary:
                n["summary"], n["summary_by"] = summary["summary"], summary["by"]
        catalog.append(entry)
        tocs[book_id] = toc
        all_passages += passages
        with (args.out / "passages" / f"{book_id}.jsonl").open("w", encoding="utf-8") as f:
            for p in passages:
                f.write(json.dumps(p, ensure_ascii=False) + "\n")
        print(f"  {entry['title'][:30]:<30} {entry['pages']:>4} 页 {entry['passages']:>5} 段 "
              f"印刷页 {entry['page_map']['printed_pages_found']:>4} 页  {entry['label'] or '（无标签）'}")
    catalog.sort(key=lambda b: (b["library"], b["files"]["pdf"]))
    (args.out / "catalog").mkdir(parents=True, exist_ok=True)
    (args.out / "catalog" / "kb_catalog.json").write_text(
        json.dumps({"version": time.strftime("%Y-%m-%d"), "books": catalog}, ensure_ascii=False, indent=1), encoding="utf-8")
    # 版本号随内容变：编号、印刷页、所在标题、身份标签任何一样变了都换新版本（引用时随原文存下）
    digest = hashlib.sha256("".join(f"{p['hit_id']}|{p['printed_page']}|{p['heading']}|{p['label']}\n"
                                    for p in all_passages).encode()).hexdigest()[:12]
    version_dir = args.out / "library" / f"{time.strftime('%Y%m%d')}-{digest}"
    version_dir.mkdir(parents=True, exist_ok=True)
    write_index(version_dir / "library.sqlite3", catalog, all_passages, tocs)
    record = {"version": version_dir.name, "built_at": time.strftime("%Y-%m-%d %H:%M"), "books": len(catalog),
              "passages": len(all_passages), "chars": sum(len(p["quote"]) for p in all_passages),
              "sources": {b["book_id"]: b["files"]["json_sha256"] for b in catalog}}
    (version_dir / "manifest.json").write_text(json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8")
    if not args.only:
        (args.out / "library" / "current.json").write_text(json.dumps({"version": version_dir.name}), encoding="utf-8")
    size = (version_dir / "library.sqlite3").stat().st_size / 1e6
    print(f"完成：{len(catalog)} 本，{len(all_passages)} 段，{record['chars'] // 10000} 万字；"
          f"索引 {size:.0f} MB；用时 {time.time() - t0:.0f} 秒 → {version_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
