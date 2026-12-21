"""字帖。

- 字：从本课词表勾词（拆成单字，同一个字只写一次），也可以直接打字。
- 一个字一行，“先看、再描、后写”：第一格黑字示范 → 几格浅灰描红 → 几格“写到一半”（按笔顺只给前几笔，学生接着写完）
  → 剩下的空格自己写。
- 笔顺：每个字上面一排小格，一笔一笔加上去（新的一笔黑、之前的浅灰）。不在字上标编号：15 毫米的格子里数字
  不到半毫米高，印出来看不清。
- 格子：米字格、田字格、回宫格、九宫格、空白格；大（20 毫米）、中（15 毫米）、小（12 毫米）。格线用浅绿（字帖常见），
  字只用黑和灰——这样排完核对时一眼分得开哪是格线、哪是字。
- 字用笔顺数据画成线条（third_party/hanzi-writer-data，来自 Make Me a Hanzi，文鼎公开许可证），不用字体：
  笔顺、写到一半都要一笔一笔分开画。
- 拼音走 pinyin_std（《等级标准》词表，一个音节一个空格）：从哪个词来就用那个词里的读音（便宜的“便”是 pián）；
  在词里读轻声的字，单写时用它本来的声调（朋友的“友”写 yǒu）。
- 按《等级标准》手写汉字表标出每个字是初等、中等还是高等要求会写（只告诉老师，不拦，也不印在学生那张上）。
- 排完核对：没有笔顺数据的字先说出来，不硬排；排完把每页重新画一遍看墨——示范格有黑字、描红格有浅灰字、
  写到一半的格比描红格少、空格是空的、笔顺小格一格比一格多；拼音、标题从 PDF 读回来。
"""
from __future__ import annotations

import json
import math
import os
import re
import time
import unicodedata
import zipfile
from functools import lru_cache
from pathlib import Path

import exercises as X
import pinyin_std
import print_cards as P
import simple_tools as S

ROOT = Path(__file__).resolve().parents[1]
STROKE_ZIP = ROOT / "third_party" / "hanzi-writer-data" / "full-data.zip"
GRIDS = {"米字格": "mi", "田字格": "tian", "回宫格": "hui", "九宫格": "jiu", "空白格": "blank"}
SIZES = {"大": 20.0, "中": 15.0, "小": 12.0}
A4_W, A4_H, M = X.A4_W, X.A4_H, X.M
MAX_CHARS = 60
GRID_OUTER, GRID_INNER = (110, 170, 135), (160, 205, 178)
MODEL, TRACE, BEFORE = (20, 20, 20), (200, 200, 200), (195, 195, 195)
INSTRUCTION = ("先看示范，再描红，接着写完，最后自己写", "Look, trace, finish the character, then write it on your own.")
HAND_FILES = (("5.8.1初等手写汉字表.json", "初等"), ("5.8.2中等手写汉字表.json", "中等"), ("5.8.3高等手写汉字表.json", "高等"))
LEVEL_FILES = [(f"5.{i + 1}{name}汉字表.json", name) for i, name in enumerate(pinyin_std.LEVELS)]


class CopybookError(ValueError):
    """给老师、给智能体看的：说清楚哪里不对、怎么改。"""


# ── 笔顺数据 ───────────────────────────────────────────
@lru_cache(maxsize=1)
def _archive():
    path = Path(os.environ.get("BEIKE_HANZI_DATA") or STROKE_ZIP)
    if not path.is_file():
        raise CopybookError("笔顺数据没装上（third_party/hanzi-writer-data/full-data.zip），做不了字帖。")
    archive = zipfile.ZipFile(path)
    index = {name.rsplit("/", 1)[-1][:-5]: name for name in archive.namelist() if name.endswith(".json")}
    return archive, index


@lru_cache(maxsize=4096)
def strokes_of(char: str) -> dict | None:
    """一个字的笔顺数据：strokes（每一笔的轮廓，SVG 路径，1024×1024，y 朝上）、radStrokes（哪几笔是部首）。没有就是 None。"""
    archive, index = _archive()
    name = index.get(char)
    return json.loads(archive.read(name)) if name else None


def _ops(path: str):
    """SVG 路径（只有 M L Q C Z，坐标都是绝对的）→ [(命令, 坐标…)]。"""
    tokens = re.findall(r"[MLQCZ]|-?\d+(?:\.\d+)?", path)
    sizes = {"M": 2, "L": 2, "Q": 4, "C": 6, "Z": 0}
    out, i = [], 0
    while i < len(tokens):
        cmd = tokens[i]
        n = sizes[cmd]
        out.append((cmd, *[float(v) for v in tokens[i + 1:i + 1 + n]]))
        i += 1 + n
    return out


def stroke_areas(strokes) -> list[float]:
    """每一笔轮廓围起来的面积（曲线按折线算），核对“写到一半”的格里该剩多少墨。"""
    def shoelace(points):
        return sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in zip(points, points[1:] + points[:1])) / 2
    out = []
    for path in strokes:
        total, points, cur = 0.0, [], (0.0, 0.0)
        for cmd, *v in _ops(path):
            if cmd == "M":
                if len(points) > 2:
                    total += abs(shoelace(points))
                cur = (v[0], v[1])
                points = [cur]
            elif cmd == "L":
                cur = (v[0], v[1])
                points.append(cur)
            elif cmd == "Q":
                (x0, y0), (x1, y1, x2, y2) = cur, v
                points += [((1 - t) ** 2 * x0 + 2 * (1 - t) * t * x1 + t * t * x2,
                            (1 - t) ** 2 * y0 + 2 * (1 - t) * t * y1 + t * t * y2) for t in (0.25, 0.5, 0.75, 1.0)]
                cur = (x2, y2)
            elif cmd == "C":
                (x0, y0), (x1, y1, x2, y2, x3, y3) = cur, v
                points += [((1 - t) ** 3 * x0 + 3 * (1 - t) ** 2 * t * x1 + 3 * (1 - t) * t * t * x2 + t ** 3 * x3,
                            (1 - t) ** 3 * y0 + 3 * (1 - t) ** 2 * t * y1 + 3 * (1 - t) * t * t * y2 + t ** 3 * y3)
                           for t in (0.25, 0.5, 0.75, 1.0)]
                cur = (x3, y3)
        if len(points) > 2:
            total += abs(shoelace(points))
        out.append(total)
    return out


def draw_char(pdf, strokes, x: float, y: float, size: float, color_of) -> None:
    """在 (x, y) 起、边长 size 毫米的格子里画字；color_of(第几笔) 给颜色，给 None 的那一笔不画。"""
    s = size / 1024
    point = lambda a, b: (x + a * s, y + (900 - b) * s)   # 笔顺数据 y 朝上、基线在 900
    for index, path in enumerate(strokes):
        rgb = color_of(index)
        if rgb is None:
            continue
        color = "#%02x%02x%02x" % rgb
        with pdf.new_path() as shape:
            shape.style.fill_color = color
            shape.style.stroke_color = color
            shape.style.stroke_width = 0.04
            for cmd, *v in _ops(path):
                if cmd == "M":
                    shape.move_to(*point(*v))
                elif cmd == "L":
                    shape.line_to(*point(*v))
                elif cmd == "Q":
                    shape.quadratic_curve_to(*point(v[0], v[1]), *point(v[2], v[3]))
                elif cmd == "C":
                    shape.curve_to(*point(v[0], v[1]), *point(v[2], v[3]), *point(v[4], v[5]))
                else:
                    shape.close()


def grid(pdf, kind: str, x: float, y: float, size: float) -> None:
    pdf.set_draw_color(*GRID_OUTER)
    pdf.set_line_width(0.3)
    pdf.rect(x, y, size, size)
    if kind == "blank":
        return
    pdf.set_draw_color(*GRID_INNER)
    pdf.set_line_width(0.15)
    pdf.set_dash_pattern(dash=0.8, gap=0.7)
    if kind in ("tian", "mi", "hui"):
        pdf.line(x + size / 2, y, x + size / 2, y + size)
        pdf.line(x, y + size / 2, x + size, y + size / 2)
    if kind == "mi":
        pdf.line(x, y, x + size, y + size)
        pdf.line(x + size, y, x, y + size)
    if kind == "jiu":
        for k in (1, 2):
            pdf.line(x + size * k / 3, y, x + size * k / 3, y + size)
            pdf.line(x, y + size * k / 3, x + size, y + size * k / 3)
    if kind == "hui":
        inner = size * 0.484   # 回宫格的“中宫”
        pdf.rect(x + (size - inner) / 2, y + (size - inner) / 2, inner, inner)
    pdf.set_dash_pattern()


# ── 写哪些字、怎么读 ─────────────────────────────────────
@lru_cache(maxsize=1)
def _hand_levels() -> dict[str, str]:
    out: dict[str, str] = {}
    for name, label in HAND_FILES:
        path = pinyin_std.DATA / name
        if path.exists():
            for entry in json.loads(path.read_text(encoding="utf-8")).get("entries", []):
                out.setdefault(entry["hanzi"], label)
    return out


@lru_cache(maxsize=1)
def _char_levels() -> dict[str, str]:
    out: dict[str, str] = {}
    for name, label in LEVEL_FILES:
        path = pinyin_std.DATA / name
        if path.exists():
            for entry in json.loads(path.read_text(encoding="utf-8")).get("entries", []):
                out.setdefault(entry["hanzi"], label)
    return out


def _toned(syllable: str) -> bool:
    return pinyin_std.unmarked(syllable) != unicodedata.normalize("NFC", syllable).lower()


def _citation(char: str, heard: str) -> str:
    """词里读轻声的字单写时用本来的声调（友：you → yǒu）；本来的读音对不上（多音字）就照词里的。"""
    alone = pinyin_std.word_reading(char)["pinyin"].lower()
    if " " not in alone and _toned(alone) and pinyin_std.unmarked(alone) == pinyin_std.unmarked(heard):
        return alone
    return heard


def _word_chars(hanzi: str, pinyin: str) -> list[tuple[str, str]]:
    """一个词拆成 (字, 这个字在词里的读音)。儿化的“儿”单写读 ér。"""
    chars = [c for c in hanzi if pinyin_std.HANZI.match(c)]
    syllables = pinyin_std.split_syllables(pinyin, hanzi) or pinyin.split()
    out, k = [], 0
    for i, char in enumerate(chars):
        if char == "儿" and len(syllables) < len(chars) and k > 0 and syllables[k - 1].lower().endswith("r"):
            out[-1] = (out[-1][0], out[-1][1][:-1])   # diǎnr → 点 diǎn、儿 ér
            out.append((char, "ér"))
            continue
        reading = syllables[k].lower() if k < len(syllables) else pinyin_std.word_reading(char)["pinyin"].lower()
        k += 1
        out.append((char, reading if _toned(reading) else _citation(char, reading)))
    return out


def plan_chars(lesson=None, word_ids=None, text: str = "", exclude: str = "") -> tuple[list[dict], list[str]]:
    """要写的字：词表里勾的词（按勾的顺序）拆成字，再加上直接打的字；同一个字只写一次；exclude 里的字不写
    （词里拆出来、这次不练的字，比如“香蕉”只练“香”——这样别的字照样用词里的读音）。
    返回 [{char, pinyin, word_id, word, hand, level}] 和要老师核对的话。"""
    items, notes = [], []
    seen = {c for c in unicodedata.normalize("NFC", str(exclude or "")) if pinyin_std.HANZI.match(c)}
    if word_ids:
        if lesson is None:
            raise CopybookError("这里没有绑定课包，不能从词表选词；要写的字直接写在 text 里。")
        try:
            words = lesson.pick([str(i) for i in word_ids])
        except ValueError as exc:
            raise CopybookError(str(exc)) from exc
        for word in words:
            for char, reading in _word_chars(word["hanzi"], word["pinyin"]):
                if char not in seen:
                    seen.add(char)
                    items.append({"char": char, "pinyin": reading, "word_id": word["id"], "word": word["hanzi"]})
    typed = unicodedata.normalize("NFC", str(text or ""))
    for char in typed:
        if not pinyin_std.HANZI.match(char) or char in seen:
            continue
        seen.add(char)
        reading = pinyin_std.word_reading(char)
        notes += [f"「{char}」{n}" if not n.startswith(char) else n for n in reading["notes"]]
        items.append({"char": char, "pinyin": reading["pinyin"].lower(), "word_id": "", "word": ""})
    if not items:
        raise CopybookError("要说明写哪些字：从本课词表勾几个词，或者直接打几个字。")
    if len(items) > MAX_CHARS:
        raise CopybookError(f"一份字帖最多 {MAX_CHARS} 个字（这次有 {len(items)} 个），分几份做。")
    hand, level = _hand_levels(), _char_levels()
    for item in items:
        item["hand"] = hand.get(item["char"], "")
        item["level"] = level.get(item["char"], "")
    return items, list(dict.fromkeys(notes))


# ── 排版 ─────────────────────────────────────────────
def row_plan(cells: int, trace: int, partial: int) -> list[str]:
    plan = ["model"] + ["trace"] * trace + ["partial"] * partial
    if len(plan) > cells:
        raise CopybookError(f"这个大小一行只有 {cells} 格：示范 1 格＋描红 {trace} 格＋写到一半 {partial} 格放不下，少几格。")
    return plan + ["blank"] * (cells - len(plan))


def shown_strokes(n: int, j: int, m: int) -> int:
    """写到一半的第 j 格（共 m 格）给前几笔：一格比一格少，至少给 1 笔、至少留 1 笔给学生写。"""
    if n <= 1:
        return 0
    return max(1, min(n - 1, math.ceil(n * (m + 1 - j) / (m + 1))))


def render(items: list[dict], options: dict, title: str, target: Path) -> dict:
    """排成 A4 竖版 PDF。返回每一格、每个拼音的位置（核对时用）。"""
    sheet = X._Sheet(title, False)
    pdf = sheet.pdf
    pdf.set_creator("备课系统 · 字帖")
    sheet.head(INSTRUCTION)
    size = SIZES[options["size"]]
    kind = GRIDS[options["grid"]]
    cells = int((A4_W - 2 * M) // size)
    plan = row_plan(cells, options["trace"], options["partial"])
    left = M + (A4_W - 2 * M - cells * size) / 2
    py_size = {"大": 11.5, "中": 10.0, "小": 9.0}[options["size"]]
    placed = {"cells": [], "steps": [], "pinyin": [], "cells_per_row": cells}
    for item in items:
        strokes = strokes_of(item["char"])["strokes"]
        n = len(strokes)
        strip_rows, step = [], 0.0
        if options["strokes"]:
            label_w, avail = 9.0, A4_W - 2 * M - 9.0
            per_line = n
            step = min(8.0, avail / per_line - 0.8)
            while step < 5.5 and per_line > 1:   # 笔画太多就折成两行
                per_line = math.ceil(per_line / 2)
                step = min(8.0, avail / per_line - 0.8)
            strip_rows = [list(range(k, min(n, k + per_line))) for k in range(0, n, per_line)]
        strip_h = len(strip_rows) * (step + 1.2) + 1.5 if strip_rows else 0.0
        block = strip_h + (py_size * P.PT * 1.25 + 1.5 if options["pinyin"] else 1.5) + size + 5.5
        sheet.need(block)
        page = pdf.page - 1
        y = sheet.y
        for line in strip_rows:
            sheet.text("sans", 8, P.SOFT, left, y + step * 0.68, "笔顺")
            for col, k in enumerate(line):
                gx = left + 9.0 + col * (step + 0.8)
                grid(pdf, "tian", gx, y, step)
                draw_char(pdf, strokes[:k + 1], gx, y, step, lambda i, k=k: MODEL if i == k else BEFORE)
                placed["steps"].append({"page": page, "char": item["char"], "k": k, "box": (gx, y, step)})
            y += step + 1.2
        y += 1.5 if strip_rows else 0.0
        if options["pinyin"]:
            y += py_size * P.PT * 1.25
            width = sheet.width("sans", py_size, item["pinyin"])
            sheet.text("sans", py_size, P.PINYIN_INK, left + (size - width) / 2, y - 0.4, item["pinyin"])
            placed["pinyin"].append({"page": page, "text": item["pinyin"], "char": item["char"]})
        y += 1.5
        partial_total = plan.count("partial")
        partial_seen = 0
        for col, role in enumerate(plan):
            gx = left + col * size
            grid(pdf, kind, gx, y, size)
            shown = n
            if role == "model":
                draw_char(pdf, strokes, gx, y, size, lambda i: MODEL)
            elif role == "trace":
                draw_char(pdf, strokes, gx, y, size, lambda i: TRACE)
            elif role == "partial":
                partial_seen += 1
                shown = shown_strokes(n, partial_seen, partial_total)
                draw_char(pdf, strokes, gx, y, size, lambda i, shown=shown: TRACE if i < shown else None)
            else:
                shown = 0
            placed["cells"].append({"page": page, "char": item["char"], "role": role, "shown": shown, "n": n,
                                    "box": (gx, y, size)})
        sheet.y = y + size + 5.5
    sheet.footer()
    pdf.output(str(target))
    return placed


# ── 排完核对 ──────────────────────────────────────────
def _ink(page_image, box: tuple, px_per_mm: float) -> tuple[int, int, int]:
    """一格里的墨（只算黑白灰，不算浅绿的格线、蓝色的拼音）：(黑字的点数, 灰字的点数, 格子总点数)。"""
    from PIL import ImageChops
    x, y, size = box
    inset = max(2, int(px_per_mm * 0.35))
    left, top = int(round(x * px_per_mm)) + inset, int(round(y * px_per_mm)) + inset
    right, bottom = int(round((x + size) * px_per_mm)) - inset, int(round((y + size) * px_per_mm)) - inset
    crop = page_image.crop((left, top, right, bottom))
    red, green, blue = crop.split()
    flat = lambda a, b: ImageChops.difference(a, b).point(lambda v: 255 if v < 9 else 0)
    gray = ImageChops.multiply(flat(red, green), flat(green, blue))
    lum = crop.convert("L")
    dark = ImageChops.multiply(gray, lum.point(lambda v: 255 if v < 90 else 0))
    light = ImageChops.multiply(gray, lum.point(lambda v: 255 if 150 <= v < 232 else 0))
    return dark.histogram()[255], light.histogram()[255], crop.width * crop.height


def verify(pdf_path: Path, placed: dict, items: list[dict], title: str) -> list[str]:
    import pypdfium2 as pdfium
    problems = []
    px_per_mm = 5.0
    doc = pdfium.PdfDocument(str(pdf_path))
    try:
        pages = [doc[i].render(scale=px_per_mm * 25.4 / 72).to_pil().convert("RGB") for i in range(len(doc))]
    finally:
        doc.close()
    by_char: dict[str, list] = {}
    for cell in placed["cells"]:
        dark, light, area = _ink(pages[cell["page"]], cell["box"], px_per_mm)
        by_char.setdefault(cell["char"], []).append((cell, dark, light, area))
    for char, row in by_char.items():
        areas = stroke_areas(strokes_of(char)["strokes"])
        traces = [light for cell, _d, light, _a in row if cell["role"] == "trace"]
        full = max(traces) if traces else None
        where = f"「{char}」那一行"
        for cell, dark, light, area in row:
            role = cell["role"]
            if role == "model" and dark < area * 0.004:
                problems.append(f"{where}的示范格里没看到黑字")
            elif role == "trace":
                if light < area * 0.004:
                    problems.append(f"{where}有一格描红是空的")
                elif full and light < full * 0.85:
                    problems.append(f"{where}的描红格深浅不一样")
            elif role == "partial" and full:
                share = sum(areas[:cell["shown"]]) / sum(areas) if sum(areas) else 0
                if abs(light - full * share) > full * 0.12 + area * 0.002:
                    problems.append(f"{where}“写到一半”的格里该给前 {cell['shown']} 笔（约 {share:.0%} 的笔画），画出来的对不上")
            elif role == "blank" and (dark + light) > area * 0.003:
                problems.append(f"{where}自己写的空格里有东西")
    steps: dict[str, list[int]] = {}
    for step in placed["steps"]:
        dark, light, area = _ink(pages[step["page"]], step["box"], px_per_mm)
        steps.setdefault(step["char"], []).append(dark + light)
    for char, counts in steps.items():
        if any(b < a * 0.9 for a, b in zip(counts, counts[1:])) or (counts and counts[-1] <= 0):
            problems.append(f"「{char}」的笔顺小格没有一格比一格多")
    text = X._texts(pdf_path)
    for entry in placed["pinyin"]:
        if P._squash(entry["text"]) not in P._squash(text):
            problems.append(f"「{entry['char']}」的拼音 {entry['text']} 没能从 PDF 里读回来")
    if re.sub(r"\s+", "", title) not in text:
        problems.append("标题没能从 PDF 里读回来")
    if b"/FontFile" not in Path(pdf_path).read_bytes():
        problems.append("字体没装进 PDF（换台电脑打开会走样）")
    return problems


# ── 做一份 ───────────────────────────────────────────
def _reserve(folder: Path, name_part: str, grid_label: str) -> tuple[Path, int]:
    directory = folder / S.MATERIAL_DIR
    directory.mkdir(parents=True, exist_ok=True)
    stem = "_".join(x for x in ("字帖", name_part) if x)
    versions = [int(m.group(1)) for p in directory.glob(f"{stem}_*_第*版.pdf") if (m := re.search(r"_第(\d+)版\.pdf$", p.name))]
    version = max(versions, default=0) + 1
    while True:
        target = directory / f"{stem}_{grid_label}_第{version}版.pdf"
        try:
            os.close(os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            return target, version
        except FileExistsError:
            version += 1


def options_from(args: dict) -> dict:
    grid_label = args.get("grid") or "米字格"
    if grid_label not in GRIDS:
        raise CopybookError("格子只有米字格、田字格、回宫格、九宫格、空白格五种。")
    size = args.get("size") or "中"
    if size not in SIZES:
        raise CopybookError("格子大小只有大（20 毫米）、中（15 毫米）、小（12 毫米）三种。")
    try:
        trace = int(args.get("trace", 3))
        partial = int(args.get("partial", 2))
    except (TypeError, ValueError):
        raise CopybookError("描红几格、写到一半几格要写数字。") from None
    if not 0 <= trace <= 10 or not 0 <= partial <= 5:
        raise CopybookError("描红最多 10 格，写到一半最多 5 格。")
    return {"grid": grid_label, "size": size, "trace": trace, "partial": partial,
            "strokes": args.get("strokes", True) is not False, "pinyin": args.get("pinyin", True) is not False}


def make_copybook(folder: Path | None, work: Path, args: dict, *, lesson=None) -> dict:
    """做一份字帖 PDF。args：word_ids（本课词表编号，拆成字）和/或 text（直接写的字）、grid（格子）、size（大中小）、
    trace（描红几格）、partial（写到一半几格）、strokes（上面画笔顺，默认画）、pinyin（加拼音，默认加）、title。"""
    if not folder:
        raise CopybookError("服务端没有绑定任务文件夹，存不了字帖。")
    folder, work = Path(folder), Path(work)
    options = options_from(args)
    items, notes = plan_chars(lesson, args.get("word_ids"), args.get("text") or "", args.get("exclude") or "")
    lacking = [item["char"] for item in items if strokes_of(item["char"]) is None]
    if lacking:
        raise CopybookError(f"这几个字没有笔顺数据，画不了：{'、'.join(lacking)}。去掉它们再做。")
    given_title = S.plain_title(args.get("title"), "字帖")
    title = given_title or "汉字书写练习"
    glyphs = P.missing_glyphs(title + "".join(i["pinyin"] for i in items) + INSTRUCTION[0] + "笔顺班级姓名第页/0123456789", "sans") \
        + P.missing_glyphs(title, "kai")
    if glyphs:
        raise CopybookError(f"字体里没有这几个字，印出来会是方框，所以没排：{glyphs}。换个写法，或者去掉这几个字。")
    name_part = S._name_part(given_title, 24) if given_title else ""
    target, version = _reserve(folder, name_part, options["grid"])
    draft = target.with_name(f".{target.stem}.{os.getpid()}.part.pdf")
    try:
        placed = render(items, options, title, draft)
        problems = verify(draft, placed, items, title)
        if problems:
            raise CopybookError("字帖排出来了，但核对没通过，所以没交：" + "；".join(problems[:5]))
        os.replace(draft, target)
    except BaseException:
        draft.unlink(missing_ok=True)
        target.unlink(missing_ok=True)
        raise
    job_id = str(int(time.time() * 1000))
    pages = max(c["page"] for c in placed["cells"]) + 1
    try:
        P.previews(target, work / "previews" / job_id)
    except Exception:   # 小图只给网页看，出不来不影响 PDF
        pass
    rows = placed["cells_per_row"]
    plan = row_plan(rows, options["trace"], options["partial"])
    out = {
        "path": str(target.relative_to(folder)), "name": target.name, "title": title, "version": version,
        "pages": pages, "grid": options["grid"], "size": options["size"],
        "row": f"一行 {rows} 格：示范 1 格、描红 {plan.count('trace')} 格、写到一半 {plan.count('partial')} 格、自己写 {plan.count('blank')} 格",
        "chars": [{"char": i["char"], "pinyin": i["pinyin"], "level": i["level"] or "等级表外",
                   "handwriting": f"{i['hand']}阶段要求会写" if i["hand"] else "只要求认读（手写汉字表里没有）"} for i in items],
        "shown_on_sheet": "字帖上印的是字、笔顺、拼音；等级和手写要求只给老师看，不印",
        "to_check": notes,
        "check": f"程序核对通过：{len(items)} 个字一字一行，示范、描红、写到一半、空格都画对了"
                 + ("，笔顺一格比一格多" if options["strokes"] else "") + ("，拼音从 PDF 里原样读回来了" if options["pinyin"] else "")
                 + "，字体已装进文件。",
        "job_id": job_id,
    }
    not_hand = [i["char"] for i in items if not i["hand"]]
    if not_hand:
        out["hand_note"] = f"《等级标准》手写汉字表里没有：{'、'.join(not_hand)}（只要求认读，要不要写由老师定）"
    if lesson is not None:
        used = list(dict.fromkeys(i["word_id"] for i in items if i["word_id"]))
        material = lesson.record(
            f"字帖:{name_part}", "字帖", f"{title}（字帖）", [out["path"]], used,
            {"word_ids": [str(i) for i in args.get("word_ids") or []] or None, "text": args.get("text") or None,
             "exclude": args.get("exclude") or None, "title": given_title, **options},
            fields=("hanzi", "pinyin") if options["pinyin"] else ("hanzi",))
        out["material"] = {"id": material["id"], "v": material["v"]}
    return out
