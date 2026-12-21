"""中文 UNO。

- 玩法和普通 UNO 差一处：牌角不是 0–9 的数字，“词就当数字用”——每个词红黄绿蓝四种颜色各一张，
  同色或同一个词都能出，出牌要把词读出来。打牌就是在认词、读词。
- 一副：每个词四色各一张；每种颜色各一张跳过、反转、+2；万能 4 张（功能牌都能去掉）。6 个词正好 40 张。
- 牌面：汉字＋拼音、只有汉字、拼音、英文。每张牌上印颜色的名字（红、黄、绿、蓝），色弱的学生也分得清。
- A4 竖版一页 9 张（63×88 毫米，扑克牌大小，沿虚线剪开）；最后一张是规则卡，最后一页是牌背（双面打印时用）。
- 拼音走 pinyin_std（《等级标准》词表，一个音节一个空格），英文用本课词表里老师写的；排完从 PDF 里一张张读回核对。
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

A4_W, A4_H = 210.0, 297.0
CARD_W, CARD_H, COLS, ROWS = 63.0, 88.0, 3, 3
LEFT, TOP = (A4_W - COLS * CARD_W) / 2, (A4_H - ROWS * CARD_H) / 2
MIN_WORDS, MAX_WORDS = 3, 12
# 颜色：边框用亮的，字用深一点的（黄字印在白底上看不清）
COLORS = [("红", "red", (214, 48, 39), (176, 30, 24)), ("黄", "yellow", (240, 178, 0), (150, 100, 0)),
          ("绿", "green", (34, 139, 68), (24, 105, 48)), ("蓝", "blue", (25, 95, 190), (18, 70, 150))]
FACES = {"汉字＋拼音": ("hanzi", "pinyin"), "只有汉字": ("hanzi",), "拼音": ("pinyin",), "英文": ("english",)}
ACTIONS = (("跳过", "Skip", "skip"), ("反转", "Reverse", "reverse"), ("+2", "Draw 2", "draw2"))
INK, SOFT, CUT = (25, 25, 25), (110, 110, 110), (170, 170, 170)
RULES = [
    "每人 7 张，其余扣着放中间，翻开一张。",
    "轮到你：出一张和上一张同颜色、或者同一个词的牌，出牌时大声读出这个词；读错了把牌收回，再摸一张。",
    "没有能出的牌，就摸一张。",
    "跳过：下一个人停一轮。反转：换方向。+2：下一个人摸两张、停一轮。万能：什么时候都能出，出的人说一种颜色。",
    "只剩一张时喊“UNO”！先出完的人赢。",
]
RULES_EN = ("Same colour or same word.", "Say the word when you play it.")


class UnoError(ValueError):
    """给老师、给智能体看的：说清楚哪里不对、怎么改。"""


def _words(lesson, word_ids, words) -> list[dict]:
    if word_ids:
        if lesson is None:
            raise UnoError("这里没有绑定课包，不能从词表选词；把词直接写在 words 里。")
        try:
            picked = lesson.pick([str(i) for i in word_ids])
        except ValueError as exc:
            raise UnoError(str(exc)) from exc
        out = [{"id": w["id"], "hanzi": w["hanzi"], "pinyin": w["pinyin"], "english": w["english"]} for w in picked]
    else:
        out = []
        for raw in words or []:
            hanzi = re.sub(r"\s+", "", unicodedata.normalize("NFC", str(raw)))
            if hanzi and pinyin_std.HANZI.search(hanzi) and hanzi not in {w["hanzi"] for w in out}:
                ids = lesson.ids_for([hanzi]) if lesson is not None else {}
                word = lesson.word(ids[hanzi]) if hanzi in ids else None
                out.append({"id": word["id"] if word else "", "hanzi": hanzi,
                            "pinyin": word["pinyin"] if word else pinyin_std.word_reading(hanzi)["pinyin"],
                            "english": word["english"] if word else ""})
    if len(out) < MIN_WORDS:
        raise UnoError(f"UNO 至少要 {MIN_WORDS} 个词（这次 {len(out)} 个）。")
    if len(out) > MAX_WORDS:
        raise UnoError(f"一副 UNO 最多 {MAX_WORDS} 个词（这次 {len(out)} 个），分两副做。")
    long = [w["hanzi"] for w in out if len(w["hanzi"]) > 6]
    if long:
        raise UnoError(f"这几个太长了，牌上放不下：{'、'.join(long)}（一张牌最多 6 个字）。")
    return out


def deck(words: list[dict], actions: dict, wild: bool) -> list[dict]:
    """一副牌：每个词四色各一张；每种颜色的功能牌；万能。"""
    cards = []
    for color in COLORS:
        cards += [{"kind": "word", "color": color, "word": w} for w in words]
        cards += [{"kind": "action", "color": color, "action": a} for a in ACTIONS if actions.get(a[2])]
    if wild:
        cards += [{"kind": "wild"} for _ in range(4)]
    return cards


def _fit(pdf, family: str, text: str, size: float, width: float, smallest: float = 7.0) -> float:
    while size > smallest:
        pdf.set_font(family, size=size)
        if pdf.get_string_width(text) <= width:
            return size
        size -= 0.5
    return smallest


def _center(pdf, family: str, size: float, color, text: str, x: float, width: float, baseline: float) -> None:
    pdf.set_font(family, size=size)
    pdf.set_text_color(*color)
    pdf.text(x + (width - pdf.get_string_width(text)) / 2, baseline, text)


def _frame(pdf, x: float, y: float, color) -> None:
    pdf.set_draw_color(*CUT)
    pdf.set_line_width(0.2)
    pdf.set_dash_pattern(dash=1.2, gap=1.2)
    pdf.rect(x, y, CARD_W, CARD_H)
    pdf.set_dash_pattern()
    pdf.set_draw_color(*color)
    pdf.set_line_width(1.2)
    pdf.rect(x + 3, y + 3, CARD_W - 6, CARD_H - 6, round_corners=True, corner_radius=3)


def _band(pdf, x: float, y: float, h: float, colors) -> None:
    """一条色带：一种颜色，或者万能牌那样四种颜色各占一段。"""
    width = (CARD_W - 9) / len(colors)
    for i, color in enumerate(colors):
        pdf.set_fill_color(*color)
        pdf.rect(x + 4.5 + i * width, y, width, h, style="F")


def _card(pdf, card: dict, x: float, y: float, face: tuple) -> list[str]:
    """画一张牌，返回这张牌上应该读得回来的字。"""
    inner_w = CARD_W - 14
    if card["kind"] == "wild":
        _frame(pdf, x, y, INK)
        _band(pdf, x, y + 4.5, 10, [c[2] for c in COLORS])
        _band(pdf, x, y + CARD_H - 14.5, 10, [c[2] for c in COLORS])
        _center(pdf, "kai", 30, INK, "万能", x, CARD_W, y + CARD_H / 2 + 2)
        _center(pdf, "sans", 8.5, SOFT, "Wild · 出的人说一种颜色", x, CARD_W, y + CARD_H / 2 + 10)
        return ["万能"]
    name, english, bright, dark = card["color"]
    _frame(pdf, x, y, bright)
    _band(pdf, x, y + 4.5, 10, [bright])
    _band(pdf, x, y + CARD_H - 14.5, 10, [bright])
    label = f"{name} · {english}"
    _center(pdf, "sans", 9, (255, 255, 255), label, x, CARD_W, y + CARD_H - 7.8)
    expect = [name]
    if card["kind"] == "action":
        word, action_en, _key = card["action"]
        _center(pdf, "sans", 9, (255, 255, 255), word, x, CARD_W, y + 11.3)
        family = "sans" if word == "+2" else "kai"
        _center(pdf, family, 34 if word == "+2" else 30, dark, word, x, CARD_W, y + CARD_H / 2 + 3)
        _center(pdf, "sans", 10, SOFT, action_en, x, CARD_W, y + CARD_H / 2 + 11)
        return expect + [word]
    word = card["word"]
    shown = {"hanzi": word["hanzi"], "pinyin": word["pinyin"], "english": word["english"]}
    corner = shown[face[0]]
    corner_size = _fit(pdf, "kai" if face[0] == "hanzi" else "sans", corner, 9, inner_w)
    _center(pdf, "kai" if face[0] == "hanzi" else "sans", corner_size, (255, 255, 255), corner, x, CARD_W, y + 11.3)
    main = shown[face[0]]
    if face[0] == "hanzi":
        size = _fit(pdf, "kai", main, 40, inner_w)
        _center(pdf, "kai", size, dark, main, x, CARD_W, y + CARD_H / 2 + (0 if len(face) > 1 else 5))
    else:
        size = _fit(pdf, "sans", main, 22, inner_w)
        _center(pdf, "sans", size, dark, main, x, CARD_W, y + CARD_H / 2 + 3)
    expect.append(main)
    if len(face) > 1:
        sub = shown[face[1]]
        _center(pdf, "sans", _fit(pdf, "sans", sub, 13, inner_w), INK, sub, x, CARD_W, y + CARD_H / 2 + 12)
        expect.append(sub)
    return expect


def _rules(pdf, x: float, y: float) -> list[str]:
    _frame(pdf, x, y, SOFT)
    _center(pdf, "kai", 14, INK, "怎么玩", x, CARD_W, y + 14)
    pdf.set_font("sans", size=7.2)
    pdf.set_text_color(*INK)
    baseline, width = y + 21, CARD_W - 14
    for number, rule in enumerate(RULES, start=1):
        line, text = "", f"{number}. {rule}"
        for ch in text:
            if pdf.get_string_width(line + ch) > width:
                pdf.text(x + 7, baseline, line)
                baseline += 3.6
                line = "   " + ch
            else:
                line += ch
        pdf.text(x + 7, baseline, line)
        baseline += 4.6
    for i, line in enumerate(RULES_EN):
        _center(pdf, "sans", _fit(pdf, "sans", line, 6.8, CARD_W - 14), SOFT, line, x, CARD_W, y + CARD_H - 11 + i * 3.4)
    return ["怎么玩"]


def _back(pdf, x: float, y: float, title: str) -> None:
    _frame(pdf, x, y, (60, 60, 60))
    pdf.set_fill_color(245, 245, 245)
    pdf.rect(x + 3.6, y + 3.6, CARD_W - 7.2, CARD_H - 7.2, style="F", round_corners=True, corner_radius=3)
    _center(pdf, "sans", 20, INK, "中文 UNO", x, CARD_W, y + CARD_H / 2)
    _center(pdf, "kai", _fit(pdf, "kai", title, 12, CARD_W - 14), SOFT, title, x, CARD_W, y + CARD_H / 2 + 9)


def render(cards: list[dict], face: tuple, title: str, target: Path) -> tuple[list, int]:
    from fpdf import FPDF
    kai_path, kai_index = P.font_file("kai")
    sans_path, sans_index = P.font_file("sans")
    pdf = FPDF(orientation="P", unit="mm", format="A4")
    pdf.set_auto_page_break(False)
    pdf.set_margins(0, 0, 0)
    pdf.set_title(f"{title}（中文 UNO）")
    pdf.set_creator("备课系统 · 中文 UNO")
    pdf.set_lang("zh-CN")
    pdf.add_font("kai", "", str(kai_path), collection_font_number=kai_index)
    pdf.add_font("sans", "", str(sans_path), collection_font_number=sans_index)
    placed = []
    items = cards + [{"kind": "rules"}]
    per_page = COLS * ROWS
    for start in range(0, len(items), per_page):
        pdf.add_page()
        for slot, card in enumerate(items[start:start + per_page]):
            x, y = LEFT + (slot % COLS) * CARD_W, TOP + (slot // COLS) * CARD_H
            expect = _rules(pdf, x, y) if card["kind"] == "rules" else _card(pdf, card, x, y, face)
            placed.append((start + slot + 1, pdf.page - 1, (x, y, x + CARD_W, y + CARD_H), expect))
        pdf.set_font("sans", size=7)
        pdf.set_text_color(*SOFT)
        pdf.text(LEFT, A4_H - 4.5, f"{title} · 中文 UNO · 第 {pdf.page} 页 · 沿虚线剪开")
    pdf.add_page()   # 牌背：双面打印时每张正面的背面印这一页
    for slot in range(per_page):
        _back(pdf, LEFT + (slot % COLS) * CARD_W, TOP + (slot // COLS) * CARD_H, title)
    pdf.set_font("sans", size=7)
    pdf.set_text_color(*SOFT)
    pdf.text(LEFT, A4_H - 4.5, "牌背：双面打印时，每张正面的背面印这一页；单面打印可以不印")
    pdf.output(str(target))
    return placed, pdf.page


def verify(pdf_path: Path, placed: list) -> list[str]:
    """一张张从 PDF 里读回牌上的字（词、拼音、英文、颜色、功能），对不上的列出来。"""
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


def _reserve(folder: Path, name_part: str) -> tuple[Path, int]:
    directory = folder / S.MATERIAL_DIR
    directory.mkdir(parents=True, exist_ok=True)
    stem = "_".join(x for x in ("中文UNO", name_part) if x)
    versions = [int(m.group(1)) for p in directory.glob(f"{stem}_第*版.pdf") if (m := re.search(r"_第(\d+)版\.pdf$", p.name))]
    version = max(versions, default=0) + 1
    while True:
        target = directory / f"{stem}_第{version}版.pdf"
        try:
            os.close(os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            return target, version
        except FileExistsError:
            version += 1


def make_uno(folder: Path | None, work: Path, args: dict, *, lesson=None) -> dict:
    """做一副中文 UNO 的 PDF。args：word_ids（本课词表编号）或 words（直接写的词）、face（牌面）、
    skip / reverse / draw2 / wild（要不要这几种功能牌，默认都要）、title。"""
    if not folder:
        raise UnoError("服务端没有绑定任务文件夹，存不了 UNO 牌。")
    folder, work = Path(folder), Path(work)
    face_label = args.get("face") or "汉字＋拼音"
    if face_label not in FACES:
        raise UnoError("牌面只有“汉字＋拼音”“只有汉字”“拼音”“英文”四种。")
    face = FACES[face_label]
    words = _words(lesson, args.get("word_ids"), args.get("words"))
    if "english" in face:
        lacking = [w["hanzi"] for w in words if not w["english"]]
        if lacking:
            raise UnoError(f"这几个词还没写英文：{'、'.join(lacking)}。先去本课词表写上，或者换别的牌面。")
    actions = {key: args.get(key, True) is not False for _w, _e, key in ACTIONS}
    wild = args.get("wild", True) is not False
    cards = deck(words, actions, wild)
    given_title = S.plain_title(args.get("title"), "UNO牌", "UNO 牌", "中文UNO", "中文 UNO", "UNO")
    title = given_title or "、".join(w["hanzi"] for w in words[:3]) + ("等" if len(words) > 3 else "")
    sans_text = title + "".join(w["pinyin"] + w["english"] for w in words) + "".join(RULES) + "".join(RULES_EN) \
        + "中文 UNO 红黄绿蓝 red yellow green blue Skip Reverse Draw 2 Wild 出的人说一种颜色 第页沿虚线剪开牌背：双面打印时，每张正面的背面印这一页；单面打印可以不印"
    lacking = P.missing_glyphs(title + "".join(w["hanzi"] for w in words) + "万能跳过反转怎么玩", "kai") + P.missing_glyphs(sans_text, "sans")
    if lacking:
        raise UnoError(f"字体里没有这几个字，印出来会是方框，所以没排：{lacking}。换个写法，或者去掉这几个字。")
    name_part = S._name_part(given_title, 24) if given_title else S._name_part(title, 24)
    target, version = _reserve(folder, name_part)
    draft = target.with_name(f".{target.stem}.{os.getpid()}.part.pdf")
    try:
        placed, pages = render(cards, face, title, draft)
        problems = verify(draft, placed)
        if problems:
            raise UnoError("牌排出来了，但核对没通过，所以没交：" + "；".join(problems[:5]))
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
    n_words, n_actions = len(words) * 4, sum(actions.values()) * 4
    out = {
        "path": str(target.relative_to(folder)), "name": target.name, "title": title, "version": version, "pages": pages,
        "face": face_label, "cards": len(cards),
        "deck": f"{len(words)} 个词 × 4 色 = {n_words} 张" + (f"，功能牌 {n_actions} 张" if n_actions else "")
                + ("，万能 4 张" if wild else "") + f"，共 {len(cards)} 张；另有规则卡 1 张、牌背 1 页",
        "words": [{"hanzi": w["hanzi"], "pinyin": w["pinyin"], "english": w["english"]} for w in words],
        "rules": "同色或同一个词能出，出牌要把词读出来",
        "check": f"程序核对通过：{len(cards) + 1} 张牌上的字都从 PDF 里原样读回来了，字体已装进文件。",
        "job_id": job_id,
    }
    if lesson is not None:
        fields = ("hanzi",) + tuple(f for f in ("pinyin", "english") if f in face)   # 词换了总算受影响；拼音、英文印了才算
        material = lesson.record(
            f"UNO:{name_part}", "UNO", f"{title}（中文 UNO）", [out["path"]], [w["id"] for w in words if w["id"]],
            {"word_ids": [str(i) for i in args.get("word_ids") or []] or None, "words": args.get("words") or None,
             "face": face_label, "title": given_title, **actions, "wild": wild},
            fields=fields)
        out["material"] = {"id": material["id"], "v": material["v"]}
    return out
