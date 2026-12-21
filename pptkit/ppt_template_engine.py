# 例句朗读文本不在问句后面多加句号（不然会拼出“你叫什么名字？。”）；
# 辨音对比的朗读读提示里的汉字（读拼音的话，配音把 jiǎng/jiàng 都读成“讲”，声调对比就没了）。
"""综合课 PPT 槽位模板引擎（三套主题）。

设计约定（不可随意更改）：
- 色彩语义三套主题通用：绿=生词、蓝=语法、橙=课文、红=活动/操练。
- 字体：栏目/大标题宋体（SimSun）、田字格示范大字宋体、正文黑体
  （Microsoft YaHei）、例句楷体（KaiTi）、拼音与英文 Times New Roman。
- 模型今后只提供"页型 + 槽位内容"；坐标、字号、颜色全部由本引擎锁死。
- 元素 ID 用 uuid5 从 deckId+页键+槽位名派生：同一蓝图重复构建得到
  完全相同的 ID，精确修改（v4_ppt_delta 按 elementId 打补丁）和版本
  恢复才不会断。
- 输出完全合法的 openmaic-teacher-deck/1.0 场景（含 semanticMap），
  直接走现有 render_html / export_pptx / 验收 / 发布链路。

字号统一使用 pt；坐标仍使用 1000×562.5 的逻辑画布单位。
课堂正文最小 16pt；页型模板和导出器不得再用 CSS px 猜测 PPT 字号。
"""

from __future__ import annotations

import copy
import hashlib
import html
import math
import re
import uuid
from typing import Any, Callable

from pptkit.ppt_outline_contract import (
    IMAGE_SLOT_BY_PAGE_TYPE,
    validate_outline_contract,
)

VIEWPORT = 1000.0
CANVAS_HEIGHT = 562.5  # 1000 / (16/9)
MIN_TEXT_PT = 16.0
MAX_TEXT_PT = 180.0
THEME_VERSION = "1.0"
THEME_ORDER = ("daishan", "molan", "dunhuang")

SEMANTIC_ROLE_MIN_FONT_PT = {
    "deck.title": 50.0,
    "slide.title": 35.0,
    "slide.subtitle": 24.0,
    "content.heading": 24.0,
    "content.keyPoint": 24.0,
    "content.body": 16.0,
    "content.example": 16.0,
    "content.pinyin": 16.0,
    "content.translation": 16.0,
    "content.partOfSpeech": 16.0,
    "content.instruction": 16.0,
    "content.prompt": 16.0,
    "content.answer": 16.0,
    "chrome.sectionLabel": 12.0,
    "chrome.lessonName": 12.0,
    "metadata.teacher": 12.0,
    "navigation.pageNumber": 10.0,
    "decoration": 10.0,
}

DEFAULT_OVERFLOW_POLICY = (
    "rewrite_shorter",
    "switch_template",
    "split_slide",
    "reject",
)

_NAMESPACE = uuid.uuid5(uuid.NAMESPACE_URL, "v4://ppt-template-engine")

FONT_TITLE = "SimSun"
FONT_BODY = "Microsoft YaHei"
FONT_EXAMPLE = "KaiTi"
FONT_LATIN = "Times New Roman"

# ---------------------------------------------------------------------------
# 主题令牌（色值与定稿视觉稿逐一对应）
# ---------------------------------------------------------------------------

THEMES: dict[str, dict[str, Any]] = {
    "daishan": {
        "label": "黛山 · 水墨远黛",
        "bg": "#F6F4EE",
        "ink": "#2A2E33",
        "sub": "#7D8288",
        "line": "#E2DFD5",
        "band": None,
        "bandLine": None,
        "bandTextLight": False,
        "rule": "#E2DFD5",
        "lessonColor": None,
        "modules": {
            "vocab": {"main": "#4F7D6B", "deep": "#3A6152", "tint": "#E8EFEB"},
            "grammar": {"main": "#3F5C77", "deep": "#30475C", "tint": "#E7EDF2"},
            "text": {"main": "#C08442", "deep": "#8F5E2B", "tint": "#F5EBDA"},
            "activity": {"main": "#A34E58", "deep": "#7C3944", "tint": "#F3E6E8"},
        },
    },
    "molan": {
        "label": "墨蓝 · 沉稳雅正",
        "bg": "#F7F4EC",
        "ink": "#232F42",
        "sub": "#7C7668",
        "line": "#E2DBC9",
        "band": "#22395C",
        "bandLine": "#C2A15B",
        "bandTextLight": True,
        "rule": "#C2A15B",
        "lessonColor": "#C8D2E2",
        "modules": {
            "vocab": {"main": "#347A67", "deep": "#28604F", "tint": "#E7EFEA"},
            "grammar": {"main": "#3D6396", "deep": "#2E4C74", "tint": "#E8EDF4"},
            "text": {"main": "#B97F2E", "deep": "#8A5E20", "tint": "#F5ECDC"},
            "activity": {"main": "#9C4450", "deep": "#75333C", "tint": "#F2E6E7"},
        },
    },
    "dunhuang": {
        "label": "敦煌 · 暖沙石彩",
        "bg": "#F8F0E1",
        "ink": "#4A3826",
        "sub": "#9B7E56",
        "line": "#EBDCC0",
        "band": "#F2E5CC",
        "bandLine": "#C97E3D",
        "bandTextLight": False,
        "rule": "#EBDCC0",
        "lessonColor": None,
        "modules": {
            "vocab": {"main": "#57876C", "deep": "#3F6A52", "tint": "#E9F0E9"},
            "grammar": {"main": "#4A6D96", "deep": "#385478", "tint": "#E8EDF3"},
            "text": {"main": "#C97E3D", "deep": "#985E2B", "tint": "#F7EAD8"},
            "activity": {"main": "#AF5546", "deep": "#833F34", "tint": "#F4E5E1"},
        },
    },
}

MODULE_TAGS = {
    "vocab": ("生词", "New Words"),
    "grammar": ("语法", "Grammar"),
    "phonetics": ("语音", "Sound"),
    "text": ("课文", "Text"),
    "activity": ("活动", "Activity"),
    "drill": ("操练", "Practice"),
    "assessment": ("检测", "Assessment"),
    "culture": ("文化", "Culture"),
    "none": ("综合课", "Lesson"),
}

# 操练页归红色（活动模块色）
_MODULE_COLOR_KEY = {
    "phonetics": "grammar",
    "drill": "activity",
    "assessment": "activity",
    "culture": "text",
    "none": None,
}


def _blend(fg: str, bg: str, alpha: float) -> str:
    """把带透明度的颜色预混成实心 hex（HTML 与 PPTX 都只吃实心色）。"""

    f = fg.lstrip("#")
    b = bg.lstrip("#")
    mixed = [
        round(int(f[i : i + 2], 16) * alpha + int(b[i : i + 2], 16) * (1 - alpha))
        for i in (0, 2, 4)
    ]
    return "#" + "".join(f"{max(0, min(255, c)):02X}" for c in mixed)


def _module_colors(theme: dict[str, Any], module: str) -> dict[str, str]:
    key = _MODULE_COLOR_KEY.get(module, module)
    if key is None:
        return {
            "main": theme["sub"],
            "deep": theme["ink"],
            "tint": _blend(theme["line"], theme["bg"], 0.55),
        }
    return theme["modules"][key]


class _PageBuilder:
    """收集一页的元素并保证确定性 ID 与 semanticMap 完整。"""

    def __init__(self, deck_key: str, page_key: str, theme: dict[str, Any]):
        self.deck_key = deck_key
        self.page_key = page_key
        self.theme = theme
        self.elements: list[dict[str, Any]] = []
        self.audio_specs: list[dict[str, Any]] = []
        self._slots: set[str] = set()

    def audio_slot(
        self,
        slot: str,
        x: float,
        y: float,
        *,
        speech: str,
        label: str,
        voice_hint: str = "reading",
    ) -> None:
        """登记一个朗读音频槽位（44×44 小喇叭的落点与朗读文本）。

        模板阶段不产出任何画布元素——没有数据的假音频按钮是欺骗。
        媒体填充器（ppt_media_filler）拿到真实 TTS 后才据此创建
        audio 元素；未填充时页面保持干净。
        """

        if not str(speech).strip():
            raise ValueError(f"页面 {self.page_key} 音频槽位 {slot} 朗读文本为空")
        element_id = self._element_id(slot)
        self.audio_specs.append(
            {
                "slot": slot,
                "elementId": element_id,
                "left": x,
                "top": y,
                "width": 44,
                "height": 44,
                "speech": str(speech).strip(),
                "label": label,
                "voiceHint": voice_hint,
                "status": "unresolved",
            }
        )

    def _element_id(self, slot: str) -> str:
        if slot in self._slots:
            raise ValueError(f"页面 {self.page_key} 槽位重复：{slot}")
        self._slots.add(slot)
        return f"elm_{uuid.uuid5(_NAMESPACE, f'{self.deck_key}|{self.page_key}|{slot}')}"

    def text(
        self,
        slot: str,
        x: float,
        y: float,
        w: float,
        h: float,
        content: str,
        *,
        font_size_pt: float,
        role: str,
        font: str = FONT_BODY,
        color: str | None = None,
        bold: bool = False,
        align: str = "left",
        fill: str | None = None,
        name: str | None = None,
        max_lines: int | None = None,
        max_graphemes: int | None = None,
        minimum_font_pt: float | None = None,
        overflow_policy: tuple[str, ...] = DEFAULT_OVERFLOW_POLICY,
    ) -> None:
        if not str(content).strip():
            raise ValueError(f"页面 {self.page_key} 槽位 {slot} 文字为空")
        role_minimum = SEMANTIC_ROLE_MIN_FONT_PT.get(role, MIN_TEXT_PT)
        minimum_font_pt = (
            float(minimum_font_pt)
            if minimum_font_pt is not None
            else role_minimum
        )
        if font_size_pt < minimum_font_pt or font_size_pt > MAX_TEXT_PT:
            raise ValueError(
                f"页面 {self.page_key} 槽位 {slot} 字号 {font_size_pt}pt "
                f"超出 {minimum_font_pt:g}-{MAX_TEXT_PT:g}pt 范围"
            )
        color = color or self.theme["ink"]
        weight = "font-weight:700;" if bold else ""
        lines = html.escape(str(content)).replace("\n", "<br>")
        font_size_canvas = font_size_pt * 25 / 24
        available_height = max(h - 4.0, 1.0)
        derived_lines = max(
            1,
            math.floor(available_height / max(font_size_canvas * 1.05, 1.0)),
        )
        if role in {"deck.title", "slide.title", "navigation.pageNumber"} or role.startswith("chrome."):
            derived_lines = 1
        max_lines = int(max_lines or derived_lines)
        available_width = max(w - 12.0, 1.0)
        derived_graphemes = max(
            1,
            math.floor(
                available_width
                / max(font_size_canvas * 0.8, 1.0)
                * max_lines
            ),
        )
        max_graphemes = int(max_graphemes or derived_graphemes)
        self.elements.append(
            {
                "id": self._element_id(slot),
                "type": "text",
                "left": x,
                "top": y,
                "width": w,
                "height": h,
                "rotate": 0,
                "content": (
                    f'<p style="font-size:{font_size_pt:g}pt;{weight}'
                    f'text-align:{align};color:{color}">{lines}</p>'
                ),
                "fontSizePt": font_size_pt,
                "defaultFontName": font,
                "defaultColor": color,
                "semanticRole": role,
                "templateSlot": slot,
                "name": name or slot,
                "slotPolicy": {
                    "maxLines": max_lines,
                    "maxGraphemes": max_graphemes,
                    "preferredFontPt": font_size_pt,
                    "minimumFontPt": minimum_font_pt,
                    "overflowPolicy": list(overflow_policy),
                },
                **({"fill": fill} if fill else {}),
            }
        )

    def shape(
        self,
        slot: str,
        x: float,
        y: float,
        w: float,
        h: float,
        *,
        fill: str,
        role: str = "decoration",
        radius: float = 0,
        outline: dict[str, Any] | None = None,
        name: str | None = None,
        placeholder: dict[str, Any] | None = None,
    ) -> None:
        self.elements.append(
            {
                "id": self._element_id(slot),
                "type": "shape",
                "left": x,
                "top": y,
                "width": w,
                "height": h,
                "rotate": 0,
                "path": "M 0 0 L 1 0 L 1 1 L 0 1 Z",
                "viewBox": [1, 1],
                "fill": fill,
                "radius": radius,
                "outline": outline or {"style": "none"},
                "fixedRatio": False,
                "semanticRole": role,
                "templateSlot": slot,
                "name": name or slot,
                **({"placeholder": dict(placeholder)} if placeholder else {}),
            }
        )

    def hline(self, slot: str, x: float, y: float, w: float, *, color: str, width_px: int = 1, dashed: bool = False) -> None:
        self.elements.append(
            {
                "id": self._element_id(slot),
                "type": "line",
                "left": x,
                "top": y,
                "width": w,
                "height": 1,
                "rotate": 0,
                "color": color,
                "widthPx": width_px,
                **({"style": "dashed"} if dashed else {}),
                "semanticRole": "decoration",
                "templateSlot": slot,
                "name": slot,
            }
        )

    def vline(self, slot: str, x: float, y: float, h: float, *, color: str, width_px: int = 1, dashed: bool = False) -> None:
        self.elements.append(
            {
                "id": self._element_id(slot),
                "type": "line",
                "left": x,
                "top": y,
                "width": 1,
                "height": h,
                "rotate": 0,
                "color": color,
                "widthPx": width_px,
                **({"style": "dashed"} if dashed else {}),
                "semanticRole": "decoration",
                "templateSlot": slot,
                "name": slot,
            }
        )

    def table(
        self,
        slot: str,
        x: float,
        y: float,
        w: float,
        h: float,
        rows: list[list[dict[str, Any]]],
        *,
        col_widths: list[float],
        name: str | None = None,
    ) -> None:
        self.elements.append(
            {
                "id": self._element_id(slot),
                "type": "table",
                "left": x,
                "top": y,
                "width": w,
                "height": h,
                "rotate": 0,
                "data": rows,
                "colWidths": col_widths,
                "outline": {"color": self.theme["line"], "width": 1},
                "semanticRole": "data.table",
                "templateSlot": slot,
                "name": name or slot,
            }
        )


def _chrome(
    b: _PageBuilder,
    theme: dict[str, Any],
    module: str,
    *,
    lesson_label: str,
    page_no: int,
) -> None:
    """标准页顶部栏目条 + 右下页码。封面/章节页不用。"""

    colors = _module_colors(theme, module)
    tag_zh, tag_en = MODULE_TAGS[module]
    # 三套主题共享完全相同的逻辑槽位；无色带主题用背景色和细分隔线着色，
    # 主题切换因此只改样式值，不增加、删除或改名元素。
    b.shape(
        "chrome.band",
        0,
        0,
        VIEWPORT,
        62,
        fill=theme["band"] or theme["bg"],
    )
    b.shape(
        "chrome.bandline",
        0,
        62,
        VIEWPORT,
        3,
        fill=theme["bandLine"] or theme["rule"],
    )
    b.shape("chrome.dot", 45, 21, 22, 22, fill=colors["main"], radius=4)
    tag_color = "#FFFFFF" if theme["bandTextLight"] else colors["deep"]
    b.text(
        "chrome.tag",
        78,
        14,
        360,
        36,
        f"{tag_zh} {tag_en}",
        font_size_pt=30,
        role="chrome.sectionLabel",
        font=FONT_TITLE,
        color=tag_color,
        bold=True,
        name="栏目",
    )
    lesson_color = theme["lessonColor"] if (theme["band"] and theme["lessonColor"]) else theme["sub"]
    b.text(
        "chrome.lesson",
        520,
        17,
        430,
        30,
        lesson_label,
        font_size_pt=22,
        role="chrome.lessonName",
        font=FONT_TITLE,
        color=lesson_color,
        align="right",
        name="课名",
    )
    b.text(
        "chrome.pageno",
        910,
        524,
        66,
        28,
        f"{page_no:02d}",
        font_size_pt=22,
        role="navigation.pageNumber",
        color=theme["sub"],
        align="right",
        name="页码",
    )


def _image_slot(
    b: _PageBuilder,
    theme: dict[str, Any],
    colors: dict[str, str],
    slot: str,
    x: float,
    y: float,
    w: float,
    h: float,
    caption: str,
    *,
    requirement: dict[str, Any],
) -> None:
    """教师可执行的图片占位：用途、比例和最低分辨率都留在页面上。"""

    aspect_ratio = f"{w:g}:{h:g}"
    minimum_resolution = (
        f"{max(1200, round(w * 2))}x{max(450, round(h * 2))}"
    )
    b.shape(
        f"{slot}.frame",
        x,
        y,
        w,
        h,
        fill=_blend(colors["tint"], theme["bg"], 0.55),
        radius=4,
        outline={"color": _blend(colors["main"], theme["bg"], 0.45), "width": 2, "style": "dashed"},
        name="配图框",
        placeholder={
            "kind": "image",
            "status": "unresolved",
            "assetType": "image",
            "aspectRatio": aspect_ratio,
            "minimumResolution": minimum_resolution,
            "placeholderAllowed": True,
            "finalPlaceholderAllowed": False,
            "teachingPurpose": str(
                requirement.get("teachingPurpose") or ""
            ),
            "criticality": str(
                requirement.get("criticality") or "supporting"
            ),
        },
    )
    b.text(
        f"{slot}.caption",
        x + 28,
        y + 42,
        w - 56,
        max(80, h - 120),
        f"图片占位\n{str(caption).strip()[:90]}",
        font_size_pt=22,
        role="content.prompt",
        color=theme["sub"],
        align="center",
        name="配图说明",
    )
    b.text(
        f"{slot}.spec",
        x + 24,
        y + h - 58,
        w - 48,
        34,
        f"建议比例 {aspect_ratio} · 至少 {minimum_resolution}",
        font_size_pt=16,
        role="content.instruction",
        color=theme["sub"],
        align="center",
        name="配图规格",
    )


def _page_image_requirement(ctx: dict[str, Any]) -> dict[str, Any]:
    value = ctx.get("imageRequirement")
    return dict(value) if isinstance(value, dict) else {
        "required": False,
        "slot": "",
        "teachingPurpose": "",
        "criticality": "none",
        "status": "not_requested",
    }


# ---------------------------------------------------------------------------
# 23 种页型模板
# ---------------------------------------------------------------------------


def _tpl_cover(b: _PageBuilder, theme: dict[str, Any], slots: dict[str, Any], ctx: dict[str, Any]) -> None:
    m = theme["modules"]
    b.text(
        "cover.kicker",
        100,
        142,
        800,
        38,
        str(slots.get("kicker") or "国际中文 · 综合课"),
        font_size_pt=26,
        role="chrome.sectionLabel",
        font=FONT_TITLE,
        color=theme["sub"],
        align="center",
    )
    b.shape("cover.rule", 430, 196, 140, 3, fill=theme["rule"])
    b.text(
        "cover.title",
        100,
        216,
        800,
        130,
        str(slots["title"]),
        font_size_pt=110,
        role="deck.title",
        font=FONT_TITLE,
        bold=True,
        align="center",
    )
    title_en = str(slots.get("titleEn") or "").strip()
    if title_en:
        b.text(
            "cover.en",
            100,
            356,
            800,
            42,
            title_en,
            font_size_pt=30,
            role="content.translation",
            font=FONT_LATIN,
            color=theme["sub"],
            align="center",
        )
    for index, key in enumerate(("vocab", "grammar", "text", "activity")):
        b.shape(f"cover.mark{index + 1}", 452 + index * 26, 424, 18, 18, fill=m[key]["main"], radius=3)
    b.text(
        "cover.byline",
        100,
        468,
        800,
        34,
        str(slots.get("byline") or "执教：________"),
        font_size_pt=22,
        role="metadata.teacher",
        color=theme["sub"],
        align="center",
    )


def _tpl_objectives(b: _PageBuilder, theme: dict[str, Any], slots: dict[str, Any], ctx: dict[str, Any]) -> None:
    b.text(
        "obj.title",
        60,
        92,
        620,
        56,
        str(slots.get("title") or "教学内容与目标"),
        font_size_pt=40,
        role="slide.title",
        font=FONT_TITLE,
        bold=True,
    )
    cards = [
        ("vocab", "obj.vocab", str(slots.get("vocabHead") or "生词"), str(slots.get("vocabBody") or "").strip()),
        ("grammar", "obj.grammar", str(slots.get("grammarHead") or "语法"), str(slots.get("grammarBody") or "").strip()),
        ("text", "obj.text", str(slots.get("textHead") or "课文"), str(slots.get("textBody") or "").strip()),
    ]
    cards = [card for card in cards if card[3]]
    if not cards:
        cards = [
            (
                "activity",
                "obj.general",
                "本页重点",
                str(
                    slots.get("goal")
                    or ctx.get("contentBrief")
                    or ctx.get("teachingPurpose")
                    or "围绕本课目标开展学习"
                ),
            )
        ]
    gap = 28
    card_width = (880 - gap * (len(cards) - 1)) / len(cards)
    for index, (module, slot, head, body) in enumerate(cards):
        colors = theme["modules"][module]
        x = 60 + index * (card_width + gap)
        b.shape(f"{slot}.card", x, 166, card_width, 246, fill=colors["tint"], radius=6)
        b.shape(f"{slot}.bar", x, 166, card_width, 6, fill=colors["main"], radius=0)
        b.text(f"{slot}.head", x + 24, 190, card_width - 48, 40, head, font_size_pt=30, role="content.heading", font=FONT_TITLE, color=colors["deep"], bold=True)
        b.text(
            f"{slot}.body",
            x + 24,
            238,
            card_width - 48,
            168,
            body,
            font_size_pt=24,
            role="content.body",
            color=theme["ink"],
            max_lines=6,
        )
    goal_colors = theme["modules"]["activity"]
    b.shape("obj.goal", 60, 440, 880, 66, fill=_blend(goal_colors["tint"], theme["bg"], 0.6), radius=6)
    b.text(
        "obj.goalText",
        90,
        452,
        820,
        44,
        str(
            slots.get("goal")
            or ctx.get("teachingPurpose")
            or "学完本页后，能够完成相应课堂任务"
        ),
        font_size_pt=28,
        role="content.keyPoint",
        color=goal_colors["deep"],
        bold=True,
    )


def _tpl_warmup(b: _PageBuilder, theme: dict[str, Any], slots: dict[str, Any], ctx: dict[str, Any]) -> None:
    colors = _module_colors(theme, "none")
    image_requirement = _page_image_requirement(ctx)
    if image_requirement["required"]:
        _image_slot(
            b,
            theme,
            _module_colors(theme, "text"),
            "warm.img",
            60,
            108,
            520,
            400,
            str(slots["imagePrompt"]),
            requirement=image_requirement,
        )
    questions = list(slots["questions"])[:3]
    if not questions:
        raise ValueError("情境导入页需要 1-3 个问题")
    for index, question in enumerate(questions):
        y = 132 + index * 128
        index_x = 620 if image_requirement["required"] else 110
        question_x = 684 if image_requirement["required"] else 184
        question_width = 268 if image_requirement["required"] else 716
        b.text(
            f"warm.q{index + 1}.idx",
            index_x,
            y,
            48,
            48,
            "①②③"[index],
            font_size_pt=28,
            role="content.instruction",
            color=colors["deep"],
            align="center",
            fill=colors["tint"],
        )
        b.text(
            f"warm.q{index + 1}.zh",
            question_x,
            y - 6,
            question_width,
            110,
            str(question),
            font_size_pt=32,
            role="content.prompt",
            font=FONT_EXAMPLE,
            bold=True,
        )


def _tpl_visual_prompt(
    b: _PageBuilder,
    theme: dict[str, Any],
    slots: dict[str, Any],
    ctx: dict[str, Any],
) -> None:
    """通用视觉任务页：一张主视觉 + 少量观察/表达支架。"""

    colors = _module_colors(theme, str(ctx.get("module") or "activity"))
    requirement = _page_image_requirement(ctx)
    if not requirement["required"]:
        raise ValueError("视觉任务页必须由冻结大纲声明图片教学任务")
    b.text(
        "visual.title",
        60,
        92,
        880,
        54,
        str(slots.get("title") or ctx.get("pageTitle") or "看图说一说"),
        font_size_pt=42,
        role="slide.title",
        font=FONT_TITLE,
        bold=True,
    )
    _image_slot(
        b,
        theme,
        colors,
        "visual.img",
        60,
        166,
        560,
        326,
        str(
            slots.get("imagePrompt")
            or requirement.get("teachingPurpose")
            or "本页教学图片"
        ),
        requirement=requirement,
    )
    b.text(
        "visual.instruction",
        650,
        166,
        300,
        62,
        str(slots.get("instruction") or "观察图片，完成右侧任务"),
        font_size_pt=24,
        role="content.instruction",
        color=colors["deep"],
        bold=True,
    )
    prompts = [
        str(item).strip()
        for item in list(slots.get("prompts") or [])[:4]
        if str(item).strip()
    ]
    if not prompts:
        raise ValueError("视觉任务页需要 1-4 个观察或表达提示")
    for index, prompt in enumerate(prompts):
        y = 238 + index * 58
        b.text(
            f"visual.p{index + 1}.num",
            650,
            y,
            36,
            42,
            str(index + 1),
            font_size_pt=24,
            role="content.instruction",
            color="#FFFFFF",
            bold=True,
            align="center",
            fill=colors["main"],
        )
        b.text(
            f"visual.p{index + 1}.text",
            700,
            y - 4,
            250,
            58,
            prompt,
            font_size_pt=23,
            role="content.prompt",
            font=FONT_EXAMPLE,
            bold=True,
            max_lines=2,
            max_graphemes=20,
        )
    b.text(
        "visual.output",
        650,
        476,
        300,
        52,
        str(slots.get("outputLine") or "我看到____。"),
        font_size_pt=24,
        role="content.keyPoint",
        color=colors["deep"],
        bold=True,
        align="center",
        fill=colors["tint"],
    )


def _tpl_section(b: _PageBuilder, theme: dict[str, Any], slots: dict[str, Any], ctx: dict[str, Any]) -> None:
    module = str(slots["module"])
    colors = _module_colors(theme, module)
    b.text(
        "sec.part",
        100,
        148,
        800,
        42,
        str(slots["part"]),
        font_size_pt=30,
        role="chrome.sectionLabel",
        font=FONT_TITLE,
        color=colors["deep"],
        align="center",
    )
    b.shape("sec.ruleL", 250, 272, 120, 2, fill=theme["rule"])
    b.shape("sec.ruleR", 630, 272, 120, 2, fill=theme["rule"])
    b.text(
        "sec.title",
        100,
        212,
        800,
        124,
        str(slots["title"]),
        font_size_pt=100,
        role="slide.title",
        font=FONT_TITLE,
        bold=True,
        align="center",
    )
    b.text(
        "sec.en",
        100,
        352,
        800,
        42,
        str(slots["titleEn"]),
        font_size_pt=30,
        role="content.translation",
        font=FONT_LATIN,
        color=theme["sub"],
        align="center",
    )
    b.shape("sec.dot", 490, 414, 20, 20, fill=colors["main"], radius=4)


def _tpl_vocab_overview(b: _PageBuilder, theme: dict[str, Any], slots: dict[str, Any], ctx: dict[str, Any]) -> None:
    colors = theme["modules"]["vocab"]
    words = list(slots["words"])
    if not 3 <= len(words) <= 8:
        raise ValueError("生词总览一页放 3-8 个词")
    header_style = {"bold": True, "backcolor": colors["tint"], "color": colors["deep"], "fontSizePt": 20, "align": "center"}
    rows: list[list[dict[str, Any]]] = [
        [
            {"text": "生词", "style": header_style},
            {"text": "拼音", "style": header_style},
            {"text": "词性", "style": header_style},
            {"text": "意思", "style": header_style},
        ]
    ]
    for word in words:
        rows.append(
            [
                {"text": str(word["hanzi"]), "style": {"fontSizePt": 20, "align": "center", "bold": True, "color": theme["ink"], "backcolor": "#FFFFFF"}},
                {"text": str(word["pinyin"]), "style": {"fontSizePt": 18, "align": "center", "color": colors["deep"], "backcolor": "#FFFFFF"}},
                {"text": str(word["pos"]), "style": {"fontSizePt": 18, "align": "center", "color": theme["sub"], "backcolor": "#FFFFFF"}},
                {"text": str(word["gloss"]), "style": {"fontSizePt": 18, "align": "left", "color": theme["ink"], "backcolor": "#FFFFFF"}},
            ]
        )
    b.table("ov.table", 60, 112, 880, min(56 * len(rows), 396), rows, col_widths=[0.16, 0.22, 0.14, 0.48], name="生词总览")


def _tpl_vocab_word(b: _PageBuilder, theme: dict[str, Any], slots: dict[str, Any], ctx: dict[str, Any]) -> None:
    colors = theme["modules"]["vocab"]
    hanzi = str(slots["hanzi"]).strip()
    # 田字格同样用于展示人名、国名等短专名。不再用“最多两字”
    # 作为内容发布门，而是在固定 308×308 槽位内按字数选择字号。
    # 三、四字人名保持大字可读；更长内容也不拒绝，但守住 slide.title
    # 35pt 的技术底线。
    hanzi_count = max(1, len(hanzi))
    if hanzi_count == 1:
        hanzi_font_pt = 150.0
    elif hanzi_count == 2:
        hanzi_font_pt = 97.5
    else:
        hanzi_font_pt = max(35.0, 224.0 / hanzi_count)
    grid_line = _blend(colors["main"], theme["bg"], 0.36)
    b.shape(
        "word.tzg",
        60,
        112,
        308,
        308,
        fill="none",
        radius=0,
        outline={"color": _blend(colors["main"], theme["bg"], 0.42), "width": 2},
        name="田字格",
    )
    b.vline("word.tzg.v", 213.5, 126, 280, color=grid_line, dashed=True)
    b.hline("word.tzg.h", 74, 265.5, 280, color=grid_line, dashed=True)
    b.text(
        "word.hanzi",
        60,
        112,
        308,
        308,
        hanzi,
        font_size_pt=hanzi_font_pt,
        role="slide.title",
        font=FONT_TITLE,
        bold=True,
        align="center",
        name="示范大字",
    )
    b.text(
        "word.pinyin",
        60,
        432,
        308,
        50,
        str(slots["pinyin"]),
        font_size_pt=40,
        role="content.pinyin",
        font=FONT_LATIN,
        color=colors["deep"],
        align="center",
    )
    b.audio_slot(
        "word.audio",
        372,
        246,
        speech=hanzi,
        label=f"生词朗读：{hanzi}",
        voice_hint="word",
    )
    image_requirement = _page_image_requirement(ctx)
    if image_requirement["required"]:
        _image_slot(
            b,
            theme,
            colors,
            "word.img",
            420,
            112,
            530,
            148,
            str(slots["imagePrompt"]),
            requirement=image_requirement,
        )
    pos_y = 282 if image_requirement["required"] else 124
    meaning_y = 280 if image_requirement["required"] else 122
    gloss_y = 334 if image_requirement["required"] else 176
    panel_y = 374 if image_requirement["required"] else 228
    panel_height = 142 if image_requirement["required"] else 288
    example_start = 378 if image_requirement["required"] else 246
    example_step = 68 if image_requirement["required"] else 118
    b.text(
        "word.pos",
        420,
        pos_y,
        70,
        42,
        str(slots["pos"]),
        font_size_pt=28,
        role="content.partOfSpeech",
        color="#FFFFFF",
        bold=True,
        align="center",
        fill=colors["main"],
    )
    b.text("word.meaning", 504, meaning_y, 446, 46, str(slots["meaning"]), font_size_pt=36, role="content.body", bold=True)
    b.text(
        "word.gloss",
        420,
        gloss_y,
        530,
        34,
        str(slots["gloss"]),
        font_size_pt=24,
        role="content.translation",
        font=FONT_LATIN,
        color=theme["sub"],
    )
    examples = list(slots["examples"])[:2]
    if not examples:
        raise ValueError("单个生词页至少要有 1 个例句")
    b.shape("word.panel", 420, panel_y, 530, panel_height, fill=colors["tint"], radius=0)
    b.shape("word.panelbar", 420, panel_y, 8, panel_height, fill=colors["main"], radius=0)
    for index, example in enumerate(examples):
        y = example_start + index * example_step
        b.text(
            f"word.ex{index + 1}.zh",
            452,
            y,
            480,
            34,
            str(example["zh"]),
            font_size_pt=24,
            role="content.example",
            font=FONT_EXAMPLE,
            bold=True,
            max_lines=1,
        )
        b.text(
            f"word.ex{index + 1}.py",
            452,
            y + 36,
            480,
            26,
            str(example["pinyin"]),
            font_size_pt=16,
            role="content.pinyin",
            font=FONT_LATIN,
            color=theme["sub"],
            max_lines=1,
        )


def _spoken_sentence(text: Any) -> str:
    """例句连起来朗读：每句保留自己的句末标点，没有的补句号。"""
    text = str(text).strip()
    return text if text[-1:] in "。！？!?…" else text + "。"


def _contrast_speech(pair: dict[str, Any]) -> str:
    """辨音对比朗读一组：提示里写了两个汉字词（如“买 / 卖”）就读汉字。

    配音照拼音读会读错声调（qwen3-tts-flash 把 jiǎng、jiàng 都读成“讲”，
    wǔ、wù 都读成“五”），Instruct 模型拿到拼音还会乱编内容；汉字才读得准。
    """
    parts = [part.strip() for part in re.split(r"[/／]", str(pair.get("cue") or ""))]
    if len(parts) == 2 and all(re.fullmatch(r"[\u4e00-\u9fff]{1,4}", part) for part in parts):
        return f"{parts[0]}，{parts[1]}"
    return f"{pair['left']}，{pair['right']}"


def _tpl_vocab_example(b: _PageBuilder, theme: dict[str, Any], slots: dict[str, Any], ctx: dict[str, Any]) -> None:
    colors = theme["modules"]["vocab"]
    b.text("vex.hanzi", 60, 100, 150, 92, str(slots["hanzi"]), font_size_pt=64, role="slide.title", font=FONT_TITLE, bold=True)
    b.text("vex.pinyin", 220, 126, 200, 46, str(slots["pinyin"]), font_size_pt=32, role="content.pinyin", font=FONT_LATIN, color=colors["deep"])
    b.hline("vex.rule", 60, 206, 880, color=theme["line"])
    examples = list(slots["examples"])[:3]
    if len(examples) < 2:
        raise ValueError("例句页需要 2-3 个例句")
    b.audio_slot(
        "vex.audio",
        430,
        118,
        speech="".join(_spoken_sentence(item["zh"]) for item in examples),
        label=f"例句朗读：{slots['hanzi']}",
        voice_hint="examples",
    )
    for index, example in enumerate(examples):
        y = 226 + index * 98
        b.text(
            f"vex.e{index + 1}.idx",
            60,
            y,
            48,
            48,
            "①②③"[index],
            font_size_pt=28,
            role="content.instruction",
            color=colors["deep"],
            align="center",
            fill=colors["tint"],
        )
        b.text(f"vex.e{index + 1}.zh", 124, y - 4, 620, 54, str(example["zh"]), font_size_pt=42, role="content.example", font=FONT_EXAMPLE, bold=True)
        b.text(f"vex.e{index + 1}.py", 124, y + 52, 760, 36, str(example["pinyin"]), font_size_pt=24, role="content.pinyin", font=FONT_LATIN, color=theme["sub"])


def _tpl_vocab_review(b: _PageBuilder, theme: dict[str, Any], slots: dict[str, Any], ctx: dict[str, Any]) -> None:
    colors = theme["modules"]["vocab"]
    b.text("rev.rule", 60, 92, 880, 42, str(slots.get("instruction") or "看字读词：两人一组，互相检查"), font_size_pt=28, role="content.instruction", bold=True)
    words = list(slots["words"])
    if not 4 <= len(words) <= 6:
        raise ValueError("生词复习一页放 4-6 个词")
    for index, word in enumerate(words):
        col, row = index % 3, index // 3
        x, y = 60 + col * 300, 152 + row * 186
        b.shape(f"rev.w{index + 1}.card", x, y, 280, 170, fill=_blend(colors["tint"], theme["bg"], 0.7), radius=6, outline={"color": theme["line"], "width": 1})
        b.text(f"rev.w{index + 1}.hanzi", x, y + 16, 280, 94, str(word["hanzi"]), font_size_pt=64, role="content.keyPoint", font=FONT_TITLE, bold=True, align="center")
        b.text(f"rev.w{index + 1}.py", x, y + 118, 280, 38, str(word["pinyin"]), font_size_pt=24, role="content.pinyin", font=FONT_LATIN, color=colors["deep"], align="center")


def _grammar_chips(b: _PageBuilder, theme: dict[str, Any], colors: dict[str, str], slot: str, x: float, y: float, parts: list[str]) -> float:
    """公式芯片行：「月」＋「日/号」。返回行尾 x。"""

    cursor = x
    for index, part in enumerate(parts):
        text = str(part)
        if text in {"＋", "+", "→", "＝"}:
            b.text(f"{slot}.op{index}", cursor, y + 6, 44, 40, "＋" if text == "+" else text, font_size_pt=32, role="content.body", color=colors["main"], bold=True, align="center")
            cursor += 52
            continue
        width = 44 + 38 * len(text)
        b.text(
            f"{slot}.chip{index}",
            cursor,
            y,
            width,
            52,
            text,
            font_size_pt=34,
            role="content.keyPoint",
            color=colors["deep"],
            bold=True,
            align="center",
            fill=colors["tint"],
        )
        cursor += width + 12
    return cursor


def _tpl_grammar_point(b: _PageBuilder, theme: dict[str, Any], slots: dict[str, Any], ctx: dict[str, Any]) -> None:
    colors = theme["modules"]["grammar"]
    b.text("gp.title", 60, 98, 880, 62, str(slots["title"]), font_size_pt=46, role="slide.title", font=FONT_TITLE, bold=True)
    if slots.get("titleEn"):
        b.text(
            "gp.en",
            60,
            168,
            880,
            34,
            str(slots["titleEn"]),
            font_size_pt=24,
            role="content.translation",
            font=FONT_LATIN,
            color=theme["sub"],
            max_graphemes=60,
        )
    b.text("gp.label", 60, 236, 84, 40, "结构", font_size_pt=26, role="content.instruction", color="#FFFFFF", bold=True, align="center", fill=colors["main"])
    formulas = [list(f) for f in slots["formulas"]][:2]
    if not formulas:
        raise ValueError("语法结构页需要至少 1 条公式")
    _grammar_chips(b, theme, colors, "gp.f1", 168, 230, formulas[0])
    if len(formulas) > 1:
        _grammar_chips(b, theme, colors, "gp.f2", 168, 296, formulas[1])
    b.text("gp.explain", 60, 384, 880, 122, str(slots["explain"]), font_size_pt=30, role="content.body")


def _tpl_grammar_example(b: _PageBuilder, theme: dict[str, Any], slots: dict[str, Any], ctx: dict[str, Any]) -> None:
    colors = theme["modules"]["grammar"]
    b.text("gx.point", 60, 96, 880, 48, str(slots["point"]), font_size_pt=35, role="slide.title", font=FONT_TITLE, color=colors["deep"], bold=True)
    examples = list(slots["examples"])[:3]
    if len(examples) < 2:
        raise ValueError("语法例句页需要 2-3 个例句")
    for index, example in enumerate(examples):
        y = 176 + index * 110
        b.text(
            f"gx.e{index + 1}.idx",
            60,
            y,
            48,
            48,
            "①②③"[index],
            font_size_pt=28,
            role="content.instruction",
            color=colors["deep"],
            align="center",
            fill=colors["tint"],
        )
        b.text(f"gx.e{index + 1}.zh", 124, y - 4, 640, 54, str(example["zh"]), font_size_pt=40, role="content.example", font=FONT_EXAMPLE, bold=True)
        b.text(f"gx.e{index + 1}.py", 124, y + 50, 780, 36, str(example["pinyin"]), font_size_pt=24, role="content.pinyin", font=FONT_LATIN, color=theme["sub"])


def _tpl_grammar_check(b: _PageBuilder, theme: dict[str, Any], slots: dict[str, Any], ctx: dict[str, Any]) -> None:
    grammar = theme["modules"]["grammar"]
    wrong = theme["modules"]["activity"]
    b.text("gc.title", 60, 94, 880, 52, str(slots.get("title") or "对不对？"), font_size_pt=38, role="slide.title", font=FONT_TITLE, bold=True)
    b.shape("gc.okPanel", 60, 166, 430, 342, fill=_blend(grammar["tint"], theme["bg"], 0.8), radius=6)
    b.text("gc.okMark", 84, 184, 160, 44, "✓ 对", font_size_pt=30, role="content.heading", color=grammar["deep"], bold=True)
    b.shape("gc.noPanel", 510, 166, 430, 342, fill=_blend(wrong["tint"], theme["bg"], 0.8), radius=6)
    b.text("gc.noMark", 534, 184, 200, 44, "✗ 不对", font_size_pt=30, role="content.heading", color=wrong["deep"], bold=True)
    goods = list(slots["good"])[:2]
    bads = list(slots["bad"])[:2]
    if not goods or not bads:
        raise ValueError("正误辨析页两边都要有句子")
    for index, sentence in enumerate(goods):
        b.text(f"gc.good{index + 1}", 84, 248 + index * 118, 382, 96, str(sentence), font_size_pt=34, role="content.example", font=FONT_EXAMPLE, bold=True)
    for index, sentence in enumerate(bads):
        b.text(f"gc.bad{index + 1}", 534, 248 + index * 118, 382, 96, str(sentence), font_size_pt=34, role="content.example", font=FONT_EXAMPLE, bold=True)


def _tpl_text_dialogue(b: _PageBuilder, theme: dict[str, Any], slots: dict[str, Any], ctx: dict[str, Any]) -> None:
    colors = theme["modules"]["text"]
    lines = list(slots["lines"])[:4]
    if len(lines) < 2:
        raise ValueError("课文对话页需要 2-4 句")
    b.audio_slot(
        "dlg.audio",
        896,
        112,
        speech="\n".join(str(line["zh"]) for line in lines),
        label="课文对话朗读",
        voice_hint="dialogue",
    )
    for index, line in enumerate(lines):
        y = 108 + index * 102
        speaker = str(line["speaker"])
        is_a = index % 2 == 0
        b.text(
            f"dlg.l{index + 1}.spk",
            60,
            y + 2,
            116,
            48,
            speaker,
            font_size_pt=24,
            role="content.instruction",
            color="#FFFFFF" if is_a else colors["deep"],
            bold=True,
            align="center",
            fill=colors["main"] if is_a else colors["tint"],
        )
        b.text(f"dlg.l{index + 1}.zh", 192, y - 2, 632, 52, str(line["zh"]), font_size_pt=38, role="content.example", font=FONT_EXAMPLE, bold=True)
        b.text(f"dlg.l{index + 1}.py", 192, y + 54, 732, 34, str(line["pinyin"]), font_size_pt=22, role="content.pinyin", font=FONT_LATIN, color=theme["sub"])


def _tpl_drill(b: _PageBuilder, theme: dict[str, Any], slots: dict[str, Any], ctx: dict[str, Any]) -> None:
    colors = theme["modules"]["activity"]
    b.text("dr.rule", 60, 92, 880, 42, str(slots.get("instruction") or "替换练习：同桌轮流问答"), font_size_pt=28, role="content.instruction", bold=True)
    b.shape("dr.panel1", 60, 148, 880, 152, fill=_blend(colors["tint"], theme["bg"], 0.7), radius=6)
    b.text("dr.q1", 92, 164, 816, 56, str(slots["pattern1Q"]), font_size_pt=40, role="content.example", font=FONT_EXAMPLE, bold=True)
    b.text("dr.a1", 92, 228, 816, 56, str(slots["pattern1A"]), font_size_pt=40, role="content.example", font=FONT_EXAMPLE, bold=True, color=colors["deep"])
    substitutions1 = [str(item) for item in list(slots["substitutions1"])[:4]]
    if substitutions1:
        gap = 14.0
        width = (880.0 - gap * (len(substitutions1) - 1)) / len(substitutions1)
        for index, text in enumerate(substitutions1):
            b.text(
                f"dr.sub1.{index + 1}",
                60.0 + index * (width + gap),
                318,
                width,
                48,
                text,
                font_size_pt=28,
                role="content.keyPoint",
                color=colors["deep"],
                bold=True,
                align="center",
                fill=colors["tint"],
            )
    b.shape("dr.panel2", 60, 392, 880, 60, fill=_blend(colors["tint"], theme["bg"], 0.7), radius=6)
    b.text("dr.q2", 92, 396, 816, 52, str(slots["pattern2"]), font_size_pt=36, role="content.example", font=FONT_EXAMPLE, bold=True)
    # 第二组最多六项。原实现按文字长度横向累加，第三个稍长的拼音项就会
    # 把元素推到画布外并中断整份课件。这里使用最多三列、两行的稳定网格；
    # 内容长短只影响格内换行，不再改变画布坐标，也不再成为发布门。
    substitutions2 = [str(item) for item in list(slots["substitutions2"])[:6]]
    if substitutions2:
        columns = min(3, len(substitutions2))
        gap_x = 14.0
        gap_y = 6.0
        width = (880.0 - gap_x * (columns - 1)) / columns
        height = 40.0
        for index, text in enumerate(substitutions2):
            row, column = divmod(index, columns)
            b.text(
                f"dr.sub2.{index + 1}",
                60.0 + column * (width + gap_x),
                462.0 + row * (height + gap_y),
                width,
                height,
                text,
                font_size_pt=24,
                role="content.keyPoint",
                color=colors["deep"],
                bold=True,
                align="center",
                fill=colors["tint"],
            )


def _tpl_activity(b: _PageBuilder, theme: dict[str, Any], slots: dict[str, Any], ctx: dict[str, Any]) -> None:
    colors = theme["modules"]["activity"]
    b.text("act.title", 60, 96, 700, 58, str(slots["title"]), font_size_pt=44, role="slide.title", font=FONT_TITLE, bold=True)
    b.text("act.time", 790, 106, 160, 44, f"时间：{slots.get('minutes') or 8} 分钟", font_size_pt=24, role="content.instruction", color=colors["deep"], bold=True, align="center", fill=colors["tint"])
    steps = list(slots["steps"])[:3]
    if len(steps) < 2:
        raise ValueError("交际活动页需要 2-3 个步骤")
    for index, step in enumerate(steps):
        y = 188 + index * 82
        b.text(f"act.s{index + 1}.num", 60, y, 48, 48, str(index + 1), font_size_pt=28, role="content.instruction", color="#FFFFFF", bold=True, align="center", fill=colors["main"])
        b.text(f"act.s{index + 1}.text", 124, y - 2, 826, 56, str(step), font_size_pt=30, role="content.body")
    b.shape(
        "act.frame",
        124,
        436,
        700,
        72,
        fill="none",
        radius=6,
        outline={"color": _blend(colors["main"], theme["bg"], 0.5), "width": 2, "style": "dashed"},
    )
    b.text("act.report", 124, 436, 700, 72, str(slots["reportLine"]), font_size_pt=32, role="content.prompt", font=FONT_EXAMPLE, bold=True, align="center")


def _tpl_phonetics_focus(
    b: _PageBuilder,
    theme: dict[str, Any],
    slots: dict[str, Any],
    ctx: dict[str, Any],
) -> None:
    colors = theme["modules"]["grammar"]
    b.text(
        "pho.title",
        60,
        94,
        880,
        56,
        str(slots["title"]),
        font_size_pt=44,
        role="slide.title",
        font=FONT_TITLE,
        bold=True,
    )
    b.shape(
        "pho.symbolCard",
        60,
        172,
        270,
        248,
        fill=_blend(colors["tint"], theme["bg"], 0.7),
        radius=8,
        outline={"color": _blend(colors["main"], theme["bg"], 0.5), "width": 2},
    )
    b.text(
        "pho.symbol",
        60,
        188,
        270,
        152,
        str(slots["symbol"]),
        font_size_pt=112,
        role="content.keyPoint",
        font=FONT_LATIN,
        color=colors["deep"],
        bold=True,
        align="center",
    )
    b.text(
        "pho.symbolLabel",
        84,
        346,
        222,
        48,
        str(slots.get("symbolLabel") or "发音要点"),
        font_size_pt=26,
        role="content.heading",
        color=colors["deep"],
        bold=True,
        align="center",
    )
    b.text(
        "pho.rule",
        370,
        174,
        570,
        76,
        str(slots["rule"]),
        font_size_pt=34,
        role="content.keyPoint",
        font=FONT_TITLE,
        color=colors["deep"],
        bold=True,
    )
    b.text(
        "pho.tip",
        370,
        264,
        570,
        64,
        str(slots["articulationTip"]),
        font_size_pt=27,
        role="content.body",
    )
    examples = list(slots["examples"])[:4]
    if not 2 <= len(examples) <= 4:
        raise ValueError("语音要点页需要 2-4 个示例")
    speech = []
    for index, example in enumerate(examples):
        col, row = index % 2, index // 2
        x, y = 370 + col * 292, 344 + row * 82
        b.shape(
            f"pho.ex{index + 1}.card",
            x,
            y,
            276,
            68,
            fill=colors["tint"],
            radius=5,
        )
        b.text(
            f"pho.ex{index + 1}.py",
            x + 14,
            y + 7,
            118,
            50,
            str(example["pinyin"]),
            font_size_pt=28,
            role="content.pinyin",
            font=FONT_LATIN,
            color=colors["deep"],
            bold=True,
            align="center",
        )
        b.text(
            f"pho.ex{index + 1}.zh",
            x + 140,
            y + 7,
            122,
            50,
            str(example["hanzi"]),
            font_size_pt=28,
            role="content.example",
            font=FONT_EXAMPLE,
            bold=True,
            align="center",
        )
        speech.append(str(example["hanzi"]))
    b.audio_slot(
        "pho.audio",
        882,
        116,
        speech="，".join(speech),
        label=f"语音示例朗读：{slots['title']}",
        voice_hint="pronunciation",
    )


def _tpl_phonetics_contrast(
    b: _PageBuilder,
    theme: dict[str, Any],
    slots: dict[str, Any],
    ctx: dict[str, Any],
) -> None:
    colors = theme["modules"]["grammar"]
    b.text(
        "pc.title",
        60,
        94,
        880,
        56,
        str(slots["title"]),
        font_size_pt=44,
        role="slide.title",
        font=FONT_TITLE,
        bold=True,
    )
    b.text(
        "pc.instruction",
        60,
        154,
        880,
        42,
        str(slots.get("instruction") or "先听辨，再跟读，最后说出意思"),
        font_size_pt=26,
        role="content.instruction",
        color=theme["sub"],
    )
    pairs = list(slots["pairs"])[:4]
    if not 2 <= len(pairs) <= 4:
        raise ValueError("辨音操练页需要 2-4 组对比")
    for index, pair in enumerate(pairs):
        y = 210 + index * 70
        b.text(
            f"pc.p{index + 1}.num",
            60,
            y,
            44,
            44,
            str(index + 1),
            font_size_pt=24,
            role="content.instruction",
            color="#FFFFFF",
            bold=True,
            align="center",
            fill=colors["main"],
        )
        b.text(
            f"pc.p{index + 1}.left",
            128,
            y - 4,
            250,
            52,
            str(pair["left"]),
            font_size_pt=34,
            role="content.pinyin",
            font=FONT_LATIN,
            color=colors["deep"],
            bold=True,
            align="center",
            fill=colors["tint"],
        )
        b.text(
            f"pc.p{index + 1}.vs",
            396,
            y + 2,
            64,
            40,
            "↔",
            font_size_pt=28,
            role="content.instruction",
            color=colors["main"],
            bold=True,
            align="center",
        )
        b.text(
            f"pc.p{index + 1}.right",
            478,
            y - 4,
            250,
            52,
            str(pair["right"]),
            font_size_pt=34,
            role="content.pinyin",
            font=FONT_LATIN,
            color=colors["deep"],
            bold=True,
            align="center",
            fill=colors["tint"],
        )
        b.text(
            f"pc.p{index + 1}.cue",
            752,
            y - 2,
            188,
            50,
            str(pair["cue"]),
            font_size_pt=24,
            role="content.example",
            font=FONT_EXAMPLE,
            align="center",
        )
    b.shape(
        "pc.outputFrame",
        128,
        492,
        600,
        52,
        fill="none",
        radius=5,
        outline={"color": _blend(colors["main"], theme["bg"], 0.5), "width": 2, "style": "dashed"},
    )
    b.text(
        "pc.output",
        128,
        492,
        600,
        52,
        str(slots["outputPrompt"]),
        font_size_pt=26,
        role="content.prompt",
        font=FONT_EXAMPLE,
        bold=True,
        align="center",
    )
    b.audio_slot(
        "pc.audio",
        884,
        158,
        speech="；".join(_contrast_speech(pair) for pair in pairs),
        label=f"辨音对比朗读：{slots['title']}",
        voice_hint="pronunciation-contrast",
    )


def _tpl_text_reading(
    b: _PageBuilder,
    theme: dict[str, Any],
    slots: dict[str, Any],
    ctx: dict[str, Any],
) -> None:
    colors = theme["modules"]["text"]
    b.text(
        "tr.title",
        60,
        92,
        880,
        54,
        str(slots["title"]),
        font_size_pt=42,
        role="slide.title",
        font=FONT_TITLE,
        bold=True,
    )
    paragraphs = [str(item).strip() for item in list(slots["paragraphs"])[:3] if str(item).strip()]
    if not 1 <= len(paragraphs) <= 3:
        raise ValueError("课文整段呈现页需要 1-3 个短段落")
    b.shape(
        "tr.textPanel",
        60,
        164,
        630,
        344,
        fill=_blend(colors["tint"], theme["bg"], 0.6),
        radius=6,
    )
    paragraph_height = 300 / len(paragraphs)
    for index, paragraph in enumerate(paragraphs):
        b.text(
            f"tr.p{index + 1}",
            88,
            184 + index * paragraph_height,
            574,
            paragraph_height - 12,
            paragraph,
            font_size_pt=30,
            role="content.body",
            font=FONT_EXAMPLE,
            max_lines=3,
            max_graphemes=62,
        )
    keywords = [str(item).strip() for item in list(slots["keywords"])[:4] if str(item).strip()]
    if not 2 <= len(keywords) <= 4:
        raise ValueError("课文整段呈现页需要 2-4 个关键词")
    b.text(
        "tr.keywordLabel",
        724,
        170,
        216,
        38,
        str(slots.get("keywordLabel") or "阅读关键词"),
        font_size_pt=26,
        role="content.heading",
        color=colors["deep"],
        bold=True,
        align="center",
    )
    for index, keyword in enumerate(keywords):
        b.text(
            f"tr.k{index + 1}",
            724,
            224 + index * 64,
            216,
            48,
            keyword,
            font_size_pt=26,
            role="content.keyPoint",
            color=colors["deep"],
            bold=True,
            align="center",
            fill=colors["tint"],
        )
    b.audio_slot(
        "tr.audio",
        884,
        116,
        speech="\n".join(paragraphs),
        label=f"课文朗读：{slots['title']}",
        voice_hint="reading",
    )


def _tpl_text_comprehension(
    b: _PageBuilder,
    theme: dict[str, Any],
    slots: dict[str, Any],
    ctx: dict[str, Any],
) -> None:
    colors = theme["modules"]["text"]
    b.text(
        "tc.title",
        60,
        92,
        880,
        54,
        str(slots["title"]),
        font_size_pt=42,
        role="slide.title",
        font=FONT_TITLE,
        bold=True,
    )
    b.text(
        "tc.instruction",
        60,
        150,
        880,
        38,
        str(slots.get("instruction") or "读课文，和同伴讨论下面的问题"),
        font_size_pt=25,
        role="content.instruction",
        color=theme["sub"],
    )
    questions = [str(item).strip() for item in list(slots["questions"])[:4] if str(item).strip()]
    if not 3 <= len(questions) <= 4:
        raise ValueError("课文理解页需要 3-4 个问题")
    for index, question in enumerate(questions):
        col, row = index % 2, index // 2
        x, y = 60 + col * 450, 208 + row * 128
        b.shape(
            f"tc.q{index + 1}.card",
            x,
            y,
            430,
            108,
            fill=_blend(colors["tint"], theme["bg"], 0.7),
            radius=6,
            outline={"color": theme["line"], "width": 1},
        )
        b.text(
            f"tc.q{index + 1}.num",
            x + 18,
            y + 27,
            44,
            44,
            str(index + 1),
            font_size_pt=24,
            role="content.instruction",
            color="#FFFFFF",
            bold=True,
            align="center",
            fill=colors["main"],
        )
        b.text(
            f"tc.q{index + 1}.text",
            x + 78,
            y + 12,
            328,
            82,
            question,
            font_size_pt=27,
            role="content.prompt",
            font=FONT_EXAMPLE,
            bold=True,
        )
    b.shape(
        "tc.evidenceFrame",
        150,
        478,
        700,
        56,
        fill="none",
        radius=6,
        outline={"color": _blend(colors["main"], theme["bg"], 0.5), "width": 2, "style": "dashed"},
    )
    b.text(
        "tc.evidence",
        150,
        478,
        700,
        56,
        str(slots["evidencePrompt"]),
        font_size_pt=25,
        role="content.prompt",
        color=colors["deep"],
        bold=True,
        align="center",
    )


def _tpl_semi_open_practice(
    b: _PageBuilder,
    theme: dict[str, Any],
    slots: dict[str, Any],
    ctx: dict[str, Any],
) -> None:
    colors = theme["modules"]["activity"]
    b.text(
        "sop.title",
        60,
        92,
        880,
        54,
        str(slots["title"]),
        font_size_pt=42,
        role="slide.title",
        font=FONT_TITLE,
        bold=True,
    )
    b.text(
        "sop.instruction",
        60,
        150,
        880,
        38,
        str(slots["instruction"]),
        font_size_pt=25,
        role="content.instruction",
        color=theme["sub"],
    )
    b.shape(
        "sop.modelCard",
        60,
        206,
        880,
        82,
        fill=_blend(colors["tint"], theme["bg"], 0.7),
        radius=6,
    )
    b.text(
        "sop.modelLabel",
        82,
        222,
        94,
        42,
        "示例",
        font_size_pt=24,
        role="content.instruction",
        color="#FFFFFF",
        bold=True,
        align="center",
        fill=colors["main"],
    )
    b.text(
        "sop.model",
        198,
        218,
        714,
        50,
        str(slots["model"]),
        font_size_pt=31,
        role="content.example",
        font=FONT_EXAMPLE,
        bold=True,
    )
    prompts = [str(item).strip() for item in list(slots["prompts"])[:3] if str(item).strip()]
    if len(prompts) != 3:
        raise ValueError("半开放操练页需要 3 个信息提示")
    for index, prompt in enumerate(prompts):
        x = 60 + index * 300
        b.text(
            f"sop.p{index + 1}.num",
            x,
            322,
            42,
            42,
            str(index + 1),
            font_size_pt=24,
            role="content.instruction",
            color="#FFFFFF",
            bold=True,
            align="center",
            fill=colors["main"],
        )
        b.text(
            f"sop.p{index + 1}.text",
            x,
            376,
            280,
            72,
            prompt,
            font_size_pt=27,
            role="content.prompt",
            font=FONT_EXAMPLE,
            bold=True,
            align="center",
            fill=colors["tint"],
        )
    b.shape(
        "sop.outputFrame",
        160,
        474,
        680,
        58,
        fill="none",
        radius=6,
        outline={"color": _blend(colors["main"], theme["bg"], 0.5), "width": 2, "style": "dashed"},
    )
    b.text(
        "sop.output",
        160,
        474,
        680,
        58,
        str(slots["outputLine"]),
        font_size_pt=27,
        role="content.prompt",
        font=FONT_EXAMPLE,
        bold=True,
        align="center",
    )


def _tpl_assessment(
    b: _PageBuilder,
    theme: dict[str, Any],
    slots: dict[str, Any],
    ctx: dict[str, Any],
) -> None:
    colors = theme["modules"]["activity"]
    b.text(
        "asm.title",
        60,
        92,
        880,
        54,
        str(slots["title"]),
        font_size_pt=42,
        role="slide.title",
        font=FONT_TITLE,
        bold=True,
    )
    b.text(
        "asm.instruction",
        60,
        150,
        880,
        38,
        str(slots["instruction"]),
        font_size_pt=25,
        role="content.instruction",
        color=theme["sub"],
    )
    items = list(slots["items"])[:3]
    if not 2 <= len(items) <= 3:
        raise ValueError("课堂检测页需要 2-3 道题")
    for index, item in enumerate(items):
        y = 206 + index * 100
        choices = [str(value).strip() for value in list(item["choices"])[:3] if str(value).strip()]
        if not 2 <= len(choices) <= 3:
            raise ValueError("课堂检测题每题需要 2-3 个选项")
        b.shape(
            f"asm.i{index + 1}.card",
            60,
            y,
            880,
            84,
            fill=_blend(colors["tint"], theme["bg"], 0.7),
            radius=5,
        )
        b.text(
            f"asm.i{index + 1}.num",
            78,
            y + 20,
            44,
            44,
            str(index + 1),
            font_size_pt=23,
            role="content.instruction",
            color="#FFFFFF",
            bold=True,
            align="center",
            fill=colors["main"],
        )
        b.text(
            f"asm.i{index + 1}.prompt",
            142,
            y + 10,
            390,
            62,
            str(item["prompt"]),
            font_size_pt=25,
            role="content.prompt",
            font=FONT_EXAMPLE,
            bold=True,
        )
        choice_text = "　".join(
            f"{chr(65 + choice_index)}. {choice}"
            for choice_index, choice in enumerate(choices)
        )
        b.text(
            f"asm.i{index + 1}.choices",
            548,
            y + 14,
            368,
            56,
            choice_text,
            font_size_pt=22,
            role="content.body",
            align="center",
        )
    b.text(
        "asm.check",
        160,
        510,
        680,
        30,
        str(slots.get("checkPrompt") or "完成后和同伴说明理由"),
        font_size_pt=22,
        role="content.instruction",
        color=colors["deep"],
        bold=True,
        align="center",
    )


def _tpl_role_play(
    b: _PageBuilder,
    theme: dict[str, Any],
    slots: dict[str, Any],
    ctx: dict[str, Any],
) -> None:
    colors = theme["modules"]["activity"]
    b.text(
        "rp.title",
        60,
        92,
        700,
        54,
        str(slots["title"]),
        font_size_pt=42,
        role="slide.title",
        font=FONT_TITLE,
        bold=True,
    )
    b.text(
        "rp.time",
        790,
        100,
        150,
        42,
        f"{slots.get('minutes') or 6} 分钟",
        font_size_pt=24,
        role="content.instruction",
        color=colors["deep"],
        bold=True,
        align="center",
        fill=colors["tint"],
    )
    b.text(
        "rp.scenario",
        60,
        158,
        880,
        54,
        str(slots["scenario"]),
        font_size_pt=29,
        role="content.prompt",
        font=FONT_EXAMPLE,
        bold=True,
        align="center",
    )
    roles = list(slots["roles"])[:2]
    if len(roles) != 2:
        raise ValueError("角色扮演页必须有 2 个角色")
    for index, role in enumerate(roles):
        x = 60 + index * 450
        b.shape(
            f"rp.r{index + 1}.card",
            x,
            236,
            430,
            218,
            fill=_blend(colors["tint"], theme["bg"], 0.7),
            radius=7,
            outline={"color": theme["line"], "width": 1},
        )
        b.text(
            f"rp.r{index + 1}.name",
            x + 24,
            254,
            382,
            44,
            str(role["name"]),
            font_size_pt=30,
            role="content.heading",
            color=colors["deep"],
            bold=True,
            align="center",
        )
        b.text(
            f"rp.r{index + 1}.task",
            x + 28,
            314,
            374,
            62,
            str(role["task"]),
            font_size_pt=25,
            role="content.body",
            align="center",
        )
        b.text(
            f"rp.r{index + 1}.must",
            x + 28,
            392,
            374,
            46,
            f"必用：{role['mustUse']}",
            font_size_pt=24,
            role="content.keyPoint",
            color=colors["deep"],
            bold=True,
            align="center",
            fill=colors["tint"],
        )
    b.shape(
        "rp.outcomeFrame",
        160,
        482,
        680,
        54,
        fill="none",
        radius=6,
        outline={"color": _blend(colors["main"], theme["bg"], 0.5), "width": 2, "style": "dashed"},
    )
    b.text(
        "rp.outcome",
        160,
        482,
        680,
        54,
        str(slots["outcome"]),
        font_size_pt=25,
        role="content.prompt",
        font=FONT_EXAMPLE,
        bold=True,
        align="center",
    )


def _tpl_culture_compare(
    b: _PageBuilder,
    theme: dict[str, Any],
    slots: dict[str, Any],
    ctx: dict[str, Any],
) -> None:
    colors = theme["modules"]["text"]
    b.text(
        "cul.title",
        60,
        92,
        880,
        54,
        str(slots["title"]),
        font_size_pt=42,
        role="slide.title",
        font=FONT_TITLE,
        bold=True,
    )
    columns = [
        ("left", 60, str(slots["leftTitle"]), list(slots["leftPoints"])),
        ("right", 510, str(slots["rightTitle"]), list(slots["rightPoints"])),
    ]
    for side, x, heading, raw_points in columns:
        points = [str(item).strip() for item in raw_points[:3] if str(item).strip()]
        if not 2 <= len(points) <= 3:
            raise ValueError("文化比较页两栏都需要 2-3 个要点")
        b.shape(
            f"cul.{side}.card",
            x,
            176,
            430,
            284,
            fill=_blend(colors["tint"], theme["bg"], 0.7),
            radius=7,
            outline={"color": theme["line"], "width": 1},
        )
        b.text(
            f"cul.{side}.title",
            x + 24,
            196,
            382,
            48,
            heading,
            font_size_pt=30,
            role="content.heading",
            color=colors["deep"],
            bold=True,
            align="center",
        )
        for index, point in enumerate(points):
            y = 266 + index * 62
            b.shape(
                f"cul.{side}.p{index + 1}.dot",
                x + 34,
                y + 12,
                14,
                14,
                fill=colors["main"],
                radius=3,
            )
            b.text(
                f"cul.{side}.p{index + 1}.text",
                x + 64,
                y,
                334,
                46,
                point,
                font_size_pt=24,
                role="content.body",
            )
    b.shape(
        "cul.questionFrame",
        120,
        486,
        760,
        54,
        fill="none",
        radius=6,
        outline={"color": _blend(colors["main"], theme["bg"], 0.5), "width": 2, "style": "dashed"},
    )
    b.text(
        "cul.question",
        120,
        486,
        760,
        54,
        str(slots["discussionQuestion"]),
        font_size_pt=25,
        role="content.prompt",
        font=FONT_EXAMPLE,
        bold=True,
        align="center",
    )


def _tpl_summary(b: _PageBuilder, theme: dict[str, Any], slots: dict[str, Any], ctx: dict[str, Any]) -> None:
    b.text("sum.title", 60, 96, 880, 58, str(slots.get("title") or "今天我学会了"), font_size_pt=44, role="slide.title", font=FONT_TITLE, bold=True)
    rows = [
        ("vocab", "sum.vocab", str(slots["vocabLine"])),
        ("grammar", "sum.grammar", str(slots["grammarLine"])),
        ("activity", "sum.comm", str(slots["commLine"])),
    ]
    for index, (module, slot, line) in enumerate(rows):
        colors = theme["modules"][module]
        y = 182 + index * 64
        b.shape(f"{slot}.dot", 64, y + 14, 16, 16, fill=colors["main"], radius=3)
        b.text(f"{slot}.text", 100, y, 850, 48, line, font_size_pt=30, role="content.body")
    b.shape("sum.exit", 60, 388, 880, 120, fill=_blend(theme["line"], theme["bg"], 0.5), radius=6, outline={"color": theme["line"], "width": 1})
    b.text("sum.exitLabel", 88, 400, 400, 34, "退出卡 Exit ticket", font_size_pt=22, role="content.instruction", font=FONT_TITLE, color=theme["sub"], bold=True)
    b.text("sum.exitLine", 88, 440, 824, 56, str(slots["exitLine"]), font_size_pt=38, role="content.prompt", font=FONT_EXAMPLE, bold=True)


def _tpl_dynamic(
    b: _PageBuilder,
    theme: dict[str, Any],
    slots: dict[str, Any],
    ctx: dict[str, Any],
) -> None:
    """按当前主题参数现场生成的通用内容页。"""

    colors = _module_colors(theme, str(ctx.get("module") or "activity"))
    title = str(
        slots.get("title") or ctx.get("pageTitle") or "课堂学习"
    ).strip()
    fallback_speech = str(ctx.get("fallbackAudioSpeech") or "").strip()
    if fallback_speech:
        # 这一页是从生词/语音/课文页降级来的。版式可以退成通用版，
        # 朗读不能退——那是本页的教学内容。
        b.audio_slot(
            "dyn.audio",
            372,
            246,
            speech=fallback_speech,
            label=f"课堂朗读：{fallback_speech[:12]}",
            voice_hint="word",
        )
    subtitle = str(slots.get("subtitle") or "").strip()
    body = str(
        slots.get("body")
        or ctx.get("contentBrief")
        or ctx.get("teachingPurpose")
        or "本页内容可根据课堂反馈继续调整"
    ).strip()
    raw_points = slots.get("keyPoints")
    key_points = (
        [str(item).strip() for item in raw_points if str(item).strip()][:4]
        if isinstance(raw_points, list)
        else []
    )
    prompt = str(slots.get("prompt") or "").strip()

    b.text(
        "dyn.title",
        60,
        92,
        880,
        58,
        title,
        font_size_pt=44,
        role="slide.title",
        font=FONT_TITLE,
        bold=True,
    )
    if subtitle:
        b.text(
            "dyn.subtitle",
            60,
            150,
            880,
            34,
            subtitle,
            font_size_pt=22,
            role="content.instruction",
            color=theme["sub"],
        )
    body_top = 196 if subtitle else 174
    body_height = 142 if key_points or prompt else 310
    b.shape(
        "dyn.body.card",
        60,
        body_top,
        880,
        body_height,
        fill=_blend(colors["tint"], theme["bg"], 0.65),
        radius=8,
        outline={"color": theme["line"], "width": 1},
    )
    b.text(
        "dyn.body",
        88,
        body_top + 22,
        824,
        body_height - 44,
        body,
        font_size_pt=28,
        role="content.body",
    )
    if key_points:
        point_top = body_top + body_height + 20
        point_width = (860 - 18 * (len(key_points) - 1)) / len(key_points)
        for index, point in enumerate(key_points):
            x = 70 + index * (point_width + 18)
            b.shape(
                f"dyn.point{index + 1}.card",
                x,
                point_top,
                point_width,
                88,
                fill=colors["tint"],
                radius=6,
            )
            b.text(
                f"dyn.point{index + 1}.text",
                x + 14,
                point_top + 12,
                point_width - 28,
                64,
                point,
                font_size_pt=24,
                role="content.keyPoint",
                bold=True,
                align="center",
            )
    if prompt:
        b.shape(
            "dyn.prompt.frame",
            100,
            478,
            800,
            58,
            fill="none",
            radius=6,
            outline={"color": colors["main"], "width": 2, "style": "dashed"},
        )
        b.text(
            "dyn.prompt",
            118,
            486,
            764,
            42,
            prompt,
            font_size_pt=25,
            role="content.prompt",
            font=FONT_EXAMPLE,
            bold=True,
            align="center",
        )


TEMPLATES: dict[str, dict[str, Any]] = {
    "cover": {"fn": _tpl_cover, "module": "none", "chrome": False, "type": "cover"},
    "objectives": {"fn": _tpl_objectives, "module": "none", "chrome": True, "type": "content"},
    "warmup": {"fn": _tpl_warmup, "module": "none", "chrome": True, "type": "content"},
    "section": {"fn": _tpl_section, "module": None, "chrome": False, "type": "content"},
    "vocab_overview": {"fn": _tpl_vocab_overview, "module": "vocab", "chrome": True, "type": "content"},
    "vocab_word": {"fn": _tpl_vocab_word, "module": "vocab", "chrome": True, "type": "content"},
    "vocab_example": {"fn": _tpl_vocab_example, "module": "vocab", "chrome": True, "type": "content"},
    "vocab_review": {"fn": _tpl_vocab_review, "module": "vocab", "chrome": True, "type": "content"},
    "grammar_point": {"fn": _tpl_grammar_point, "module": "grammar", "chrome": True, "type": "content"},
    "grammar_example": {"fn": _tpl_grammar_example, "module": "grammar", "chrome": True, "type": "content"},
    "grammar_check": {"fn": _tpl_grammar_check, "module": "grammar", "chrome": True, "type": "content"},
    "phonetics_focus": {"fn": _tpl_phonetics_focus, "module": "phonetics", "chrome": True, "type": "content"},
    "phonetics_contrast": {"fn": _tpl_phonetics_contrast, "module": "phonetics", "chrome": True, "type": "content"},
    "text_dialogue": {"fn": _tpl_text_dialogue, "module": "text", "chrome": True, "type": "content"},
    "text_reading": {"fn": _tpl_text_reading, "module": "text", "chrome": True, "type": "content"},
    "text_comprehension": {"fn": _tpl_text_comprehension, "module": "text", "chrome": True, "type": "content"},
    "drill": {"fn": _tpl_drill, "module": "drill", "chrome": True, "type": "content"},
    "semi_open_practice": {"fn": _tpl_semi_open_practice, "module": "drill", "chrome": True, "type": "content"},
    "assessment": {"fn": _tpl_assessment, "module": "assessment", "chrome": True, "type": "content"},
    "activity": {"fn": _tpl_activity, "module": "activity", "chrome": True, "type": "content"},
    "visual_prompt": {"fn": _tpl_visual_prompt, "module": "activity", "chrome": True, "type": "content"},
    "role_play": {"fn": _tpl_role_play, "module": "activity", "chrome": True, "type": "content"},
    "culture_compare": {"fn": _tpl_culture_compare, "module": "culture", "chrome": True, "type": "content"},
    "summary": {"fn": _tpl_summary, "module": "none", "chrome": True, "type": "content"},
    # dynamic 不是第 24 种教学功能页，而是现有功能模板无法装配时，
    # 继承当前主题参数生成的技术兜底页。
    "dynamic": {"fn": _tpl_dynamic, "module": "activity", "chrome": True, "type": "content"},
}


# ---------------------------------------------------------------------------
# 组装与校验
# ---------------------------------------------------------------------------


def _validate_canvas(page_key: str, elements: list[dict[str, Any]]) -> list[str]:
    """守住可导出的几何结构，但不再把内容/版式问题当发布硬门。

    模板自身算出的越界坐标会确定性收回画布，并留下内部 warning；字号、
    槽位溢出策略等内容判断只记录、不抛错。这样一页排得不够漂亮也能先
    交给教师，而不会让第 7 页拖垮后面的全部页面。
    """

    warnings: list[str] = []
    seen: set[str] = set()
    for element in elements:
        element_id = element["id"]
        if element_id in seen:
            raise ValueError(f"页面 {page_key} 元素 ID 重复：{element_id}")
        seen.add(element_id)
        left, top = float(element["left"]), float(element["top"])
        width, height = float(element["width"]), float(element["height"])
        if width <= 0 or height <= 0:
            raise ValueError(f"页面 {page_key} 元素 {element['templateSlot']} 尺寸不是正数")
        if left < 0 or top < 0 or left + width > VIEWPORT + 0.001 or top + height > CANVAS_HEIGHT + 0.001:
            old_geometry = (left, top, width, height)
            left = max(0.0, min(left, VIEWPORT - 1.0))
            top = max(0.0, min(top, CANVAS_HEIGHT - 1.0))
            width = max(1.0, min(width, VIEWPORT - left))
            height = max(1.0, min(height, CANVAS_HEIGHT - top))
            element.update(
                {"left": left, "top": top, "width": width, "height": height}
            )
            warnings.append(
                f"页面 {page_key} 元素 {element['templateSlot']} 已从越界坐标 "
                f"{old_geometry} 自动收回画布"
            )
        if element["type"] == "text":
            size_pt = float(element.get("fontSizePt") or 0)
            role = str(element.get("semanticRole") or "")
            minimum_pt = SEMANTIC_ROLE_MIN_FONT_PT.get(role, MIN_TEXT_PT)
            if size_pt < minimum_pt:
                warnings.append(
                    f"页面 {page_key} 元素 {element['templateSlot']} 字号 "
                    f"{size_pt:g}pt 低于建议值 {minimum_pt:g}pt"
                )
            policy = element.get("slotPolicy")
            if not isinstance(policy, dict) or not policy.get("overflowPolicy"):
                warnings.append(
                    f"页面 {page_key} 元素 {element['templateSlot']} "
                    "未声明文字溢出策略"
                )
    return warnings


def _semantic_map(elements: list[dict[str, Any]]) -> dict[str, list[str]]:
    by_role: dict[str, list[str]] = {}
    for element in elements:
        by_role.setdefault(str(element["semanticRole"]), []).append(str(element["id"]))
    return by_role


def build_slide(
    deck_key: str,
    theme_id: str,
    page: dict[str, Any],
    *,
    order: int,
    lesson_label: str,
) -> dict[str, Any]:
    theme = THEMES[theme_id]
    template_id = str(page.get("pageType") or page.get("template") or "")
    spec = TEMPLATES.get(template_id)
    if spec is None:
        raise ValueError(f"未知页型：{template_id}")
    page_key = str(page.get("slideKey") or page.get("key") or "")
    builder = _PageBuilder(deck_key, page_key, theme)
    module = page.get("module") or spec["module"] or "none"
    if spec["chrome"]:
        _chrome(builder, theme, str(module), lesson_label=lesson_label, page_no=order)
    ctx = {
        "lesson_label": lesson_label,
        "order": order,
        "module": str(module),
        "pageTitle": str(page.get("title") or "").strip(),
        "teachingPurpose": str(page.get("teachingPurpose") or "").strip(),
        "contentBrief": str(page.get("contentBrief") or "").strip(),
        # 兜底页保留原页型的朗读：文本来自冻结大纲，与版式无关。
        "fallbackAudioSpeech": str(page.get("fallbackAudioSpeech") or "").strip(),
    }
    image_required = bool(page.get("needsImage"))
    image_requirement = {
        "required": image_required,
        "slot": (
            IMAGE_SLOT_BY_PAGE_TYPE.get(template_id, "")
            if image_required
            else ""
        ),
        "teachingPurpose": str(
            page.get("imageTeachingPurpose") or ""
        ),
        "criticality": str(
            page.get("imageCriticality")
            or ("supporting" if image_required else "none")
        ),
        "status": "requested" if image_required else "not_requested",
    }
    ctx["imageRequirement"] = image_requirement
    spec["fn"](
        builder,
        theme,
        dict(page.get("screenContent") or page.get("slots") or {}),
        ctx,
    )
    layout_warnings = _validate_canvas(page_key, builder.elements)

    slide_id = f"sld_{uuid.uuid5(_NAMESPACE, f'{deck_key}|slide|{page_key}')}"
    modules = theme["modules"]
    canvas = {
        "id": f"tpl-{deck_key}-{page_key}",
        "viewportSize": VIEWPORT,
        "viewportRatio": 16 / 9,
        "theme": {
            "backgroundColor": theme["bg"],
            "themeColors": [modules[key]["main"] for key in ("vocab", "grammar", "text", "activity")],
            "fontColor": theme["ink"],
            "fontName": FONT_BODY,
        },
        "background": {"type": "solid", "color": theme["bg"]},
        "animations": [],
        "turningMode": "fade",
        "type": spec["type"],
        "script": str(page.get("teacherNotes") or page.get("notes") or ""),
        "elements": builder.elements,
        "semanticMap": {"byRole": _semantic_map(builder.elements)},
    }
    title = str(page.get("title") or page_key)
    return {
        "id": slide_id,
        "order": order,
        "title": title,
        "outline": {
            "id": f"{slide_id}_outline",
            "type": "slide",
            "title": title,
            "description": str(
                page.get("teacherNotes") or page.get("notes") or ""
            ),
            "keyPoints": [],
            "order": order,
        },
        "content": {
            "type": "slide",
            "schemaVersion": 1,
            "template": {
                "id": template_id,
                "theme": theme_id,
                "module": module,
                # 音频槽位是声明不是元素：没拿到真实 TTS 前页面上不出现
                # 假按钮；媒体填充器据此创建 audio 元素并翻转 status。
                "audioSlots": builder.audio_specs,
                "imageRequirement": image_requirement,
                # 只作为内部排版诊断，不是发布门。
                "layoutWarnings": layout_warnings,
                **(
                    {
                        "fallbackUsed": True,
                        "fallbackMode": "outline_dynamic",
                        "requestedTemplateId": str(page["requestedPageType"]),
                    }
                    if template_id == "dynamic"
                    and str(page.get("requestedPageType") or "").strip()
                    else {}
                ),
            },
            "canvas": canvas,
        },
    }


def select_theme(
    ppt_task_id: str,
    *,
    requested_theme_id: str | None = None,
    locked_theme: dict[str, Any] | None = None,
) -> dict[str, str]:
    """自动主题按任务 ID 确定性选择；已有主题锁优先于重新抽取。"""

    seed = str(ppt_task_id or "").strip()
    if locked_theme:
        locked_id = str(locked_theme.get("theme_id") or "").strip()
        if locked_id not in THEMES:
            raise ValueError("已有 PPT 的主题锁无效，不能静默重新选主题。")
        return {
            "theme_id": locked_id,
            "theme_version": str(
                locked_theme.get("theme_version") or THEME_VERSION
            ),
            "theme_seed": str(locked_theme.get("theme_seed") or seed),
            "theme_selection": str(
                locked_theme.get("theme_selection") or "automatic"
            ),
        }
    if requested_theme_id is not None:
        theme_id = str(requested_theme_id).strip()
        if theme_id not in THEMES:
            raise ValueError(
                f"未知主题：{theme_id}（可选：{'、'.join(THEME_ORDER)}）"
            )
        selection = "manual"
    else:
        if not seed:
            raise ValueError("自动搭配主题需要稳定的 ppt_task_id。")
        digest = hashlib.sha256(seed.encode("utf-8")).digest()
        theme_id = THEME_ORDER[int.from_bytes(digest[:8], "big") % len(THEME_ORDER)]
        selection = "automatic"
    return {
        "theme_id": theme_id,
        "theme_version": THEME_VERSION,
        "theme_seed": seed,
        "theme_selection": selection,
    }


def assemble_deck(
    contract: dict[str, Any],
    theme_meta: dict[str, str],
    slides: list[dict[str, Any]],
    *,
    generation: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """把已构建的页面记录组装成 deck 信封。

    generation 为 None 表示完整成稿；否则携带逐页事务的交付状态
    （partial/stopped：已完成页照常交付，绝不作废）。
    """

    if not slides:
        raise ValueError("至少需要一页已完成页面才能组装课件")
    selected_theme_id = str(theme_meta["theme_id"])
    created_at = str(contract.get("createdAt") or "2026-07-30T00:00:00+08:00")
    status = str((generation or {}).get("status") or "complete")
    degraded = status != "complete"
    deck = {
        "schemaVersion": "openmaic-teacher-deck/1.0",
        "deckId": f"v4-{contract['logicalDeckId']}",
        "version": 1,
        "revisionOf": None,
        "status": "draft",
        "title": str(contract.get("title") or "综合课课件"),
        "requirement": str(contract.get("requirement") or "模板引擎构建"),
        "materials": [],
        "generationMode": "template-engine/v2",
        "qualityStage": "template",
        "theme": theme_meta,
        "outlineContract": contract,
        "outlineContractSha256": contract["contractSha256"],
        "degraded": degraded,
        "warnings": [],
        "createdAt": created_at,
        "updatedAt": created_at,
        "media": [],
        "providers": {"layout": f"template-engine/{selected_theme_id}"},
        "progress": {"phase": "done", "detail": "模板引擎一次成型"},
        "slides": slides,
    }
    if generation is not None:
        deck["templateGeneration"] = dict(generation)
        deck["progress"] = {
            "phase": status,
            "detail": (
                f"逐页事务：完成 {generation.get('completedPages')}"
                f"/{generation.get('plannedPages')} 页"
            ),
        }
    return deck


def build_deck(
    outline_contract: dict[str, Any],
    theme_id: str | None = None,
    *,
    ppt_task_id: str | None = None,
    locked_theme: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """从已冻结 OutlineContract 一次构建完整 deck（要求所有页槽位齐全）。

    正式生成链路请用 ppt_template_pipeline.run_template_generation：
    它按"做一页、验一页、存一页"执行，支持部分交付与续做。
    """

    contract = validate_outline_contract(outline_contract)
    logical_deck_id = str(contract["logicalDeckId"])
    theme_meta = select_theme(
        ppt_task_id or logical_deck_id,
        requested_theme_id=theme_id,
        locked_theme=locked_theme,
    )
    selected_theme_id = theme_meta["theme_id"]
    pages = list(contract["slides"])
    if not 1 <= len(pages) <= 60:
        raise ValueError("课件必须在 1-60 页之间")
    keys = [str(page["slideKey"]) for page in pages]
    if len(set(keys)) != len(keys):
        raise ValueError("蓝图页键重复")
    lesson_label = str(contract.get("lessonLabel") or contract.get("title") or "")
    slides = [
        build_slide(
            logical_deck_id,
            selected_theme_id,
            page,
            order=index + 1,
            lesson_label=lesson_label,
        )
        for index, page in enumerate(pages)
    ]
    return assemble_deck(contract, theme_meta, slides)


def switch_theme(deck: dict[str, Any], requested_theme_id: str) -> dict[str, Any]:
    """创建只改变样式的 layout_revision；逻辑页面、元素 ID 和备注保持不变。"""

    contract = validate_outline_contract(dict(deck.get("outlineContract") or {}))
    revised = build_deck(
        contract,
        requested_theme_id,
        ppt_task_id=str(deck.get("deckId") or contract["logicalDeckId"]),
    )
    old_slides = {
        str(slide.get("id") or ""): slide
        for slide in deck.get("slides") or []
        if isinstance(slide, dict)
    }
    for new_slide in revised["slides"]:
        old_slide = old_slides.get(str(new_slide["id"]))
        if not old_slide:
            continue
        new_slide["title"] = str(old_slide.get("title") or new_slide["title"])
        old_outline = old_slide.get("outline")
        if isinstance(old_outline, dict):
            new_slide["outline"] = copy.deepcopy(old_outline)
        old_canvas = (
            old_slide.get("content", {}).get("canvas", {})
            if isinstance(old_slide.get("content"), dict)
            else {}
        )
        new_canvas = new_slide["content"]["canvas"]
        new_canvas["script"] = str(
            old_canvas.get("script") or new_canvas.get("script") or ""
        )
        old_elements = {
            str(element.get("id") or ""): element
            for element in old_canvas.get("elements") or []
            if isinstance(element, dict)
        }
        merged_elements: list[dict[str, Any]] = []
        for new_element in new_canvas["elements"]:
            old_element = old_elements.get(str(new_element["id"]))
            if not old_element:
                merged_elements.append(new_element)
                continue
            old_type = str(old_element.get("type") or "")
            new_type = str(new_element.get("type") or "")
            if old_type == new_type == "text":
                old_match = re.search(
                    r"<p\b[^>]*>(.*?)</p>",
                    str(old_element.get("content") or ""),
                    flags=re.IGNORECASE | re.DOTALL,
                )
                if old_match:
                    new_element["content"] = re.sub(
                        r"(<p\b[^>]*>).*?(</p>)",
                        lambda match: (
                            match.group(1)
                            + old_match.group(1)
                            + match.group(2)
                        ),
                        str(new_element.get("content") or ""),
                        count=1,
                        flags=re.IGNORECASE | re.DOTALL,
                    )
            elif old_type == new_type == "table":
                for new_row, old_row in zip(
                    new_element.get("data") or [],
                    old_element.get("data") or [],
                ):
                    if not isinstance(new_row, list) or not isinstance(old_row, list):
                        continue
                    for new_cell, old_cell in zip(new_row, old_row):
                        if isinstance(new_cell, dict) and isinstance(old_cell, dict):
                            new_cell["text"] = str(old_cell.get("text") or "")
            elif old_type in {"image", "audio", "video"}:
                media_element = copy.deepcopy(old_element)
                for key in (
                    "left",
                    "top",
                    "width",
                    "height",
                    "rotate",
                    "semanticRole",
                    "templateSlot",
                    "name",
                ):
                    if key in new_element:
                        media_element[key] = copy.deepcopy(new_element[key])
                new_element = media_element
            merged_elements.append(new_element)
        new_canvas["elements"] = merged_elements
        new_canvas["semanticMap"] = {"byRole": _semantic_map(merged_elements)}
    revised["version"] = int(deck.get("version") or 0) + 1
    revised["revisionOf"] = int(deck.get("version") or 0)
    revised["createdAt"] = str(deck.get("createdAt") or revised["createdAt"])
    revised["revisionType"] = "layout_revision"
    return revised


def available_templates() -> list[str]:
    return sorted(TEMPLATES)


def available_themes() -> list[dict[str, str]]:
    return [{"id": key, "label": value["label"]} for key, value in THEMES.items()]


__all__ = [
    "THEMES",
    "TEMPLATES",
    "THEME_ORDER",
    "THEME_VERSION",
    "SEMANTIC_ROLE_MIN_FONT_PT",
    "available_templates",
    "available_themes",
    "assemble_deck",
    "build_deck",
    "build_slide",
    "select_theme",
    "switch_theme",
]
