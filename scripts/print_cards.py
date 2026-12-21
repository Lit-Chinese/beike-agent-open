"""打印素材：可打印的词卡 PDF（放在“简单任务”模式里）。

为什么这样做：智能体没有排版的工具时，会让生图模型把汉字、拼音、英文画进图里，
声调写错、漏字、写成别的字，还会自称“拼音逐张核对过”（它自己看图、自己说）。所以：

- 版式只有两种（预设）：A4 竖版“一页一张”“一页三张”（虚线处剪开）。位置、字号全由程序定，智能体只交内容。
- 插图用生图，只画图、不画字（描述里要字的直接不画，生图时带“不要文字”的反向要求）；
  汉字、拼音、英文由程序按字体排上去。
- 字体装进 PDF：汉字楷体（文鼎 PL 中楷，开源）；拼音、英文、页脚思源黑体。谁打开、在哪打印都一样。
  排之前先查字体里有没有这些字，缺字就不排（不会印出方框）。
- 出完把 PDF 重新打开，逐张卡读回汉字、拼音、英文，跟要排的一字一字比；对不上就不交。
- 拼音：没填就按《等级标准》词表注（pinyin_std.py）；填了但和词表不一样的，在核对单上标出来。
- 三种版本：讲解版全显示；认读版藏拼音（留一条虚线让学生写）；
  回忆版藏汉字（每个字留一个虚线方格让学生写）。读回核对时也查藏起来的确实没印出来。
- 可以直接从这节课的词表里选词（word_ids，见 lesson_store.py）：读音、英文、插图描述都用词表里确认过的；
  每出一版记进课包，词表后来改了，这一版会列为“受影响”。
- 插图按“画什么”记住：改版式、改英文都不重画；每出一版列出和上一版比改了什么；PDF 不覆盖，一版一个文件。
- 网页上：输入框上方一行小标签（“词卡第 2 版 · 3 张 · 核对通过 ›”），点开抽屉看每页小图和核对单（beike-reader）。

排版用 fpdf2（能直接装进思源字体那种 OpenType 字体）＋pdfium（读回、出小图），两个许可都宽松。

命令行（给网页用）：print_cards.py status <毫秒> | page <版本编号> <页码>
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import sys
import tempfile
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor, as_completed
from functools import lru_cache
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import pinyin_std  # noqa: E402
import simple_tools as S  # noqa: E402
from media_profile import MEDIA_PROFILE, apply_media_profile  # noqa: E402

LAYOUTS = {"一页三张": 3, "一页一张": 1}
CARD_VERSIONS = {"讲解": "", "认读": "pinyin", "回忆": "hanzi"}   # 版本 → 藏起哪一样
STYLES = ("卡通", "照片", "简笔画")
MAX_CARDS = 60
MAX_HANZI = 8
MAX_PINYIN = 48
MAX_ENGLISH = 60
MAX_PICTURE = 200
PICTURE_RATIO = "4:3"
PICTURE_DIR = "插图"
WORKERS = 4

A4_W, A4_H, MARGIN = 210.0, 297.0, 12.0
PT = 25.4 / 72                      # 1 磅 = 0.3528 毫米
INK, PINYIN_INK, SOFT, LINE = (25, 25, 25), (28, 76, 140), (100, 100, 100), (160, 160, 160)
# 两种版式各自的字号（磅）：最大号放得下就用最大号，放不下往小缩，缩到最小还放不下就不排
SIZES = {
    3: {"pinyin": (24, 12), "hanzi": (72, 30), "english": (18, 10)},
    1: {"pinyin": (34, 18), "hanzi": (120, 48), "english": (26, 14)},
}
FONT_FILES = {
    "kai": [("ukai.ttc", 0), ("LXGWWenKai-Regular.ttf", 0)],   # 文鼎 PL 中楷（简体那一款）；没有就用霞鹜文楷
    "sans": [("NotoSansCJK-Regular.ttc", 2)],                  # 思源黑体（简体那一款）
}
FONT_LABEL = {"kai": "楷体（文鼎 PL 中楷或霞鹜文楷）", "sans": "思源黑体（Noto Sans CJK）"}
# 仓库自带的三套字体（third_party/fonts，和服务器系统里装的是同一批文件，两边排出来一模一样）排在系统字体前面
SYSTEM_FONT_DIRS = (str(Path(__file__).resolve().parents[1] / "third_party" / "fonts"), "/usr/share/fonts/truetype/arphic", "/usr/share/fonts/truetype/lxgw-wenkai",
                    "/usr/share/fonts/opentype/noto")


class PrintError(ValueError):
    """给智能体看的：说清楚哪里不对、怎么改。"""


# ── 字体 ─────────────────────────────────────────────
def font_file(kind: str) -> tuple[Path, int]:
    dirs = [Path(p) for p in os.environ.get("BEIKE_FONT_DIR", "").split(os.pathsep) if p]
    dirs += [Path(d) for d in SYSTEM_FONT_DIRS]
    for name, index in FONT_FILES[kind]:
        for directory in dirs:
            if (directory / name).is_file():
                return directory / name, index
    raise PrintError(f"服务器上没装{FONT_LABEL[kind]}，排不了版（要管理员装字体）。")


@lru_cache(maxsize=8)
def _cmap(path: str, index: int) -> frozenset:
    from fontTools.ttLib import TTFont
    font = TTFont(path, fontNumber=index, lazy=True)
    try:
        return frozenset(font.getBestCmap())
    finally:
        font.close()


def missing_glyphs(text: str, kind: str) -> str:
    path, index = font_file(kind)
    cmap = _cmap(str(path), index)
    return "".join(dict.fromkeys(ch for ch in text if not ch.isspace() and ord(ch) not in cmap))


# ── 内容 ─────────────────────────────────────────────
def _clean(value, limit: int) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", str(value or ""))).strip()[:limit + 1]


def read_cards(raw) -> list[dict]:
    if not isinstance(raw, list) or not raw:
        raise PrintError("要给出词卡内容：cards 是一个列表，每张至少写 hanzi（汉字）。")
    if len(raw) > MAX_CARDS:
        raise PrintError(f"一次最多 {MAX_CARDS} 张，多的请分几次做。")
    cards = []
    for no, item in enumerate(raw, 1):
        if not isinstance(item, dict):
            raise PrintError(f"第 {no} 张的格式不对：每张写成 {{hanzi, pinyin, english, picture}}。")
        hanzi = re.sub(r"\s+", "", _clean(item.get("hanzi"), MAX_HANZI + 20))
        if not pinyin_std.HANZI.search(hanzi):
            raise PrintError(f"第 {no} 张没有汉字。")
        if len(hanzi) > MAX_HANZI:
            raise PrintError(f"第 {no} 张的汉字「{hanzi}」有 {len(hanzi)} 个字，词卡上最多 {MAX_HANZI} 个字；长句子请拆开，或者用 PPT。")
        pinyin = _clean(pinyin_std.marks_from_numbers(str(item.get("pinyin") or "")), MAX_PINYIN)
        english = _clean(item.get("english"), MAX_ENGLISH)
        picture = _clean(item.get("picture"), MAX_PICTURE)
        for value, limit, label in ((pinyin, MAX_PINYIN, "拼音"), (english, MAX_ENGLISH, "英文"), (picture, MAX_PICTURE, "插图描述")):
            if len(value) > limit:
                raise PrintError(f"第 {no} 张（{hanzi}）的{label}太长了，最多 {limit} 个字符。")
        if picture:
            snippet = S.text_request(picture)
            if snippet:
                raise PrintError(f"第 {no} 张（{hanzi}）的插图描述要求图里写字（“{snippet.strip()}”）。插图只画图、不画字，"
                                 "字由程序排在卡片上；把要写的字从描述里去掉。")
        cards.append({"no": no, "hanzi": hanzi, "pinyin_given": pinyin, "english": english, "picture": picture})
    return cards


def resolve_pinyin(card: dict) -> None:
    """拼音从哪来：给了就按给的（和词表不一样的标出来），没给按《等级标准》词表，表里没有才程序注。"""
    reading = pinyin_std.word_reading(card["hanzi"], card["pinyin_given"])
    card.update(pinyin=reading["pinyin"], pinyin_source=reading["source"], notes=reading["notes"])


# ── 插图 ─────────────────────────────────────────────
def _read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def _unique(directory: Path, stem: str, suffix: str) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path, n = directory / f"{stem}{suffix}", 2
    while path.exists():
        path, n = directory / f"{stem}_{n}{suffix}", n + 1
    return path


def draw_pictures(cards: list[dict], style: str, folder: Path, work: Path, generate=None) -> None:
    """给要配图的卡生图：同样的“画什么＋画风”画过就直接用（改版式、改文字不重画）；没画过的几张一起画。
    画好的另存一份到“素材/插图”，学生也能单独拿去用。generate 只给测试用：(提示词, 比例, 画风说明, 目录) → 图片路径。"""
    style_text = S.IMAGE_STYLES[style]
    model = "test" if generate else (os.environ.get("QWEN_IMAGE_MODEL") or MEDIA_PROFILE["QWEN_IMAGE_MODEL"])
    store = work / "store"
    store.mkdir(parents=True, exist_ok=True)
    index_path = work / "pictures.json"
    index = _read_json(index_path, {})
    todo: dict[str, tuple[str, list[dict]]] = {}
    for card in cards:
        if not card["picture"]:
            card["picture_status"] = "none"
            continue
        prompt = f"国际中文课堂教学插图：{card['picture']}。"
        key = hashlib.sha256(json.dumps([prompt, style_text, PICTURE_RATIO, S.NO_TEXT_NEGATIVE, model],
                                        ensure_ascii=False).encode("utf-8")).hexdigest()[:32]
        card["picture_key"] = key
        if (store / f"{key}.img").is_file():
            card["picture_status"] = "reused"
        else:
            todo.setdefault(key, (prompt, []))[1].append(card)

    def paint(key: str, prompt: str) -> None:
        from PIL import Image
        with tempfile.TemporaryDirectory() as tmp:
            if generate is not None:
                produced = Path(generate(prompt, PICTURE_RATIO, style_text, Path(tmp)))
            else:
                produced, _model = S.generate_picture(prompt, PICTURE_RATIO, style_text, Path(tmp))
            # 生图回来的是 PNG，一张 1 MB 多，原样放进 PDF 三张卡就 4.6 MB；存成 JPG 一张一两百 KB，印出来看不出差别
            part = store / f".{key}.{os.getpid()}.part"
            with Image.open(produced) as im:
                im.convert("RGB").save(part, format="JPEG", quality=88)
        os.replace(part, store / f"{key}.img")

    if todo:
        if generate is None:
            apply_media_profile()
        with ThreadPoolExecutor(max_workers=min(WORKERS, len(todo))) as pool:
            running = {pool.submit(paint, key, prompt): key for key, (prompt, _) in todo.items()}
            for future in as_completed(running):
                key = running[future]
                try:
                    future.result()
                    status, reason = "new", ""
                except S.SimpleToolError as exc:
                    status, reason = "failed", str(exc)
                except Exception as exc:   # 网络、服务出错：这张不画，别的照做
                    status, reason = "failed", f"图没生成出来：{exc}"
                for card in todo[key][1]:
                    card.update(picture_status=status, picture_reason=reason)

    for card in cards:
        if card["picture_status"] not in ("new", "reused"):
            continue
        key = card["picture_key"]
        card["picture_abs"] = str(store / f"{key}.img")
        from PIL import Image
        with Image.open(card["picture_abs"]) as im:
            stored_as = (im.format or "").upper()
        if stored_as != "JPEG":   # 早先存下的原样 PNG：转一次 JPG，PDF 才不会太大
            part = store / f".{key}.{os.getpid()}.part"
            with Image.open(card["picture_abs"]) as im:
                im.convert("RGB").save(part, format="JPEG", quality=88)
            os.replace(part, card["picture_abs"])
        entry = index.get(key) or {}
        rel = entry.get("file")
        if not rel or not (folder / rel).is_file():
            from PIL import Image
            with Image.open(card["picture_abs"]) as im:
                suffix = ".jpg" if (im.format or "").upper() == "JPEG" else ".png"
            target = _unique(folder / S.MATERIAL_DIR / PICTURE_DIR, f"插图_{S._name_part(card['hanzi'], 12)}", suffix)
            target.write_bytes(Path(card["picture_abs"]).read_bytes())
            rel = str(target.relative_to(folder))
            index[key] = {"file": rel, "picture": card["picture"], "style": style, "at": int(time.time() * 1000)}
        card["picture_file"] = rel
    _write_json(index_path, index)


# ── 排版 ─────────────────────────────────────────────
def _fit(pdf, family: str, text: str, sizes: tuple[int, int], width: float):
    biggest, smallest = sizes
    for size in range(biggest, smallest - 1, -1):
        pdf.set_font(family, size=size)
        if pdf.get_string_width(text) <= width:
            return size
    return None


def _lines(pdf, text: str, width: float) -> list[str]:
    out, current = [], ""
    for word in text.split(" "):
        candidate = f"{current} {word}".strip()
        if not current or pdf.get_string_width(candidate) <= width:
            current = candidate
        else:
            out.append(current)
            current = word
    if current:
        out.append(current)
    return out


def _fit_english(pdf, text: str, sizes: tuple[int, int], width: float):
    biggest, smallest = sizes
    for size in range(biggest, smallest - 1, -1):
        pdf.set_font("sans", size=size)
        lines = _lines(pdf, text, width)
        if len(lines) <= 2 and all(pdf.get_string_width(line) <= width for line in lines):
            return size, lines
    return None, []


def _center(pdf, text: str, cx: float, baseline: float) -> None:
    pdf.text(cx - pdf.get_string_width(text) / 2, baseline, text)


def _blank_line(pdf, cx: float, baseline: float, width: float) -> None:
    """藏起来的拼音：一条虚线，让学生自己写。"""
    pdf.set_draw_color(*LINE)
    pdf.set_line_width(0.3)
    pdf.set_dash_pattern(dash=1.2, gap=1.2)
    pdf.line(cx - width / 2, baseline, cx + width / 2, baseline)
    pdf.set_dash_pattern()


def _blank_boxes(pdf, cx: float, top: float, count: int, side: float) -> None:
    """藏起来的汉字：每个字一个虚线方格，让学生自己写。"""
    gap = side * 0.12
    left = cx - (count * side + (count - 1) * gap) / 2
    pdf.set_draw_color(*LINE)
    pdf.set_line_width(0.3)
    pdf.set_dash_pattern(dash=1.5, gap=1.5)
    for i in range(count):
        pdf.rect(left + i * (side + gap), top, side, side, style="D")
    pdf.set_dash_pattern()


def _text_block(pdf, card: dict, x0: float, x1: float, y0: float, y1: float, sizes: dict, hide: str = "") -> None:
    """在 [x0,x1]×[y0,y1] 里竖着居中排：拼音、汉字、英文。放不下就缩字号，缩到最小还放不下就报错。
    hide 是 "pinyin"（认读版）或 "hanzi"（回忆版）：那一样不印，留虚线让学生写。"""
    width = x1 - x0
    too_long = f"第 {card['no']} 张（{card['hanzi']}）的{{}}太长，词卡上放不下；请改短一点。"
    py = _fit(pdf, "sans", card["pinyin"], sizes["pinyin"], width) if card["pinyin"] else 0
    hz = _fit(pdf, "kai", card["hanzi"], sizes["hanzi"], width)
    en, en_lines = _fit_english(pdf, card["english"], sizes["english"], width) if card["english"] else (0, [])
    if py is None:
        raise PrintError(too_long.format("拼音"))
    if hz is None:
        raise PrintError(too_long.format("汉字"))
    if en is None:
        raise PrintError(too_long.format("英文"))
    py_h, hz_h, en_h = py * PT * 1.3, hz * PT * 1.12, len(en_lines) * en * PT * 1.3
    gap_top = 2.5 if py else 0
    gap_bottom = 3.5 if en_lines else 0
    y = y0 + ((y1 - y0) - (py_h + gap_top + hz_h + gap_bottom + en_h)) / 2
    cx = (x0 + x1) / 2
    if py:
        pdf.set_font("sans", size=py)
        if hide == "pinyin":
            _blank_line(pdf, cx, y + py * PT * 1.02, max(pdf.get_string_width(card["pinyin"]) * 1.2, 30))
        else:
            pdf.set_text_color(*PINYIN_INK)
            _center(pdf, card["pinyin"], cx, y + py * PT * 1.02)
        y += py_h + gap_top
    pdf.set_font("kai", size=hz)
    if hide == "hanzi":
        side = hz * PT * 0.95
        _blank_boxes(pdf, cx, y + (hz_h - side) / 2, len(card["hanzi"]), side)
    else:
        pdf.set_text_color(*INK)
        _center(pdf, card["hanzi"], cx, y + hz * PT * 0.9)
    y += hz_h + gap_bottom
    if en_lines:
        pdf.set_font("sans", size=en)
        pdf.set_text_color(*SOFT)
        for line in en_lines:
            _center(pdf, line, cx, y + en * PT * 1.0)
            y += en * PT * 1.3


def _picture(pdf, card: dict, x: float, y: float, w: float, h: float) -> None:
    if card.get("picture_abs"):
        pdf.image(card["picture_abs"], x=x, y=y, w=w, h=h, keep_aspect_ratio=True)
    elif card.get("picture_status") == "failed":   # 没画成：留个浅色虚线框，版面不乱，老师也能自己贴一张
        pdf.set_draw_color(*LINE)
        pdf.set_line_width(0.3)
        pdf.set_dash_pattern(dash=1.5, gap=1.5)
        pdf.rect(x, y, w, h, style="D")
        pdf.set_dash_pattern()


def _draw_strips(pdf, group: list[dict], hide: str = "") -> list[tuple[int, tuple]]:
    """一页三张：每张一条横卡，左边插图、右边拼音汉字英文；整块外框和卡与卡之间是虚线，照着剪。"""
    strip = (A4_H - 2 * MARGIN) / 3
    pic_w, pic_h = 90.0, 67.5
    boxes = []
    for slot, card in enumerate(group):
        top = MARGIN + slot * strip
        has_picture = card["picture_status"] != "none"
        if has_picture:
            _picture(pdf, card, MARGIN + 5, top + (strip - pic_h) / 2, pic_w, pic_h)
            x0 = MARGIN + 5 + pic_w + 6
        else:
            x0 = MARGIN + 8
        _text_block(pdf, card, x0, A4_W - MARGIN - 6, top + 4, top + strip - 4, SIZES[3], hide)
        boxes.append((card["no"], (MARGIN, top, A4_W - MARGIN, top + strip)))
    pdf.set_draw_color(*LINE)
    pdf.set_line_width(0.3)
    pdf.set_dash_pattern(dash=2.5, gap=2)
    pdf.rect(MARGIN, MARGIN, A4_W - 2 * MARGIN, strip * len(group), style="D")
    for slot in range(1, len(group)):
        pdf.line(MARGIN, MARGIN + slot * strip, A4_W - MARGIN, MARGIN + slot * strip)
    pdf.set_dash_pattern()
    return boxes


def _draw_single(pdf, card: dict, hide: str = "") -> list[tuple[int, tuple]]:
    """一页一张：上面一大张插图（没配图就整页排字），下面拼音、汉字、英文。"""
    if card["picture_status"] != "none":
        pic_w = A4_W - 2 * MARGIN
        pic_h = pic_w * 3 / 4
        _picture(pdf, card, MARGIN, MARGIN + 4, pic_w, pic_h)
        top = MARGIN + 4 + pic_h + 6
    else:
        top = MARGIN + 20
    _text_block(pdf, card, MARGIN, A4_W - MARGIN, top, A4_H - MARGIN - 10, SIZES[1], hide)
    return [(card["no"], (0, 0, A4_W, A4_H - MARGIN + 2))]


def render(cards: list[dict], layout: str, title: str, target: Path, hide: str = "") -> tuple[list, int]:
    """排版出 PDF。返回每张卡在第几页、在哪一块（读回核对用）和总页数。"""
    from fpdf import FPDF
    kai_path, kai_index = font_file("kai")
    sans_path, sans_index = font_file("sans")
    pdf = FPDF(orientation="P", unit="mm", format="A4")
    pdf.set_auto_page_break(False)
    pdf.set_margins(0, 0, 0)
    pdf.set_title(title)
    pdf.set_creator("备课系统 · 打印素材")
    pdf.set_lang("zh-CN")
    pdf.add_font("kai", "", str(kai_path), collection_font_number=kai_index)
    pdf.add_font("sans", "", str(sans_path), collection_font_number=sans_index)
    per_page = LAYOUTS[layout]
    groups = [cards[i:i + per_page] for i in range(0, len(cards), per_page)]
    placed = []
    for page, group in enumerate(groups):
        pdf.add_page()
        boxes = _draw_strips(pdf, group, hide) if per_page == 3 else _draw_single(pdf, group[0], hide)
        placed.extend((no, page, box) for no, box in boxes)
        pdf.set_font("sans", size=8)
        pdf.set_text_color(*SOFT)
        pdf.text(MARGIN, A4_H - 5, title)
        mark = f"第 {page + 1}/{len(groups)} 页"
        pdf.text(A4_W - MARGIN - pdf.get_string_width(mark), A4_H - 5, mark)
    pdf.output(str(target))
    return placed, len(groups)


def _squash(text: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFC", text or ""))


def verify(pdf_path: Path, placed: list, cards: list[dict], hide: str = "") -> list[str]:
    """把 PDF 重新打开，逐张卡从它那一块里读回汉字、拼音、英文，跟要排的比；藏起来的那一样确实没印；
    再看字体装进去没有。"""
    import pypdfium2 as pdfium
    problems = []
    k = 72 / 25.4
    doc = pdfium.PdfDocument(str(pdf_path))
    try:
        by_no = {card["no"]: card for card in cards}
        for no, page, (x0, y0, x1, y1) in placed:
            textpage = doc[page].get_textpage()
            got = _squash(textpage.get_text_bounded(left=x0 * k, bottom=(A4_H - y1) * k, right=x1 * k, top=(A4_H - y0) * k))
            card = by_no[no]
            for key, label in (("hanzi", "汉字"), ("pinyin", "拼音"), ("english", "英文")):
                want = card[key]
                if not want:
                    continue
                if key == hide:
                    if _squash(want) in got:
                        problems.append(f"第 {no} 张的{label}「{want}」应该藏起来，却印出来了")
                elif _squash(want) not in got:
                    problems.append(f"第 {no} 张的{label}「{want}」没能从 PDF 里原样读回来")
    finally:
        doc.close()
    if b"/FontFile" not in Path(pdf_path).read_bytes():
        problems.append("字体没装进 PDF（换台电脑打开会走样）")
    return problems


def previews(pdf_path: Path, out_dir: Path, scale: float = 1.2) -> int:
    import pypdfium2 as pdfium
    out_dir.mkdir(parents=True, exist_ok=True)
    doc = pdfium.PdfDocument(str(pdf_path))
    try:
        for i in range(len(doc)):
            doc[i].render(scale=scale).to_pil().convert("RGB").save(out_dir / f"{i + 1}.jpg", quality=85)
        return len(doc)
    finally:
        doc.close()


# ── 一次做词卡 ─────────────────────────────────────────
def _jobs(work: Path) -> list[dict]:
    try:
        lines = (work / "jobs.jsonl").read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out = []
    for line in lines:
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def _log(work: Path, job: dict) -> None:
    work.mkdir(parents=True, exist_ok=True)
    with (work / "jobs.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(job, ensure_ascii=False) + "\n")


def _reserve(folder: Path, name_part: str, layout: str, card_version: str = "讲解") -> tuple[Path, int]:
    """占一个新版本的文件名（整个标题连续编号，跨版式也接着编），从不覆盖旧版。"""
    directory = folder / S.MATERIAL_DIR
    directory.mkdir(parents=True, exist_ok=True)
    versions = [int(m.group(1)) for p in directory.glob(f"词卡_{name_part}_*版.pdf")
                if (m := re.search(r"_第(\d+)版\.pdf$", p.name))]
    version = max(versions, default=0) + 1
    while True:
        kind = f"{card_version}_" if card_version != "讲解" else ""
        path = directory / f"词卡_{name_part}_{kind}{layout}_第{version}版.pdf"
        try:
            os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            return path, version
        except FileExistsError:
            version += 1


def _changes(previous: dict | None, job: dict) -> list[str]:
    if not previous:
        return []
    out = []
    if (previous.get("card_version") or "讲解") != job["card_version"]:
        out.append(f"版本：{previous.get('card_version') or '讲解'} → {job['card_version']}")
    if previous.get("layout") != job["layout"]:
        out.append(f"版式：{previous.get('layout')} → {job['layout']}")
    if previous.get("style") != job["style"] and any(c["picture"] for c in job["cards"]):
        out.append(f"画风：{previous.get('style')} → {job['style']}")
    before, after = previous.get("cards") or [], job["cards"]
    for i in range(max(len(before), len(after))):
        a = before[i] if i < len(before) else None
        b = after[i] if i < len(after) else None
        if a is None:
            out.append(f"加了第 {i + 1} 张：{b['hanzi']}")
            continue
        if b is None:
            out.append(f"去掉了原来的第 {i + 1} 张：{a['hanzi']}")
            continue
        diffs = [f"{label} {a.get(key) or '（空）'} → {b.get(key) or '（空）'}"
                 for key, label in (("hanzi", "汉字"), ("pinyin", "拼音"), ("english", "英文")) if a.get(key) != b.get(key)]
        if a.get("picture") != b.get("picture"):
            diffs.append("换了插图" if b.get("picture") else "去掉了插图")
        if diffs:
            out.append(f"第 {i + 1} 张（{b['hanzi']}）：" + "；".join(diffs))
    return out or ["内容和上一版一样"]


def _picture_word(card: dict) -> str:
    return {"none": "不配图", "new": "新画的", "reused": "沿用画过的",
            "failed": "没画成：" + (card.get("picture_reason") or "")}.get(card.get("picture_status"), "")


def _cards_from_lesson(lesson, word_ids) -> list[dict]:
    """从这节课的词表里取词做卡：读音、英文、插图描述都用词表里的（老师确认过的就是确认过的）。"""
    if lesson is None:
        raise PrintError("这里没有绑定课包，不能从词表选词；把词直接写在 cards 里。")
    try:
        words = lesson.pick(word_ids)
    except ValueError as exc:
        raise PrintError(str(exc)) from exc
    cards = read_cards([{"hanzi": w["hanzi"], "english": w["english"], "picture": w["picture"]} for w in words])
    for card, word in zip(cards, words):
        card.update(pinyin=word["pinyin"], pinyin_source=word["pinyin_source"], notes=list(word["notes"]), word_id=word["id"])
    return cards


def make_cards(folder: Path | None, work: Path, args: dict, *, generate=None, lesson=None) -> dict:
    """做一版词卡 PDF。folder 是任务文件夹（PDF 和插图放它的“素材”里），work 是这个任务的运行目录下的 print/
    （记录、插图缓存）；lesson 是这节课的课包（lesson_store.Lesson），有它就能从词表选词，做好的这一版也记进课包。"""
    if not folder:
        raise PrintError("服务端没有绑定任务文件夹，存不了素材。")
    folder, work = Path(folder), Path(work)
    layout = args.get("layout") or "一页三张"
    if layout not in LAYOUTS:
        raise PrintError("版式只有“一页三张”和“一页一张”两种。")
    style = args.get("style") or "卡通"
    if style not in STYLES:
        raise PrintError("插图画风只有“卡通”“照片”“简笔画”三种。")
    card_version = args.get("version") or "讲解"
    if card_version not in CARD_VERSIONS:
        raise PrintError("词卡版本只有“讲解”（全显示）、“认读”（藏拼音）、“回忆”（藏汉字）三种。")
    hide = CARD_VERSIONS[card_version]
    from_list = bool(args.get("word_ids"))
    if from_list:
        cards = _cards_from_lesson(lesson, args.get("word_ids"))
        if args.get("no_pictures"):   # 快捷工具里选了“不配图”：词表里写了画什么也不画
            for card in cards:
                card["picture"] = ""
    else:
        cards = read_cards(args.get("cards"))
        for card in cards:
            resolve_pinyin(card)
        if lesson is not None:   # 词表里有的词，记下是哪一项（词表改了，这一版才知道受影响）
            ids = lesson.ids_for([c["hanzi"] for c in cards])
            for card in cards:
                if card["hanzi"] in ids:
                    card["word_id"] = ids[card["hanzi"]]
    title = _clean(args.get("title"), 40) or "、".join(c["hanzi"] for c in cards[:3]) + ("等" if len(cards) > 3 else "")
    lacking = {
        "kai": missing_glyphs("".join(c["hanzi"] for c in cards), "kai"),
        "sans": missing_glyphs(title + "".join(c["pinyin"] + c["english"] for c in cards) + "第页/0123456789", "sans"),
    }
    if lacking["kai"] or lacking["sans"]:
        raise PrintError("字体里没有这几个字，印出来会是方框，所以没排：" + "".join(lacking.values())
                         + "。换个写法（比如换成常用字形），或者去掉这几个字。")
    draw_pictures(cards, style, folder, work, generate=generate)

    job_id = str(int(time.time() * 1000))
    name_part = S._name_part(title, 24)
    target, version = _reserve(folder, name_part, layout, card_version)
    draft = target.with_name(f".{target.stem}.{os.getpid()}.part.pdf")
    try:
        placed, pages = render(cards, layout, title, draft, hide)
        problems = verify(draft, placed, cards, hide)
        if problems:
            raise PrintError("PDF 做出来了，但核对没通过，所以没交：" + "；".join(problems))
        os.replace(draft, target)
    except BaseException as exc:
        draft.unlink(missing_ok=True)
        target.unlink(missing_ok=True)
        if isinstance(exc, PrintError):
            _log(work, {"id": job_id, "at": int(job_id), "ok": False, "title": title, "layout": layout,
                        "card_version": card_version, "error": str(exc)})
        raise
    try:
        previews(target, work / "previews" / job_id)
    except Exception:   # 小图只给网页看，出不来不影响 PDF
        pass

    kept = ("no", "hanzi", "pinyin", "pinyin_source", "english", "picture", "picture_status", "picture_reason",
            "picture_file", "notes", "word_id")
    job = {"id": job_id, "at": int(job_id), "ok": True, "title": title, "name_part": name_part, "layout": layout,
           "style": style, "card_version": card_version, "version": version, "pdf": str(target.relative_to(folder)),
           "pdf_abs": str(target), "pages": pages, "cards": [{k: c.get(k) for k in kept} for c in cards]}
    previous = next((j for j in reversed(_jobs(work)) if j.get("ok") and j.get("name_part") == name_part), None)
    job["changes"] = _changes(previous, job)
    job["to_check"] = [f"第 {c['no']} 张（{c['hanzi']}）：" + "；".join(c["notes"]) for c in cards if c["notes"]]
    job["missing_pictures"] = [f"第 {c['no']} 张（{c['hanzi']}）：{c.get('picture_reason') or '没画成'}"
                               for c in cards if c.get("picture_status") == "failed"]
    shown = "、".join(label for key, label in (("hanzi", "汉字"), ("pinyin", "拼音"), ("english", "英文")) if key != hide)
    hidden = {"pinyin": "拼音确实没印出来（留了虚线让学生写）", "hanzi": "汉字确实没印出来（留了方格让学生写）"}.get(hide)
    job["check"] = (f"程序核对通过：{len(cards)} 张卡的{shown}都从 PDF 里原样读回来了"
                    + (f"，{hidden}" if hidden else "") + "，字体已装进文件。")
    if lesson is not None:
        material = lesson.record(
            f"词卡:{name_part}:{card_version}", "词卡", f"{title}（{card_version}版）", [job["pdf"]],
            [c["word_id"] for c in cards if c.get("word_id")],
            {"word_ids": args.get("word_ids") if from_list else None,
             "cards": None if from_list else args.get("cards"),
             "version": card_version, "layout": layout, "style": style, "title": args.get("title") or "",
             "no_pictures": bool(args.get("no_pictures"))},
            fields=("hanzi", "pinyin", "english") + (("picture",) if any(c["picture"] for c in cards) else ()))
        job["material"] = {"id": material["id"], "v": material["v"]}
    _log(work, job)
    return {
        "path": job["pdf"], "name": target.name, "title": title, "version": version, "card_version": card_version,
        "layout": layout, "pages": pages, "check": job["check"],
        "cards": [{"no": c["no"], "hanzi": c["hanzi"], "pinyin": c["pinyin"], "pinyin_from": c["pinyin_source"],
                   "english": c["english"], "picture": _picture_word(c), **({"word_id": c["word_id"]} if c.get("word_id") else {})}
                  for c in cards],
        "to_check": job["to_check"], "missing_pictures": job["missing_pictures"],
        "changes": job["changes"] or ["第 1 版"], "job_id": job_id,
        **({"material": job["material"]} if job.get("material") else {}),
    }


# ── 网页用：本轮做了哪几版、看某一页的小图 ───────────────────────
def status(work: Path, since_ms: int) -> dict:
    jobs = [j for j in _jobs(work) if int(j.get("at") or 0) >= since_ms]
    for job in jobs:
        job.pop("name_part", None)
    return {"now": int(time.time() * 1000), "jobs": jobs[-10:]}


def page_image(work: Path, job_id: str, page: int) -> dict:
    if not re.fullmatch(r"\d{10,16}", job_id) or page < 1:
        raise PrintError("版本编号或页码不对。")
    path = work / "previews" / job_id / f"{page}.jpg"
    if not path.is_file():
        raise PrintError("这一页的小图不在了。")
    return {"image": "data:image/jpeg;base64," + base64.b64encode(path.read_bytes()).decode("ascii")}


def _work_from_env() -> Path:
    owner, task = os.environ.get("BEIKE_OWNER_ID", ""), os.environ.get("BEIKE_TASK_ID", "")
    valid = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
    if not valid.fullmatch(owner) or not valid.fullmatch(task):
        raise PrintError("服务端没有绑定教师和任务。")
    return Path(os.environ.get("BEIKE_TASK_ROOT", "")).resolve() / owner / task / "print"


def main(argv: list[str]) -> int:
    try:
        if len(argv) == 3 and argv[1] == "status" and argv[2].isdigit():
            out = {"ok": True, **status(_work_from_env(), int(argv[2]))}
        elif len(argv) == 4 and argv[1] == "page" and argv[3].isdigit():
            out = {"ok": True, **page_image(_work_from_env(), argv[2], int(argv[3]))}
        else:
            out = {"ok": False, "error": "用法：print_cards.py status <毫秒> | page <版本编号> <页码>"}
    except PrintError as exc:
        out = {"ok": False, "error": str(exc)}
    sys.stdout.write(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
