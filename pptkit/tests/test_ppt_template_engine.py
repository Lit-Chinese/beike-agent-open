"""模板引擎的合同测试：确定性 ID、语义地图、字号底线、色彩语义。"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from pptkit.ppt_template_engine import (
    CANVAS_HEIGHT,
    MIN_TEXT_PT,
    SEMANTIC_ROLE_MIN_FONT_PT,
    THEMES,
    VIEWPORT,
    available_templates,
    build_deck,
    build_slide,
    select_theme,
    switch_theme,
)
from pptkit.sample_jintianjihao import BLUEPRINT, OUTLINE_CONTRACT

ELEMENT_ID = re.compile(r"^elm_[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")
SLIDE_ID = re.compile(r"^sld_[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")


def _elements(deck):
    for slide in deck["slides"]:
        for element in slide["content"]["canvas"]["elements"]:
            yield slide, element


def test_deterministic_ids_across_rebuilds():
    first = build_deck(OUTLINE_CONTRACT, "daishan")
    second = build_deck(OUTLINE_CONTRACT, "daishan")
    assert first == second, "同一蓝图两次构建必须逐字节一致（精确修改与版本恢复依赖它）"


def test_ids_match_exporter_contract_and_unique():
    deck = build_deck(OUTLINE_CONTRACT, "molan")
    seen: set[str] = set()
    for slide in deck["slides"]:
        assert SLIDE_ID.match(slide["id"]), slide["id"]
        for element in slide["content"]["canvas"]["elements"]:
            assert ELEMENT_ID.match(element["id"]), element["id"]
            assert element["id"] not in seen
            seen.add(element["id"])


def test_semantic_map_is_complete():
    deck = build_deck(OUTLINE_CONTRACT, "dunhuang")
    for slide in deck["slides"]:
        canvas = slide["content"]["canvas"]
        mapped = {
            element_id
            for ids in canvas["semanticMap"]["byRole"].values()
            for element_id in ids
        }
        actual = {element["id"] for element in canvas["elements"]}
        assert mapped == actual


def test_geometry_stays_on_canvas():
    for theme_id in THEMES:
        deck = build_deck(OUTLINE_CONTRACT, theme_id)
        for slide, element in _elements(deck):
            left, top = float(element["left"]), float(element["top"])
            right = left + float(element["width"])
            bottom = top + float(element["height"])
            assert left >= 0 and top >= 0, (slide["title"], element["templateSlot"])
            assert right <= VIEWPORT + 0.001, (slide["title"], element["templateSlot"])
            assert bottom <= CANVAS_HEIGHT + 0.001, (slide["title"], element["templateSlot"])


def test_visual_prompt_accepts_one_real_task_and_has_placeholder_specs():
    slide = build_slide(
        "visual-contract-test",
        "dunhuang",
        {
            "slideKey": "family-photo-task",
            "pageType": "visual_prompt",
            "requestedPageType": "activity",
            "title": "介绍李小雨的家",
            "teachingPurpose": "看图介绍家庭成员",
            "module": "activity",
            "needsImage": True,
            "imageTeachingPurpose": "李小雨的全家福",
            "imageCriticality": "core",
            "teacherNotes": "让学生指着人物介绍",
            "screenContent": {
                "title": "介绍李小雨的家",
                "instruction": "看图并指着人物介绍",
                "prompts": ["这是谁？"],
                "outputLine": "这是____，她叫____。",
                "imagePrompt": "李小雨的全家福",
            },
        },
        order=6,
        lesson_label="第5课 · 我家有四个人",
    )
    elements = slide["content"]["canvas"]["elements"]
    placeholder = next(
        element for element in elements if element.get("placeholder")
    )
    visible_text = "\n".join(
        str(element.get("content") or "") for element in elements
    )

    assert placeholder["templateSlot"] == "visual.img.frame"
    assert placeholder["placeholder"]["criticality"] == "core"
    assert "图片占位" in visible_text
    assert "建议比例" in visible_text
    assert "AI配图位" not in visible_text


def test_visual_prompt_can_show_four_grounded_questions_without_dropping_media():
    slide = build_slide(
        "visual-four-prompts",
        "dunhuang",
        {
            "slideKey": "visual-four",
            "pageType": "visual_prompt",
            "title": "看图问答",
            "needsImage": True,
            "imageTeachingPurpose": "学生看图回答家庭成员问题",
            "imageCriticality": "core",
            "screenContent": {
                "title": "看图问答",
                "instruction": "看图回答。",
                "prompts": [
                    "她家有几个人？",
                    "这是谁？",
                    "她有哥哥吗？她有姐姐吗？",
                    "她有弟弟吗？她有妹妹吗？",
                ],
                "outputLine": "她家有____个人。",
                "imagePrompt": "家庭成员示意图",
            },
        },
        order=7,
        lesson_label="家庭课",
    )

    slots = {
        element["templateSlot"]
        for element in slide["content"]["canvas"]["elements"]
    }
    assert "visual.p4.text" in slots
    assert slide["content"]["template"]["imageRequirement"]["required"] is True


def test_warmup_accepts_one_grounded_question_without_padding_content():
    slide = build_slide(
        "warmup-single-question",
        "dunhuang",
        {
            "slideKey": "warmup",
            "pageType": "warmup",
            "title": "看图猜一猜",
            "needsImage": True,
            "imageTeachingPurpose": "学生看图猜人物",
            "imageCriticality": "core",
            "screenContent": {
                "questions": ["图里有谁？"],
                "imagePrompt": "课堂人物图",
            },
        },
        order=1,
        lesson_label="看图任务",
    )

    elements = slide["content"]["canvas"]["elements"]
    prompts = [
        element
        for element in elements
        if str(element.get("templateSlot") or "").startswith("warm.q")
        and str(element.get("templateSlot") or "").endswith(".zh")
    ]
    assert len(prompts) == 1
    assert any(element.get("placeholder") for element in elements)


def test_text_never_below_16pt_floor():
    deck = build_deck(OUTLINE_CONTRACT, "daishan")
    for slide, element in _elements(deck):
        if element["type"] != "text":
            continue
        size = float(element["fontSizePt"])
        role = element["semanticRole"]
        required = SEMANTIC_ROLE_MIN_FONT_PT.get(role, MIN_TEXT_PT)
        assert size >= required, (slide["title"], element["templateSlot"], size)
        assert "font-size:" in element["content"]
        assert "pt;" in element["content"]
        assert "px;" not in element["content"]
        assert element["slotPolicy"]["preferredFontPt"] == size
        assert element["slotPolicy"]["minimumFontPt"] == required
        assert element["slotPolicy"]["overflowPolicy"] == [
            "rewrite_shorter",
            "switch_template",
            "split_slide",
            "reject",
        ]


def test_colors_come_from_theme_palette_only():
    """每个主题里出现的颜色必须能追溯到该主题的令牌（含预混色）。"""

    from pptkit.ppt_template_engine import _blend  # noqa: PLC2701

    for theme_id, theme in THEMES.items():
        allowed = {"#FFFFFF", theme["bg"].upper(), theme["ink"].upper(), theme["sub"].upper(), theme["line"].upper(), theme["rule"].upper()}
        for value in (theme["band"], theme["bandLine"], theme["lessonColor"]):
            if value:
                allowed.add(value.upper())
        for colors in theme["modules"].values():
            allowed.update(v.upper() for v in colors.values())
            for alpha in (0.36, 0.42, 0.45, 0.5, 0.55, 0.6, 0.7, 0.8):
                allowed.add(_blend(colors["tint"], theme["bg"], alpha).upper())
                allowed.add(_blend(colors["main"], theme["bg"], alpha).upper())
        for alpha in (0.5, 0.55, 0.6):
            allowed.add(_blend(theme["line"], theme["bg"], alpha).upper())
        deck = build_deck(OUTLINE_CONTRACT, theme_id)
        for slide, element in _elements(deck):
            candidates = []
            if element["type"] == "text":
                candidates.append(re.search(r"color:(#[0-9A-Fa-f]{6})", element["content"]).group(1))
                if element.get("fill"):
                    candidates.append(element["fill"])
            elif element["type"] == "shape":
                if str(element.get("fill")).casefold() != "none":
                    candidates.append(element["fill"])
                outline = element.get("outline") or {}
                if outline.get("color"):
                    candidates.append(outline["color"])
            elif element["type"] == "line":
                candidates.append(element["color"])
            for color in candidates:
                assert color.upper() in allowed, (theme_id, slide["title"], element["templateSlot"], color)


def test_sample_blueprint_covers_non_visual_functional_templates():
    used = {page["template"] for page in BLUEPRINT["pages"]}
    # visual_prompt 由独立的大图占位用例覆盖；30页历史样板保持稳定，
    # 避免为了新增一个能力破坏三主题的既有视觉基线。
    functional_templates = set(available_templates()) - {
        "dynamic",
        "visual_prompt",
    }
    assert len(functional_templates) == 23
    assert used == functional_templates, used.symmetric_difference(
        functional_templates
    )
    assert len(BLUEPRINT["pages"]) == 30


def test_hidden_dynamic_fallback_builds_with_the_locked_theme():
    page = {
        "slideKey": "dynamic-fallback",
        "pageType": "dynamic",
        "requestedPageType": "teacher_custom_activity",
        "title": "现场生成的课堂活动",
        "module": "grammar",
        "teachingPurpose": "帮助学生使用“有”字句完成表达",
        "contentBrief": "两人互相介绍家庭成员",
        "screenContent": {
            "title": "家庭信息差",
            "body": "两人轮流提问并记录对方家庭成员。",
            "keyPoints": ["先问人数", "再问称谓"],
            "prompt": "你家有几口人？",
        },
        "needsImage": False,
        "imageTeachingPurpose": "",
        "imageCriticality": "none",
    }

    slide = build_slide(
        "dynamic-theme-test",
        "dunhuang",
        page,
        order=1,
        lesson_label="第五课",
    )

    assert slide["content"]["template"]["id"] == "dynamic"
    assert slide["content"]["template"]["theme"] == "dunhuang"
    assert slide["content"]["template"]["module"] == "grammar"
    slots = {
        element["templateSlot"]
        for element in slide["content"]["canvas"]["elements"]
    }
    assert {"dyn.title", "dyn.body", "dyn.prompt"} <= slots


def test_extension_adds_only_missing_functional_templates():
    added = {
        "phonetics_focus",
        "phonetics_contrast",
        "text_reading",
        "text_comprehension",
        "semi_open_practice",
        "assessment",
        "role_play",
        "culture_compare",
    }
    templates = set(available_templates())
    assert added <= templates
    assert "vocab_word" in templates, "已有田字格单字能力必须继续复用"
    assert not ({"hanzi_word", "character_word", "single_hanzi"} & templates)


@pytest.mark.parametrize(
    ("hanzi", "expected_font_pt"),
    (("李小雪", 224.0 / 3), ("欧阳小雪", 56.0)),
)
def test_vocab_word_accepts_person_name_with_adaptive_font(
    hanzi: str,
    expected_font_pt: float,
):
    page = {
        "slideKey": f"vocab-name-{len(hanzi)}",
        "pageType": "vocab_word",
        "title": f"专名：{hanzi}",
        "module": "vocab",
        "screenContent": {
            "hanzi": hanzi,
            "pinyin": "lǐ Xiǎoxuě",
            "pos": "专",
            "meaning": "人名",
            "gloss": "a person's name",
            "examples": [
                {"zh": "她叫李小雪。", "pinyin": "Tā jiào Lǐ Xiǎoxuě."}
            ],
        },
    }

    slide = build_slide(
        "v4-name-regression",
        "daishan",
        page,
        order=14,
        lesson_label="第五课",
    )

    hanzi_element = next(
        element
        for element in slide["content"]["canvas"]["elements"]
        if element.get("templateSlot") == "word.hanzi"
    )
    assert hanzi_element["fontSizePt"] == pytest.approx(expected_font_pt)
    assert hanzi in hanzi_element["content"]


def test_drill_long_tone_chips_stay_deliverable_and_on_canvas():
    """语音操练的长拼音项不能再让 dr.sub2.3 中断整份课件。"""

    slide = build_slide(
        "v6-drill-long-chips",
        "daishan",
        {
            "slideKey": "drill-tones",
            "pageType": "drill",
            "title": "语音练习",
            "module": "drill",
            "screenContent": {
                "instruction": "听辨声调后跟读",
                "pattern1Q": "Nǐ hǎo ma?",
                "pattern1A": "Wǒ hěn hǎo.",
                "substitutions1": ["你好", "我很好", "你也好", "大家好"],
                "pattern2": "先听一遍，再读出完整声调",
                "substitutions2": [
                    "nǐ hǎo（三声+三声）",
                    "nín hǎo（二声+三声）",
                    "lǐ lǎoshī hǎo（完整称呼）",
                    "wǒ yě hěn hǎo",
                    "xièxie nǐ",
                    "zàijiàn lǐ lǎoshī",
                ],
            },
        },
        order=7,
        lesson_label="第1课《你好》",
    )

    chips = [
        element
        for element in slide["content"]["canvas"]["elements"]
        if str(element.get("templateSlot") or "").startswith("dr.sub2.")
    ]
    assert len(chips) == 6
    assert any(element["templateSlot"] == "dr.sub2.3" for element in chips)
    assert all(
        float(element["left"]) + float(element["width"]) <= VIEWPORT + 0.001
        and float(element["top"]) + float(element["height"])
        <= CANVAS_HEIGHT + 0.001
        for element in chips
    )


def test_module_color_semantics():
    """生词页只能用绿系、语法页蓝系、课文页橙系、操练与活动红系。"""

    deck = build_deck(OUTLINE_CONTRACT, "daishan")
    theme = THEMES["daishan"]
    module_of = {
        "vocab_overview": "vocab",
        "vocab_word": "vocab",
        "vocab_example": "vocab",
        "vocab_review": "vocab",
        "grammar_point": "grammar",
        "grammar_example": "grammar",
        "phonetics_focus": "grammar",
        "phonetics_contrast": "grammar",
        "text_reading": "text",
        "text_dialogue": "text",
        "text_comprehension": "text",
        "drill": "activity",
        "semi_open_practice": "activity",
        "assessment": "activity",
        "activity": "activity",
        "role_play": "activity",
        "culture_compare": "text",
    }
    page_by_key = {page["key"]: page for page in BLUEPRINT["pages"]}
    for slide in deck["slides"]:
        template = slide["content"]["template"]["id"]
        expected = module_of.get(template)
        if expected is None:
            continue
        chrome_dot = next(
            element
            for element in slide["content"]["canvas"]["elements"]
            if element.get("templateSlot") == "chrome.dot"
        )
        assert chrome_dot["fill"].upper() == theme["modules"][expected]["main"].upper(), (
            slide["title"],
            template,
        )
        assert page_by_key  # 蓝图存在性防呆


def test_element_and_slide_ids_do_not_change_with_theme():
    decks = [build_deck(OUTLINE_CONTRACT, theme_id) for theme_id in THEMES]
    slide_ids = [[slide["id"] for slide in deck["slides"]] for deck in decks]
    element_ids = [
        [element["id"] for _, element in _elements(deck)]
        for deck in decks
    ]
    assert slide_ids[0] == slide_ids[1] == slide_ids[2]
    assert element_ids[0] == element_ids[1] == element_ids[2]


def test_theme_selection_is_reproducible_manual_and_lockable():
    automatic = select_theme("ppt_task_123")
    assert automatic == select_theme("ppt_task_123")
    assert automatic["theme_selection"] == "automatic"
    assert select_theme(
        "different-task",
        locked_theme=automatic,
    ) == automatic
    manual = select_theme("ppt_task_123", requested_theme_id="dunhuang")
    assert manual["theme_id"] == "dunhuang"
    assert manual["theme_selection"] == "manual"


def test_theme_switch_is_layout_only_and_keeps_logical_content():
    original = build_deck(OUTLINE_CONTRACT, "daishan")
    edited_slide = original["slides"][5]
    edited_slide["content"]["canvas"]["script"] = "教师刚补充的讲解备注"
    edited_example = next(
        element
        for element in edited_slide["content"]["canvas"]["elements"]
        if element.get("semanticRole") == "content.example"
    )
    edited_example["content"] = (
        '<p style="font-size:24pt;color:#2A2E33">刚修改的例句。</p>'
    )
    revised = switch_theme(original, "molan")
    assert revised["revisionType"] == "layout_revision"
    assert revised["version"] == original["version"] + 1
    assert revised["outlineContractSha256"] == original["outlineContractSha256"]
    for old_slide, new_slide in zip(original["slides"], revised["slides"]):
        assert old_slide["id"] == new_slide["id"]
        assert old_slide["title"] == new_slide["title"]
        assert old_slide["content"]["canvas"]["script"] == new_slide["content"]["canvas"]["script"]
        assert [
            (element["id"], element["templateSlot"])
            for element in old_slide["content"]["canvas"]["elements"]
        ] == [
            (element["id"], element["templateSlot"])
            for element in new_slide["content"]["canvas"]["elements"]
        ]
    revised_slide = revised["slides"][5]
    assert revised_slide["content"]["canvas"]["script"] == "教师刚补充的讲解备注"
    revised_example = next(
        element
        for element in revised_slide["content"]["canvas"]["elements"]
        if element["id"] == edited_example["id"]
    )
    assert "刚修改的例句。" in revised_example["content"]
    assert THEMES["molan"]["ink"] in revised_example["content"]
