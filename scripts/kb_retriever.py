#!/usr/bin/env python3
"""知识库检索层 —— 给 chain_lookup 用的"翻书"后端。

**为什么要有这一层**：模型如果自己重打原话，就会漂移；而规矩是「原话不许改写、
页码必须真」。所以引用一律按 `hit_id` 走，原话由本层直接取——
**漂移在结构上不可能发生**。

**注意**：这里的相关度排序与 READING_GUIDE §八「不许给路径打分或排名」是两回事。
那条管的是**走图择优**（选哪条教学路径），检索本来就要排相关度。
本层只负责把书翻到，选不选、怎么用，仍然是模型的判断。

后端是可插拔的：

    ChainEvidenceStore   ← 现在能用：按当前图纸实际收集引文；只证明图内可取回
    （预留）真知识库      ← 原件与校正正文完成映射后再接入

新增后端只需实现 Retriever 的两个方法，见文件末尾的 KnowledgeBaseStore 骨架。
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol, runtime_checkable

from kb_publication import PublicationStore
from kb_weknora import WeKnoraSearch, KBUnavailable, KBAuthError, KBTimeout

NESTED = Path(__file__).resolve().parents[1] / "data/chain/canonical/nested"


@dataclass
class Passage:
    """一条可引用的原话。book/page/quote 三样是对教师显示的，其余内部用。"""
    hit_id: str
    book: str
    quote: str
    author: str | None = None
    page: int | None = None
    kind: str = ""            # rationale／practice／guard／evidence
    status: str | None = None  # 实际采用／原计划／专家建议…（tree.json 原生词表）
    did: str | None = None     # 教师真做了什么（只有做法记录有）
    outcome: str | None = None
    where: str = ""            # 挂在图上哪里——内部溯源用，不给教师看
    source_name: str = ""      # 哪个后端给的
    source_revision: str = ""  # 图纸发布件的内容摘要；引用时随原文保存
    edition: str | None = None
    pdf_page: int | None = None
    file_id: str | None = None
    source_verification: str = "已找到引文；原件未核验"
    label: str | None = None     # 身份标签：【教材原文】【编者荣继华这么安排】【崔永华主张】……
    heading: str | None = None   # 这段在书里哪一章、哪一课、哪个板块

    def cite(self) -> dict:
        """引用快照保留证据身份与版本，供旧任务重新读取。"""
        return {"hit_id": self.hit_id, "book": self.book, "author": self.author,
                "page": self.page, "quote": self.quote,
                "edition": self.edition, "pdf_page": self.pdf_page,
                "file_id": self.file_id,
                "source_name": self.source_name,
                "source_revision": self.source_revision,
                "source_verification": self.source_verification,
                "label": self.label, "heading": self.heading}


@runtime_checkable
class Retriever(Protocol):
    name: str
    def search(self, query: str, k: int = 5, book: str | None = None
               ) -> list[tuple[float, Passage]]: ...
    def get(self, hit_id: str) -> Passage | None: ...


# ─────────────────────────────────────────────────────────────
# 中文检索：字符二元组 + IDF。零依赖，够用。
# ─────────────────────────────────────────────────────────────
def grams(s: str) -> list[str]:
    s = re.sub(r"[\s，。；：、（）()「」『』“”‘’…—·\-]+", "", s)
    return [s[i:i + 2] for i in range(len(s) - 1)] or ([s] if s else [])


class _GramIndex:
    def __init__(self, docs: list[str]):
        self.df: dict[str, int] = defaultdict(int)
        self.doc_grams: list[set[str]] = []
        for d in docs:
            g = set(grams(d))
            self.doc_grams.append(g)
            for x in g:
                self.df[x] += 1
        self.n = max(len(docs), 1)

    def score(self, query: str, i: int) -> float:
        qg = set(grams(query))
        if not qg or not self.doc_grams[i]:
            return 0.0
        hit = qg & self.doc_grams[i]
        s = sum(math.log(1 + self.n / (1 + self.df[g])) for g in hit)
        return s / math.sqrt(len(self.doc_grams[i]))


# ─────────────────────────────────────────────────────────────
# 后端一：图上自带的原话与做法（今天就能跑）
# ─────────────────────────────────────────────────────────────
class ChainEvidenceStore:
    name = "chain"

    def __init__(self, root: Path = NESTED):
        self.passages: list[Passage] = []
        self._by_id: dict[str, Passage] = {}
        for f in sorted(root.glob("*.json")):
            raw = f.read_bytes()
            node = json.loads(raw)
            self._collect(node, node.get("node_id", f.stem),
                          revision=hashlib.sha256(raw).hexdigest()[:16])
        # 检索面 = 原话 + 做法描述：做法里常有原话没有的具体动作
        self._idx = _GramIndex([f"{p.quote} {p.did or ''}" for p in self.passages])

    def _collect(self, obj, node_id: str, where: str = "", revision: str = "") -> None:
        if isinstance(obj, dict):
            if obj.get("quote"):
                pid = hashlib.sha1(
                    f"{obj.get('book')}|{obj.get('book_page')}|{obj['quote']}"
                    .encode()).hexdigest()[:10]
                if pid not in self._by_id:
                    p = Passage(
                        hit_id=pid, book=obj.get("book") or "（未记书名）",
                        quote=obj["quote"], author=obj.get("author"),
                        page=obj.get("book_page"),
                        kind=obj.get("contributes") or "evidence",
                        status=obj.get("status"), did=obj.get("did"),
                        outcome=obj.get("outcome"),
                        where=where or node_id, source_name=self.name,
                        source_revision=revision)
                    self.passages.append(p)
                    self._by_id[pid] = p
            here = obj.get("label") or obj.get("q_id") or where
            for v in obj.values():
                self._collect(v, node_id, here if isinstance(here, str) else where,
                              revision)
        elif isinstance(obj, list):
            for v in obj:
                self._collect(v, node_id, where, revision)

    def search(self, query: str, k: int = 5, book: str | None = None):
        out = []
        for i, p in enumerate(self.passages):
            if book and book not in p.book:
                continue
            s = self._idx.score(query, i)
            if s > 0:
                out.append((s, p))
        out.sort(key=lambda x: -x[0])
        return out[:k]

    def get(self, hit_id: str) -> Passage | None:
        return self._by_id.get(hit_id)


# ─────────────────────────────────────────────────────────────
# 后端二（预留）：真知识库
# ─────────────────────────────────────────────────────────────
class KnowledgeBaseStore:
    """WeKnora ranks; the immutable local publication supplies the exact text."""
    name = "kb"

    def __init__(self, root: Path | None = None):
        self.root = Path(root or os.environ.get("BEIKE_KB_ROOT", str(NESTED.parents[2] / "kb")))
        self.publication = PublicationStore(self.root)
        base = os.environ.get("KB_WEKNORA_BASE_URL", "")
        self.remote = WeKnoraSearch(
            base, os.environ.get("KB_WEKNORA_API_KEY", ""),
            [item for item in os.environ.get("KB_WEKNORA_BASE_IDS", "").split(",") if item],
            self.root / "weknora_mapping.jsonl",
            os.environ.get("KB_WEKNORA_TENANT_ID"),
            float(os.environ.get("KB_WEKNORA_TIMEOUT", "8"))) if base else None

    def _passage(self, row: dict) -> Passage:
        return Passage(hit_id=row["hit_id"], book=row["book"], quote=row["text"],
                       author=row.get("author"), page=row.get("book_page"),
                       kind=row.get("kind", ""), where=row.get("block_id", ""),
                       source_name=self.name, source_revision=row["source_revision"],
                       edition=row.get("edition"), pdf_page=row.get("pdf_page"),
                       file_id=row.get("file_id"),
                       source_verification=row["source_verification"])

    def search(self, query: str, k: int = 5, book: str | None = None):
        if self.remote is None:
            return []
        ids = self.remote.search_ids(query, k)
        rows = [self.publication.get(hit_id) for hit_id in ids]
        return [(1 / (i + 1), self._passage(row)) for i, row in enumerate(rows)
                if row and row["text"].strip() and (not book or book == row["book"])]

    def get(self, hit_id: str) -> Passage | None:
        row = self.publication.get(hit_id)
        return self._passage(row) if row else None

    def lesson(self, lesson_id: str) -> list[dict]:
        return self.publication.lesson(lesson_id)


# ─────────────────────────────────────────────────────────────
# 后端三：书库（A、B 两库 133 份，自建关键词索引）
# ─────────────────────────────────────────────────────────────
class LibraryStore:
    """kb_library.py 离线建好的书库；原话、印刷页、身份标签都从书库取。"""
    name = "library"

    def __init__(self, library=None):
        from kb_library_store import Library, VERIFICATION
        self.library = library or Library()
        self.verification = VERIFICATION

    def _passage(self, row: dict) -> Passage:
        return Passage(hit_id=row["hit_id"], book=row["book"], quote=row["quote"], author=row.get("author"),
                       page=row.get("printed_page"), kind=row.get("kind", ""), where=row.get("heading") or "",
                       source_name=self.name, source_revision=row["source_revision"],
                       pdf_page=row.get("pdf_page"), file_id=(row.get("pdf_sha256") or "")[:16] or None,
                       source_verification=row.get("verification") or self.verification, label=row.get("label"),
                       heading=row.get("heading"))

    def search(self, query: str, k: int = 5, book: str | None = None):
        ids = None
        if book:
            found = self.library.book(book)
            if not found:
                return []
            ids = [found["book_id"]]
        return [(score, self._passage(row)) for score, row in self.library.search(query, k=k, book_ids=ids)]

    def get(self, hit_id: str) -> Passage | None:
        row = self.library.get(hit_id)
        return self._passage(row) if row else None


# ─────────────────────────────────────────────────────────────
# 注册表：新后端从这里插进来
# ─────────────────────────────────────────────────────────────
REGISTRY: dict[str, Retriever] = {}


def register(r: Retriever) -> None:
    REGISTRY[r.name] = r


def _ensure() -> None:
    if not REGISTRY:
        register(ChainEvidenceStore())
        store = LibraryStore()
        if store.library.available:
            register(store)
        register(KnowledgeBaseStore())


def library() -> "LibraryStore | None":
    _ensure()
    return REGISTRY.get("library")


def search(query: str, k: int = 5, book: str | None = None,
           source: str | None = None) -> list[Passage]:
    """Fuse each backend's ranks; raw scores from different systems are incomparable."""
    if not 1 <= k <= 20:
        raise ValueError("k must be between 1 and 20")
    _ensure()
    fused: dict[str, tuple[float, Passage]] = {}
    for name, r in REGISTRY.items():
        if source and name != source:
            continue
        if (source == "kb" and isinstance(r, KnowledgeBaseStore)
                and r.remote is None):
            raise KBUnavailable("WeKnora 未配置；正式知识库检索不可用")
        ranked = r.search(query, k=k, book=book)
        for rank, (_, passage) in enumerate(ranked, 1):
            old = fused.get(passage.hit_id)
            fused[passage.hit_id] = ((old[0] if old else 0) + 1 / (60 + rank), passage)
    return [p for _, p in sorted(fused.values(), key=lambda x: -x[0])[:k]]


def get(hit_id: str) -> Passage | None:
    _ensure()
    for r in REGISTRY.values():
        p = r.get(hit_id)
        if p:
            return p
    return None


def verify(src: dict) -> str:
    """核对一条**手工填的**出处。按 hit_id 引的不用核——原话本来就是系统取的。

    verbatim   原话在语料里逐字找得到 → 可信
    page_only  书和页码对得上，但这句话语料里没有 → 可能是同页别处，也可能是编的
    unknown    书页都对不上 → 语料里没有这本书／这一页，无法核对
    """
    _ensure()
    q, book, page = src.get("quote", ""), src.get("book", ""), src.get("page")
    page_seen = False
    if not q or not book or page is None:
        return "unknown"
    for r in REGISTRY.values():
        published = [r._passage(row) for row in r.publication.page(book, page)] \
            if isinstance(r, KnowledgeBaseStore) else []
        if isinstance(r, LibraryStore):
            quotes = r.library.page_quotes(book, page)
            page_seen = page_seen or bool(quotes)
            if any(q in text for text in quotes):
                return "verbatim"
        for p in list(getattr(r, "passages", [])) + published:
            if book == p.book and page == p.page:
                page_seen = True
                if q in p.quote:
                    return "verbatim"
    return "page_only" if page_seen else "unknown"


if __name__ == "__main__":
    import sys
    _ensure()
    n = len(REGISTRY["chain"].passages)
    q = " ".join(sys.argv[1:]) or "领读该由谁来带"
    print(f"图上语料 {n} 条 ｜ 知识库后端：未接（如实返回空）\n查：{q}\n")
    for p in search(q, k=5):
        who = f"{p.author} " if p.author else ""
        print(f"[{p.hit_id}] {who}《{p.book}》书 {p.page} 页  〔{p.kind}〕")
        print(f"         「{p.quote[:64]}」")
        if p.did:
            print(f"         做法：{p.did[:60]}")
