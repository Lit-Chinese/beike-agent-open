"""课堂 PPT 模板的确定性静态质量检查。

检查只读取 OpenMAIC 场景 JSON 和可选的最终 PPTX，不输出课件正文、媒体
base64、教师资料或绝对路径。正式 PPTX 三层验收仍由
``pptkit.acceptance`` 负责；本模块补足课堂可读性与模板完整性检查：

* 按语义角色检查字号；
* 检查颜色是否来自所选主题令牌；
* 找出尚未替换的配图占位图形；
* 在导出前估算文字是否会换行或溢出，禁止靠自动缩小字号交付。
"""

from __future__ import annotations

import hashlib
import html
import json
import math
import re
import tempfile
import unicodedata
import zipfile
from pathlib import Path
from typing import Any, Mapping

from pptkit.ppt_outline_contract import validate_outline_contract
from pptkit.ppt_template_engine import (
    MIN_TEXT_PT,
    SEMANTIC_ROLE_MIN_FONT_PT,
    THEMES,
    _blend,
)


QUALITY_SCHEMA_VERSION = "beike-classroom-ppt-quality/1.0"
MIN_TABLE_FONT_PT = 16.0
# 1000 个逻辑画布单位对应 13.333 英寸；1pt 在画布中约占 25/24 单位。
# CSS 预览虽然宽 1000px，但 PPTX 的物理字号不能按 CSS 的 96dpi 换算。
PT_TO_CANVAS_UNIT = 25 / 24
TEXT_LINE_HEIGHT = 1.05
TEXT_HORIZONTAL_PADDING_PX = 12.0
TEXT_VERTICAL_PADDING_PX = 4.0
TABLE_CELL_MARGIN_PX = 6.0

ROLE_MIN_FONT_PT = dict(SEMANTIC_ROLE_MIN_FONT_PT)

_BLEND_ALPHAS = (0.36, 0.42, 0.45, 0.5, 0.55, 0.6, 0.7, 0.8)
_HEX_COLOR = re.compile(r"#[0-9A-Fa-f]{6}")
_FONT_SIZE_PX = re.compile(r"font-size\s*:\s*([0-9.]+)px", re.IGNORECASE)
_PPTX_SLIDE = re.compile(r"ppt/slides/slide[0-9]+\.xml")
_ONE_LINE_ROLES = {"deck.title", "slide.title", "navigation.pageNumber"}


def _plain_rich_text(value: Any) -> str:
    text = str(value or "")
    text = re.sub(r"<\s*br\s*/?\s*>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(
        r"</\s*(?:div|p|li|h[1-6])\s*>",
        "\n",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(
        r"<script\b[^>]*>.*?</script>",
        "",
        text,
        flags=re.IGNORECASE | re.DOTALL,
    )
    text = re.sub(
        r"<style\b[^>]*>.*?</style>",
        "",
        text,
        flags=re.IGNORECASE | re.DOTALL,
    )
    return html.unescape(re.sub(r"<[^>]+>", "", text)).strip()


def _slides(deck: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    slides = deck.get("slides")
    if not isinstance(slides, list):
        return []
    return [slide for slide in slides if isinstance(slide, Mapping)]


def _canvas(slide: Mapping[str, Any]) -> Mapping[str, Any]:
    content = slide.get("content")
    canvas = content.get("canvas") if isinstance(content, Mapping) else None
    return canvas if isinstance(canvas, Mapping) else {}


def _elements(slide: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    elements = _canvas(slide).get("elements")
    if not isinstance(elements, list):
        return []
    return [element for element in elements if isinstance(element, Mapping)]


def _issue(
    code: str,
    message: str,
    severity: str,
    *,
    slide: Mapping[str, Any] | None = None,
    slide_number: int | None = None,
    element: Mapping[str, Any] | None = None,
    detail: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "code": code,
        "severity": severity,
        "message": message,
    }
    if slide_number is not None:
        result["slideNumber"] = slide_number
    if slide:
        result["slideId"] = str(slide.get("id") or "")
    if element:
        result["elementId"] = str(element.get("id") or "")
        result["templateSlot"] = str(element.get("templateSlot") or "")
    if detail:
        result["detail"] = dict(detail)
    return result


def _check_status(issues: list[dict[str, Any]]) -> str:
    if any(issue["severity"] == "error" for issue in issues):
        return "failed"
    if issues:
        return "needs_attention"
    return "passed"


def _role_minimum_pt(role: Any) -> float:
    return ROLE_MIN_FONT_PT.get(str(role or ""), MIN_TEXT_PT)


def _font_size_pt(element: Mapping[str, Any]) -> float | None:
    try:
        explicit = float(element.get("fontSizePt") or 0)
    except (TypeError, ValueError):
        explicit = 0.0
    if math.isfinite(explicit) and explicit > 0:
        return explicit
    match = _FONT_SIZE_PX.search(str(element.get("content") or ""))
    if not match:
        return None
    try:
        size = float(match.group(1))
    except ValueError:
        return None
    return size * 0.75 if math.isfinite(size) and size > 0 else None


def _font_size_check(deck: Mapping[str, Any]) -> dict[str, Any]:
    issues: list[dict[str, Any]] = []
    text_count = 0
    table_cell_count = 0
    observed_text_pt: list[float] = []
    observed_table_pt: list[float] = []
    for slide_number, slide in enumerate(_slides(deck), start=1):
        for element in _elements(slide):
            element_type = str(element.get("type") or "").casefold()
            if element_type == "text":
                text_count += 1
                size_pt = _font_size_pt(element)
                if size_pt is None:
                    issues.append(
                        _issue(
                            "FONT_SIZE_MISSING",
                            "文字元素没有可解析的 pt 字号。",
                            "error",
                            slide=slide,
                            slide_number=slide_number,
                            element=element,
                        )
                    )
                    continue
                observed_text_pt.append(size_pt)
                required_pt = _role_minimum_pt(element.get("semanticRole"))
                if size_pt + 0.001 < required_pt:
                    issues.append(
                        _issue(
                            "FONT_SIZE_BELOW_ROLE_MINIMUM",
                            "文字字号低于该语义角色的课堂投影下限。",
                            "error",
                            slide=slide,
                            slide_number=slide_number,
                            element=element,
                            detail={
                                "semanticRole": str(
                                    element.get("semanticRole") or ""
                                ),
                                "actualPt": round(size_pt, 2),
                                "requiredPt": required_pt,
                            },
                        )
                    )
            elif element_type == "table":
                rows = element.get("data")
                if not isinstance(rows, list):
                    continue
                for row_index, row in enumerate(rows):
                    if not isinstance(row, list):
                        continue
                    for column_index, cell in enumerate(row):
                        if not isinstance(cell, Mapping):
                            continue
                        table_cell_count += 1
                        style = cell.get("style")
                        style = style if isinstance(style, Mapping) else {}
                        try:
                            size_pt = float(
                                style.get("fontSizePt")
                                or style.get("fontsize")
                                or 16
                            )
                        except (TypeError, ValueError):
                            size_pt = 0.0
                        observed_table_pt.append(size_pt)
                        if size_pt + 0.001 < MIN_TABLE_FONT_PT:
                            issues.append(
                                _issue(
                                    "TABLE_FONT_SIZE_BELOW_MINIMUM",
                                    "表格单元格字号低于课堂投影下限。",
                                    "error",
                                    slide=slide,
                                    slide_number=slide_number,
                                    element=element,
                                    detail={
                                        "row": row_index + 1,
                                        "column": column_index + 1,
                                        "actualPt": round(size_pt, 2),
                                        "requiredPt": MIN_TABLE_FONT_PT,
                                    },
                                )
                            )
    return {
        "status": _check_status(issues),
        "textElementsChecked": text_count,
        "tableCellsChecked": table_cell_count,
        "minimumObservedTextPt": (
            round(min(observed_text_pt), 2) if observed_text_pt else None
        ),
        "minimumObservedTablePt": (
            round(min(observed_table_pt), 2) if observed_table_pt else None
        ),
        "roleMinimumsPt": {
            **ROLE_MIN_FONT_PT,
            "default": MIN_TEXT_PT,
            "tableCell": MIN_TABLE_FONT_PT,
        },
        "issues": issues,
    }


def _allowed_palette(theme: Mapping[str, Any]) -> set[str]:
    allowed = {"#FFFFFF"}
    for key in ("bg", "ink", "sub", "line", "rule", "band", "bandLine", "lessonColor"):
        value = theme.get(key)
        if isinstance(value, str) and _HEX_COLOR.fullmatch(value):
            allowed.add(value.upper())
    modules = theme.get("modules")
    modules = modules if isinstance(modules, Mapping) else {}
    for colors in modules.values():
        if not isinstance(colors, Mapping):
            continue
        for value in colors.values():
            if isinstance(value, str) and _HEX_COLOR.fullmatch(value):
                allowed.add(value.upper())
        for source_key in ("main", "tint"):
            source = colors.get(source_key)
            background = theme.get("bg")
            if not isinstance(source, str) or not isinstance(background, str):
                continue
            for alpha in _BLEND_ALPHAS:
                allowed.add(_blend(source, background, alpha).upper())
    line = theme.get("line")
    background = theme.get("bg")
    if isinstance(line, str) and isinstance(background, str):
        for alpha in _BLEND_ALPHAS:
            allowed.add(_blend(line, background, alpha).upper())
    return allowed


def _append_colors(value: Any, destination: list[str]) -> None:
    if isinstance(value, str):
        destination.extend(color.upper() for color in _HEX_COLOR.findall(value))


def _element_colors(element: Mapping[str, Any]) -> list[str]:
    colors: list[str] = []
    for key in ("content", "defaultColor", "fill", "color"):
        _append_colors(element.get(key), colors)
    outline = element.get("outline")
    if isinstance(outline, Mapping):
        _append_colors(outline.get("color"), colors)
    rows = element.get("data")
    if isinstance(rows, list):
        for row in rows:
            if not isinstance(row, list):
                continue
            for cell in row:
                if not isinstance(cell, Mapping):
                    continue
                style = cell.get("style")
                if not isinstance(style, Mapping):
                    continue
                for key in ("color", "backcolor", "backgroundColor", "fill"):
                    _append_colors(style.get(key), colors)
    return colors


def _theme_id(slide: Mapping[str, Any]) -> str:
    content = slide.get("content")
    template = content.get("template") if isinstance(content, Mapping) else None
    return str(template.get("theme") or "") if isinstance(template, Mapping) else ""


def _theme_color_check(deck: Mapping[str, Any]) -> dict[str, Any]:
    issues: list[dict[str, Any]] = []
    inspected = 0
    distinct: set[str] = set()
    theme_ids: set[str] = set()
    for slide_number, slide in enumerate(_slides(deck), start=1):
        theme_id = _theme_id(slide)
        theme_ids.add(theme_id)
        theme = THEMES.get(theme_id)
        if theme is None:
            issues.append(
                _issue(
                    "THEME_UNKNOWN",
                    "页面引用了未知主题，无法校验颜色来源。",
                    "error",
                    slide=slide,
                    slide_number=slide_number,
                    detail={"themeId": theme_id},
                )
            )
            continue
        allowed = _allowed_palette(theme)
        canvas = _canvas(slide)
        canvas_colors: list[str] = []
        background = canvas.get("background")
        canvas_theme = canvas.get("theme")
        if isinstance(background, Mapping):
            _append_colors(background.get("color"), canvas_colors)
        if isinstance(canvas_theme, Mapping):
            for key in ("backgroundColor", "fontColor"):
                _append_colors(canvas_theme.get(key), canvas_colors)
            theme_colors = canvas_theme.get("themeColors")
            if isinstance(theme_colors, list):
                for value in theme_colors:
                    _append_colors(value, canvas_colors)
        for color in canvas_colors:
            inspected += 1
            distinct.add(color)
            if color not in allowed:
                issues.append(
                    _issue(
                        "COLOR_OUTSIDE_THEME",
                        "画布颜色不属于所选主题令牌。",
                        "error",
                        slide=slide,
                        slide_number=slide_number,
                        detail={"color": color, "themeId": theme_id},
                    )
                )
        for element in _elements(slide):
            for color in _element_colors(element):
                inspected += 1
                distinct.add(color)
                if color not in allowed:
                    issues.append(
                        _issue(
                            "COLOR_OUTSIDE_THEME",
                            "元素颜色不属于所选主题令牌。",
                            "error",
                            slide=slide,
                            slide_number=slide_number,
                            element=element,
                            detail={"color": color, "themeId": theme_id},
                        )
                    )
    if len(theme_ids - {""}) > 1:
        issues.append(
            _issue(
                "MIXED_DECK_THEMES",
                "同一课件混用了多个模板主题。",
                "error",
                detail={"themeIds": sorted(theme_ids - {""})},
            )
        )
    return {
        "status": _check_status(issues),
        "colorsChecked": inspected,
        "distinctColors": sorted(distinct),
        "themeIds": sorted(theme_ids - {""}),
        "issues": issues,
    }


def _placeholder_check(deck: Mapping[str, Any]) -> dict[str, Any]:
    issues: list[dict[str, Any]] = []
    placeholder_count = 0
    template_stage = str(deck.get("qualityStage") or "").casefold() == "template"
    for slide_number, slide in enumerate(_slides(deck), start=1):
        for element in _elements(slide):
            placeholder = element.get("placeholder")
            explicit = placeholder if isinstance(placeholder, Mapping) else None
            legacy = (
                str(element.get("type") or "").casefold() == "shape"
                and str(element.get("name") or "") == "配图框"
                and str(element.get("templateSlot") or "").endswith(".frame")
            )
            if explicit:
                status = str(explicit.get("status") or "unresolved").casefold()
                if status in {"resolved", "replaced", "filled"}:
                    continue
                kind = str(explicit.get("kind") or "visual")
            elif legacy:
                kind = "image"
                status = "unresolved"
            else:
                continue
            placeholder_count += 1
            issues.append(
                _issue(
                    "UNRESOLVED_VISUAL_PLACEHOLDER",
                    "页面仍含尚未替换的占位图形。",
                    "warning" if template_stage else "error",
                    slide=slide,
                    slide_number=slide_number,
                    element=element,
                    detail={"kind": kind, "status": status},
                )
            )
    return {
        "status": _check_status(issues),
        "placeholdersChecked": placeholder_count,
        "unresolvedCount": placeholder_count,
        "templatePlaceholdersAreWarnings": True,
        "finalPlaceholdersAreErrors": True,
        "issues": issues,
    }


def _glyph_width_units(character: str) -> float:
    if not character or unicodedata.combining(character):
        return 0.0
    if character.isspace():
        return 0.34
    width = unicodedata.east_asian_width(character)
    if width in {"W", "F", "A"}:
        return 1.0
    if character.isupper():
        return 0.66
    if character.islower():
        return 0.55
    if character.isdigit():
        return 0.58
    if character in ".,;:!?()[]{}'\"·—–-_/\\＋":
        return 0.38
    return 0.72


def _line_width_px(text: str, font_size_px: float) -> float:
    return sum(_glyph_width_units(character) for character in text) * font_size_px


def _estimate_wrapped_lines(
    text: str,
    available_width_px: float,
    font_size_px: float,
) -> tuple[int, bool]:
    line_count = 0
    unbreakable_overflow = False
    for raw_line in text.split("\n") or [""]:
        if not raw_line:
            line_count += 1
            continue
        for token in re.findall(r"\S+", raw_line):
            if (
                not any(unicodedata.east_asian_width(char) in {"W", "F", "A"} for char in token)
                and _line_width_px(token, font_size_px) > available_width_px + 0.5
            ):
                unbreakable_overflow = True
        current_width = 0.0
        line_count += 1
        for character in raw_line:
            width = _glyph_width_units(character) * font_size_px
            if current_width and current_width + width > available_width_px:
                line_count += 1
                current_width = 0.0
            current_width += width
    return max(line_count, 1), unbreakable_overflow


def _text_overflow_issue(
    slide: Mapping[str, Any],
    slide_number: int,
    element: Mapping[str, Any],
    *,
    text: str,
    font_size_px: float,
    available_width_px: float,
    available_height_px: float,
    one_line_expected: bool,
    max_lines: int | None = None,
    max_graphemes: int | None = None,
    detail: Mapping[str, Any] | None = None,
) -> dict[str, Any] | None:
    lines, horizontal_overflow = _estimate_wrapped_lines(
        text,
        max(available_width_px, 1.0),
        font_size_px,
    )
    required_height = lines * font_size_px * TEXT_LINE_HEIGHT
    vertical_overflow = required_height > available_height_px + 1.0
    unexpected_wrap = one_line_expected and "\n" not in text and lines > 1
    line_capacity_exceeded = bool(max_lines and lines > max_lines)
    grapheme_capacity_exceeded = bool(
        max_graphemes and len(text) > max_graphemes
    )
    if not (
        horizontal_overflow
        or vertical_overflow
        or unexpected_wrap
        or line_capacity_exceeded
        or grapheme_capacity_exceeded
    ):
        return None
    overflow_types = []
    if horizontal_overflow:
        overflow_types.append("horizontal")
    if vertical_overflow:
        overflow_types.append("vertical")
    if unexpected_wrap:
        overflow_types.append("unexpectedWrap")
    if line_capacity_exceeded:
        overflow_types.append("maxLines")
    if grapheme_capacity_exceeded:
        overflow_types.append("maxGraphemes")
    merged_detail = {
        "estimatedLines": lines,
        "requiredHeightPx": round(required_height, 2),
        "availableWidthPx": round(max(available_width_px, 1.0), 2),
        "availableHeightPx": round(max(available_height_px, 1.0), 2),
        "overflowTypes": overflow_types,
        "maxLines": max_lines,
        "maxGraphemes": max_graphemes,
        "actualGraphemes": len(text),
    }
    if detail:
        merged_detail.update(detail)
    return _issue(
        "TEXT_OVERFLOW_RISK",
        "文字容量超过槽位上限；应压缩措辞、换页型、拆页或拒绝生成。",
        "error",
        slide=slide,
        slide_number=slide_number,
        element=element,
        detail=merged_detail,
    )


def _text_overflow_check(deck: Mapping[str, Any]) -> dict[str, Any]:
    issues: list[dict[str, Any]] = []
    checked = 0
    for slide_number, slide in enumerate(_slides(deck), start=1):
        for element in _elements(slide):
            element_type = str(element.get("type") or "").casefold()
            if element_type == "text":
                checked += 1
                size_pt = _font_size_pt(element)
                if size_pt is None:
                    continue
                size_px = size_pt * PT_TO_CANVAS_UNIT
                text = _plain_rich_text(element.get("content"))
                try:
                    width = float(element.get("width") or 0)
                    height = float(element.get("height") or 0)
                except (TypeError, ValueError):
                    continue
                role = str(element.get("semanticRole") or "")
                slot = str(element.get("templateSlot") or "")
                policy = element.get("slotPolicy")
                policy = policy if isinstance(policy, Mapping) else {}
                try:
                    max_lines = int(policy.get("maxLines") or 0) or None
                    max_graphemes = (
                        int(policy.get("maxGraphemes") or 0) or None
                    )
                except (TypeError, ValueError):
                    max_lines = None
                    max_graphemes = None
                issue = _text_overflow_issue(
                    slide,
                    slide_number,
                    element,
                    text=text,
                    font_size_px=size_px,
                    available_width_px=width - TEXT_HORIZONTAL_PADDING_PX,
                    available_height_px=height - TEXT_VERTICAL_PADDING_PX,
                    one_line_expected=(
                        role in _ONE_LINE_ROLES or slot.startswith("chrome.")
                    ),
                    max_lines=max_lines,
                    max_graphemes=max_graphemes,
                    detail={
                        "overflowPolicy": list(
                            policy.get("overflowPolicy") or []
                        )
                    },
                )
                if issue:
                    issues.append(issue)
            elif element_type == "table":
                rows = element.get("data")
                if not isinstance(rows, list) or not rows:
                    continue
                try:
                    table_width = float(element.get("width") or 0)
                    table_height = float(element.get("height") or 0)
                except (TypeError, ValueError):
                    continue
                col_widths = element.get("colWidths")
                col_widths = col_widths if isinstance(col_widths, list) else []
                row_height = table_height / len(rows)
                for row_index, row in enumerate(rows):
                    if not isinstance(row, list) or not row:
                        continue
                    for column_index, cell in enumerate(row):
                        if not isinstance(cell, Mapping):
                            continue
                        checked += 1
                        style = cell.get("style")
                        style = style if isinstance(style, Mapping) else {}
                        try:
                            font_size_pt = float(
                                style.get("fontSizePt")
                                or style.get("fontsize")
                                or 16
                            )
                        except (TypeError, ValueError):
                            continue
                        font_size_px = font_size_pt * PT_TO_CANVAS_UNIT
                        if column_index < len(col_widths):
                            try:
                                cell_width = table_width * float(
                                    col_widths[column_index]
                                )
                            except (TypeError, ValueError):
                                cell_width = table_width / len(row)
                        else:
                            cell_width = table_width / len(row)
                        issue = _text_overflow_issue(
                            slide,
                            slide_number,
                            element,
                            text=str(cell.get("text") or ""),
                            font_size_px=font_size_px,
                            available_width_px=cell_width - TABLE_CELL_MARGIN_PX,
                            available_height_px=row_height - TABLE_CELL_MARGIN_PX,
                            one_line_expected=False,
                            detail={
                                "row": row_index + 1,
                                "column": column_index + 1,
                            },
                        )
                        if issue:
                            issues.append(issue)
    return {
        "status": _check_status(issues),
        "textContainersChecked": checked,
        "estimation": {
            "lineHeightMultiplier": TEXT_LINE_HEIGHT,
            "pptxExporterBehavior": "no automatic shrink for governed slots",
        },
        "issues": issues,
    }


def text_overflow_issues(deck: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Return deterministic text-capacity failures for a deck or one slide.

    The full quality report also checks palette, fonts and unresolved media.
    Page generation only needs the objective capacity signal before it commits
    a checkpoint, so expose that signal without turning subjective visual
    preferences back into a publication gate.
    """

    return [dict(issue) for issue in _text_overflow_check(deck)["issues"]]


def _outline_coverage_check(deck: Mapping[str, Any]) -> dict[str, Any]:
    contract = deck.get("outlineContract")
    issues: list[dict[str, Any]] = []
    if not isinstance(contract, Mapping):
        issues.append(
            _issue(
                "OUTLINE_CONTRACT_MISSING",
                "课件缺少教师确认并冻结的大纲合同。",
                "error",
            )
        )
        return {
            "status": "failed",
            "requiredCoverageCount": 0,
            "omittedCoverageCount": 0,
            "coveredSlideCount": 0,
            "issues": issues,
        }
    try:
        validated = validate_outline_contract(contract)
    except (TypeError, ValueError):
        issues.append(
            _issue(
                "OUTLINE_CONTRACT_INVALID",
                "大纲合同未通过哈希、页数或教学点覆盖校验。",
                "error",
            )
        )
        return {
            "status": "failed",
            "requiredCoverageCount": 0,
            "omittedCoverageCount": 0,
            "coveredSlideCount": 0,
            "issues": issues,
        }
    requirements = list(validated.get("coverageRequirements") or [])
    slides = list(validated.get("slides") or [])
    return {
        "status": "passed",
        "requiredCoverageCount": sum(
            item.get("status") == "required" for item in requirements
        ),
        "omittedCoverageCount": sum(
            item.get("status") == "omitted" for item in requirements
        ),
        "coveredSlideCount": sum(
            bool(slide.get("coverageRefs")) for slide in slides
        ),
        "issues": [],
    }


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _pptx_evidence(
    pptx_path: str | Path | None,
    expected_slide_count: int,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    if pptx_path is None:
        return {"status": "not_provided"}, []
    path = Path(pptx_path)
    issues: list[dict[str, Any]] = []
    if not path.is_file():
        issues.append(
            _issue(
                "PPTX_NOT_FOUND",
                "质量报告对应的 PPTX 文件不存在。",
                "error",
            )
        )
        return {"status": "failed", "filename": path.name}, issues
    try:
        with zipfile.ZipFile(path) as archive:
            bad_member = archive.testzip()
            slide_count = sum(
                1 for name in archive.namelist() if _PPTX_SLIDE.fullmatch(name)
            )
    except (OSError, zipfile.BadZipFile):
        issues.append(
            _issue(
                "PPTX_PACKAGE_INVALID",
                "质量报告对应的 PPTX 不是可读取的 OpenXML 包。",
                "error",
            )
        )
        return {"status": "failed", "filename": path.name}, issues
    if bad_member:
        issues.append(
            _issue(
                "PPTX_CRC_FAILED",
                "PPTX 包内存在 CRC 校验失败的成员。",
                "error",
            )
        )
    if slide_count != expected_slide_count:
        issues.append(
            _issue(
                "PPTX_SLIDE_COUNT_MISMATCH",
                "PPTX 页数与场景 JSON 不一致。",
                "error",
                detail={
                    "expectedSlideCount": expected_slide_count,
                    "actualSlideCount": slide_count,
                },
            )
        )
    return {
        "status": _check_status(issues),
        "filename": path.name,
        "sha256": _file_sha256(path),
        "slideCount": slide_count,
        "sizeBytes": path.stat().st_size,
    }, issues


def build_quality_report(
    deck: Mapping[str, Any],
    pptx_path: str | Path | None = None,
) -> dict[str, Any]:
    """返回不含课件正文和媒体数据的课堂 PPT 质量报告。"""

    slides = _slides(deck)
    checks = {
        "outlineCoverage": _outline_coverage_check(deck),
        "fontSize": _font_size_check(deck),
        "themeColors": _theme_color_check(deck),
        "placeholderGraphics": _placeholder_check(deck),
        "textOverflow": _text_overflow_check(deck),
    }
    artifact, artifact_issues = _pptx_evidence(pptx_path, len(slides))
    issues = [
        issue
        for check in checks.values()
        for issue in check.get("issues", [])
        if isinstance(issue, Mapping)
    ]
    issues.extend(artifact_issues)
    error_count = sum(issue.get("severity") == "error" for issue in issues)
    warning_count = sum(issue.get("severity") == "warning" for issue in issues)
    status = (
        "failed"
        if error_count
        else "needs_attention"
        if warning_count
        else "passed"
    )
    return {
        "schemaVersion": QUALITY_SCHEMA_VERSION,
        "deckId": str(deck.get("deckId") or ""),
        "deckVersion": int(deck.get("version") or 0),
        "sourceSchemaVersion": str(deck.get("schemaVersion") or ""),
        "slideCount": len(slides),
        "status": status,
        "success": status == "passed",
        "summary": {
            "errorCount": error_count,
            "warningCount": warning_count,
            "checksPassed": sum(
                check.get("status") == "passed" for check in checks.values()
            ),
            "checksTotal": len(checks),
        },
        "artifact": artifact,
        "checks": checks,
        "privacy": {
            "slideTextIncluded": False,
            "mediaDataIncluded": False,
            "absolutePathsIncluded": False,
        },
    }


def write_quality_report(
    report: Mapping[str, Any],
    destination: str | Path,
) -> Path:
    """原子写入 JSON 报告，避免留下半截文件。"""

    path = Path(destination)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(dict(report), ensure_ascii=False, indent=2) + "\n"
    with tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        dir=path.parent,
        prefix=f".{path.name}.",
        suffix=".tmp",
        delete=False,
    ) as handle:
        handle.write(payload)
        temporary = Path(handle.name)
    temporary.replace(path)
    return path


__all__ = [
    "MIN_TABLE_FONT_PT",
    "QUALITY_SCHEMA_VERSION",
    "ROLE_MIN_FONT_PT",
    "build_quality_report",
    "write_quality_report",
]
