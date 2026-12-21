#!/usr/bin/env python3
"""目录摘要（《知识库建设方案》21.2a、21.4）：每本书最上面一级的章节，各用一句话说这一节讲什么。
只描述，不评价、不给建议；结果标“模型所写”。离线跑一次，存 data/kb/derived/toc_summaries.jsonl，
kb_library.py 入库时并进目录，kb_toc 显示。

    python3 kb_toc_summaries.py [--limit N] [--workers 8]

断了重跑只补没做完的。用 DeepSeek 官方接口（deepseek-flash）；密钥取环境变量 DEEPSEEK_API_KEY，
没有就读本机 dsh 存的 ~/.dsh/.credentials.yaml（只在内存里用，不打印）。
建议闲时跑：北京时间工作日 9—12 点、14—18 点以外，价格是忙时的一半。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from kb_library_store import Library

PROJECT = Path(__file__).resolve().parents[1]
OUT = PROJECT / "data/kb/derived/toc_summaries.jsonl"
MODEL, API = "deepseek-flash", "https://api.deepseek.com/chat/completions"
PRICE = {"miss": 1.0, "hit": 0.02, "out": 4.0}   # 元/百万 tokens，闲时（2026-09-10 起的官方价）
SYSTEM = ("你给一本书的目录写摘要。读给出的这一节原文，用一句话（不超过 60 个汉字）说这一节讲什么内容。"
          "只描述内容，不评价好坏，不给使用建议，不写原文里没有的东西。直接输出这一句话，不加任何前缀。")
MAX_TEXT, MAX_NODES = 3000, 80


def api_key() -> str:
    key = os.environ.get("DEEPSEEK_API_KEY")
    if key:
        return key
    saved = (Path.home() / ".dsh" / ".credentials.yaml").read_text(encoding="utf-8")
    m = re.search(r"DEEPSEEK_API_KEY:\s*['\"]?([^'\"\s]+)", saved)
    if not m:
        raise SystemExit("没找到 DeepSeek 密钥：设环境变量 DEEPSEEK_API_KEY，或先在 dsh 里存好。")
    return m.group(1)


def pick_nodes(lib: Library) -> list[dict]:
    """每本书取最上面一级（不足 5 条再加下一级）；顶层超过 80 条的是逐条词条的手册，标题本身就是索引，不做。"""
    items = []
    with sqlite3.connect(f"file:{lib.path}?mode=ro", uri=True) as db:
        for book in lib.books():
            if book["book_id"] in ("dc_ec1", "dc_ec2"):   # 教材两册按课已有生词、语法点，不另写
                continue
            nodes = db.execute("SELECT level, title, pdf_start, pdf_end, printed_start, printed_end "
                               "FROM toc WHERE book_id=? ORDER BY node", (book["book_id"],)).fetchall()
            if not nodes:
                continue
            top = min(n[0] for n in nodes)
            chosen = [n for n in nodes if n[0] == top]
            if len(chosen) < 5:
                chosen = [n for n in nodes if n[0] in (top, top + 1)]
            if len(chosen) > MAX_NODES:
                continue
            for level, title, start, end, p_start, p_end in chosen:
                rows = db.execute("SELECT heading, quote FROM passages WHERE book_id=? AND pdf_page BETWEEN ? AND ? "
                                  "ORDER BY pdf_page, seq", (book["book_id"], start, end)).fetchall()
                # 这一节从某页中间开始的：那一页标题前面的几段属于上一节，不算进来
                first = next((i for i, (heading, _) in enumerate(rows) if title in (heading or "")), 0)
                text = "\n".join(quote for _, quote in rows[first:])[:MAX_TEXT]
                if len(re.sub(r"\s", "", text)) < 30:
                    continue
                items.append({"book_id": book["book_id"], "book": book["title"], "title": title, "level": level,
                              "pdf_start": start, "pdf_end": end, "printed_start": p_start, "printed_end": p_end,
                              "text": text})
    return items


def summarize(key: str, item: dict) -> tuple[str, dict]:
    pages = (f"书 {item['printed_start']}—{item['printed_end']} 页" if item["printed_start"] else
             f"PDF 第 {item['pdf_start']}—{item['pdf_end']} 页")
    body = {"model": MODEL, "temperature": 0.2, "max_tokens": 200,
            "thinking": {"type": "disabled"},   # 一句话的活不用先思考；开着会把输出额度耗在思考上，正文变空
            "messages": [{"role": "system", "content": SYSTEM},
                         {"role": "user", "content": f"书名：《{item['book']}》\n这一节：{item['title']}（{pages}）\n"
                                                     f"原文（节选）：\n{item['text']}"}]}
    request = urllib.request.Request(API, data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(request, timeout=120) as response:
                data = json.loads(response.read())
            text = (data["choices"][0]["message"].get("content") or "").strip()
            text = re.sub(r"^(这一节|本节|这节)[:：]?\s*", "", text).strip().strip("“”\"")
            if text:
                return text, data.get("usage") or {}
        except Exception as error:   # 网络或限流：退避重试
            if attempt == 3:
                raise RuntimeError(f"{item['book']} / {item['title']}：{error}") from error
        time.sleep(2 ** attempt)
    raise RuntimeError(f"{item['book']} / {item['title']}：模型没有给出摘要")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="目录摘要：每节一句话，只描述不评价")
    ap.add_argument("--limit", type=int, help="只做前几节（试跑用）")
    ap.add_argument("--workers", type=int, default=8)
    args = ap.parse_args(argv)
    lib = Library()
    done = set()
    if OUT.exists():
        for line in OUT.read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            done.add((row["book_id"], row["title"], row["pdf_start"]))
    todo = [i for i in pick_nodes(lib) if (i["book_id"], i["title"], i["pdf_start"]) not in done]
    if args.limit:
        todo = todo[:args.limit]
    print(f"要做 {len(todo)} 节（已做过 {len(done)} 节）")
    key, lock, usage = api_key(), threading.Lock(), {"miss": 0, "hit": 0, "out": 0}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    failed = 0
    with OUT.open("a", encoding="utf-8") as out, ThreadPoolExecutor(args.workers) as pool:
        futures = {pool.submit(summarize, key, item): item for item in todo}
        for count, future in enumerate(as_completed(futures), 1):
            item = futures[future]
            try:
                summary, used = future.result()
            except Exception as error:
                failed += 1
                print(f"  没做成：{error}")
                continue
            hit = used.get("prompt_cache_hit_tokens", 0)
            with lock:
                usage["hit"] += hit
                usage["miss"] += used.get("prompt_tokens", 0) - hit
                usage["out"] += used.get("completion_tokens", 0)
                out.write(json.dumps({"book_id": item["book_id"], "title": item["title"], "pdf_start": item["pdf_start"],
                                      "level": item["level"], "summary": summary, "by": f"模型所写（{MODEL}）",
                                      "made_at": time.strftime("%Y-%m-%d %H:%M")}, ensure_ascii=False) + "\n")
                out.flush()
            if count % 100 == 0 or count == len(todo):
                print(f"  {count}/{len(todo)}")
    cost = sum(usage[k] * PRICE[k] for k in usage) / 1e6
    print(f"完成 {len(todo) - failed} 节，没做成 {failed} 节；输入 {usage['miss'] + usage['hit']:,} tokens"
          f"（缓存命中 {usage['hit']:,}），输出 {usage['out']:,} tokens；按闲时价约 {cost:.2f} 元")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
