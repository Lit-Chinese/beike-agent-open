"""部首卡。

- 大字上的部首一个颜色、其余部分黑色；旁边拆开画：部首一格、其余一格（你 = 亻 + 尔），都画在它在字里原来的位置。
- 哪几笔是部首，笔顺数据里本来就标着（radStrokes），不用联网。
- 《等级标准》3000 个字里 2740 个标了部首。剩下 260 个不全是独体字：人、口、山、水是，哥、就、前、最不是
  （没标部首不等于独体字）。所以只有确认过的独体字（下面 SINGLES）卡上标“独体字”；其余没标部首的字只画大字、不拆，
  卡上不写结论，交给老师的说明里点名这几个字没拆。
- 部首的名字（单人旁、木字旁……）数据里没有：卡上留一条横线，老师或学生自己写。
- 字从本课词表来（勾词拆成单字，同一个字只做一张；点一下哪个字这次不做），也能直接打字；拼音走 pinyin_std，
  从哪个词来用那个词里的读音，卡上写出自哪个词（有英文的带上英文）。
- A4 竖版一页 6 张或 4 张，沿虚线剪开。排完核对：读回拼音、出处；再看墨——大字和部首格里有颜色、其余格里有黑字、
  部首格里没有黑字、其余格里没有颜色；独体字只有黑字。
"""
from __future__ import annotations

import os
import re
import time
from pathlib import Path

import copybook as CB
import print_cards as P
import simple_tools as S

A4_W, A4_H, MARGIN = 210.0, 297.0, 12.0
PER_PAGE = {6: (2, 3), 4: (2, 2)}
RADICAL, INK, SOFT, CUT = (29, 110, 140), (25, 25, 25), (110, 110, 110), (170, 170, 170)


class RadicalError(ValueError):
    """给老师、给智能体看的：说清楚哪里不对、怎么改。"""


# 笔顺数据没标部首的 260 个《等级标准》字里，确认是独体字的（不是两个以上部件合成的）
SINGLES = frozenset(
    "八白车大东儿二方飞非风工火几见口来马毛门米面牛女气人日肉山身生十手水文午西小页一衣用雨月再子长而广己斤久"
    "力目鸟片平王心言已由又鱼自厂刀父龙母民木内皮齐石世土乡羊止贝虫寸耳瓜户巾牙玉之丑革甲欠乙羽竹田卜臣川丹丁"
    "戈弓禾犬尸矢氏瓦穴曰舟爪夕辛立申士无甘首豆示角予凹凸甩矛")


def kind(char: str) -> str:
    """split：标了部首，拆开画；single：独体字；unmarked：数据里没标部首、也不在确认过的独体字里，不拆、不下结论。"""
    data = CB.strokes_of(char)
    rad = sorted(set(data.get("radStrokes") or []))
    if rad and len(rad) < len(data["strokes"]):
        return "split"
    return "single" if rad or char in SINGLES else "unmarked"


def parts(char: str) -> tuple[list[int], bool]:
    """部首是哪几笔；不拆的字（独体字、没标部首的）返回 ([], True)。"""
    if kind(char) != "split":
        return [], True
    return sorted(set(CB.strokes_of(char).get("radStrokes") or [])), False


def _card(pdf, item: dict, x: float, y: float, w: float, h: float) -> dict:
    """画一张部首卡，返回核对要看的几块地方和该读回来的字。
    一页 6 张的卡是横的：大字在左、拆开和拼音在右；一页 4 张的卡是竖的：大字在上（大一些）、拆开和拼音在下。"""
    pdf.set_draw_color(*CUT)
    pdf.set_line_width(0.2)
    pdf.set_dash_pattern(dash=1.2, gap=1.2)
    pdf.rect(x, y, w, h)
    pdf.set_dash_pattern()
    strokes = CB.strokes_of(item["char"])["strokes"]
    rad, single = parts(item["char"])
    tall = h > w * 1.2
    if tall:
        big = min(w - 26, h * 0.52)
        bx, by = x + (w - big) / 2, y + 8
        left, top, room = x + 13, by + big + 7, w - 26
    else:
        big = min(w * 0.48, h * 0.62)
        bx, by = x + 6, y + (h - big) / 2 - 4
        left, top, room = bx + big + 6, by, x + w - 6 - (bx + big + 6)
    CB.grid(pdf, "tian", bx, by, big)
    CB.draw_char(pdf, strokes, bx, by, big, lambda i: RADICAL if i in rad else INK)
    boxes = {"big": (bx, by, big)}
    expect = [item["pinyin"]]
    if single:
        if kind(item["char"]) == "single":
            pdf.set_font("kai", size=15)
            pdf.set_text_color(*SOFT)
            pdf.text(left, top + 8, "独体字")
            expect.append("独体字")
        line_y = top + 18
    else:
        small = min((room - 7) / 2, big * 0.5, 24.0)
        sx = left + (room - 2 * small - 7) / 2 if tall else left
        CB.grid(pdf, "blank", sx, top, small)
        CB.draw_char(pdf, strokes, sx, top, small, lambda i: RADICAL if i in rad else None)
        pdf.set_font("sans", size=14)
        pdf.set_text_color(*SOFT)
        pdf.text(sx + small + 1.6, top + small / 2 + 2, "+")
        CB.grid(pdf, "blank", sx + small + 7, top, small)
        CB.draw_char(pdf, strokes, sx + small + 7, top, small, lambda i: None if i in rad else INK)
        boxes.update(radical=(sx, top, small), rest=(sx + small + 7, top, small))
        pdf.set_font("sans", size=8)
        pdf.text(left, top + small + 4.5, "部首名称 ______________")
        expect.append("部首名称")
        line_y = top + small + 12
    pdf.set_font("sans", size=15)
    pdf.set_text_color(*P.PINYIN_INK)
    pdf.text(left, line_y + 4, item["pinyin"])
    if item.get("word"):
        source = f"出自：{item['word']}" + (f"  {item['english']}" if item.get("english") else "")
        size = 9.0
        pdf.set_font("sans", size=size)
        while size > 6.5 and pdf.get_string_width(source) > room:
            size -= 0.5
            pdf.set_font("sans", size=size)
        pdf.set_text_color(*SOFT)
        pdf.text(left, line_y + 11, source)
        expect.append(f"出自：{item['word']}")
    return {"boxes": boxes, "expect": expect, "single": single, "big": round(big)}


def render(items: list[dict], per_page: int, title: str, target: Path) -> tuple[list, int]:
    from fpdf import FPDF
    kai_path, kai_index = P.font_file("kai")
    sans_path, sans_index = P.font_file("sans")
    pdf = FPDF(orientation="P", unit="mm", format="A4")
    pdf.set_auto_page_break(False)
    pdf.set_margins(0, 0, 0)
    pdf.set_title(f"{title}（部首卡）")
    pdf.set_creator("备课系统 · 部首卡")
    pdf.set_lang("zh-CN")
    pdf.add_font("kai", "", str(kai_path), collection_font_number=kai_index)
    pdf.add_font("sans", "", str(sans_path), collection_font_number=sans_index)
    cols, rows = PER_PAGE[per_page]
    w, h = (A4_W - 2 * MARGIN) / cols, (A4_H - 2 * MARGIN - 6) / rows
    placed = []
    for start in range(0, len(items), per_page):
        pdf.add_page()
        for slot, item in enumerate(items[start:start + per_page]):
            x, y = MARGIN + (slot % cols) * w, MARGIN + (slot // cols) * h
            card = _card(pdf, item, x, y, w, h)
            placed.append({"no": start + slot + 1, "page": pdf.page - 1, "char": item["char"], "box": (x, y, x + w, y + h), **card})
        pdf.set_font("sans", size=7)
        pdf.set_text_color(*SOFT)
        pdf.text(MARGIN, A4_H - 6, f"{title} · 部首卡 · 第 {pdf.page} 页 · 沿虚线剪开")
    pdf.output(str(target))
    return placed, pdf.page


def _colors(page_image, box: tuple, px_per_mm: float) -> tuple[int, int, int]:
    """一格里：部首色的点数、黑字的点数、总点数（格线是浅绿，不算）。"""
    from PIL import ImageChops
    x, y, size = box
    inset = max(2, int(px_per_mm * 0.4))
    crop = page_image.crop((int(round(x * px_per_mm)) + inset, int(round(y * px_per_mm)) + inset,
                            int(round((x + size) * px_per_mm)) - inset, int(round((y + size) * px_per_mm)) - inset))
    red, green, blue = crop.split()
    near = lambda band, value: band.point(lambda v: 255 if abs(v - value) < 40 else 0)
    radical = ImageChops.multiply(ImageChops.multiply(near(red, RADICAL[0]), near(green, RADICAL[1])), near(blue, RADICAL[2]))
    flat = lambda a, b: ImageChops.difference(a, b).point(lambda v: 255 if v < 9 else 0)
    black = ImageChops.multiply(ImageChops.multiply(flat(red, green), flat(green, blue)), crop.convert("L").point(lambda v: 255 if v < 90 else 0))
    return radical.histogram()[255], black.histogram()[255], crop.width * crop.height


def verify(pdf_path: Path, placed: list) -> list[str]:
    import pypdfium2 as pdfium
    problems, px_per_mm, k = [], 5.0, 72 / 25.4
    doc = pdfium.PdfDocument(str(pdf_path))
    try:
        pages = {}
        for card in placed:
            page = card["page"]
            if page not in pages:
                pages[page] = doc[page].render(scale=px_per_mm * 25.4 / 72).to_pil().convert("RGB")
            x0, y0, x1, y1 = card["box"]
            got = P._squash(doc[page].get_textpage().get_text_bounded(left=x0 * k, bottom=(A4_H - y1) * k, right=x1 * k, top=(A4_H - y0) * k))
            for text in card["expect"]:
                if P._squash(text) not in got:
                    problems.append(f"第 {card['no']} 张（{card['char']}）的「{text}」没能从 PDF 里读回来")
            where = f"第 {card['no']} 张（{card['char']}）"
            colored, black, area = _colors(pages[page], card["boxes"]["big"], px_per_mm)
            if black < area * 0.003:
                problems.append(f"{where}的大字里没看到黑色的部分")
            if card["single"]:
                if colored > area * 0.001:
                    problems.append(f"{where}是独体字，却有部首颜色")
                continue
            if colored < area * 0.003:
                problems.append(f"{where}的大字里没看到部首的颜色")
            colored, black, area = _colors(pages[page], card["boxes"]["radical"], px_per_mm)
            if colored < area * 0.003 or black > area * 0.002:
                problems.append(f"{where}拆开的部首格不对（应该只有部首）")
            colored, black, area = _colors(pages[page], card["boxes"]["rest"], px_per_mm)
            if black < area * 0.003 or colored > area * 0.002:
                problems.append(f"{where}拆开的另一格不对（应该只有部首以外的笔画）")
    finally:
        doc.close()
    if b"/FontFile" not in Path(pdf_path).read_bytes():
        problems.append("字体没装进 PDF（换台电脑打开会走样）")
    return problems


def _reserve(folder: Path, name_part: str) -> tuple[Path, int]:
    directory = folder / S.MATERIAL_DIR
    directory.mkdir(parents=True, exist_ok=True)
    stem = "_".join(x for x in ("部首卡", name_part) if x)
    versions = [int(m.group(1)) for p in directory.glob(f"{stem}_第*版.pdf") if (m := re.search(r"_第(\d+)版\.pdf$", p.name))]
    version = max(versions, default=0) + 1
    while True:
        target = directory / f"{stem}_第{version}版.pdf"
        try:
            os.close(os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            return target, version
        except FileExistsError:
            version += 1


def make_radical_cards(folder: Path | None, work: Path, args: dict, *, lesson=None) -> dict:
    """做一份部首卡 PDF。args：word_ids（本课词表编号，拆成字）和/或 text（直接写的字）、exclude（不做的字）、
    per_page（一页 6 张或 4 张）、title。"""
    if not folder:
        raise RadicalError("服务端没有绑定任务文件夹，存不了部首卡。")
    folder, work = Path(folder), Path(work)
    try:
        per_page = int(args.get("per_page") or 6)
    except (TypeError, ValueError):
        per_page = 0
    if per_page not in PER_PAGE:
        raise RadicalError("一页只能放 6 张或 4 张。")
    try:
        items, notes = CB.plan_chars(lesson, args.get("word_ids"), args.get("text") or "", args.get("exclude") or "")
    except CB.CopybookError as exc:
        raise RadicalError(str(exc).replace("字帖", "部首卡")) from exc
    lacking = [i["char"] for i in items if CB.strokes_of(i["char"]) is None]
    if lacking:
        raise RadicalError(f"这几个字没有笔顺数据，画不了：{'、'.join(lacking)}。去掉它们再做。")
    english = {w["id"]: w["english"] for w in (lesson.words() if lesson is not None else [])}
    for item in items:
        item["english"] = english.get(item["word_id"], "")
    given_title = S.plain_title(args.get("title"), "部首卡")
    title = given_title or "部首卡"
    sans_text = title + "".join(i["pinyin"] + i["english"] + i["word"] for i in items) + "出自：部首名称 ____+部首卡第页沿虚线剪开·0123456789"
    lacking = P.missing_glyphs(sans_text, "sans") + P.missing_glyphs("独体字", "kai")
    if lacking:
        raise RadicalError(f"字体里没有这几个字，印出来会是方框，所以没排：{lacking}。换个写法，或者去掉这几个字。")
    name_part = S._name_part(given_title, 24) if given_title else ""
    target, version = _reserve(folder, name_part)
    draft = target.with_name(f".{target.stem}.{os.getpid()}.part.pdf")
    try:
        placed, pages = render(items, per_page, title, draft)
        problems = verify(draft, placed)
        if problems:
            raise RadicalError("部首卡排出来了，但核对没通过，所以没交：" + "；".join(problems[:5]))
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
    singles = [c["char"] for c in placed if c["single"] and kind(c["char"]) == "single"]
    unmarked = [c["char"] for c in placed if kind(c["char"]) == "unmarked"]
    out = {
        "path": str(target.relative_to(folder)), "name": target.name, "title": title, "version": version, "pages": pages,
        "per_page": per_page, "char_size": f"大字边长 {placed[0]['big']} 毫米",
        "cards": [{"char": c["char"], "pinyin": i["pinyin"],
                   "split": {"split": "部首和其余部分拆开画", "single": "独体字，不拆"}.get(kind(c["char"]), "数据里没标部首，没拆")}
                  for c, i in zip(placed, items)],
        "to_check": notes,
        "note": "部首的名字（单人旁、木字旁……）数据里没有，卡上留了横线，老师或学生自己写。"
                + (f"独体字不拆：{'、'.join(singles)}。" if singles else "")
                + (f"{'、'.join(unmarked)}：笔顺数据里没标部首，这几张只画了大字、没拆，卡上也没写“独体字”；要拆请老师在卡上自己标。"
                   if unmarked else ""),
        "check": f"程序核对通过：{len(items)} 张卡的部首颜色、拆开的两格都画对了，拼音和出处从 PDF 里读回来了，字体已装进文件。",
        "job_id": job_id,
    }
    if lesson is not None:
        material = lesson.record(
            f"部首卡:{name_part}", "部首卡", f"{title}（部首卡）", [out["path"]],
            list(dict.fromkeys(i["word_id"] for i in items if i["word_id"])),
            {"word_ids": [str(i) for i in args.get("word_ids") or []] or None, "text": args.get("text") or None,
             "exclude": args.get("exclude") or None, "per_page": per_page, "title": given_title},
            fields=("hanzi", "pinyin", "english"))
        out["material"] = {"id": material["id"], "v": material["v"]}
    return out
