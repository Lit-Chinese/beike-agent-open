"""蓝图智能体与正式链路接线测试（逐页事务版）。

覆盖：槽位说明书对齐、轻量大纲修复回路、单页填槽修复回路、
generate_ppt 完整/部分交付接线、开关行为、诚实失败。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from pptkit import (
    llm,
    ppt_blueprint_agent,
    ppt_media_filler,
    ppt_template_pipeline,
)
from pptkit.ppt_template_engine import TEMPLATES
from pptkit.sample_jintianjihao import BLUEPRINT


@pytest.fixture(autouse=True)
def _media_off_by_default(monkeypatch):
    """本模块聚焦蓝图与接线合同；媒体填充链路由专门用例单独开启。"""

    monkeypatch.setenv("V4_PPT_TEMPLATE_MEDIA", "0")


def _model_outline_json(*, strip_slots_for: set[str] | None = None) -> dict:
    """一份完整合法的大纲（模型视角）。默认每页自带 screenContent，
    从而逐页阶段零 LLM 调用；strip_slots_for 里的页走填槽 LLM。"""

    pages = []
    for page in BLUEPRINT["pages"]:
        row = {
            "slideKey": page["key"],
            "pageType": page["template"],
            "title": page["title"],
            "teachingPurpose": "覆盖样板页型",
            "contentBrief": f"{page['title']} 的内容提要",
            "teacherNotes": page.get("notes") or "",
            "coverageRefs": ["vocab:请"] if page["key"] == "word-qing" else [],
        }
        if not (strip_slots_for and page["key"] in strip_slots_for):
            row["screenContent"] = page["slots"]
        pages.append(row)
    return {
        "title": "今天几号",
        "lessonLabel": "第1课 · 今天几号",
        "coverageRequirements": [{"coverageRef": "vocab:请", "status": "required"}],
        "slides": pages,
    }


def test_slot_specs_cover_every_template_exactly():
    assert set(ppt_blueprint_agent.TEMPLATE_SLOT_SPECS) == set(TEMPLATES), (
        "槽位说明书与模板引擎页型清单漂移"
    )


def test_template_selection_families_cover_every_template_once():
    grouped = [
        page_type
        for page_types in ppt_blueprint_agent.PAGE_TYPE_FAMILIES.values()
        for page_type in page_types
    ]
    assert len(grouped) == len(set(grouped)), "同一页型不能归入多个功能族"
    assert set(grouped) == set(TEMPLATES), "页型选择逻辑与模板引擎清单漂移"
    assert len(set(grouped) - {"dynamic"}) == 24
    assert ppt_blueprint_agent.PAGE_TYPE_FAMILIES["动态兜底"] == ("dynamic",)
    manual = ppt_blueprint_agent.template_selection_manual()
    assert "找不到合适功能页时使用 dynamic" in manual
    assert "22页和30页都只是覆盖样板" in manual
    assert "单词或单字精讲统一复用 vocab_word" in manual


def test_draft_outline_success_and_page_menu_in_prompt():
    calls: list[list[dict]] = []

    def fake_model(messages):
        calls.append(messages)
        return json.dumps(_model_outline_json(), ensure_ascii=False)

    contract = ppt_blueprint_agent.draft_outline(
        requirement="做一份《今天几号》综合课课件",
        materials_text="生词：请",
        deck_key="v4-outline-ok",
        created_at="2026-07-30T10:00:00+08:00",
        model_call=fake_model,
    )
    assert contract["status"] == "confirmed"
    assert len(contract["slides"]) == len(BLUEPRINT["pages"])
    assert contract["contractSha256"]
    system_prompt = calls[0][0]["content"]
    assert "vocab_word" in system_prompt
    assert "找不到合适功能页时使用 dynamic" in system_prompt
    assert "压缩措辞 → 换预设页型 → 拆成两页 → 停止说明" in system_prompt


def test_draft_outline_repairs_once_then_fails_honestly():
    responses = [
        json.dumps({"title": "x", "slides": []}, ensure_ascii=False),
        json.dumps(_model_outline_json(), ensure_ascii=False),
    ]

    def repairing_model(messages):
        return responses.pop(0)

    contract = ppt_blueprint_agent.draft_outline(
        requirement="做课件",
        materials_text="",
        deck_key="v4-outline-repair",
        created_at="2026-07-30T10:00:00+08:00",
        model_call=repairing_model,
    )
    assert contract["confirmedPageCount"] == len(BLUEPRINT["pages"])

    with pytest.raises(ppt_blueprint_agent.BlueprintError, match="未生成任何版本"):
        ppt_blueprint_agent.draft_outline(
            requirement="做课件",
            materials_text="",
            deck_key="v4-outline-fail",
            created_at="2026-07-30T10:00:00+08:00",
            model_call=lambda messages: json.dumps({"slides": []}, ensure_ascii=False),
        )


def test_draft_outline_second_page_count_miss_is_compacted_not_discarded():
    """真模型两次都给31页时，20页明确要求不能因此整轮报废。"""

    outline = {
        "title": "你是哪国人",
        "lessonLabel": "第二课·你是哪国人",
        "coverageRequirements": [
            {"coverageRef": "grammar:不", "status": "required"},
            {"coverageRef": "grammar:也", "status": "required"},
        ],
        "slides": [
            {
                "slideKey": f"source-{index + 1}",
                "pageType": (
                    "cover"
                    if index == 0
                    else "summary"
                    if index == 30
                    else "dynamic"
                ),
                "title": f"原始第{index + 1}页",
                "teachingPurpose": f"教学作用{index + 1}",
                "contentBrief": f"页面内容{index + 1}",
                "coverageRefs": (
                    ["grammar:不"]
                    if index == 5
                    else ["grammar:也"]
                    if index == 18
                    else []
                ),
            }
            for index in range(31)
        ],
    }
    calls = 0

    def ignores_exact_count(messages):
        nonlocal calls
        calls += 1
        return json.dumps(outline, ensure_ascii=False)

    contract = ppt_blueprint_agent.draft_outline(
        requirement="基于这个PDF生成20页PPT",
        materials_text="第二课《你是哪国人》",
        deck_key="exact-count-compaction",
        page_count=20,
        created_at="2026-08-01T03:40:00+08:00",
        model_call=ignores_exact_count,
    )

    assert calls == 2
    assert contract["confirmedPageCount"] == 20
    assert len(contract["slides"]) == 20
    assert contract["pageCountSource"] == "teacher"
    assert {
        ref
        for slide in contract["slides"]
        for ref in slide["coverageRefs"]
    } == {"grammar:不", "grammar:也"}
    assert any(
        slide["requestedPageType"]
        for slide in contract["slides"]
        if slide["pageType"] == "dynamic"
    )


def test_draft_outline_coverage_miss_is_attached_not_discarded():
    """模型漏掉教材教学点时，首轮就应归一交付而不是重试或归零。"""

    required_refs = [
        "vocab:金淑美",
        "text:课文1",
        "phonetics:不的变调",
    ]
    outline = {
        "title": "你是哪国人",
        "lessonLabel": "第二课·你是哪国人",
        "coverageRequirements": [
            {"coverageRef": ref, "status": "required"} for ref in required_refs
        ],
        "slides": [
            {
                "slideKey": "cover",
                "pageType": "cover",
                "title": "你是哪国人",
                "teachingPurpose": "进入本课主题",
                "contentBrief": "课题封面",
                "coverageRefs": [],
            },
            {
                "slideKey": "vocab",
                "pageType": "vocab_overview",
                "title": "重点词汇",
                "teachingPurpose": "学习生词",
                "contentBrief": "国籍与人名",
                "coverageRefs": [],
            },
            {
                "slideKey": "phonetics",
                "pageType": "phonetics_focus",
                "title": "语音练习",
                "teachingPurpose": "练习语音",
                "contentBrief": "语音操练",
                "coverageRefs": [],
            },
            {
                "slideKey": "text",
                "pageType": "text_dialogue",
                "title": "课文",
                "teachingPurpose": "理解对话",
                "contentBrief": "对话理解",
                "coverageRefs": [],
            },
        ],
    }
    calls = 0

    def misses_required_coverage(messages):
        nonlocal calls
        calls += 1
        return json.dumps(outline, ensure_ascii=False)

    contract = ppt_blueprint_agent.draft_outline(
        requirement="基于这个PDF生成4页PPT",
        materials_text="第二课《你是哪国人》",
        deck_key="coverage-auto-attach",
        page_count=4,
        created_at="2026-08-01T04:00:00+08:00",
        model_call=misses_required_coverage,
    )

    assert calls == 1
    assert len(contract["slides"]) == 4
    assert {
        ref
        for slide in contract["slides"]
        for ref in slide["coverageRefs"]
    } == set(required_refs)
    assert "补充教学点：金淑美" in next(
        slide for slide in contract["slides"] if slide["slideKey"] == "vocab"
    )["contentBrief"]
    assert "补充教学点：课文1" in next(
        slide for slide in contract["slides"] if slide["slideKey"] == "text"
    )["contentBrief"]
    assert "补充教学点：不的变调" in next(
        slide for slide in contract["slides"] if slide["slideKey"] == "phonetics"
    )["contentBrief"]


def test_default_outline_repair_reuses_text_model(monkeypatch):
    calls: list[str] = []

    def broken_primary(messages):
        calls.append("primary")
        return '{"title":"坏掉的大纲","slides":['

    def valid_repair(messages):
        calls.append("repair")
        return json.dumps(_model_outline_json(), ensure_ascii=False)

    monkeypatch.setattr(ppt_blueprint_agent, "_default_model_call", broken_primary)
    monkeypatch.setattr(
        ppt_blueprint_agent,
        "_default_repair_model_call",
        valid_repair,
    )

    contract = ppt_blueprint_agent.draft_outline(
        requirement="做课件",
        materials_text="",
        deck_key="v4-outline-cross-model-repair",
        created_at="2026-07-30T10:00:00+08:00",
    )

    assert contract["confirmedPageCount"] == len(BLUEPRINT["pages"])
    assert calls == ["primary", "repair"]


def test_default_outline_calls_never_use_vision_config(monkeypatch):
    calls: list[dict] = []

    def fake_chat(messages, **kwargs):
        calls.append(kwargs)
        if len(calls) == 1:
            raise llm.LLMError("文本服务暂时不可用")
        return json.dumps(_model_outline_json(), ensure_ascii=False)

    monkeypatch.setattr(ppt_blueprint_agent.llm, "chat_completion", fake_chat)
    monkeypatch.setattr(
        ppt_blueprint_agent.llm,
        "get_vision_config",
        lambda: pytest.fail("课件文本生成不得读取视觉模型配置"),
    )

    with pytest.raises(
        ppt_blueprint_agent.BlueprintError,
        match="文本模型本轮没有完成课件蓝图",
    ):
        ppt_blueprint_agent._default_model_call([])

    repaired = ppt_blueprint_agent._default_repair_model_call([])

    assert json.loads(repaired)["title"] == "今天几号"
    assert "model" not in calls[1]
    assert "config" not in calls[1]


def test_draft_outline_normalizes_unknown_page_type_to_dynamic():
    outline = _model_outline_json()
    outline["slides"][3]["pageType"] = "magic_page"

    contract = ppt_blueprint_agent.draft_outline(
        requirement="做课件",
        materials_text="",
        deck_key="v4-outline-dynamic",
        created_at="2026-07-30T10:00:00+08:00",
        model_call=lambda messages: json.dumps(outline, ensure_ascii=False),
    )

    normalized = contract["slides"][3]
    assert normalized["pageType"] == "dynamic"
    assert normalized["requestedPageType"] == "magic_page"


def test_fill_page_slots_preset_needs_no_model():
    contract = ppt_blueprint_agent.draft_outline(
        requirement="做课件",
        materials_text="",
        deck_key="v4-fill-preset",
        created_at="2026-07-30T10:00:00+08:00",
        model_call=lambda messages: json.dumps(_model_outline_json(), ensure_ascii=False),
    )
    row = next(r for r in contract["slides"] if r["slideKey"] == "word-qing")

    def must_not_call(messages):
        raise AssertionError("预置槽位不应触发模型调用")

    slots = ppt_blueprint_agent.fill_page_slots(
        contract=contract,
        slide_row=row,
        materials_text="",
        theme_id="daishan",
        deck_key="v4-fill-preset",
        order=6,
        model_call=must_not_call,
    )
    assert slots["hanzi"] == "请"


def test_fill_page_slots_unwraps_screen_content_shell():
    """回归：deepseek 把槽位包进 screenContent 外壳导致封面失败。"""

    contract = ppt_blueprint_agent.draft_outline(
        requirement="做课件",
        materials_text="",
        deck_key="v4-fill-shell",
        created_at="2026-07-30T10:00:00+08:00",
        model_call=lambda messages: json.dumps(
            _model_outline_json(strip_slots_for={"cover"}), ensure_ascii=False
        ),
    )
    row = next(r for r in contract["slides"] if r["slideKey"] == "cover")
    wrapped = {"screenContent": {"title": "今天几号", "titleEn": "What's the date today?"}}
    slots = ppt_blueprint_agent.fill_page_slots(
        contract=contract,
        slide_row=row,
        materials_text="",
        theme_id="daishan",
        deck_key="v4-fill-shell",
        order=1,
        model_call=lambda messages: json.dumps(wrapped, ensure_ascii=False),
    )
    assert slots["title"] == "今天几号"


def test_vocab_overview_uses_structured_materials_without_model():
    """回归：材料已有 vocab_list 时不再让模型决定 ``words`` 字段名。"""

    contract = ppt_blueprint_agent.draft_outline(
        requirement="做课件",
        materials_text="",
        deck_key="v4-fill-material-vocab",
        created_at="2026-07-30T10:00:00+08:00",
        model_call=lambda messages: json.dumps(
            _model_outline_json(strip_slots_for={"vocab-overview"}),
            ensure_ascii=False,
        ),
    )
    row = next(
        r for r in contract["slides"] if r["slideKey"] == "vocab-overview"
    )
    materials = {
        "vocab_list": [
            {"word": "新", "pinyin": "xīn", "pos": "adj.", "gloss": "new"},
            {
                "word": "同学",
                "pinyin": "tóngxué",
                "pos": "n.",
                "gloss": "classmate",
            },
            {"word": "吗", "pinyin": "ma", "pos": "part.", "gloss": "question"},
            {"word": "也", "pinyin": "yě", "pos": "adv.", "gloss": "also"},
        ]
    }

    slots = ppt_blueprint_agent.fill_page_slots(
        contract=contract,
        slide_row=row,
        materials_text=json.dumps(materials, ensure_ascii=False),
        theme_id="daishan",
        deck_key="v4-fill-material-vocab",
        order=5,
        model_call=lambda messages: pytest.fail("结构化生词不应再调用模型"),
    )

    assert [item["hanzi"] for item in slots["words"]] == [
        "新",
        "同学",
        "吗",
        "也",
    ]
    assert [item["pos"] for item in slots["words"]] == ["形", "名", "助", "副"]


def test_visual_vocab_overflow_uses_structured_materials_without_model():
    """三个带核心配图的词不能硬塞进单词页，也不应再交给模型猜。"""

    contract = ppt_blueprint_agent.freeze_outline_contract(
        {
            "logicalDeckId": "v4-visual-vocab",
            "title": "我的家",
            "lessonLabel": "第一课 · 我的家",
            "coverageRequirements": [
                {"coverageRef": "vocab:家", "status": "required"},
                {"coverageRef": "vocab:爸爸", "status": "required"},
                {"coverageRef": "vocab:妈妈", "status": "required"},
            ],
            "slides": [
                {
                    "slideKey": "family-words",
                    "pageType": "vocab_word",
                    "title": "家人称谓",
                    "teachingPurpose": "认读三个家庭称谓",
                    "contentBrief": "教'家'、'爸爸'和'妈妈'，每个词配对应人物大图。",
                    "coverageRefs": ["vocab:家", "vocab:爸爸", "vocab:妈妈"],
                    "needsImage": True,
                    "imageTeachingPurpose": "看图认读家庭成员称谓",
                    "imageCriticality": "core",
                }
            ],
        },
        confirmed_at="2026-08-03T10:00:00+08:00",
    )
    row = contract["slides"][0]
    materials = {
        "vocab_list": [
            {"word": "家", "pinyin": "jiā"},
            {"word": "爸爸", "pinyin": "bàbɑ"},
            {"word": "妈妈", "pinyin": "māmɑ"},
            {"word": "哥哥", "pinyin": "gēge"},
        ]
    }

    assert row["pageType"] == "visual_prompt"
    assert row["requestedPageType"] == "vocab_word"
    slots = ppt_blueprint_agent.fill_page_slots(
        contract=contract,
        slide_row=row,
        materials_text=json.dumps(materials, ensure_ascii=False),
        theme_id="daishan",
        deck_key="v4-visual-vocab",
        order=1,
        model_call=lambda messages: pytest.fail("结构化视觉词汇页不应再调用模型"),
    )

    assert slots["prompts"] == ["家 jiā", "爸爸 bàbɑ", "妈妈 māmɑ"]
    assert slots["imagePrompt"] == "看图认读家庭成员称谓"


def test_vocab_overview_normalizes_common_model_aliases():
    parsed = {
        "vocabulary": [
            {"word": "新", "pinyin": "xīn", "partOfSpeech": "adj.", "meaning": "new"},
            {"word": "同学", "pinyin": "tóngxué", "partOfSpeech": "n.", "meaning": "classmate"},
            {"word": "吗", "pinyin": "ma", "partOfSpeech": "part.", "meaning": "question"},
        ]
    }

    slots = ppt_blueprint_agent._normalize_slots("vocab_overview", parsed)

    assert slots["words"][0] == {
        "hanzi": "新",
        "pinyin": "xīn",
        "pos": "形",
        "gloss": "new",
    }


def test_text_dialogue_uses_structured_lesson_text_without_model():
    """回归：材料已有角色台词时不再让模型决定 ``lines`` 字段名。"""

    contract = ppt_blueprint_agent.draft_outline(
        requirement="做课件",
        materials_text="",
        deck_key="v4-fill-material-dialogue",
        created_at="2026-07-30T10:00:00+08:00",
        model_call=lambda messages: json.dumps(
            _model_outline_json(strip_slots_for={"dialogue"}),
            ensure_ascii=False,
        ),
    )
    row = next(r for r in contract["slides"] if r["slideKey"] == "dialogue")
    row["title"] = "课文2：她是哪国人？"
    row["coverageRefs"] = ["text:课文2"]
    materials = {
        "lesson_text": (
            "课文1：\n"
            "大卫：你好！\n"
            "玛丽：你好！\n\n"
            "课文2：\n"
            "玛丽：小雨，金淑美是哪国人？\n"
            "李晓雨：她是韩国人。\n"
            "玛丽：他也是韩国人吗？\n"
            "李晓雨：他不是韩国人。他叫田中光一，是日本人。\n"
        )
    }

    slots = ppt_blueprint_agent.fill_page_slots(
        contract=contract,
        slide_row=row,
        materials_text=json.dumps(materials, ensure_ascii=False),
        theme_id="daishan",
        deck_key="v4-fill-material-dialogue",
        order=17,
        model_call=lambda messages: pytest.fail("结构化课文不应再调用模型"),
    )

    assert [item["speaker"] for item in slots["lines"]] == [
        "玛丽",
        "李晓雨",
        "玛丽",
        "李晓雨",
    ]
    assert [item["zh"] for item in slots["lines"]] == [
        "小雨，金淑美是哪国人？",
        "她是韩国人。",
        "他也是韩国人吗？",
        "他不是韩国人。",
    ]
    assert slots["lines"][0]["pinyin"].startswith("xiǎo yǔ")


def test_fill_page_slots_retries_when_json_cannot_be_parsed():
    """槽位阶段先保证 JSON 可读；语义 Critic 由独立用例覆盖。"""

    contract = ppt_blueprint_agent.draft_outline(
        requirement="做课件",
        materials_text="",
        deck_key="v4-fill-keyerr",
        created_at="2026-07-30T10:00:00+08:00",
        model_call=lambda messages: json.dumps(
            _model_outline_json(strip_slots_for={"cover"}), ensure_ascii=False
        ),
    )
    row = next(r for r in contract["slides"] if r["slideKey"] == "cover")
    responses = [
        '{"title": "少了右引号}',
        json.dumps({"title": "今天几号"}, ensure_ascii=False),
    ]
    feedback: list[str] = []

    def model(messages):
        if len(messages) > 2:
            feedback.append(messages[-1]["content"])
        return responses.pop(0)

    slots = ppt_blueprint_agent.fill_page_slots(
        contract=contract,
        slide_row=row,
        materials_text="",
        theme_id="daishan",
        deck_key="v4-fill-keyerr",
        order=1,
        model_call=model,
    )
    assert slots["title"] == "今天几号"
    assert feedback and "不是可读取的 JSON" in feedback[0]


def test_fill_page_slots_retries_when_quoted_frozen_text_is_not_visible():
    outline = _model_outline_json(strip_slots_for={"cover"})
    cover = next(row for row in outline["slides"] if row["slideKey"] == "cover")
    cover["contentBrief"] = "大标题'你好'，拼音'Nǐ hǎo'"
    contract = ppt_blueprint_agent.draft_outline(
        requirement="按已确认封面生成",
        materials_text="",
        deck_key="v4-visible-literal-review",
        created_at="2026-08-03T10:00:00+08:00",
        model_call=lambda messages: json.dumps(outline, ensure_ascii=False),
    )
    row = next(item for item in contract["slides"] if item["slideKey"] == "cover")
    responses = [
        {"title": "你好"},
        {"title": "你好", "titleEn": "Nǐ hǎo"},
    ]
    feedback: list[str] = []

    def worker(messages):
        if len(messages) > 2:
            feedback.append(messages[-1]["content"])
        return json.dumps(responses.pop(0), ensure_ascii=False)

    slots = ppt_blueprint_agent.fill_page_slots(
        contract=contract,
        slide_row=row,
        materials_text="",
        theme_id="dunhuang",
        deck_key="v4-visible-literal-review",
        order=1,
        model_call=worker,
    )

    assert slots["titleEn"] == "Nǐ hǎo"
    assert feedback and "引号点名的可见文字" in feedback[0]


def test_image_prompt_cannot_hide_a_required_visible_literal():
    missing = ppt_blueprint_agent._missing_brief_literals(
        {"contentBrief": "学生页面显示'你好吗？'"},
        {"title": "问候", "imagePrompt": "画面中出现你好吗？"},
    )

    assert missing == ["你好吗？"]


def test_one_character_quoted_words_do_not_cross_pair_neighboring_quotes():
    missing = ppt_blueprint_agent._missing_brief_literals(
        {
            "contentBrief": (
                "教'家'：家 jiā；教'爸爸'：爸爸 bàba；"
                "教'妈妈'：妈妈 māma。"
            )
        },
        {
            "title": "家庭成员词语库",
            "words": [
                {"word": "家", "pinyin": "jiā"},
                {"word": "爸爸", "pinyin": "bàba"},
                {"word": "妈妈", "pinyin": "māma"},
            ],
        },
    )

    assert missing == []


def test_page_preflight_rejects_template_geometry_recovery():
    row = {
        "slideKey": "long-formula",
        "pageType": "grammar_point",
        "title": "句型",
        "contentBrief": "展示句型结构",
    }
    candidate = {
        "title": "句型",
        "formulas": [[*"我家有四个人：我爸爸、我妈妈、我妹妹和我。"]],
        "explain": "用“有”说明数量。",
    }

    with pytest.raises(ValueError, match="自动收回画布"):
        ppt_blueprint_agent._validate_page_candidate(
            page_type="grammar_point",
            slide_row=row,
            candidate=candidate,
            theme_id="dunhuang",
            deck_key="v4-long-formula",
            order=3,
            lesson_label="句型课",
        )


def test_fill_page_slots_critic_vetoes_missing_items_and_worker_repairs():
    outline = _model_outline_json(strip_slots_for={"objectives"})
    objective = next(
        row for row in outline["slides"] if row["slideKey"] == "objectives"
    )
    objective["contentBrief"] = (
        "三条目标：1.称呼家庭成员；2.说明家庭构成；3.了解家庭结构"
    )
    contract = ppt_blueprint_agent.draft_outline(
        requirement="按三条确认目标生成，不得漏项",
        materials_text="",
        deck_key="v4-fill-semantic-review",
        created_at="2026-08-03T10:00:00+08:00",
        model_call=lambda messages: json.dumps(outline, ensure_ascii=False),
    )
    row = next(
        item for item in contract["slides"] if item["slideKey"] == "objectives"
    )
    worker_responses = [
        {"goal": "学完你能用中文介绍自己的家。"},
        {
            "vocabHead": "目标1",
            "vocabBody": "称呼家庭成员",
            "grammarHead": "目标2",
            "grammarBody": "说明家庭构成",
            "textHead": "目标3",
            "textBody": "了解家庭结构",
            "goal": "学完你能介绍自己的家。",
        },
    ]
    review_responses = [
        {
            "approved": False,
            "missing_requirements": ["遗漏目标2和目标3"],
            "unauthorized_changes": [],
        },
        {
            "approved": True,
            "missing_requirements": [],
            "unauthorized_changes": [],
        },
    ]
    worker_feedback: list[str] = []

    def worker(messages):
        if len(messages) > 2:
            worker_feedback.append(messages[-1]["content"])
        return json.dumps(worker_responses.pop(0), ensure_ascii=False)

    def critic(_messages):
        return json.dumps(review_responses.pop(0), ensure_ascii=False)

    slots = ppt_blueprint_agent.fill_page_slots(
        contract=contract,
        slide_row=row,
        materials_text="",
        theme_id="dunhuang",
        deck_key="v4-fill-semantic-review",
        order=2,
        model_call=worker,
        semantic_review_call=critic,
    )

    assert slots["vocabBody"] == "称呼家庭成员"
    assert slots["grammarBody"] == "说明家庭构成"
    assert slots["textBody"] == "了解家庭结构"
    assert worker_feedback and "遗漏目标2和目标3" in worker_feedback[0]


def test_fill_objectives_from_matching_structured_textbook_section():
    outline = _model_outline_json(strip_slots_for={"objectives"})
    objective = next(
        row for row in outline["slides"] if row["slideKey"] == "objectives"
    )
    objective["contentBrief"] = (
        "三条目标：1. 能称呼家庭成员；2. 能说明家庭构成；"
        "3. 能比较家庭结构。中文加英文对照。"
    )
    contract = ppt_blueprint_agent.draft_outline(
        requirement="按教材目标生成",
        materials_text="",
        deck_key="v4-material-objectives",
        created_at="2026-08-03T10:00:00+08:00",
        model_call=lambda messages: json.dumps(outline, ensure_ascii=False),
    )
    row = next(
        item for item in contract["slides"] if item["slideKey"] == "objectives"
    )
    materials = json.dumps(
        {
            "lesson_text": (
                "话题和情景 Topic and situation\n"
                "学习目标 Learning objectives\n"
                "1. 能称呼家庭成员。\nCan address family members.\n"
                "2. 能说明家庭构成。\nCan explain family composition.\n"
                "3. 能比较家庭结构。\nCan compare family structures.\n"
                "你家有几个人？\n"
                "1. 后续练习不属于学习目标。\n"
            )
        },
        ensure_ascii=False,
    )

    slots = ppt_blueprint_agent.fill_page_slots(
        contract=contract,
        slide_row=row,
        materials_text=materials,
        theme_id="dunhuang",
        deck_key="v4-material-objectives",
        order=2,
        model_call=lambda _messages: (_ for _ in ()).throw(
            AssertionError("匹配的教材目标不应再次交给模型改写")
        ),
    )

    assert slots["vocabHead"] == "目标 1"
    assert slots["vocabBody"] == "能称呼家庭成员。\nCan address family members."
    assert slots["grammarBody"] == "能说明家庭构成。\nCan explain family composition."
    assert slots["textBody"] == "能比较家庭结构。\nCan compare family structures."


def test_textbook_objectives_do_not_override_teacher_modified_contract():
    materials = json.dumps(
        {
            "lesson_text": (
                "学习目标 Learning objectives\n"
                "1. 教材目标甲。\nTextbook objective A.\n"
                "2. 教材目标乙。\nTextbook objective B.\n"
                "话题和情景 Topic and situation\n"
            )
        },
        ensure_ascii=False,
    )
    row = {
        "pageType": "objectives",
        "contentBrief": "教师已将目标改为：能够完成新的课堂任务。",
        "title": "教学目标",
    }

    assert (
        ppt_blueprint_agent._material_objective_slots(
            "objectives",
            row,
            materials,
        )
        is None
    )


def test_fill_page_slots_repairs_structure_before_semantic_review():
    outline = _model_outline_json(strip_slots_for={"warmup"})
    contract = ppt_blueprint_agent.draft_outline(
        requirement="热身页要保留两个看图问题",
        materials_text="",
        deck_key="v4-structure-before-critic",
        created_at="2026-08-03T10:00:00+08:00",
        model_call=lambda messages: json.dumps(outline, ensure_ascii=False),
    )
    row = next(
        item for item in contract["slides"] if item["slideKey"] == "warmup"
    )
    worker_responses = [
        {"questions": []},
        {"questions": ["图里有谁？"]},
    ]
    worker_feedback: list[str] = []
    critic_calls = {"count": 0}

    def worker(messages):
        if len(messages) > 2:
            worker_feedback.append(messages[-1]["content"])
        return json.dumps(worker_responses.pop(0), ensure_ascii=False)

    def critic(_messages):
        critic_calls["count"] += 1
        return json.dumps(
            {
                "approved": True,
                "missing_requirements": [],
                "unauthorized_changes": [],
            },
            ensure_ascii=False,
        )

    slots = ppt_blueprint_agent.fill_page_slots(
        contract=contract,
        slide_row=row,
        materials_text="",
        theme_id="dunhuang",
        deck_key="v4-structure-before-critic",
        order=2,
        model_call=worker,
        semantic_review_call=critic,
    )

    assert slots["questions"] == ["图里有谁？"]
    assert worker_feedback and "1-3 个问题" in worker_feedback[0]
    assert critic_calls["count"] == 1


def test_fill_page_slots_does_not_reject_or_retry_three_character_name():
    contract = ppt_blueprint_agent.draft_outline(
        requirement="做课件",
        materials_text="",
        deck_key="v4-fill-repair",
        created_at="2026-07-30T10:00:00+08:00",
        model_call=lambda messages: json.dumps(
            _model_outline_json(strip_slots_for={"word-qing"}), ensure_ascii=False
        ),
    )
    row = next(r for r in contract["slides"] if r["slideKey"] == "word-qing")
    calls = 0
    name_slots = {
        "hanzi": "李小雪",
        "pinyin": "lǐ Xiǎoxuě",
        "pos": "专",
        "meaning": "人名",
        "gloss": "a person's name",
        "examples": [{"zh": "她叫李小雪。", "pinyin": "Tā jiào Lǐ Xiǎoxuě."}],
    }

    def model(messages):
        nonlocal calls
        calls += 1
        return json.dumps(name_slots, ensure_ascii=False)

    slots = ppt_blueprint_agent.fill_page_slots(
        contract=contract,
        slide_row=row,
        materials_text="",
        theme_id="molan",
        deck_key="v4-fill-repair",
        order=6,
        model_call=model,
    )
    assert slots["hanzi"] == "李小雪"
    assert calls == 1


class _CapturingAdapter:
    """替身服务：记录 payload 并按 providedScene 回放一份入库后的 deck。"""

    base_url = "http://127.0.0.1:0"
    last_prepared_publication: dict = {}

    def __init__(self):
        self.captured: dict | None = None

    def status(self):
        return {"available": True, "url": self.base_url, "response": {}}

    def generate_teacher_deck(self, **kwargs):
        self.captured = kwargs
        scene = kwargs.get("provided_scene") or {}
        deck = {
            "schemaVersion": "openmaic-teacher-deck/1.0",
            "deckId": kwargs.get("deck_id"),
            "version": 1,
            "revisionOf": None,
            "status": "ready",
            "title": kwargs.get("title") or "课堂 PPT",
            "requirement": kwargs.get("requirement") or "",
            "materials": "",
            "generationMode": scene.get("generationMode") or "openmaic-model",
            "degraded": bool(scene.get("degraded")),
            "warnings": list(scene.get("warnings") or []),
            "createdAt": "2026-07-30T10:00:00+08:00",
            "updatedAt": "2026-07-30T10:00:00+08:00",
            "media": list(scene.get("media") or []),
            "providers": {},
            "progress": [],
            "slides": scene.get("slides") or [],
            "theme": scene.get("theme"),
            "templateGeneration": scene.get("templateGeneration"),
            "outlineContract": scene.get("outlineContract"),
            "outlineContractSha256": scene.get("outlineContractSha256"),
        }
        return {"success": True, "deck": deck, "summary": {}}










