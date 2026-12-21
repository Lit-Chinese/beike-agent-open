"""游戏卡片。

游戏模式里，采访卡、星星板这类材料没有现成工具能出时，智能体会自己写网页，
跟小工具出 PDF 的做法不一致，也没有核对。词卡、练习、UNO、字帖、部首卡照旧用各自的程序；这里管它们装不下的：
采访卡、任务卡、角色卡、记分板、规则卡这类“一张卡上写几行字”的材料。

- 每张卡：可选一个小标题，下面 1—8 行字。要学生填的地方直接写成“（　）”或“____”，原样印出来。
- 一页 1、2、4、6、8 张（A4 竖版，沿虚线剪开）；copies 是每张印几份（全班 20 人就写 20）。
- 要拼音就在有汉字的那一行上面注一行拼音，走 pinyin_std（《等级标准》词表，一个音节一个空格；这节课词表里老师确认过的读音优先）。
- 排完一张张从 PDF 里读回来核对（标题、每一行、拼音），字体装进文件；同样的标题和种类再做一次是新的一版，旧版留着。
"""
from __future__ import annotations

import os
import re
import time
import unicodedata
from pathlib import Path

import pinyin_std
import print_cards as P
import simple_tools as S

A4_W, A4_H, MARGIN = 210.0, 297.0, 10.0
GRIDS = {1: (1, 1), 2: (1, 2), 4: (2, 2), 6: (2, 3), 8: (2, 4)}
MAX_CARDS, MAX_LINES, MAX_CHARS, MAX_COPIES, MAX_TOTAL = 40, 8, 40, 40, 400
INK, SOFT, CUT = (25, 25, 25), (110, 110, 110), (170, 170, 170)


class GameCardError(ValueError):
    """给老师、给智能体看的：说清楚哪里不对、怎么改。"""


def _text(value, limit: int, what: str) -> str:
    text = re.sub(r"\s+", " ", unicodedata.normalize("NFC", str(value or ""))).strip()
    if len(text) > limit:
        raise GameCardError(f"{what}太长了（{len(text)} 个字），一行最多 {limit} 个字，拆成两行。")
    return text


def read_cards(raw) -> list[dict]:
    if not isinstance(raw, list) or not raw:
        raise GameCardError("cards 要写成一张张卡：[{heading（可不写）, lines：[第一行, 第二行……]}]。")
    if len(raw) > MAX_CARDS:
        raise GameCardError(f"一次最多 {MAX_CARDS} 种卡；要印很多份同样的卡用 copies。")
    cards = []
    for n, item in enumerate(raw, 1):
        item = item if isinstance(item, dict) else {"lines": [item]}
        lines = item.get("lines") if isinstance(item.get("lines"), list) else [item.get("lines")]
        lines = [_text(line, MAX_CHARS, f"第 {n} 张卡的第 {i} 行") for i, line in enumerate(lines, 1)]
        lines = [line for line in lines if line]
        if not lines:
            raise GameCardError(f"第 {n} 张卡没有内容。")
        if len(lines) > MAX_LINES:
            raise GameCardError(f"第 {n} 张卡 {len(lines)} 行，一张最多 {MAX_LINES} 行；分成两张卡。")
        cards.append({"heading": _text(item.get("heading"), 20, f"第 {n} 张卡的小标题"), "lines": lines})
    return cards


def _with_pinyin(cards: list[dict], overrides: dict) -> list[str]:
    """有汉字的行上面注拼音；返回要老师核对的多音字。"""
    check = []
    for card in cards:
        card["pinyin"] = []
        for line in card["lines"]:
            if not pinyin_std.HANZI.search(line):
                card["pinyin"].append("")
                continue
            out = pinyin_std.standard_pinyin(line, overrides)
            card["pinyin"].append(out["pinyin"])
            check += [f"{p}（{line}）" for p in out.get("polyphones", [])]
    return list(dict.fromkeys(check))


def _fit(pdf, family: str, text: str, size: float, width: float, smallest: float) -> float:
    while size > smallest:
        pdf.set_font(family, size=size)
        if pdf.get_string_width(text) <= width:
            return size
        size -= 0.5
    pdf.set_font(family, size=smallest)
    return smallest if pdf.get_string_width(text) <= width else 0


def _card(pdf, card: dict, x: float, y: float, w: float, h: float, pinyin: bool) -> list[str]:
    pdf.set_draw_color(*CUT)
    pdf.set_line_width(0.2)
    pdf.set_dash_pattern(dash=1.2, gap=1.2)
    pdf.rect(x, y, w, h)
    pdf.set_dash_pattern()
    pad, expect = 5.0, []
    top = y + pad
    if card["heading"]:
        size = _fit(pdf, "sans", card["heading"], 13, w - 2 * pad, 8)
        if not size:
            raise GameCardError(f"小标题“{card['heading']}”在这么小的卡上放不下，改短一点，或者一页少放几张。")
        pdf.set_text_color(*SOFT)
        pdf.text(x + pad, top + size * P.PT, card["heading"])
        expect.append(card["heading"])
        top += size * P.PT + 3
    rows = len(card["lines"])
    room = (y + h - pad) - top
    unit = room / rows                                    # 一行（连同上面的拼音）能占多高
    size = min(22.0, unit / P.PT / (1.9 if pinyin else 1.35))
    for i, line in enumerate(card["lines"]):
        fitted = _fit(pdf, "kai", line, size, w - 2 * pad, 8)
        if not fitted:
            raise GameCardError(f"“{line}”在这么小的卡上一行放不下：改短，拆成两行，或者一页少放几张。")
        base = top + unit * i + unit * 0.5 + fitted * P.PT * (0.75 if pinyin else 0.35)
        if pinyin and card["pinyin"][i]:
            py_size = _fit(pdf, "sans", card["pinyin"][i], fitted * 0.55, w - 2 * pad, 6)
            if not py_size:
                raise GameCardError(f"“{line}”的拼音一行放不下：改短，或者一页少放几张。")
            pdf.set_text_color(*SOFT)
            pdf.text(x + pad, base - fitted * P.PT * 1.05, card["pinyin"][i])
            expect.append(card["pinyin"][i])
            pdf.set_font("kai", size=fitted)
        pdf.set_text_color(*INK)
        pdf.text(x + pad, base, line)
        expect.append(line)
    return expect


def render(cards: list[dict], per_page: int, copies: int, title: str, kind: str, pinyin: bool, target: Path) -> tuple[list, int]:
    from fpdf import FPDF
    kai_path, kai_index = P.font_file("kai")
    sans_path, sans_index = P.font_file("sans")
    pdf = FPDF(orientation="P", unit="mm", format="A4")
    pdf.set_auto_page_break(False)
    pdf.set_margins(0, 0, 0)
    pdf.set_title(f"{title}（{kind}）")
    pdf.set_creator(f"备课系统 · {kind}")
    pdf.set_lang("zh-CN")
    pdf.add_font("kai", "", str(kai_path), collection_font_number=kai_index)
    pdf.add_font("sans", "", str(sans_path), collection_font_number=sans_index)
    cols, rows = GRIDS[per_page]
    w, h = (A4_W - 2 * MARGIN) / cols, (A4_H - 2 * MARGIN - 6) / rows
    items = [card for card in cards for _ in range(copies)]
    placed = []
    for start in range(0, len(items), per_page):
        pdf.add_page()
        for slot, card in enumerate(items[start:start + per_page]):
            x, y = MARGIN + (slot % cols) * w, MARGIN + (slot // cols) * h
            expect = _card(pdf, card, x, y, w, h, pinyin)
            placed.append((start + slot + 1, pdf.page - 1, (x, y, x + w, y + h), expect))
        pdf.set_font("sans", size=7)
        pdf.set_text_color(*SOFT)
        pdf.text(MARGIN, A4_H - 5, f"{title} · {kind} · 第 {pdf.page} 页 · 沿虚线剪开")
    pdf.output(str(target))
    return placed, pdf.page


def verify(pdf_path: Path, placed: list) -> list[str]:
    """一张张从 PDF 里读回卡上的字，对不上的列出来。"""
    import pypdfium2 as pdfium
    problems = []
    k = 72 / 25.4
    doc = pdfium.PdfDocument(str(pdf_path))
    try:
        for number, page, (x0, y0, x1, y1), expect in placed:
            got = P._squash(doc[page].get_textpage().get_text_bounded(left=x0 * k, bottom=(A4_H - y1) * k,
                                                                      right=x1 * k, top=(A4_H - y0) * k))
            for text in expect:
                if P._squash(text) not in got:
                    problems.append(f"第 {number} 张的「{text}」没能从 PDF 里原样读回来")
    finally:
        doc.close()
    if b"/FontFile" not in Path(pdf_path).read_bytes():
        problems.append("字体没装进 PDF（换台电脑打开会走样）")
    return problems


def _reserve(folder: Path, kind: str, name_part: str) -> tuple[Path, int]:
    directory = folder / S.MATERIAL_DIR
    directory.mkdir(parents=True, exist_ok=True)
    stem = "_".join(x for x in (S._name_part(kind, 8), name_part) if x)
    versions = [int(m.group(1)) for p in directory.glob(f"{stem}_第*版.pdf") if (m := re.search(r"_第(\d+)版\.pdf$", p.name))]
    version = max(versions, default=0) + 1
    while True:
        target = directory / f"{stem}_第{version}版.pdf"
        try:
            os.close(os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            return target, version
        except FileExistsError:
            version += 1


def make_game_cards(folder: Path | None, work: Path, args: dict, *, lesson=None) -> dict:
    """做一份游戏卡片 PDF。args：cards（每张 {heading, lines}）、kind（采访卡、任务卡、记分板……）、per_page（1/2/4/6/8）、
    copies（每张印几份）、pinyin（要不要注拼音）、title。"""
    if not folder:
        raise GameCardError("服务端没有绑定任务文件夹，存不了卡片。")
    folder, work = Path(folder), Path(work)
    cards = read_cards(args.get("cards"))
    kind = _text(args.get("kind") or "游戏卡片", 8, "种类名") or "游戏卡片"
    try:
        per_page = int(args.get("per_page") or 4)
        copies = int(args.get("copies") or 1)
    except (TypeError, ValueError):
        raise GameCardError("per_page、copies 要写数字。") from None
    if per_page not in GRIDS:
        raise GameCardError("一页只能放 1、2、4、6、8 张。")
    if not 1 <= copies <= MAX_COPIES:
        raise GameCardError(f"每张最多印 {MAX_COPIES} 份。")
    if len(cards) * copies > MAX_TOTAL:
        raise GameCardError(f"一共 {len(cards) * copies} 张，太多了；一次最多 {MAX_TOTAL} 张。")
    pinyin = bool(args.get("pinyin"))
    overrides = {w["hanzi"]: w["pinyin"] for w in (lesson.words() if lesson is not None else []) if w.get("pinyin")}
    check = _with_pinyin(cards, overrides) if pinyin else []
    given_title = S.plain_title(args.get("title"), kind)
    title = given_title or cards[0]["heading"] or cards[0]["lines"][0][:12]
    all_text = "".join(c["heading"] + "".join(c["lines"]) for c in cards)
    lacking = P.missing_glyphs(all_text, "kai") + P.missing_glyphs(
        title + kind + "".join("".join(c.get("pinyin", [])) for c in cards) + "第页沿虚线剪开·", "sans")
    if lacking:
        raise GameCardError(f"字体里没有这几个字，印出来会是方框，所以没排：{lacking}。换个写法，或者去掉这几个字。")
    name_part = S._name_part(title, 24)
    target, version = _reserve(folder, kind, name_part)
    draft = target.with_name(f".{target.stem}.{os.getpid()}.part.pdf")
    try:
        placed, pages = render(cards, per_page, copies, title, kind, pinyin, draft)
        problems = verify(draft, placed)
        if problems:
            raise GameCardError("卡片排出来了，但核对没通过，所以没交：" + "；".join(problems[:5]))
        os.replace(draft, target)
    except BaseException:
        draft.unlink(missing_ok=True)
        target.unlink(missing_ok=True)
        raise
    job_id = str(int(time.time() * 1000))
    try:
        P.previews(target, work / "previews" / job_id)
    except Exception:   # 小图只给网页看，出不来不影响 PDF
        pass
    out = {
        "path": str(target.relative_to(folder)), "name": target.name, "title": title, "kind": kind, "version": version,
        "pages": pages, "per_page": per_page, "cards": len(cards), "copies": copies, "total": len(cards) * copies,
        **({"to_check": check} if check else {}),
        "check": f"程序核对通过：{len(cards) * copies} 张卡上的字" + ("和拼音" if pinyin else "")
                 + "都从 PDF 里原样读回来了，字体已装进文件。",
        "job_id": job_id,
    }
    if lesson is not None:
        used = [w["id"] for w in lesson.words() if w["hanzi"] in all_text]
        material = lesson.record(   # 课包里的种类统一记“游戏卡片”（接着改、按新词表重做都走这一个程序），标题带上具体是什么卡
            f"游戏卡片:{kind}:{name_part}", "游戏卡片", f"{title}（{kind}）", [out["path"]], used,
            {"cards": [{"heading": c["heading"], "lines": c["lines"]} for c in cards], "kind": kind, "per_page": per_page,
             "copies": copies, "pinyin": pinyin, "title": given_title},
            fields=("hanzi", "pinyin") if pinyin else ("hanzi",))
        out["material"] = {"id": material["id"], "v": material["v"]}
    return out
