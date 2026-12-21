"""PPT 工作区的课件工具：拟大纲 → 学生在大纲卡片上确认 → 逐页做 → 导出 PPTX。

零件全用 pptkit（24 种页型模板、三套主题、配图配音、导出、交付验收）；这里只管状态和先后：

- 大纲要由学生在大纲卡片上点“确认大纲”才算确认（卡片在对话输入框上方）。确认由网页插件写入（scripts/ppt_tools.py confirm），
  智能体没有确认的工具，也就代点不了。
- 确认后逐页做：每页由智能体按页型填内容，这里校验、排版、配图配音，做完一页存一页；
  中断了接着做，已做好的页不重做（逐页事务：做一页、验一页、存一页）。
- 导出时没做完的页如实记为“未完成稿”，已完成的页照常交付；导出后过最低交付验收。
- 改大纲后内容没变的页沿用（连配图、朗读）；重做一页时配图描述、朗读内容没变也沿用。版本号整个任务连续，旧版不覆盖。
- 配图、朗读没成功只提醒，照样交付。

状态放在任务运行目录下 ppt/（outline.json、deck.json、media/）；成品 PPTX 放在任务文件夹的 PPT/ 里，
由智能体用 present 交给学生（交付卡片上有下载按钮）。
"""
from __future__ import annotations

import base64
import datetime as _dt
import hashlib
import html
import json
import os
import re
import sys
import uuid
from pathlib import Path
from typing import Any

PROJECT = Path(__file__).resolve().parents[1]           # beike-dsh
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))

from pptkit import ppt_blueprint_agent as blueprint           # noqa: E402
from pptkit import ppt_media_filler as media_filler           # noqa: E402
from pptkit.deck_export import export_and_accept              # noqa: E402
from pptkit.ppt_outline_contract import IMAGE_SLOT_BY_PAGE_TYPE, freeze_outline_contract  # noqa: E402
from pptkit.ppt_template_engine import (                      # noqa: E402
    THEMES, assemble_deck, build_slide, select_theme)

MAX_PAGES = 45            # 一份课件最多多少页
MAX_SLOTS_CHARS = 20000   # 一页内容的上限，防止误传整份教案
MAX_READING_STYLE = 200   # 这一页的朗读要求
PAGE_TYPE_LABELS = {
    "cover": "封面", "objectives": "教学目标", "warmup": "情境导入", "section": "章节过渡",
    "vocab_overview": "生词总览", "vocab_word": "生词精讲", "vocab_example": "生词例句", "vocab_review": "生词复习",
    "grammar_point": "语法结构", "grammar_example": "语法例句", "grammar_check": "正误辨析",
    "phonetics_focus": "语音要点", "phonetics_contrast": "辨音操练", "text_reading": "课文呈现",
    "text_dialogue": "课文对话", "text_comprehension": "课文理解", "drill": "课堂操练",
    "semi_open_practice": "半开放操练", "assessment": "课堂检测", "activity": "交际活动",
    "visual_prompt": "视觉任务", "role_play": "角色扮演", "culture_compare": "文化比较", "summary": "总结与退出卡",
}
THEME_NAMES = {"daishan": "黛山", "molan": "墨蓝", "dunhuang": "敦煌"}
THEME_ALIASES = {**{v: k for k, v in THEME_NAMES.items()}, **{k: k for k in THEME_NAMES}}


from media_profile import MEDIA_PROFILE, apply_media_profile  # noqa: E402,F401  配图朗读设置（课件、简单任务、网页按钮共用）


class PptToolError(ValueError):
    """给智能体看的错误：说清楚哪里不对、怎么改。plain、rule 是给学生看的原因和挡住它的规则（记进改动记录）。"""

    def __init__(self, message: str, *, plain: str = "", rule: str = ""):
        super().__init__(message)
        self.plain, self.rule = plain or message, rule


# ── 状态文件 ──────────────────────────────────────────────────
def _now() -> str:
    return _dt.datetime.now().astimezone().isoformat(timespec="seconds")


def _read(path: Path) -> dict | None:
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def _write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f"{path.suffix}.{os.getpid()}.tmp")   # 网页插件和工具进程可能同时写
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


class Workspace:
    """一个备课任务的课件状态：work 是运行目录下的 ppt/，folder 是学生看得见的任务文件夹。"""

    def __init__(self, work: Path, folder: Path | None, task_id: str):
        self.work, self.folder, self.task_id = Path(work), (Path(folder) if folder else None), task_id
        self.outline_path = self.work / "outline.json"
        self.deck_path = self.work / "deck.json"
        self.media_dir = self.work / "media"

    def outline(self) -> dict | None:
        return _read(self.outline_path)

    def deck(self) -> dict | None:
        return _read(self.deck_path)


# ── 页型目录 ──────────────────────────────────────────────────
def catalog() -> dict:
    """24 种页型各放什么（写给填内容模型看的说明原文）、哪几种能配图/朗读、三套主题。"""
    image_types = set(IMAGE_SLOT_BY_PAGE_TYPE)
    audio_types = {"vocab_word", "vocab_example", "phonetics_focus", "phonetics_contrast", "text_reading", "text_dialogue"}
    return {
        "page_types": [{"id": k, "label": v, "slots": blueprint.TEMPLATE_SLOT_SPECS.get(k, ""),
                        "image": k in image_types, "audio": k in audio_types,
                        "shows_title": "title(" in blueprint.TEMPLATE_SLOT_SPECS.get(k, "")} for k, v in PAGE_TYPE_LABELS.items()],
        "families": getattr(blueprint, "PAGE_TYPE_FAMILIES", None),
        "themes": [{"id": k, "label": THEMES[k].get("label") or v} for k, v in THEME_NAMES.items()],
        "rules": [
            "大纲的 content_brief 里用引号写出的原话，做这一页时必须原样出现在屏幕上（校验会查）。",
            "needs_image 只在情境导入、生词精讲、视觉任务三种页型上有效；配图先查图库，查不到再生成。",
            "生词精讲、生词例句、语音要点、辨音操练、课文呈现、课文对话会自动配朗读。",
            "页面上的标题只来自这一页 slots 里的 title；shows_title 为 false 的页型（如生词总览、课文对话）页面上没有标题，"
            "大纲里写的标题只给老师看，学生看不到。",
            f"一份课件 1—{MAX_PAGES} 页。",
        ],
    }


# ── 大纲 ──────────────────────────────────────────────────────
def _theme_id(value: str | None) -> str | None:
    if not value:
        return None
    theme = THEME_ALIASES.get(str(value).strip())
    if not theme:
        raise PptToolError("主题只有三套：黛山（daishan）、墨蓝（molan）、敦煌（dunhuang）。别的风格做不了，请学生三选一。")
    return theme


def save_outline(ws: Workspace, a: dict) -> dict:
    pages = a.get("pages")
    if not isinstance(pages, list) or not 1 <= len(pages) <= MAX_PAGES:
        raise PptToolError(f"大纲要有 1—{MAX_PAGES} 页。")
    slides = []
    for i, p in enumerate(pages, 1):
        if not isinstance(p, dict):
            raise PptToolError(f"第 {i} 页格式不对。")
        page_type = str(p.get("page_type") or "").strip()
        if page_type not in PAGE_TYPE_LABELS:
            raise PptToolError(f"第 {i} 页的页型“{page_type}”不在 24 种页型里，用 ppt_catalog 看有哪些。")
        needs_image = bool(p.get("needs_image"))
        slides.append({
            "slideKey": f"p{i:02d}-{page_type}", "pageType": page_type,
            "title": str(p.get("title") or "").strip()[:90],
            "teachingPurpose": str(p.get("teaching_purpose") or "").strip()[:300],
            "contentBrief": str(p.get("content_brief") or "").strip()[:2000],
            "teacherNotes": str(p.get("teacher_notes") or "").strip()[:2000],
            "needsImage": needs_image,
            **({"imageTeachingPurpose": str(p.get("image_purpose") or p.get("title") or "").strip()[:200],
                "imageCriticality": "supporting"} if needs_image else {}),
        })
    task_theme = _theme_id(a.get("theme"))
    theme_meta = select_theme(ws.task_id, requested_theme_id=task_theme)
    outline_id = uuid.uuid4().hex
    outline = {"logicalDeckId": f"beike-{ws.task_id}-{outline_id[:8]}",
               "title": str(a.get("title") or "").strip()[:60] or "课件", "lessonLabel": str(a.get("lesson_label") or "").strip()[:40],
               "requirement": str(a.get("requirement") or "").strip()[:2000], "slides": slides,
               "templateTheme": {**theme_meta, "theme_selection": "manual" if task_theme else "automatic"}}
    try:
        contract = freeze_outline_contract(outline, confirmed_page_count=len(slides), page_count_source="teacher")
    except ValueError as exc:
        raise PptToolError(f"大纲没通过校验：{exc}") from exc
    previous = ws.outline()
    record = {"outline_id": outline_id, "version": (previous or {}).get("version", 0) + 1,
              "status": "awaiting_confirmation", "sha256": contract["contractSha256"], "contract": contract,
              "theme": theme_meta, "created_at": _now(), "confirmed_at": None}
    _write(ws.outline_path, record)
    kept = _kept_pages(ws.deck(), contract["slides"])
    _log(ws, kind="outline", ok=True, version=record["version"], pages=len(contract["slides"]), kept=kept)
    note = ("大纲已存为草稿。确认按钮在对话输入框上方的大纲卡片上，学生点了“确认大纲并开始做”"
            "才能逐页做，点了会自动发一句开工的话。在对话里或问答框里说“确认”不算确认。")
    if kept:
        todo = [n for n in range(1, len(contract["slides"]) + 1) if n not in kept]
        note += (f"确认后，第 {_span(kept)} 页内容没变，沿用已经做好的（配图、朗读也沿用），"
                 + (f"只需做第 {_span(todo)} 页。" if todo else "不用再做，直接导出就行。"))
    return _outline_view(record, note=note, kept=kept)


def _span(pages: list[int]) -> str:
    """[1,2,3,5] → “1—3、5”"""
    parts, start = [], None
    for i, n in enumerate(pages):
        if start is None:
            start = n
        if i + 1 == len(pages) or pages[i + 1] != n + 1:
            parts.append(str(start) if start == n else f"{start}—{n}")
            start = None
    return "、".join(parts)


def _outline_view(record: dict, note: str = "", kept: list[int] | None = None) -> dict:
    contract = record["contract"]
    kept_set = set(kept or [])
    view = {"outline_id": record["outline_id"], "sha256": record["sha256"], "version": record["version"],
            "status": record["status"], "title": contract.get("title"), "lesson_label": contract.get("lessonLabel"),
            "theme": {"id": record["theme"]["theme_id"], "label": THEME_NAMES.get(record["theme"]["theme_id"])},
            "pages": [{"page": i, "page_type": s["pageType"], "label": PAGE_TYPE_LABELS.get(s["pageType"], s["pageType"]),
                       "title": s.get("title"), "purpose": s.get("teachingPurpose"), "needs_image": bool(s.get("needsImage")),
                       **({"kept": i in kept_set} if kept is not None else {})}
                      for i, s in enumerate(contract["slides"], 1)],
            "note": note}
    if kept is not None:
        view["kept"] = list(kept)
    return view


def confirm_outline(ws: Workspace, outline_id: str, sha256: str) -> dict:
    """学生点“确认大纲”时由网页插件调用（不对智能体开放）。只确认当前这份草稿，内容对得上才算。"""
    record = ws.outline()
    if not record or record["outline_id"] != outline_id or record["sha256"] != sha256:
        raise PptToolError("这份大纲已经不是最新的了，请看最新的大纲卡片再确认。")
    if record["status"] == "confirmed":
        return {"status": "confirmed", "outline_id": outline_id, "already": True}
    if record["contract"].get("contractSha256") != sha256:
        raise PptToolError("大纲内容校验对不上，不能确认。")
    record.update({"status": "confirmed", "confirmed_at": _now(), "confirmed_by": "学生在大纲卡片上确认"})
    _write(ws.outline_path, record)
    _log(ws, kind="confirm", ok=True, version=record["version"])
    return {"status": "confirmed", "outline_id": outline_id}


def _confirmed(ws: Workspace) -> dict:
    record = ws.outline()
    if not record:
        raise PptToolError("还没有大纲：先用 ppt_outline 拟大纲。")
    if record["status"] != "confirmed":
        raise PptToolError("大纲还没确认：确认按钮在对话输入框上方的大纲卡片上，要等学生点“确认大纲并开始做”"
                           "（在对话里或问答框里说“确认”不算）。可以提醒学生去点，不能替学生确认。")
    return record


# ── 逐页 ──────────────────────────────────────────────────────
# 沿用（不然为了改一页重拟大纲，所有页都要重做，新导出的版本还会把旧版盖掉）：
# - 改大纲后，内容没变的页（页型、标题、目的、提要、配图要求都一样）沿用已经做好的，只换页码；配图、朗读也沿用；
# - 重做一页时，配图描述、朗读内容和读法没变，就沿用原来的图和音频（要换就填 redo_media）；
# - 导出的版本号整个任务连续编号，已有的文件不覆盖。
# 改动记录（要防的是“嘴上答应了不动手、不知道改没改、改完不给看、不知道被哪条规则挡了”）：
# 每次做页、改页、没做成，都由工具自己记一笔（activity.jsonl），网页插件在输入框上方摆出来，不靠智能体转述。
SLOT_WORDS = {"title": "标题", "subtitle": "副标题", "kicker": "眉题", "byline": "署名", "titleEn": "英文标题",
              "hanzi": "汉字", "pinyin": "拼音", "py": "拼音", "zh": "中文", "en": "英文", "meaning": "释义",
              "pos": "词性", "examples": "例句", "lines": "句子", "speaker": "说话人", "words": "词", "items": "条目",
              "instruction": "说明", "prompt": "提示", "answer": "答案", "rule": "规则说明", "structure": "结构",
              "paragraphs": "段落", "questions": "问题", "options": "选项", "pairs": "对比组", "left": "左边", "right": "右边",
              "cue": "提示", "outputPrompt": "输出任务", "steps": "步骤", "caption": "图片说明", "imageCaption": "图片说明",
              "goals": "目标", "points": "要点", "note": "备注", "teacherNotes": "给老师的提示"}


def _slot_label(path: str) -> str:
    """slots 里的位置 → 大白话：examples[2].zh → 例句 2 · 中文"""
    parts = []
    for name, index in re.findall(r"([A-Za-z_]+)(?:\[(\d+)\])?", path):
        word = SLOT_WORDS.get(name, name)
        parts.append(f"{word} {index}" if index else word)
    return " · ".join(parts) or path


def _flat(value, prefix: str = "") -> dict[str, str]:
    if isinstance(value, dict):
        out: dict[str, str] = {}
        for k, v in value.items():
            out.update(_flat(v, f"{prefix}.{k}" if prefix else str(k)))
        return out
    if isinstance(value, list):
        out = {}
        for i, v in enumerate(value, 1):
            out.update(_flat(v, f"{prefix}[{i}]"))
        return out
    return {} if value is None or value == "" else {prefix: str(value)}


def _changes(before: dict, after: dict, limit: int = 20) -> list[dict]:
    """这一页改了哪几处：[{where, before, after}]（旧的空着＝新加，新的空着＝删掉）"""
    a, b = _flat(before or {}), _flat(after or {})
    out = []
    for key in dict.fromkeys([*a, *b]):
        if a.get(key) != b.get(key):
            out.append({"where": _slot_label(key), "before": a.get(key, "")[:120], "after": b.get(key, "")[:120]})
    return out[:limit]


# 这几栏本来就不上屏（配图描述、栏目代号），不查
_OFFSCREEN_SLOTS = {"imagePrompt", "module"}


def _screen_text(slide: dict) -> str:
    """页面上真正排出来的字（文字框＋表格），去掉标签和空白，用来核对“改了的字是不是真的上了页面”。"""
    parts = []
    for e in ((slide.get("content") or {}).get("canvas") or {}).get("elements", []):
        if e.get("type") == "text":
            parts.append(html.unescape(re.sub(r"<[^>]+>", "", e.get("content") or "")))
        elif e.get("type") == "table":
            parts += [str(cell.get("text", "")) for row in e.get("data") or [] for cell in row if isinstance(cell, dict)]
    return re.sub(r"\s+", "", "".join(parts))


def _unseen_changes(earlier_slots: dict, slots: dict, slide: dict) -> list[str]:
    """改过的单栏文字（标题、说明这类）在排好的页面上找不到 → 这一页的页型不显示这一栏。
    例：生词总览没有标题栏，智能体把“标题”改成“今天的生词”，工具照收、改动记录写“改了 1 处”，页面一个字没变。"""
    screen = _screen_text(slide)
    unseen = []
    for key, value in (slots or {}).items():
        if key in _OFFSCREEN_SLOTS or not isinstance(value, str) or not value.strip():
            continue
        if (earlier_slots or {}).get(key) == value:
            continue
        if re.sub(r"\s+", "", value) not in screen:
            unseen.append(key)
    return unseen


def _log(ws: Workspace, **entry) -> None:
    now = _dt.datetime.now().astimezone()
    line = {"ts": int(now.timestamp() * 1000), "at": now.isoformat(timespec="seconds"), **entry}
    ws.work.mkdir(parents=True, exist_ok=True)
    with (ws.work / "activity.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(line, ensure_ascii=False) + "\n")


def activity(ws: Workspace, since_ms: int = 0) -> dict:
    path = ws.work / "activity.jsonl"
    items = []
    if path.is_file():
        for raw in path.read_text(encoding="utf-8").splitlines()[-400:]:
            try:
                item = json.loads(raw)
            except ValueError:
                continue
            if item.get("ts", 0) >= since_ms:
                items.append(item)
    return {"items": items, "now": int(_dt.datetime.now().timestamp() * 1000)}


def _element_by_slot(slide: dict | None, slot: str) -> dict:
    for e in ((slide or {}).get("content") or {}).get("canvas", {}).get("elements", []):
        if e.get("templateSlot") == slot:
            return e
    return {}


def _slot_name(slot: str, slide: dict | None = None) -> str:
    name = _element_by_slot(slide, slot).get("name")
    if name and not re.fullmatch(r"[\w.]+", str(name)):
        return str(name)
    tail = slot.rsplit(".", 1)[-1]
    head = re.sub(r"\D", "", slot.split(".")[1]) if slot.count(".") >= 2 else ""
    word = SLOT_WORDS.get(tail) or {"p1": "第 1 段", "p2": "第 2 段", "p3": "第 3 段"}.get(tail, slot)
    return (f"第 {head} 个的" if head else "") + word


def _overflow_reason(issue: dict, slide: dict) -> str:
    d = issue.get("detail") or {}
    slot = str(issue.get("templateSlot") or "")
    kinds = set(d.get("overflowTypes") or [])
    parts = [f"现在 {d.get('actualGraphemes', '?')} 个字"]
    if d.get("maxGraphemes") and "maxGraphemes" in kinds:
        parts.append(f"这个框最多 {d['maxGraphemes']} 个字")
    elif kinds & {"unexpectedWrap", "maxLines", "vertical"}:
        lines = d.get("estimatedLines") or 0
        cap = d.get("maxLines") if "maxLines" in kinds else (1 if "unexpectedWrap" in kinds else None)
        if "vertical" in kinds and lines and d.get("requiredHeightPx") and d.get("availableHeightPx"):
            fit = int(float(d["availableHeightPx"]) // (float(d["requiredHeightPx"]) / lines))
            cap = min(cap, fit) if cap else fit
        parts.append(f"要排成 {lines or '?'} 行" + (f"，这个框只放得下 {cap} 行" if cap is not None else "，框里放不下"))
    else:
        parts.append("太宽，一行放不下")
    return f"「{_slot_name(slot, slide)}」放不下：" + "，".join(parts)


def _check_page(page: int, page_type: str, row: dict, slots: dict, record: dict, state: dict) -> list[str]:
    """排得下才收；“大纲里用引号点名的原话必须出现”只作提醒（学生要改的就照改，只说一声和大纲不一样）。"""
    label = PAGE_TYPE_LABELS.get(page_type, page_type)
    contract = record["contract"]
    try:
        slide = build_slide(state["deck_key"], record["theme"]["theme_id"], {**row, "screenContent": slots, "pageType": page_type},
                            order=page, lesson_label=contract.get("lessonLabel") or "")
    except (ValueError, KeyError, TypeError) as exc:
        text = str(exc)
        empty = re.search(r"槽位 ([\w.]+) 文字为空", text)
        plain = f"「{_slot_name(empty.group(1))}」不能空着，这种页型每一格都要填" if empty else (
            f"缺少「{_slot_label(str(exc).strip(chr(39)))}」" if isinstance(exc, KeyError) else text)
        raise PptToolError(f"第 {page} 页（{label}）没做成：{plain}（{label}页型的要求）。原始报错：{text}",
                           plain=plain, rule=f"{label}页型的要求") from exc
    layout = list(((slide.get("content") or {}).get("template") or {}).get("layoutWarnings") or [])
    if layout:
        raise PptToolError(f"第 {page} 页（{label}）没做成：{layout[0]}（{label}页型的版式）。",
                           plain=str(layout[0]), rule=f"{label}页型的版式")
    from pptkit.ppt_template_quality import text_overflow_issues
    overflow = [i for i in text_overflow_issues({"slides": [slide]})
                if {"horizontal", "vertical", "unexpectedWrap"} & set((i.get("detail") or {}).get("overflowTypes") or [])]
    if overflow:
        plain = _overflow_reason(overflow[0], slide)
        raise PptToolError(f"第 {page} 页（{label}）没做成：{plain}（页面排不下）。压缩措辞、拆成两页，或换一种页型。",
                           plain=plain, rule="页面排不下（字太多）")
    missing = blueprint._missing_brief_literals(row, slots)
    return [f"第 {page} 页和大纲不一样：大纲里点名要出现的“{'”“'.join(missing[:4])}”这一页没有"] if missing else []


ROW_FIELDS = ("pageType", "title", "teachingPurpose", "contentBrief", "teacherNotes", "needsImage", "imageTeachingPurpose")
MIME_EXT = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp", "image/gif": ".gif",
            "audio/wav": ".wav", "audio/mpeg": ".mp3"}


def _row_sig(row: dict) -> str:
    """一页大纲的内容指纹（不含页码）。"""
    raw = json.dumps({k: row.get(k) for k in ROW_FIELDS}, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _kept_pages(state: dict | None, rows: list[dict]) -> list[int]:
    """这份大纲里哪几页能沿用已经做好的页（指纹一一对上）。"""
    pool: dict[str, int] = {}
    for p in (state or {}).get("pages", {}).values():
        if p.get("row_sig") and p.get("slots"):
            pool[p["row_sig"]] = pool.get(p["row_sig"], 0) + 1
    kept = []
    for n, row in enumerate(rows, 1):
        sig = _row_sig(row)
        if pool.get(sig):
            pool[sig] -= 1
            kept.append(n)
    return kept


def _store_media(ws: Workspace, data_uri: str) -> dict | None:
    """配图、音频按内容存成文件，页记录里只记文件名。"""
    m = re.match(r"data:([\w/+.-]+);base64,", data_uri or "")
    if not m:
        return None
    raw = base64.b64decode(data_uri[m.end():])
    name = hashlib.sha256(raw).hexdigest()[:24] + MIME_EXT.get(m.group(1), ".bin")
    path = ws.media_dir / "store" / name
    if not path.is_file():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
    return {"mime": m.group(1), "file": name}


def _load_media(ws: Workspace, entry: dict) -> str:
    path = ws.media_dir / "store" / str(entry.get("file") or "")
    if not entry.get("file") or not path.is_file():
        return ""
    return f"data:{entry['mime']};base64," + base64.b64encode(path.read_bytes()).decode("ascii")


class _Media:
    """包在配图、配音外面：记下这一页用了哪些图和音频（存成文件），能沿用的就不再生成。

    mode="same"：重做同一页，配图提示词、朗读文本和读法都一样才沿用，不一样就生成新的；
    mode="carry"：改大纲后整页沿用，按先后顺序拿上一版的，不生成（上一版没配上的照样空着）；
    mode="fill"：只补缺的，内容没变，已有的图和音频按先后原样沿用，上一版没配上的才生成。
    """

    def __init__(self, ws: Workspace, previous: dict | None, mode: str, reading_style: str = ""):
        self.ws, self.mode, self.style = ws, mode, reading_style
        self.previous = previous or {}
        self.log: dict[str, list] = {"image": [], "tts": []}
        self.reused = 0
        self.reused_by = {"image": 0, "tts": 0}

    def _key(self, kind: str, args: tuple) -> str:
        parts = [str(a) for a in args] + ([self.style] if kind == "tts" else [])
        return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()[:16]

    def _replay(self, kind: str, entry: dict, key: str):
        uri = _load_media(self.ws, entry)
        self.log[kind].append(dict(entry, key=key))
        if not uri:
            return "", "skipped", "", entry.get("message") or "上一版这里就没配上，要配就重做这一页"
        self.reused += 1
        self.reused_by[kind] += 1
        out = (uri, entry.get("provider") or "", entry.get("model") or "", "沿用上一版的")
        return out + ((entry.get("metadata") or {},) if kind == "image" else ())

    def wrap(self, kind: str, real):
        def generate(*args):
            key = self._key(kind, args)
            earlier = self.previous.get(kind) or []
            if self.mode in ("carry", "fill"):
                i = len(self.log[kind])
                entry = earlier[i] if i < len(earlier) else {}
                if self.mode == "carry" or (entry.get("file") and _load_media(self.ws, entry)):
                    return self._replay(kind, entry, key)
            hit = next((e for e in earlier if e.get("key") == key and e.get("file")), None)
            if hit and _load_media(self.ws, hit):
                return self._replay(kind, hit, key)
            out = tuple(real(*args))
            entry = {"key": key, "provider": out[1] if len(out) > 1 else "", "model": out[2] if len(out) > 2 else "",
                     "message": str(out[3])[:300] if len(out) > 3 else ""}
            stored = _store_media(self.ws, out[0]) if out and out[0] else None
            if stored:
                entry.update(stored)
            if kind == "image" and len(out) > 4 and isinstance(out[4], dict):
                entry["metadata"] = out[4]
            self.log[kind].append(entry)
            return out
        return generate


def _missing_media(slide: dict) -> dict:
    tpl = ((slide or {}).get("content") or {}).get("template") or {}
    image = 1 if (tpl.get("imageRequirement") or {}).get("status") == "degraded_unavailable" else 0
    audio = sum(1 for spec in tpl.get("audioSlots") or []
                if isinstance(spec, dict) and spec.get("status") == "unresolved"
                and re.search(r"[\u4e00-\u9fff]", str(spec.get("speech") or "")))
    return {"image": image, "audio": audio}


def _never(*_args):
    raise RuntimeError("沿用上一版时不生成新的配图、朗读")


def _build(ws: Workspace, record: dict, state: dict, row: dict, page: int, slots: dict, media: _Media,
           generate_image, generate_tts):
    contract = record["contract"]
    slide = build_slide(state["deck_key"], record["theme"]["theme_id"], {**row, "screenContent": slots}, order=page,
                        lesson_label=contract.get("lessonLabel") or "")
    ws.media_dir.mkdir(parents=True, exist_ok=True)
    return media_filler.fill_slide_media(slide, slide_number=page, deck_title=contract.get("title") or "",
                                         generate_image=media.wrap("image", generate_image),
                                         generate_tts=media.wrap("tts", generate_tts))


def _page_record(page: int, row: dict, slots: dict, slide: dict, report, media: _Media, reading_style: str,
                 **extra) -> dict:
    return {"page": page, "row_sig": _row_sig(row), "title": row.get("title", ""), "slots": slots, "slide": slide,
            "warnings": list(report.warnings),
            "media": media.log, **({"reading_style": reading_style} if reading_style else {}), **extra,
            "updated_at": _now()}


def _carry_over(ws: Workspace, record: dict, old: dict, fresh: dict) -> None:
    """新大纲确认后：内容没变的页沿用上一版做好的，换成新页码重新排版，配图、朗读原样放回。"""
    pool: dict[str, list[dict]] = {}
    for p in sorted(old.get("pages", {}).values(), key=lambda p: p.get("page", 0)):
        if p.get("row_sig") and p.get("slots"):
            pool.setdefault(p["row_sig"], []).append(p)
    for n, row in enumerate(record["contract"]["slides"], 1):
        found = pool.get(_row_sig(row))
        if not found:
            # 这一页的大纲改了、要重做：记下原来同一页码、同一页型的标题，重做时好对比“标题改了，页面上看不看得见”
            same = old.get("pages", {}).get(row["slideKey"])   # 页码和页型都一样（slideKey 由这两样组成）
            if same and same.get("slots"):
                fresh.setdefault("before_titles", {})[row["slideKey"]] = same.get("title", "")
            continue
        earlier = found.pop(0)
        style = earlier.get("reading_style", "")
        media = _Media(ws, earlier.get("media"), "carry", style)
        try:
            slide, report = _build(ws, record, fresh, row, n, earlier["slots"], media, _never, _never)
        except Exception:   # 上一版的内容排不进这一版：这一页照常重做
            continue
        fresh["pages"][row["slideKey"]] = _page_record(n, row, earlier["slots"], slide, report, media, style,
                                                       carried_from=earlier.get("page"), words=earlier.get("words") or {})


def _deck_state(ws: Workspace, record: dict) -> dict:
    state = ws.deck()
    if state and state.get("outline_id") == record["outline_id"]:
        return state
    fresh = {"outline_id": record["outline_id"], "sha256": record["sha256"], "theme": record["theme"],
             "deck_key": record["contract"]["logicalDeckId"], "pages": {},
             "exports": list((state or {}).get("exports", []))}   # 版本号整个任务连续
    if state and state.get("pages") and record["status"] == "confirmed":
        _carry_over(ws, record, state, fresh)
        _write(ws.work / f"deck.{state['outline_id'][:8]}.json", state)   # 上一版的逐页记录留底
        fresh["dirty"] = True
        _write(ws.deck_path, fresh)
    return fresh


# 语音页上的拼音本身就是教的内容（变调、对比音节），照写的不动
OWN_PINYIN_PAGES = {"phonetics_focus", "phonetics_contrast"}


def program_pinyin(page_type: str, slots: dict) -> tuple[dict, list[str]]:
    """课件上的拼音由程序按《等级标准》词表注，不用模型自己写的（拼音要规范、
    一个音节一个空格）：有汉字（hanzi / zh）又有 pinyin 的地方，pinyin 换成程序注的。
    读音和原来写的不一样的（不只是空格、大小写），列出来告诉学生。"""
    slots, notes, _used = program_words(page_type, slots, [])
    return slots, notes


def program_words(page_type: str, slots: dict, words: list[dict]) -> tuple[dict, list[str], dict[str, set]]:
    """课件上的生词按这节课的词表来。
    - 拼音：有汉字（hanzi / zh）又有 pinyin 的地方由程序注——正好是词表里的词，用词表里的拼音（老师确认过的读音优先）；
      一句话里出现了词表里的词，那几个字也用词表里的读音；别的按《等级标准》词表注。
    - 英文：生词页、生词总览上的英文释义（gloss）正好是词表里的词、词表里写了英文的，用词表里的。
    改了原来写的（不只是空格、大小写），列出来告诉学生。返回改好的内容、提醒、这一页用了词表里哪些词的哪几样
    （{词的编号: {"hanzi", "pinyin", "english"} 的子集}）——词表后来改了这几样，这一页才算用了旧词。"""
    import pinyin_std
    by_hanzi = {w["hanzi"]: w for w in words if w.get("hanzi")}
    overrides = {h: w["pinyin"] for h, w in by_hanzi.items() if w.get("pinyin")}
    own = page_type in OWN_PINYIN_PAGES
    notes: list[str] = []
    used: dict[str, set] = {}

    def use(text: str, field: str) -> None:
        for hanzi, word in by_hanzi.items():
            if hanzi in text:
                used.setdefault(word["id"], set()).update({"hanzi", field})

    def walk(value):
        if isinstance(value, str):
            use(value, "hanzi")
            return value
        if isinstance(value, list):
            return [walk(v) for v in value]
        if not isinstance(value, dict):
            return value
        out = {k: walk(v) for k, v in value.items()}
        hanzi = next((out[k] for k in ("hanzi", "zh") if isinstance(out.get(k), str) and pinyin_std.HANZI.search(out[k])), "")
        word = by_hanzi.get(hanzi.strip()) if hanzi else None
        if hanzi and "pinyin" in out and not own:
            if word and word.get("pinyin"):
                std, source = pinyin_std.spaced(word["pinyin"], word["hanzi"]), "这节课的词表"
            else:
                std, source = pinyin_std.standard_pinyin(hanzi, overrides)["pinyin"], "《等级标准》词表"
            use(hanzi, "pinyin")
            if str(out["pinyin"] or "").strip() and not pinyin_std.same_reading(str(out["pinyin"]), std):
                notes.append(f"「{hanzi}」的拼音按{source}注成了 {std}（原来写的是 {out['pinyin']}）")
            out["pinyin"] = std
        if word and "gloss" in out and word.get("english"):
            use(hanzi, "english")
            given = str(out["gloss"] or "").strip()
            if given != word["english"]:
                if given:
                    notes.append(f"「{hanzi}」的英文按这节课的词表用了 {word['english']}（原来写的是 {given}）")
                out["gloss"] = word["english"]
        return out
    return walk(slots), notes, used


def _lesson(ws: "Workspace"):
    """这节课的课包（运行目录下的 lesson/，和 ppt/ 并列）。"""
    import lesson_store
    return lesson_store.Lesson(ws.work.parent / "lesson")


def _word_marks(words: list[dict], used: dict[str, set]) -> dict:
    """这一页用了词表里哪些词：每个词记下当时的写法和用到的那几样各改到第几次（词表后来改了才知道这一页旧了）。"""
    import lesson_store
    current = {w["id"]: w for w in words}
    return {wid: {"text": current[wid]["hanzi"], "revs": {f: lesson_store._revs(current[wid]).get(f, 1) for f in sorted(fields)}}
            for wid, fields in used.items() if wid in current}


def _stale_pages(ws: "Workspace", state: dict, rows: list[dict]) -> list[dict]:
    """做好的页里，哪几页用的词在词表里后来改了、删了。只改了拼音、英文的，不给内容重做这一页就换上新的；
    汉字改了、词删了的，这一页要重写（redo）。"""
    import lesson_store
    current = {w["id"]: w for w in _lesson(ws).words()}
    out = []
    for n, row in enumerate(rows, 1):
        page = state["pages"].get(row["slideKey"])
        changed = []
        for wid, mark in ((page or {}).get("words") or {}).items():
            word = current.get(wid)
            if word is None:
                changed.append({"id": wid, "hanzi": mark["text"], "what": "删了"})
                continue
            moved = [lesson_store.FIELD_NAMES[f] for f, rev in mark["revs"].items() if lesson_store._revs(word).get(f, 1) != rev]
            if moved:
                changed.append({"id": wid, "hanzi": mark["text"], "what": "、".join(moved) + "改了",
                                **({"now": word["hanzi"]} if word["hanzi"] != mark["text"] else {})})
        if changed:
            out.append({"page": n, "label": PAGE_TYPE_LABELS.get(row["pageType"]), "words": changed,
                        "redo": any(c["what"] == "删了" or "汉字" in c["what"] for c in changed)})
    return out


def make_page(ws: Workspace, a: dict, *, generate_image=None, generate_tts=None, reason: str = "") -> dict:
    """reason="words"：词表改了，按原来的内容重做这一页（改动记录里写“按新词表更新”）。"""
    try:
        return _make_page(ws, a, generate_image=generate_image, generate_tts=generate_tts, reason=reason)
    except PptToolError as exc:
        page = a.get("page")
        rows = ((ws.outline() or {}).get("contract") or {}).get("slides") or []
        row = rows[page - 1] if isinstance(page, int) and 1 <= page <= len(rows) else {}
        _log(ws, kind="page", ok=False, page=page, label=PAGE_TYPE_LABELS.get(row.get("pageType"), ""),
             title=row.get("title", ""), reason=exc.plain, rule=exc.rule)
        raise


def _media_note(kind: str, total: int, filled: int, reused: int) -> str:
    if not total:
        return ""
    what = "配图" if kind == "image" else "朗读"
    if reused >= total:
        return f"{what}沿用原来的"
    if filled >= total:
        return f"{what}是新配的" if not reused else f"{what}部分沿用、部分新配"
    return f"{what}没配上" if not filled else f"{what}配上 {filled}/{total}"


def _make_page(ws: Workspace, a: dict, *, generate_image=None, generate_tts=None, reason: str = "") -> dict:
    record = _confirmed(ws)
    contract = record["contract"]
    rows = contract["slides"]
    try:
        page = int(a.get("page"))
    except (TypeError, ValueError):
        raise PptToolError("page 要写页码（从 1 开始）。") from None
    if not 1 <= page <= len(rows):
        raise PptToolError(f"这份大纲只有 {len(rows)} 页。")
    row = rows[page - 1]
    page_type = row["pageType"]
    state = _deck_state(ws, record)
    earlier = state["pages"].get(row["slideKey"]) or {}
    slots = a.get("slots")
    keep_content = not slots and bool(earlier.get("slots"))   # 不给内容：沿用这一页现有的，只补图和朗读
    if keep_content:
        slots = earlier["slots"]
    if not isinstance(slots, dict) or not slots:
        raise PptToolError("slots 要按这一页的页型填内容（用 ppt_catalog 看每种页型要填哪些）。")
    if len(json.dumps(slots, ensure_ascii=False)) > MAX_SLOTS_CHARS:
        raise PptToolError("这一页内容太多了，一页只放这一页的内容。")
    reading_style = str(a.get("reading_style") if a.get("reading_style") is not None
                        else (earlier.get("reading_style", "") if keep_content else "")).strip()[:MAX_READING_STYLE]
    slots = blueprint._normalize_slots(page_type, slots)
    slots = blueprint._apply_frozen_image_policy(page_type, row, slots)
    words = _lesson(ws).words()
    slots, pinyin_notes, used = program_words(page_type, slots, words)
    notes = pinyin_notes + _check_page(page, page_type, row, slots, record, state)
    if a.get("reading_style"):
        from pptkit.audio_agent import supports_instructions
        if not supports_instructions(os.environ.get("QWEN_TTS_MODEL", "")):
            notes.append(f"朗读要求“{reading_style}”没用上：现在的配音模型不认朗读要求，按默认读法读")
    mode = "fill" if keep_content and not a.get("redo_media") else "same"
    previous_media = None if a.get("redo_media") else earlier.get("media")
    image_file = _task_image(ws, a.get("image_file"))
    if image_file:   # 用任务文件夹里现成的图（比如简单任务做的“素材”），这一页的图就换成它
        previous_media = dict(previous_media or {}, image=[])
        generate_image = _file_image(ws, image_file)
    media = _Media(ws, previous_media, mode, reading_style)
    slide, report = _build(ws, record, state, row, page, slots, media,
                           generate_image or media_filler._default_image_generator(ws.media_dir),
                           generate_tts or media_filler._default_tts_generator(ws.media_dir, reading_style))
    if image_file and not report.images_total:
        raise PptToolError(f"第 {page} 页（{PAGE_TYPE_LABELS.get(page_type)}）没有放图的位置：大纲里这一页没要配图，"
                           "要放图就改大纲，把这一页设成要配图（情境导入、生词精讲、视觉任务能放图）。",
                           plain="这一页没有放图的位置", rule="大纲里这一页没要配图")
    unseen = _unseen_changes(earlier.get("slots"), slots, slide)
    if unseen:
        names = "、".join(f"“{_slot_label(k)}”" for k in unseen)
        raise PptToolError(f"第 {page} 页（{PAGE_TYPE_LABELS.get(page_type)}）的页面上不显示{names}，写了也看不见，这一页没改。"
                           "要让学生在页面上看到这句话，换一种有这一栏的页型（改大纲），或者把它写进这一页会显示的栏里。",
                           plain=f"这种页型不显示{names}", rule="改的字必须真的出现在页面上")
    title = str(row.get("title") or "").strip()
    title_hidden = bool(title) and re.sub(r"\s+", "", title) not in _screen_text(slide)
    before_title = earlier.get("title", title) if earlier else state.get("before_titles", {}).get(row["slideKey"], title)
    if before_title != title and title_hidden:
        # 改不动页面上的字时，智能体会去改大纲里这一页的标题，确认、重做后照样说“标题现在是‘今天的生词’”，页面没变
        notes.append(f"大纲里这一页的标题改成了“{title}”，但{PAGE_TYPE_LABELS.get(page_type)}页的页面上不显示标题"
                     "（顶上只有栏目条），学生看不到这句话。要让学生看到，得换一种有标题栏的页型。")
    changes = _changes(earlier.get("slots"), slots) if earlier else []
    if earlier and reading_style != earlier.get("reading_style", ""):
        changes.append({"where": "朗读要求", "before": earlier.get("reading_style", ""), "after": reading_style})
    extra = {"previous_slide": _slim_slide(ws, earlier["slide"]), "previous_at": earlier.get("updated_at")} if earlier else {}
    state["pages"][row["slideKey"]] = _page_record(page, row, slots, slide, report, media, reading_style,
                                                   notes=notes, words=_word_marks(words, used), **extra)
    state["dirty"] = True
    _write(ws.deck_path, state)
    media_notes = [n for n in (_media_note("image", report.images_total, report.images_filled, media.reused_by["image"]),
                               _media_note("tts", report.audios_total, report.audios_filled, media.reused_by["tts"])) if n]
    _log(ws, kind="page", ok=True, page=page, label=PAGE_TYPE_LABELS.get(page_type), title=row.get("title", ""),
         action=("words" if reason == "words" else "media" if keep_content else "redo") if earlier else "new",
         changes=changes, media=media_notes,
         warnings=notes + [w for w in report.warnings if "沿用" not in w][:4])
    done = len(state["pages"])
    return {"page": page, "page_type": page_type, "label": PAGE_TYPE_LABELS.get(page_type), "title": row.get("title"),
            "status": "done", "images": f"{report.images_filled}/{report.images_total}",
            "audio": f"{report.audios_filled}/{report.audios_total}", "warnings": notes + list(report.warnings),
            **({"title_on_page": False} if title_hidden else {}),
            **({"changed": [f"{c['where']}：{c['before'] or '（空）'} → {c['after'] or '（删掉）'}" for c in changes]}
               if earlier else {}),
            **({"reused_media": media.reused} if media.reused else {}),
            "progress": f"已做 {done}/{len(rows)} 页", "remaining": _remaining(rows, state)}


def _slim_slide(ws: Workspace, slide: dict) -> dict:
    """改前的页面留一份做对照：图片、音频换成文件引用（store:文件名），不重复存大段数据。"""
    slim = json.loads(json.dumps(slide))
    for e in ((slim.get("content") or {}).get("canvas") or {}).get("elements", []):
        src = e.get("src")
        if isinstance(src, str) and src.startswith("data:"):
            stored = _store_media(ws, src)
            e["src"] = f"store:{stored['file']}" if stored else ""
    return slim


def page_preview(ws: Workspace, page: int, which: str = "current") -> dict:
    """网页上看某一页（改后或改前）：返回页面数据；音频去掉，图片还原成数据。"""
    record = ws.outline()
    state = ws.deck() or {}
    rows = ((record or {}).get("contract") or {}).get("slides") or []
    if not 1 <= page <= len(rows):
        raise PptToolError("没有这一页。")
    item = (state.get("pages") or {}).get(rows[page - 1]["slideKey"]) if state.get("outline_id") == (record or {}).get("outline_id") else None
    if not item:
        raise PptToolError("这一页还没做。")
    slide = item.get("previous_slide") if which == "previous" else item.get("slide")
    if not slide:
        raise PptToolError("这一页没有改前的版本。")
    slide = json.loads(json.dumps(slide))
    by_ext = {v: k for k, v in MIME_EXT.items()}
    for e in ((slide.get("content") or {}).get("canvas") or {}).get("elements", []):
        src = e.get("src")
        if e.get("type") == "audio":
            e["src"] = ""
        elif isinstance(src, str) and src.startswith("store:"):
            name = src[6:]
            e["src"] = _load_media(ws, {"file": name, "mime": by_ext.get(Path(name).suffix, "image/png")})
    return {"page": page, "which": which, "slide": slide, "at": item.get("previous_at") if which == "previous" else item.get("updated_at")}


IMAGE_SUFFIXES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}


_IMAGE_MAGIC = ((b"\x89PNG\r\n\x1a\n", ".png"), (b"\xff\xd8\xff", ".jpg"), (b"RIFF", ".webp"))


def _uploaded_image(ws: Workspace, path: Path) -> Path | None:
    """老师在对话里上传的图：dsh 存在附件库（按内容哈希命名、没有扩展名）。是图就拷进这节课的“素材”（同一张图只拷一次），
    之后跟素材里的图一样用，课包里也看得到。不这样做的话：智能体看得到附件的路径，课件工具却只认任务文件夹，老师传的图放不进课件。"""
    store = os.environ.get("BEIKE_ATTACHMENTS")
    if not store or not path.is_file():
        return None
    store_root = Path(store).resolve()
    if store_root not in path.parents:
        return None
    with path.open("rb") as handle:
        head = handle.read(16)
    suffix = next((ext for magic, ext in _IMAGE_MAGIC if head.startswith(magic) and (ext != ".webp" or head[8:12] == b"WEBP")), None)
    if not suffix:
        raise PptToolError("上传的这个文件不是 png、jpg、webp 图片，放不进课件。")
    target = ws.folder.resolve() / "素材" / f"上传图片_{path.name[:10]}{suffix}"
    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(path.read_bytes())
    return target


def _task_image(ws: Workspace, name) -> Path | None:
    """任务文件夹里的一张图（相对路径，如“素材/图片_苹果.png”），或老师上传到对话里的图（附件路径）；别处的、不是图的都不收。"""
    if not name:
        return None
    if not ws.folder:
        raise PptToolError("服务端没有绑定任务文件夹，找不到这张图。")
    root = ws.folder.resolve()
    path = (root / str(name)).resolve()
    uploaded = _uploaded_image(ws, path)
    if uploaded:
        return uploaded
    if root not in path.parents or not path.is_file():
        raise PptToolError(f"任务文件夹里没有这张图：{name}（写相对路径，如“素材/图片_苹果.png”）。")
    if path.suffix.lower() not in IMAGE_SUFFIXES:
        raise PptToolError("只能用 png、jpg、webp 图片。")
    return path


def _file_image(ws: Workspace, path: Path):
    uri = f"data:{IMAGE_SUFFIXES[path.suffix.lower()]};base64," + base64.b64encode(path.read_bytes()).decode("ascii")
    rel = str(path.relative_to(ws.folder.resolve()))

    def generate(_prompt, _ratio):
        return uri, "task_folder", "现成的图", f"用了任务文件夹里的图：{rel}", {"source": "task-folder", "file": rel}
    return generate


def _remaining(rows: list[dict], state: dict) -> list[int]:
    return [i for i, r in enumerate(rows, 1) if r["slideKey"] not in state["pages"]]


# ── 导出 ──────────────────────────────────────────────────────
def _file_name(title: str, version: int) -> str:
    safe = re.sub(r'[\\/:*?"<>|\s]+', "", title)[:40] or "课件"
    return f"课件_{safe}_第{version}版.pptx"


def _next_version(ws: Workspace, state: dict) -> int:
    """整个任务连续编号：记录里的、文件夹里已有的都算上。"""
    used = [int(e.get("version") or 0) for e in state.get("exports", [])]
    folder = ws.folder / "PPT" if ws.folder else None
    if folder and folder.is_dir():
        used += [int(m.group(1)) for f in folder.glob("课件_*.pptx") if (m := re.search(r"_第(\d+)版\.pptx$", f.name))]
    return max(used, default=0) + 1


def export_deck(ws: Workspace) -> dict:
    record = _confirmed(ws)
    contract = record["contract"]
    rows = contract["slides"]
    state = _deck_state(ws, record)
    done = [state["pages"][r["slideKey"]] for r in rows if r["slideKey"] in state["pages"]]
    if not done:
        raise PptToolError("一页都还没做，先用 ppt_page 逐页做。")
    if not ws.folder:
        raise PptToolError("服务端没有绑定任务文件夹，导不出来。")
    slides = [p["slide"] for p in done]
    missing = _remaining(rows, state)
    generation = None
    if missing:
        generation = {"status": "partial", "plannedPages": len(rows), "completedPages": len(done),
                      "visiblePages": len(done), "failedSlideKey": rows[missing[0] - 1]["slideKey"],
                      "reason": f"还有第 {'、'.join(map(str, missing[:10]))} 页没做", "inFlightStage": None}
    deck = assemble_deck(contract, record["theme"], slides, generation=generation)
    out_dir = ws.folder / "PPT"
    out_dir.mkdir(parents=True, exist_ok=True)
    version = _next_version(ws, state)
    while (out_dir / _file_name(contract.get("title") or "课件", version)).exists():
        version += 1
    result = export_and_accept(deck, out_dir / _file_name(contract.get("title") or "课件", version))
    if not result["accepted"]:
        issues = [i.get("message") for i in result["report"].get("runtimeDownload", {}).get("issues", [])][:3]
        _log(ws, kind="export", ok=False, reason="导出的文件没通过交付检查：" + "；".join(filter(None, issues)), rule="导出前检查")
        raise PptToolError("PPTX 导出了但没过交付验收：" + "；".join(filter(None, issues)))
    path = Path(result["path"])
    warnings = list(result["warnings"]) + [w for p in done for w in p.get("warnings", [])]
    if missing:
        warnings.insert(0, f"未完成稿：计划 {len(rows)} 页，已完成并交付 {len(done)} 页；第 {'、'.join(map(str, missing[:10]))} 页还没做。")
    state["exports"].append({"version": version, "file": path.name, "pages": len(done), "complete": not missing,
                             "outline_version": record.get("version"), "at": _now()})
    state["dirty"] = False
    _write(ws.deck_path, state)
    _record_in_lesson(ws, state, contract, done, str(path.relative_to(ws.folder)), version)
    _log(ws, kind="export", ok=True, version=version, file=path.name, pages=len(done), complete=not missing)
    return {"path": str(path.relative_to(ws.folder)), "name": path.name, "version": version, "pages": len(done),
            "planned": len(rows), "status": "complete" if not missing else "partial", "warnings": warnings}


def _record_in_lesson(ws: Workspace, state: dict, contract: dict, done: list[dict], rel_path: str, version: int) -> None:
    """导出的课件记进这节课的课包（和词卡、练习一样）：用了哪些词的哪几样。词表后来改了，
    网页“本课词表”和助理看课包时都会列出这份课件受影响（改了某个词，课件这边要收到提示）。"""
    fields: dict[str, set] = {}
    for page in done:
        for wid, mark in (page.get("words") or {}).items():
            fields.setdefault(wid, set()).update(mark["revs"])
    _lesson(ws).record(f"课件:{state['deck_key']}", "课件", contract.get("title") or "课件", [rel_path], list(fields),
                       {"outline_id": state.get("outline_id"), "version": version},
                       fields={wid: tuple(sorted(f)) for wid, f in fields.items()})


def refresh_words(ws: Workspace, *, generate_image=None, generate_tts=None) -> dict:
    """词表改了以后：只改了拼音、英文的那几页，按原来的内容重做（拼音、英文按新词表换上，文字、图和朗读不动）；
    导出过就再导出一版。汉字改了、词删了的页程序换不了，列出来交给老师或助理重写。网页“按新词表更新”和小工具用。"""
    record = _confirmed(ws)
    rows = record["contract"]["slides"]
    state = _deck_state(ws, record)
    stale = _stale_pages(ws, state, rows)
    updated, rewrite = [], []
    for item in stale:
        if item["redo"]:
            rewrite.append(item)
            continue
        make_page(ws, {"page": item["page"]}, generate_image=generate_image, generate_tts=generate_tts, reason="words")
        updated.append(item)
    state = ws.deck() or state
    exported = export_deck(ws) if updated and state.get("exports") else None
    if exported and ws.folder:
        exported["abs_path"] = str(ws.folder / exported["path"])
    return {"updated": updated, "rewrite": rewrite, "export": exported}


def fill_media(ws: Workspace, *, generate_image=None, generate_tts=None) -> dict:
    """给做好的页补上缺的配图和朗读（内容、已有的图不动），补到了就导出新一版。网页上“补上缺的图和朗读”按钮用。"""
    record = _confirmed(ws)
    rows = record["contract"]["slides"]
    state = _deck_state(ws, record)
    filled, still = [], []
    for n, row in enumerate(rows, 1):
        page = state["pages"].get(row["slideKey"])
        if not page:
            continue
        lack = _missing_media(page["slide"])
        if not (lack["image"] or lack["audio"]):
            continue
        out = make_page(ws, {"page": n}, generate_image=generate_image, generate_tts=generate_tts)
        state = ws.deck()
        after = _missing_media(state["pages"][row["slideKey"]]["slide"])
        (still if (after["image"] or after["audio"]) else filled).append(
            {"page": n, "label": out.get("label"), "images": out.get("images"), "audio": out.get("audio"),
             "warnings": [w for w in out.get("warnings", []) if "未完成" in w][:2]})
    exported = export_deck(ws) if filled else None
    if exported and ws.folder:
        exported["abs_path"] = str(ws.folder / exported["path"])
    return {"filled": filled, "still_missing": still, "export": exported}


def _missing_list(state: dict, rows: list[dict]) -> list[dict]:
    out = []
    for n, row in enumerate(rows, 1):
        page = state["pages"].get(row["slideKey"])
        lack = _missing_media(page["slide"]) if page else {"image": 0, "audio": 0}
        if lack["image"] or lack["audio"]:
            out.append({"page": n, "label": PAGE_TYPE_LABELS.get(row["pageType"]), **lack})
    return out


def status(ws: Workspace) -> dict:
    record = ws.outline()
    if not record:
        return {"outline": None, "note": "还没有大纲。"}
    rows = record["contract"]["slides"]
    if record["status"] == "confirmed":
        state = _deck_state(ws, record)
        view = _outline_view(record)
    else:   # 草稿：看一看确认后哪些页能沿用
        state = {"pages": {}, "exports": (ws.deck() or {}).get("exports", [])}
        view = _outline_view(record, kept=_kept_pages(ws.deck(), rows))
    return {"outline": view, "done": sorted(p["page"] for p in state["pages"].values()),
            "missing_media": _missing_list(state, rows),
            "carried": sorted(p["page"] for p in state["pages"].values() if p.get("carried_from")),
            "remaining": _remaining(rows, state), "exports": state.get("exports", []),
            "changed_since_export": bool(state.get("dirty")),
            # 词表改过：哪几页用的还是旧词（只改了拼音、英文的，不给 slots 重做这一页就换上新的；redo 的要重写）
            "words_changed": _stale_pages(ws, state, rows) if record["status"] == "confirmed" else []}


# ── 网页插件确认大纲用的命令行入口 ────────────────────────────────
def _workspace_from_env() -> Workspace:
    owner, task = os.environ.get("BEIKE_OWNER_ID", ""), os.environ.get("BEIKE_TASK_ID", "")
    valid = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
    if not valid.fullmatch(owner) or not valid.fullmatch(task):
        raise PptToolError("服务端没有绑定教师和任务。")
    root = Path(os.environ.get("BEIKE_TASK_ROOT", "")).resolve()
    folder = os.environ.get("BEIKE_TASK_DIR")
    return Workspace(root / owner / task / "ppt", Path(folder) if folder else None, task)


def main(argv: list[str]) -> int:
    apply_media_profile()
    try:
        if len(argv) == 4 and argv[1] == "confirm" and re.fullmatch(r"[0-9a-f]{32}", argv[2]) and re.fullmatch(r"[0-9a-f]{64}", argv[3]):
            out = {"ok": True, **confirm_outline(_workspace_from_env(), argv[2], argv[3])}
        elif len(argv) == 2 and argv[1] == "status":
            out = {"ok": True, **status(_workspace_from_env())}
        elif len(argv) == 2 and argv[1] == "fill":
            out = {"ok": True, **fill_media(_workspace_from_env())}
        elif len(argv) == 2 and argv[1] == "words":
            out = {"ok": True, **refresh_words(_workspace_from_env())}
        elif len(argv) == 3 and argv[1] == "activity" and argv[2].isdigit():
            out = {"ok": True, **activity(_workspace_from_env(), int(argv[2]))}
        elif len(argv) == 4 and argv[1] == "page" and argv[2].isdigit() and argv[3] in ("current", "previous"):
            out = {"ok": True, **page_preview(_workspace_from_env(), int(argv[2]), argv[3])}
        else:
            out = {"ok": False, "error": "用法：ppt_tools.py confirm <outline_id> <sha256> | status | fill | words | activity <毫秒> | page <页码> current|previous"}
    except PptToolError as exc:
        out = {"ok": False, "error": str(exc)}
    sys.stdout.write(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
