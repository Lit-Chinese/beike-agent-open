"""模板课件逐页事务管线：做一页、验一页、存一页。

这是“逐页事务”这条不可动摇原则的兑现层：

    冻结大纲与页数
    → 第K页：填槽(LLM) → 模板排版 → 校验 → 配图配音 → 写检查点
    → 中途失败/教师停止：已完成页组成"未完成稿"照常交付
    → 后续同一合同续做：从失败页继续，已成功页零重做

状态语义：
- generating   生成中（检查点持续落盘，尚未交付）
- partial      部分完成：交付已完成页，明确标注 完成 X/Y
- complete     全部页面完成并通过质检硬闸
- stopped      教师停止：停止前完成的页保留为未完成稿，
               不得记成教师认可的正式成品（deck.degraded=True）

检查点按 (逻辑deckId + 合同SHA) 定位；合同变了就是新任务，旧检查点
不复用也不误伤。检查点里存的是"槽位 + 已填媒体的完整页面场景"，
续做时直接复用，既不重排也不重新花模型和媒体的钱。
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from pptkit import ppt_blueprint_agent, ppt_media_filler
from pptkit.ppt_outline_contract import validate_outline_contract
from pptkit.ppt_template_engine import assemble_deck, build_slide, select_theme

ProgressHook = Callable[[dict[str, Any]], None]


@dataclass
class PipelineResult:
    deck: dict[str, Any]
    status: str  # complete | partial | stopped
    planned_pages: int
    completed_pages: int
    resumed_pages: int
    failure_reason: str = ""
    warnings: list[str] = field(default_factory=list)
    media_catalog: list[dict[str, Any]] = field(default_factory=list)
    quality: dict[str, Any] = field(default_factory=dict)
    theme: dict[str, str] = field(default_factory=dict)
    checkpoint_path: str = ""


class PipelineError(RuntimeError):
    """一页都没有完成时的教师可读错误（不产生任何版本）。"""


_RESUME_GENERATION_RE = re.compile(
    r"^\s*(?:请|麻烦)?\s*"
    r"(?:(?:从|自)\s*第\s*[0-9零〇一二两三四五六七八九十百]+\s*页\s*)?"
    r"(?:继续|接着|续做)"
    r"(?:\s*(?:生成|制作|做完|做|完成|往下做|下去))?"
    r"(?:\s*(?:剩下|余下|后面|未完成)(?:的)?"
    r"\s*(?:[0-9零〇一二两三四五六七八九十百]+\s*页|页面|部分)?)?"
    r"\s*(?:吧|哈|即可|就行)?[。！!\s]*$"
)


def is_resume_generation_instruction(instruction: str) -> bool:
    """只识别明确要求续做当前生成任务的短指令，不吞掉普通修改或否定句。"""

    text = re.sub(
        r"^\s*@(?:PPT|ppt|课件)(?:智能体)?\s*",
        "",
        str(instruction or ""),
    )
    return bool(_RESUME_GENERATION_RE.fullmatch(text))


_SLOT_TEACHER_LABELS = {
    "vocabBody": "生词", "words": "生词", "hanzi": "生词", "pinyin": "拼音",
    "lines": "例句", "sentences": "例句", "dialog": "对话", "dialogue": "对话",
    "title": "标题", "titleEn": "标题", "subtitle": "副标题",
    "imagePrompt": "配图", "image": "配图", "body": "正文", "items": "条目",
}
_SLOT_ERROR_RE = re.compile(
    r"缺少必填槽位字段\s*['\"]?([A-Za-z][A-Za-z0-9_]*)['\"]?"
)
_QUOTED_FIELD_RE = re.compile(r"['\"][A-Za-z][A-Za-z0-9_]{2,}['\"]")


def _teacher_failure_reason(reason: str) -> str:
    """槽位名是给模型的修复指令，不是给教师的。

    'vocabBody' 这类内部字段名直接进作品卡，和 JSON 指针同族——
    教师不该被要求"按槽位说明书补字段"。内部
    checkpoint/日志保留原文，教师侧翻成栏目名。
    """

    text = str(reason or "")
    match = _SLOT_ERROR_RE.search(text)
    if match:
        label = _SLOT_TEACHER_LABELS.get(match.group(1), "页面")
        return f"{label}内容没有生成完整"
    text = text.replace("，请按槽位说明书补齐该字段", "")
    text = text.replace("请按槽位说明书补齐该字段", "")
    text = _QUOTED_FIELD_RE.sub("相应", text)
    return text.replace("槽位", "内容").strip("，。 ")


_AUDIO_PAGE_TYPES = frozenset(
    {
        "vocab_word",
        "vocab_example",
        "phonetics_focus",
        "phonetics_contrast",
        "text_dialogue",
        "text_reading",
    }
)
_AUDIO_TITLE_LABELS = ("生词：", "生词:", "语音：", "语音:", "课文：", "课文:")
_CJK = re.compile(r"[㐀-鿿]")


def _fallback_audio_speech(row: Mapping[str, Any], page_type: str) -> str:
    """兜底页要朗读什么——只从冻结大纲里取，不臆造。

    只有教学上本来就带朗读的页型才保留小喇叭；标题里的“生词：”一类
    前缀是版式标签，不该被念出来。取不到可靠中文就返回空字符串，
    宁可这一页没有朗读，也不合成一段莫名其妙的语音。
    """

    if str(page_type) not in _AUDIO_PAGE_TYPES:
        return ""
    title = str(row.get("title") or "").strip()
    for label in _AUDIO_TITLE_LABELS:
        if title.startswith(label):
            title = title[len(label):].strip()
            break
    candidate = title or str(row.get("contentBrief") or "").strip()
    candidate = candidate.split("\n")[0].strip()[:60]
    return candidate if _CJK.search(candidate) else ""


def _generic_fallback_slide(
    *,
    contract: Mapping[str, Any],
    logical_deck_id: str,
    theme_id: str,
    row: Mapping[str, Any],
    order: int,
    lesson_label: str,
    materials_text: str,
    model_call: ppt_blueprint_agent.ModelCall | None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """模型槽位不完整时仍为本页生成可视化通用版式。

    PPT 内容/模板判断不得充当发布门。与其跳过坏页
    （造成计划页数缩水）或在此中断整套生成，这里用冻结大纲中已经存在
    的标题、教学目的和内容提要生成一张真实可导出的通用页。原 pageType
    和是否使用回退会留在结构化 JSON 中，后续教师仍可点名重做该页。
    """

    title = str(row.get("title") or f"第 {order} 页").strip()
    purpose = str(row.get("teachingPurpose") or "").strip()
    brief = str(row.get("contentBrief") or "").strip()
    notes = str(row.get("teacherNotes") or row.get("notes") or "").strip()
    lines = [value for value in (purpose, brief, notes) if value]
    body = "\n".join(lines) or "本页内容可根据课堂反馈继续调整"
    deterministic_slots = {
        "title": title,
        "subtitle": purpose,
        "body": body,
        "keyPoints": [],
        "prompt": "请结合本页内容完成一次课堂表达。",
    }
    requested_page_type = str(
        row.get("requestedPageType") or row.get("pageType") or ""
    )
    fallback_page = {
        **dict(row),
        "requestedPageType": requested_page_type,
        "pageType": "dynamic",
        "needsImage": False,
        "imageTeachingPurpose": "",
        "imageCriticality": "none",
        # 降级只降版式，不降教学功能。生词、语音、课文这几类页型的朗读
        # 是本页的教学内容而不是装饰；朗读文本来自冻结大纲，与模型这次
        # 有没有填对槽位无关。过去掉进兜底的页会连小喇叭一起丢掉，教师
        # 只收到一句“已用通用可视版式保留该页”，完全不知道朗读也没了。
        "fallbackAudioSpeech": _fallback_audio_speech(row, requested_page_type),
        # 不把原模板的不完整槽位带进动态页。先让 PPT 专业模型按当前
        # 主题与教学目的现场生成动态页内容；模型不可用时才落到下面的
        # 确定性最小内容，确保生成链不会再次被模型失败拦住。
        "screenContent": {},
    }
    fallback_mode = "llm"
    try:
        slots = ppt_blueprint_agent.fill_page_slots(
            contract=dict(contract),
            slide_row=fallback_page,
            materials_text=materials_text,
            theme_id=theme_id,
            deck_key=logical_deck_id,
            order=order,
            model_call=model_call,
        )
    except Exception:
        slots = deterministic_slots
        fallback_mode = "deterministic"
    fallback_page["screenContent"] = slots
    slide = build_slide(
        logical_deck_id,
        theme_id,
        fallback_page,
        order=order,
        lesson_label=lesson_label,
    )
    template = slide["content"]["template"]
    template["fallbackUsed"] = True
    template["fallbackMode"] = fallback_mode
    template["requestedTemplateId"] = str(
        row.get("requestedPageType") or row.get("pageType") or ""
    )
    return slots, slide


def _emergency_inflight_slide(
    *,
    logical_deck_id: str,
    theme_id: str,
    row: Mapping[str, Any],
    order: int,
    slots: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """不依赖模板排版器的最小可编辑临时页。

    只有模板构造本身已经异常时才使用。它不是完成页，续做仍以
    ``inFlightPage`` 为准；但教师可以立即看到、下载当时已有内容。
    """

    page_key = str(row.get("slideKey") or f"page-{order}")
    # PPTX 导出器只接受 ``sld_<uuid>`` / ``elm_<uuid>``。临时页也必须
    # 遵守同一真实场景合同，不能因为是“半张”就只在 HTML 中可见。
    slide_id = f"sld_{uuid.uuid5(uuid.NAMESPACE_URL, f'{logical_deck_id}|{page_key}|inflight')}"
    slot_values = dict(slots or {})
    title = str(
        slot_values.get("title")
        or slot_values.get("hanzi")
        or row.get("title")
        or f"第 {order} 页"
    )
    body_values = [
        str(slot_values.get(key) or "").strip()
        for key in ("subtitle", "body", "meaning", "gloss", "instruction")
    ]
    body = next(
        (value for value in body_values if value),
        str(row.get("contentBrief") or row.get("teachingPurpose") or "本页生成未完成"),
    )

    def text_element(
        key: str,
        content: str,
        *,
        top: float,
        height: float,
        size: float,
        color: str,
        weight: int = 400,
    ) -> dict[str, Any]:
        safe_text = (
            str(content)
            .replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
        )
        return {
            "id": f"elm_{uuid.uuid5(uuid.NAMESPACE_URL, f'{slide_id}|{key}')}",
            "type": "text",
            "left": 70,
            "top": top,
            "width": 860,
            "height": height,
            "rotate": 0,
            "content": (
                f'<p style="font-size:{size}pt;font-weight:{weight};'
                f'text-align:left;color:{color}">{safe_text}</p>'
            ),
            "fontSizePt": size,
            "defaultFontName": "Microsoft YaHei",
            "defaultColor": color,
            "semanticRole": key,
            "templateSlot": f"emergency.{key}",
            "name": f"emergency.{key}",
        }

    elements = [
        {
            "id": f"elm_{uuid.uuid5(uuid.NAMESPACE_URL, f'{slide_id}|background')}",
            "type": "shape",
            "left": 0,
            "top": 0,
            "width": 1000,
            "height": 562.5,
            "rotate": 0,
            "path": "M 0 0 L 1 0 L 1 1 L 0 1 Z",
            "viewBox": [1, 1],
            "fill": "#F6F4EE",
            "radius": 0,
            "outline": {"style": "none"},
            "fixedRatio": False,
            "semanticRole": "decoration",
            "templateSlot": "emergency.background",
            "name": "emergency.background",
        },
        text_element(
            "slide.title",
            title,
            top=86,
            height=72,
            size=42,
            color="#2A2E33",
            weight=700,
        ),
        text_element(
            "content.body",
            body,
            top=190,
            height=230,
            size=27,
            color="#3F4A55",
        ),
        text_element(
            "content.instruction",
            "本页仍在生成，可继续完成",
            top=485,
            height=35,
            size=18,
            color="#9A6A2F",
        ),
    ]
    semantic_map: dict[str, list[str]] = {}
    for element in elements:
        semantic_map.setdefault(
            str(element["semanticRole"]),
            [],
        ).append(str(element["id"]))
    return {
        "id": slide_id,
        "order": order,
        "title": title,
        "outline": {
            "id": f"{slide_id}_outline",
            "type": "slide",
            "title": title,
            "description": "本页在生成中断时外化，继续生成后会被完成页替换。",
            "keyPoints": [],
            "order": order,
        },
        "content": {
            "type": "slide",
            "schemaVersion": 1,
            "template": {
                "id": "dynamic",
                "theme": theme_id,
                "module": "activity",
                "audioSlots": [],
                "imageRequirement": {
                    "required": False,
                    "slot": "",
                    "teachingPurpose": "",
                    "criticality": "none",
                    "status": "not_requested",
                },
                "layoutWarnings": [],
                "fallbackUsed": True,
                "fallbackMode": "inflight_emergency_snapshot",
                "requestedTemplateId": str(row.get("pageType") or ""),
            },
            "canvas": {
                "id": f"tpl-emergency-{logical_deck_id}-{page_key}",
                "viewportSize": 1000.0,
                "viewportRatio": 16 / 9,
                "theme": {
                    "backgroundColor": "#F6F4EE",
                    "themeColors": ["#4F7D6B", "#3F5C77", "#C08442", "#A34E58"],
                    "fontColor": "#2A2E33",
                    "fontName": "Microsoft YaHei",
                },
                "background": {"type": "solid", "color": "#F6F4EE"},
                "animations": [],
                "turningMode": "fade",
                "type": "content",
                "script": "",
                "elements": elements,
                "semanticMap": {"byRole": semantic_map},
            },
        },
    }


def _atomic_write_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        "w", dir=path.parent, suffix=".tmp", delete=False, encoding="utf-8"
    ) as handle:
        json.dump(value, handle, ensure_ascii=False)
        temp_name = handle.name
    os.replace(temp_name, path)


def checkpoint_path_for(checkpoint_dir: str | Path, logical_deck_id: str) -> Path:
    safe = "".join(ch for ch in str(logical_deck_id) if ch.isalnum() or ch in "-_")[:80]
    return Path(checkpoint_dir) / f"template-checkpoint-{safe or 'deck'}.json"


def partial_snapshot_path_for(
    checkpoint_dir: str | Path,
    logical_deck_id: str,
) -> Path:
    """可直接外化为预览/PPTX的最新未完成 deck JSON。

    checkpoint 保存恢复所需的页内阶段；snapshot 保存教师能拿到的 deck。
    二者分开，避免把内部恢复字段暴露成作品正文。
    """

    safe = "".join(
        ch for ch in str(logical_deck_id) if ch.isalnum() or ch in "-_"
    )[:80]
    return Path(checkpoint_dir) / f"template-partial-{safe or 'deck'}.deck.json"


def _partial_generation(
    *,
    rows: list[dict[str, Any]],
    completed_pages: int,
    status: str = "partial",
    reason: str = "",
    current_page: Mapping[str, Any] | None = None,
    visible_pages: int | None = None,
) -> dict[str, Any]:
    planned = len(rows)
    return {
        "status": status,
        "plannedPages": planned,
        "completedPages": completed_pages,
        "visiblePages": (
            int(visible_pages)
            if visible_pages is not None
            else completed_pages
        ),
        "failedSlideKey": (
            str(rows[completed_pages]["slideKey"])
            if completed_pages < planned
            else ""
        ),
        "reason": _teacher_failure_reason(reason) or str(reason or ""),
        "inFlightStage": str((current_page or {}).get("stage") or ""),
    }


def _write_external_partial_snapshot(
    *,
    checkpoint_dir: str | Path,
    logical_deck_id: str,
    contract: dict[str, Any],
    theme: dict[str, str],
    pages: list[dict[str, Any]],
    warnings: list[str],
    status: str = "partial",
    reason: str = "",
    current_page: Mapping[str, Any] | None = None,
    completed_pages: int | None = None,
) -> str:
    """每完成一页就写一份可立即渲染、导出的未完成 deck。"""

    if not pages:
        return ""
    rows = list(contract["slides"])
    generation = _partial_generation(
        rows=rows,
        completed_pages=(
            int(completed_pages)
            if completed_pages is not None
            else len(pages)
        ),
        status=status,
        reason=reason,
        current_page=current_page,
        visible_pages=len(pages),
    )
    deck = assemble_deck(
        contract,
        theme,
        [dict(page["slide"]) for page in pages],
        generation=generation,
    )
    deck["media"] = [
        dict(item)
        for page in pages
        for item in page.get("mediaCatalog") or []
        if isinstance(item, Mapping)
    ]
    deck["warnings"] = list(warnings)
    path = partial_snapshot_path_for(checkpoint_dir, logical_deck_id)
    _atomic_write_json(
        path,
        {
            "schemaVersion": "beike-ppt-partial-snapshot/1.0",
            "logicalDeckId": logical_deck_id,
            "contractSha256": str(contract.get("contractSha256") or ""),
            "deck": deck,
        },
    )
    return str(path)


def load_checkpoint(
    checkpoint_dir: str | Path, logical_deck_id: str
) -> dict[str, Any] | None:
    path = checkpoint_path_for(checkpoint_dir, logical_deck_id)
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeError):
        return None
    return value if isinstance(value, dict) else None


def clear_checkpoint(checkpoint_dir: str | Path, logical_deck_id: str) -> None:
    checkpoint_path_for(checkpoint_dir, logical_deck_id).unlink(missing_ok=True)


def clear_partial_snapshot(
    checkpoint_dir: str | Path,
    logical_deck_id: str,
) -> None:
    """作品卡登记成功后再删除外化快照。"""

    partial_snapshot_path_for(checkpoint_dir, logical_deck_id).unlink(missing_ok=True)


def load_partial_snapshot(
    checkpoint_dir: str | Path,
    logical_deck_id: str,
) -> dict[str, Any] | None:
    path = partial_snapshot_path_for(checkpoint_dir, logical_deck_id)
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None
    deck = payload.get("deck") if isinstance(payload, Mapping) else None
    return dict(deck) if isinstance(deck, Mapping) else None


def find_resumable_contract(
    checkpoint_dir: str | Path,
    logical_deck_id: str,
    *,
    requirement: str,
    instruction: str = "",
) -> dict[str, Any] | None:
    """判断本轮是否应续做未完成稿；是则返回上次冻结的合同。

    续做条件（其一）：教师说"继续/接着做"，或本轮要求与上次逐字相同。
    不满足就按新任务处理（合同重新起草，旧检查点在新合同冻结后作废）。
    """

    checkpoint = load_checkpoint(checkpoint_dir, logical_deck_id)
    if not checkpoint or checkpoint.get("status") not in {"partial", "stopped", "generating"}:
        return None
    contract = checkpoint.get("contract")
    if not isinstance(contract, dict):
        return None
    checkpoint_sha = str(checkpoint.get("contractSha256") or "").strip()
    if (
        not checkpoint_sha
        or checkpoint_sha != str(contract.get("contractSha256") or "").strip()
        or str(contract.get("logicalDeckId") or "").strip()
        != str(logical_deck_id or "").strip()
    ):
        return None
    continue_markers = ("继续", "接着", "续做", "接上次", "从上次")
    same_requirement = (
        str(checkpoint.get("requirement") or "").strip() == str(requirement or "").strip()
    )
    wants_continue = any(marker in str(instruction or "") for marker in continue_markers)
    if not (same_requirement or wants_continue):
        return None
    try:
        return validate_outline_contract(contract)
    except (TypeError, ValueError):
        return None


def find_resumable_contract_for_deck(
    checkpoint_dir: str | Path,
    logical_deck_id: str,
    *,
    current_deck: Mapping[str, Any],
    requirement: str,
    instruction: str,
) -> dict[str, Any] | None:
    """只在未完成 deck 与同合同检查点同时成立时授权续做。

    当前作品必须确实是 partial/stopped，必须还有未生成页面；作品内冻结
    合同、检查点合同与已完成页数任一不一致，都保持原裁决而不升级为写入。
    """

    if not is_resume_generation_instruction(instruction):
        return None
    generation = current_deck.get("templateGeneration")
    if not isinstance(generation, Mapping):
        return None
    if str(generation.get("status") or "").strip().casefold() not in {
        "partial",
        "stopped",
    }:
        return None
    try:
        planned = int(
            generation.get("plannedPages")
            if generation.get("plannedPages") is not None
            else generation.get("planned_pages")
        )
        completed = int(
            generation.get("completedPages")
            if generation.get("completedPages") is not None
            else generation.get("completed_pages")
        )
    except (TypeError, ValueError):
        return None
    if completed <= 0 or planned <= completed:
        return None

    try:
        deck_contract = validate_outline_contract(
            current_deck.get("outlineContract") or {}
        )
    except (TypeError, ValueError):
        return None
    deck_sha = str(current_deck.get("outlineContractSha256") or "").strip()
    if (
        not deck_sha
        or deck_sha != str(deck_contract.get("contractSha256") or "").strip()
        or str(deck_contract.get("logicalDeckId") or "").strip()
        != str(logical_deck_id or "").strip()
    ):
        return None

    checkpoint = load_checkpoint(checkpoint_dir, logical_deck_id)
    pages = checkpoint.get("pages") if isinstance(checkpoint, Mapping) else None
    try:
        checkpoint_planned = int(
            checkpoint.get("plannedPages") if isinstance(checkpoint, Mapping) else 0
        )
    except (TypeError, ValueError):
        return None
    checkpoint_matches_deck = (
        isinstance(checkpoint, Mapping)
        and isinstance(pages, list)
        and len(pages) == completed
        and checkpoint_planned == planned
        and str(checkpoint.get("contractSha256") or "").strip() == deck_sha
    )
    if not checkpoint_matches_deck:
        # “继续”只认当前已发布的未完成作品。旧实现把同一个 logicalDeckId
        # 的检查点文件复用于新合同；一次误路由就会用 47 页新合同覆盖原来
        # 13/43 页的断点。当前 deck 已经是教师看得见、可下载的稳定事实，
        # 因而可以从其中的冻结合同和已完成页面确定性重建检查点，不调用模型、
        # 不重做任何成功页面。
        raw_slides = current_deck.get("slides")
        raw_theme = current_deck.get("theme")
        if (
            not isinstance(raw_slides, list)
            or len(raw_slides) != completed
            or len(deck_contract.get("slides") or []) != planned
            or not isinstance(raw_theme, Mapping)
        ):
            return None
        media_catalog = current_deck.get("media")
        media_catalog = (
            [dict(item) for item in media_catalog if isinstance(item, Mapping)]
            if isinstance(media_catalog, list)
            else []
        )
        rebuilt_pages: list[dict[str, Any]] = []
        contract_rows = list(deck_contract["slides"])
        for index, slide in enumerate(raw_slides):
            if not isinstance(slide, Mapping):
                return None
            rebuilt_pages.append(
                {
                    "slideKey": str(contract_rows[index]["slideKey"]),
                    "order": index + 1,
                    "slots": {},
                    "slide": dict(slide),
                    # Deck media is global. Store it once so the resume pipeline
                    # carries all existing assets forward without duplication.
                    "mediaCatalog": media_catalog if index == 0 else [],
                }
            )
        checkpoint = {
            "schemaVersion": "beike-ppt-template-checkpoint/1.0",
            "logicalDeckId": str(logical_deck_id),
            "contractSha256": deck_sha,
            "contract": deck_contract,
            "requirement": str(deck_contract.get("requirement") or requirement),
            "theme": dict(raw_theme),
            "status": str(generation.get("status") or "partial"),
            "plannedPages": planned,
            "pages": rebuilt_pages,
            "warnings": list(current_deck.get("warnings") or []),
            "recoveredFromPublishedPartial": True,
        }
        _atomic_write_json(
            checkpoint_path_for(checkpoint_dir, logical_deck_id),
            checkpoint,
        )
        pages = rebuilt_pages
        checkpoint_planned = planned

    if (
        not isinstance(checkpoint, Mapping)
        or not isinstance(pages, list)
        or len(pages) != completed
        or checkpoint_planned != planned
        or str(checkpoint.get("contractSha256") or "").strip() != deck_sha
    ):
        return None

    return deck_contract


def recover_pipeline_result_from_checkpoint(
    checkpoint_dir: str | Path,
    logical_deck_id: str,
    *,
    failure_reason: str,
) -> PipelineResult | None:
    """把异常时已经落盘的整页/半页立即组成教师可见未完成稿。

    当前页若已形成画布则原样保留；若只形成槽位，或仅进入 started
    阶段，则依据冻结大纲创建一张确定性的动态页。这样“半张”不会因为
    后续异常被丢掉，同时恢复过程不再调用模型，也不会重新生成前面的页。
    """

    checkpoint = load_checkpoint(checkpoint_dir, logical_deck_id)
    if not isinstance(checkpoint, Mapping):
        return None
    try:
        contract = validate_outline_contract(checkpoint.get("contract") or {})
        theme = select_theme(
            logical_deck_id,
            locked_theme=dict(checkpoint.get("theme") or {}),
        )
    except (TypeError, ValueError):
        return None
    if str(checkpoint.get("contractSha256") or "") != str(
        contract.get("contractSha256") or ""
    ):
        return None

    rows = list(contract["slides"])
    completed_page_records = [
        dict(page)
        for page in checkpoint.get("pages") or []
        if isinstance(page, Mapping)
        and isinstance(page.get("slide"), Mapping)
    ]
    warnings = [
        str(item)
        for item in checkpoint.get("warnings") or []
        if str(item).strip()
    ]
    current = checkpoint.get("inFlightPage")
    if not isinstance(current, Mapping):
        current = checkpoint.get("currentPage")
    current = dict(current) if isinstance(current, Mapping) else {}
    visible_page_records = list(completed_page_records)
    expected_order = len(completed_page_records) + 1
    if (
        current
        and int(current.get("order") or 0) == expected_order
        and expected_order <= len(rows)
    ):
        row = rows[expected_order - 1]
        slots = (
            dict(current.get("slots") or {})
            if isinstance(current.get("slots"), Mapping)
            else {}
        )
        slide = (
            dict(current.get("slide") or {})
            if isinstance(current.get("slide"), Mapping)
            else {}
        )
        if not slide and slots:
            try:
                slide = build_slide(
                    logical_deck_id,
                    theme["theme_id"],
                    {**dict(row), "screenContent": slots},
                    order=expected_order,
                    lesson_label=str(
                        contract.get("lessonLabel") or contract.get("title") or ""
                    ),
                )
            except Exception:
                slide = {}
        if not slide and (
            bool(slots) or str(current.get("stage") or "") != "started"
        ):
            title = str(row.get("title") or f"第 {expected_order} 页")
            purpose = str(row.get("teachingPurpose") or "")
            brief = str(row.get("contentBrief") or "")
            fallback_slots = {
                "title": title,
                "subtitle": purpose,
                "body": brief or purpose or "本页内容可继续修改",
                "keyPoints": [],
                "prompt": "请结合本页内容完成一次课堂表达。",
            }
            recovery_row = {
                **dict(row),
                "requestedPageType": str(
                    row.get("requestedPageType") or row.get("pageType") or ""
                ),
                "pageType": "dynamic",
                "needsImage": False,
                "imageTeachingPurpose": "",
                "imageCriticality": "none",
                "screenContent": fallback_slots,
            }
            try:
                slide = build_slide(
                    logical_deck_id,
                    theme["theme_id"],
                    recovery_row,
                    order=expected_order,
                    lesson_label=str(
                        contract.get("lessonLabel") or contract.get("title") or ""
                    ),
                )
                slide["content"]["template"].update(
                    {
                        "fallbackUsed": True,
                        "fallbackMode": "interrupted_page_recovery",
                        "requestedTemplateId": str(row.get("pageType") or ""),
                    }
                )
                slots = fallback_slots
            except Exception:
                slide = _emergency_inflight_slide(
                    logical_deck_id=logical_deck_id,
                    theme_id=theme["theme_id"],
                    row=row,
                    order=expected_order,
                    slots=slots or fallback_slots,
                )
        if slide:
            visible_page_records.append(
                {
                    "slideKey": str(row["slideKey"]),
                    "order": expected_order,
                    "slots": slots,
                    "slide": slide,
                    "mediaCatalog": [
                        dict(item)
                        for item in current.get("mediaCatalog") or []
                        if isinstance(item, Mapping)
                    ],
                    "recoveredFromStage": str(current.get("stage") or "started"),
                }
            )
            warnings.append(
                f"第 {expected_order} 页在“{current.get('stage') or 'started'}”"
                "阶段中断，已把当时已有内容保留为可继续修改的动态页。"
            )

    if not visible_page_records:
        return None
    completed = len(completed_page_records)
    generation = _partial_generation(
        rows=rows,
        completed_pages=completed,
        status="partial",
        reason=failure_reason,
        current_page=current,
        visible_pages=len(visible_page_records),
    )
    deck = assemble_deck(
        contract,
        theme,
        [dict(page["slide"]) for page in visible_page_records],
        generation=generation,
    )
    media_catalog = [
        dict(item)
        for page in visible_page_records
        for item in page.get("mediaCatalog") or []
        if isinstance(item, Mapping)
    ]
    deck["media"] = media_catalog
    warnings.append(
        f"生成链中断后已立即外化 {len(visible_page_records)}/{len(rows)} 页"
        f"（其中 {completed} 页已完整保存）；"
        "说“继续”会沿用同一大纲、主题和已完成页面。"
    )
    deck["warnings"] = warnings
    updated = dict(checkpoint)
    updated.update(
        {
            "schemaVersion": "beike-ppt-template-checkpoint/1.1",
            "status": "partial",
            "pages": completed_page_records,
            "inFlightPage": current or None,
            "currentPage": None,
            "warnings": warnings,
            "failureReason": str(failure_reason or ""),
        }
    )
    snapshot_path = _write_external_partial_snapshot(
        checkpoint_dir=checkpoint_dir,
        logical_deck_id=logical_deck_id,
        contract=contract,
        theme=theme,
        pages=visible_page_records,
        warnings=warnings,
        status="partial",
        reason=failure_reason,
        current_page=current,
        completed_pages=completed,
    )
    updated["partialSnapshotPath"] = snapshot_path
    _atomic_write_json(
        checkpoint_path_for(checkpoint_dir, logical_deck_id),
        updated,
    )
    return PipelineResult(
        deck=deck,
        status="partial",
        planned_pages=len(rows),
        completed_pages=completed,
        resumed_pages=int(checkpoint.get("resumedPages") or 0),
        failure_reason=str(failure_reason or ""),
        warnings=warnings,
        media_catalog=media_catalog,
        quality={
            "schemaVersion": "beike-classroom-ppt-quality/1.0",
            "status": "not_run_by_product_policy",
            "summary": {"errorCount": 0, "warningCount": 0},
            "issues": [],
        },
        theme=theme,
        checkpoint_path=str(
            checkpoint_path_for(checkpoint_dir, logical_deck_id)
        ),
    )


def _declared_media_slot_counts(
    slides: Sequence[Mapping[str, Any]],
) -> tuple[int, int]:
    """数一数模板到底声明了多少个朗读槽位和配图位。

    槽位是"这一页教学上需要一段朗读/一张图"的声明，不是画布元素。
    没填的时候页面上不会出现假按钮——这是对的；但整份都没填还报
    "已正常使用"就变成了隐瞒。返回 (朗读槽位数, 配图位数)。
    """

    audio_slots = 0
    image_frames = 0
    for slide in slides:
        content = slide.get("content") if isinstance(slide, Mapping) else None
        if not isinstance(content, Mapping):
            continue
        template_meta = content.get("template")
        if isinstance(template_meta, Mapping):
            audio_slots += len(
                [
                    item
                    for item in template_meta.get("audioSlots") or ()
                    if isinstance(item, Mapping)
                ]
            )
        canvas = content.get("canvas")
        if not isinstance(canvas, Mapping):
            continue
        for element in canvas.get("elements") or ():
            if not isinstance(element, Mapping):
                continue
            placeholder = element.get("placeholder")
            if (
                isinstance(placeholder, Mapping)
                and str(placeholder.get("kind")) == "image"
            ):
                image_frames += 1
    return audio_slots, image_frames


def run_template_generation(
    contract: dict[str, Any],
    *,
    checkpoint_dir: str | Path,
    media_output_dir: str | Path,
    theme_id: str | None = None,
    ppt_task_id: str = "",
    model_call: ppt_blueprint_agent.ModelCall | None = None,
    semantic_review_call: ppt_blueprint_agent.ModelCall | None = None,
    materials_text: str = "",
    media_enabled: bool = True,
    require_media: bool = False,
    image_generator: ppt_media_filler.ImageGenerator | None = None,
    tts_generator: ppt_media_filler.TtsGenerator | None = None,
    on_progress: ProgressHook | None = None,
    should_stop: Callable[[], bool] | None = None,
) -> PipelineResult:
    """按合同逐页生成课件。任何一页完成即不可作废。"""

    contract = validate_outline_contract(contract)
    logical_deck_id = str(contract["logicalDeckId"])
    contract_sha = str(contract["contractSha256"])
    theme_meta = select_theme(
        ppt_task_id or logical_deck_id,
        requested_theme_id=theme_id,
    )
    rows = list(contract["slides"])
    planned = len(rows)
    lesson_label = str(contract.get("lessonLabel") or contract.get("title") or "")
    deck_title = str(contract.get("title") or "综合课")

    def progress(step: str, percent: int, message: str) -> None:
        if on_progress:
            on_progress({"step": step, "percent": percent, "message": message})

    media_dir = Path(media_output_dir)
    if media_enabled:
        media_dir.mkdir(parents=True, exist_ok=True)
    generate_image = image_generator or (
        ppt_media_filler._default_image_generator(media_dir) if media_enabled else None
    )
    generate_tts = tts_generator or (
        ppt_media_filler._default_tts_generator(media_dir) if media_enabled else None
    )

    # ---- 恢复检查点：同一合同才能续做，已完成页零重做 ----------------
    checkpoint = load_checkpoint(checkpoint_dir, logical_deck_id) or {}
    resumable = (
        checkpoint.get("contractSha256") == contract_sha
        and isinstance(checkpoint.get("pages"), list)
    )
    saved_pages: list[dict[str, Any]] = list(checkpoint["pages"]) if resumable else []
    in_flight_page: dict[str, Any] = (
        dict(
            checkpoint.get("inFlightPage")
            or checkpoint.get("currentPage")
            or {}
        )
        if resumable
        and isinstance(
            checkpoint.get("inFlightPage") or checkpoint.get("currentPage"),
            Mapping,
        )
        else {}
    )
    # 主题必须沿用检查点里的锁，否则续做页与已完成页会两种衣服。
    if resumable and isinstance(checkpoint.get("theme"), dict):
        locked = checkpoint["theme"]
        theme_meta = select_theme(
            ppt_task_id or logical_deck_id, locked_theme=locked
        )
    resumed = len(saved_pages)
    if resumed:
        progress(
            "template:resume",
            8,
            f"发现同一大纲的未完成稿，已复用 {resumed}/{planned} 页，不重做已成功页面",
        )

    checkpoint_file = checkpoint_path_for(checkpoint_dir, logical_deck_id)
    state: dict[str, Any] = {
        "schemaVersion": "beike-ppt-template-checkpoint/1.1",
        "logicalDeckId": logical_deck_id,
        "contractSha256": contract_sha,
        # 合同整体入检查点：续做轮次不重新起草大纲，直接复用冻结合同。
        "contract": contract,
        "requirement": str(contract.get("requirement") or ""),
        "theme": theme_meta,
        "status": "generating",
        "plannedPages": planned,
        "pages": saved_pages,
        # 页内恢复阶段：started → slots_ready → slide_ready →
        # media_pending → media_ready。每一步都原子落盘。
        "inFlightPage": in_flight_page or None,
        # 只读兼容曾短暂写入的过渡字段；正式状态只写 inFlightPage。
        "currentPage": None,
        "resumedPages": resumed,
        "warnings": list(checkpoint.get("warnings") or []) if resumable else [],
    }
    _atomic_write_json(checkpoint_file, state)

    def persist_in_flight() -> None:
        """原子保存页内阶段，并同步生成教师可拿走的临时 deck。"""

        _atomic_write_json(checkpoint_file, state)
        recovered = recover_pipeline_result_from_checkpoint(
            checkpoint_dir,
            logical_deck_id,
            failure_reason="本页仍在生成，已保存当前可见内容",
        )
        if recovered is not None:
            state["partialSnapshotPath"] = str(
                partial_snapshot_path_for(checkpoint_dir, logical_deck_id)
            )
        # recovery 为了让异常出口可直接读取，会临时把文件标成 partial；
        # 正常生成仍在继续时恢复 generating，但不清除 inFlightPage。
        state["status"] = "generating"
        _atomic_write_json(checkpoint_file, state)

    warnings: list[str] = list(state["warnings"])
    media_catalog: list[dict[str, Any]] = [
        item
        for page in saved_pages
        for item in page.get("mediaCatalog") or []
        if isinstance(item, dict)
    ]
    status = "complete"
    failure_reason = ""

    for index in range(resumed, planned):
        row = rows[index]
        order = index + 1
        if should_stop and should_stop():
            status = "stopped"
            failure_reason = "教师停止了本次生成"
            progress(
                "template:stopped",
                12 + round(index / planned * 70),
                f"已按要求停止；停止前完成的 {index}/{planned} 页保留为未完成稿",
            )
            break
        progress(
            "template:page",
            12 + round(index / planned * 70),
            f"正在制作第 {order}/{planned} 页：{row.get('title')}",
        )
        pending = (
            dict(state.get("inFlightPage") or {})
            if isinstance(state.get("inFlightPage"), Mapping)
            and int((state.get("inFlightPage") or {}).get("order") or 0) == order
            and str((state.get("inFlightPage") or {}).get("slideKey") or "")
            == str(row["slideKey"])
            else {}
        )
        if not pending:
            pending = {
                "slideKey": str(row["slideKey"]),
                "order": order,
                "stage": "started",
                "row": dict(row),
                "mediaCatalog": [],
            }
            state["inFlightPage"] = pending
            persist_in_flight()
        used_fallback = False
        try:
            if (
                str(pending.get("stage") or "") in {
                    "slots_ready",
                    "slide_ready",
                    "media_pending",
                    "media_ready",
                }
                and isinstance(pending.get("slots"), Mapping)
            ):
                slots = dict(pending["slots"])
            else:
                def _note_shortfall(
                    notes: tuple[str, ...],
                    _order: int = order,
                    _row: Mapping[str, Any] = row,
                ) -> None:
                    detail = "；".join(notes)[:160] or "审查未通过"
                    warnings.append(
                        f"第 {_order} 页“{_row.get('title') or _order}”已保留，"
                        f"但没有完全覆盖冻结大纲：{detail}；"
                        "可在作品中点名这一页补齐。"
                    )

                slots = ppt_blueprint_agent.fill_page_slots(
                    contract=contract,
                    slide_row=row,
                    materials_text=materials_text,
                    theme_id=theme_meta["theme_id"],
                    deck_key=logical_deck_id,
                    order=order,
                    model_call=model_call,
                    semantic_review_call=semantic_review_call,
                    # 单页覆盖不全不该杀死整份课件：保留这一页并如实记账。
                    on_semantic_shortfall=_note_shortfall,
                )
                pending.update({"stage": "slots_ready", "slots": slots})
                state["inFlightPage"] = pending
                persist_in_flight()
            if (
                str(pending.get("stage") or "") in {
                    "slide_ready",
                    "media_pending",
                    "media_ready",
                }
                and isinstance(pending.get("slide"), Mapping)
            ):
                slide = dict(pending["slide"])
            else:
                slide = build_slide(
                    logical_deck_id,
                    theme_meta["theme_id"],
                    {**row, "screenContent": slots},
                    order=order,
                    lesson_label=lesson_label,
                )
                pending.update({"stage": "slide_ready", "slide": slide})
                state["inFlightPage"] = pending
                persist_in_flight()
            if (
                str(
                    ((slide.get("content") or {}).get("template") or {}).get(
                        "id"
                    )
                    or ""
                )
                != str(row.get("pageType") or "")
            ):
                raise ValueError(
                    "冻结大纲后的生成器改变了 pageType，本页已停止且没有保存。"
                )
        except Exception as exc:
            if isinstance(
                exc,
                ppt_blueprint_agent.PageSemanticReviewError,
            ) or not isinstance(
                exc,
                (
                    ppt_blueprint_agent.BlueprintError,
                    ValueError,
                    KeyError,
                    TypeError,
                ),
            ):
                # 只有语义审查否决或非排版类异常才保留断点等待续做。
                #
                # 配图页过去也走这里硬停：教师拿到 2/19 页，而"继续生成"
                # 回来还是这一页、还是同样的槽位校验、还是失败——永远过不去。
                # 例：第 3 页提要里带引号的“他是/她是……人”两次没被逐字抄全，
                # 整份 19 页课件就此停摆，教师最终只拿到 2 页。
                #
                # 图片承担教学任务确实不能悄悄消失，但代价不该是整套课件
                # 交不出来。改为照常降级排版、把这一页的图片需求原样记进
                # 占位合同并如实告知教师，然后继续做完剩下的页。
                # 产出多少给多少，比卡住不给强。
                state["status"] = "partial"
                state["failureReason"] = str(exc)
                _atomic_write_json(checkpoint_file, state)
                recovered = recover_pipeline_result_from_checkpoint(
                    checkpoint_dir,
                    logical_deck_id,
                    failure_reason=f"第 {order} 页生成中断：{exc}",
                )
                if recovered is not None:
                    progress(
                        "template:partial:saved",
                        round(recovered.completed_pages / planned * 100),
                        (
                            f"生成中断，已外化 "
                            f"{len(recovered.deck.get('slides') or [])}/{planned} 页；"
                            "可继续生成"
                        ),
                    )
                    return recovered
                raise
            if bool(row.get("needsImage")):
                # 降级页不带图片槽位，但教学上需要的那张图不能就此消失：
                # 如实登记到告警里，教师知道该往哪一页补什么图。
                warnings.append(
                    f"第 {order} 页“{row.get('title') or order}”改用了通用版式，"
                    f"原定的配图没有排进去（用途：{row.get('imageTeachingPurpose') or '教学插图'}）；"
                    "可在作品中点名这一页补图。"
                )
            used_fallback = True
            try:
                slots, slide = _generic_fallback_slide(
                    contract=contract,
                    logical_deck_id=logical_deck_id,
                    theme_id=theme_meta["theme_id"],
                    row=row,
                    order=order,
                    lesson_label=lesson_label,
                    materials_text=materials_text,
                    model_call=model_call,
                )
            except Exception as fallback_exc:
                state["status"] = "partial"
                state["failureReason"] = str(exc)
                state["warnings"] = warnings
                _atomic_write_json(checkpoint_file, state)
                recovered = recover_pipeline_result_from_checkpoint(
                    checkpoint_dir,
                    logical_deck_id,
                    failure_reason=(
                        f"第 {order} 页排版中断：{exc}；"
                        f"动态版式也未完成：{fallback_exc}"
                    ),
                )
                if recovered is not None:
                    progress(
                        "template:partial:saved",
                        round(recovered.completed_pages / planned * 100),
                        (
                            f"生成中断，已外化 "
                            f"{len(recovered.deck.get('slides') or [])}/{planned} 页；"
                            "可继续生成"
                        ),
                    )
                    return recovered
                raise
            pending.update(
                {
                    "stage": "slide_ready",
                    "slots": slots,
                    "slide": slide,
                }
            )
            state["inFlightPage"] = pending
            persist_in_flight()
            warnings.append(
                f"第 {order} 页“{row.get('title') or order}”的专用槽位不完整，"
                "已用通用可视版式保留该页；可在作品中继续点名修改。"
            )

        page_catalog: list[dict[str, Any]] = [
            dict(item)
            for item in pending.get("mediaCatalog") or []
            if isinstance(item, Mapping)
        ]
        # 兜底页原来一律跳过媒体填充。但从生词/语音/课文页降级来的兜底页
        # 仍然带着朗读槽位，跳过就等于把这一页的教学功能一起降掉了。
        fallback_keeps_audio = used_fallback and any(
            _declared_media_slot_counts([slide])
        )
        if (
            str(pending.get("stage") or "") != "media_ready"
            and (not used_fallback or fallback_keeps_audio)
            and media_enabled
            and generate_image
            and generate_tts
        ):
            pending.update(
                {
                    "stage": "slide_ready",
                    "mediaStarted": True,
                    "slots": slots,
                    "slide": slide,
                }
            )
            state["inFlightPage"] = pending
            persist_in_flight()
            try:
                slide, media_report = ppt_media_filler.fill_slide_media(
                    slide,
                    slide_number=order,
                    deck_title=deck_title,
                    generate_image=generate_image,
                    generate_tts=generate_tts,
                    require_media=require_media,
                    on_progress=on_progress,
                )
                warnings.extend(media_report.warnings)
                page_catalog = media_report.catalog
                media_catalog.extend(page_catalog)
            except Exception as exc:
                # 图片/音频是本页的增强项，不再作为 PPT 页面和整份课件的
                # 发布门。保留未填媒体的真实页面，让教师先拿到作品。
                warnings.append(
                    f"第 {order} 页“{row.get('title') or order}”的媒体本轮未填入，"
                    "页面文字与版式已照常保留。"
                )
                pending["mediaWarning"] = str(exc)
        pending.update(
            {
                "stage": "media_ready",
                "slots": slots,
                "slide": slide,
                "mediaCatalog": page_catalog,
            }
        )
        state["inFlightPage"] = pending
        state["warnings"] = warnings
        persist_in_flight()
        state["pages"].append(
            {
                "slideKey": str(row["slideKey"]),
                "order": order,
                "slots": slots,
                "slide": slide,
                "mediaCatalog": page_catalog,
            }
        )
        state["inFlightPage"] = None
        state["warnings"] = warnings
        state["partialSnapshotPath"] = _write_external_partial_snapshot(
            checkpoint_dir=checkpoint_dir,
            logical_deck_id=logical_deck_id,
            contract=contract,
            theme=theme_meta,
            pages=state["pages"],
            warnings=warnings,
            status="partial",
            reason="生成仍在继续",
        )
        _atomic_write_json(checkpoint_file, state)
        progress(
            "template:page:saved",
            12 + round(order / planned * 70),
            f"第 {order}/{planned} 页已生成并保存检查点",
        )

    completed_pages = len(state["pages"])
    if completed_pages == 0:
        state["status"] = "failed"
        _atomic_write_json(checkpoint_file, state)
        raise PipelineError(
            "一页都没有完成，本轮不产生任何版本。"
            f"{_teacher_failure_reason(failure_reason) or '原因见上一条错误。'}"
        )

    slides = [page["slide"] for page in state["pages"]]
    generation = None
    if status != "complete" or completed_pages < planned:
        if status == "complete":
            status = "partial"
        generation = {
            "status": status,
            "plannedPages": planned,
            "completedPages": completed_pages,
            "failedSlideKey": (
                str(rows[completed_pages]["slideKey"]) if completed_pages < planned else ""
            ),
            "reason": failure_reason,
        }
        teacher_reason = _teacher_failure_reason(failure_reason)
        generation["reason"] = teacher_reason or failure_reason
        warnings.append(
            f"部分课件：计划 {planned} 页，已完成并保留 {completed_pages} 页。"
            + (
                f"第 {completed_pages + 1} 页的{teacher_reason}；"
                "说“继续”可从这一页接着做，已完成页不会重做。"
                if teacher_reason
                else ""
            )
        )
        if status == "stopped":
            warnings.append(
                "本稿为教师停止后的未完成稿，不能记为教师认可的正式成品；"
                "说'继续'可从中断页接着做，已完成页不会重做。"
            )
    deck = assemble_deck(contract, theme_meta, slides, generation=generation)
    deck["media"] = media_catalog
    placeholder_left = sum(
        1
        for slide in slides
        for element in slide["content"]["canvas"]["elements"]
        if isinstance(element.get("placeholder"), dict)
        and element["placeholder"].get("status") == "unresolved"
    )
    if status == "complete" and not placeholder_left:
        deck["qualityStage"] = "final"

    # 教师已确认：模板内容、版式、媒体不再交给第二套算法复审。
    # 页面真实组装完成后直接交付；不因字数、字号、槽位或媒体的主观
    # 判定降成未完成稿。导出层仍会负责“文件真实存在、包可打开、
    # 页数正确”这些最低技术条件。
    quality = {
        "schemaVersion": "beike-classroom-ppt-quality/1.0",
        "status": "not_run_by_product_policy",
        "summary": {"errorCount": 0, "warningCount": 0},
        "issues": [],
    }
    if status == "complete":
        clear_checkpoint(checkpoint_dir, logical_deck_id)
    if status != "complete":
        state["status"] = status
        state["warnings"] = warnings
        state["failureReason"] = failure_reason
        _atomic_write_json(checkpoint_file, state)
        if placeholder_left:
            warnings.append(
                f"本稿仍有 {placeholder_left} 处 AI 配图位待填图。"
            )

    declared_audio_slots, declared_image_frames = _declared_media_slot_counts(
        slides
    )
    if (declared_audio_slots or declared_image_frames) and not media_enabled:
        # 静默交付一份没有小喇叭也没有配图的课件，是最难被发现的退化：
        # 页数、文件、可编辑读回全部通过，教师只会以为"课件就长这样"。
        # 模板声明过槽位却一个都没填，必须如实说出来。
        missing = "、".join(
            part
            for part in (
                f"{declared_image_frames} 处配图" if declared_image_frames else "",
                f"{declared_audio_slots} 处朗读" if declared_audio_slots else "",
            )
            if part
        )
        warnings.append(
            f"本轮没有制作{missing}：课件配图与朗读功能当前是关闭的，"
            "页面文字与版式照常保留。"
        )

    deck["warnings"] = warnings
    return PipelineResult(
        deck=deck,
        status=status,
        planned_pages=planned,
        completed_pages=completed_pages,
        resumed_pages=resumed,
        failure_reason=failure_reason,
        warnings=warnings,
        media_catalog=media_catalog,
        quality=quality,
        theme=theme_meta,
        checkpoint_path=str(checkpoint_file),
    )


__all__ = [
    "PipelineError",
    "PipelineResult",
    "clear_checkpoint",
    "clear_partial_snapshot",
    "find_resumable_contract",
    "find_resumable_contract_for_deck",
    "is_resume_generation_instruction",
    "load_checkpoint",
    "load_partial_snapshot",
    "partial_snapshot_path_for",
    "recover_pipeline_result_from_checkpoint",
    "run_template_generation",
]
