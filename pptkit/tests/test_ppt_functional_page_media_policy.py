"""Regression: functional page types and pedagogical image policy."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from pptkit import ppt_media_filler, ppt_template_pipeline
from pptkit.ppt_blueprint_agent import (
    _OUTLINE_SYSTEM_PROMPT,
    _SLOTS_SYSTEM_PROMPT,
    template_selection_manual,
)
from pptkit.ppt_outline_contract import freeze_outline_contract
from pptkit.ppt_template_engine import (
    DEFAULT_OVERFLOW_POLICY,
    TEMPLATES,
    build_slide,
)
from pptkit.sample_jintianjihao import BLUEPRINT


FAKE_IMAGE = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUg=="
FAKE_AUDIO = "data:audio/wav;base64,UklGRiQAAABXQVZF"


def _sample_page(page_type: str, *, key_suffix: str = "") -> dict:
    source = next(
        page
        for page in BLUEPRINT["pages"]
        if page["template"] == page_type
    )
    return {
        "slideKey": f"{source['key']}{key_suffix}",
        "pageType": page_type,
        "title": source["title"],
        "screenContent": source["slots"],
        "teacherNotes": source.get("notes") or "",
        "needsImage": False,
        "imageTeachingPurpose": "",
        "imageCriticality": "none",
    }


def _image_placeholders(slide: dict) -> list[dict]:
    return [
        element
        for element in slide["content"]["canvas"]["elements"]
        if isinstance(element.get("placeholder"), dict)
        and element["placeholder"].get("kind") == "image"
    ]


def _broken_image(_prompt: str, _ratio: str):
    return "", "unavailable", "", "图片服务不可用"


def _ok_image(_prompt: str, _ratio: str):
    return FAKE_IMAGE, "test-image", "test-model", "ok"


def _ok_tts(_speech: str, _hint: str):
    return FAKE_AUDIO, "test-tts", "test-model", "ok"




def test_b_nonvisual_function_pages_create_no_image_request_or_media():
    for order, page_type in enumerate(
        ("grammar_point", "grammar_check", "assessment", "summary"),
        start=1,
    ):
        slide = build_slide(
            "no-image-deck",
            "daishan",
            _sample_page(page_type),
            order=order,
            lesson_label="第1课",
        )
        assert _image_placeholders(slide) == []
        calls: list[str] = []
        filled, report = ppt_media_filler.fill_slide_media(
            slide,
            slide_number=order,
            deck_title="日期表达",
            generate_image=lambda prompt, ratio: (
                calls.append(prompt) or _ok_image(prompt, ratio)
            ),
            generate_tts=_ok_tts,
        )
        assert calls == []
        assert report.images_total == report.images_filled == 0
        assert not any(
            element.get("type") == "image"
            for element in filled["content"]["canvas"]["elements"]
        )


def test_c_image_purpose_is_free_text_and_only_core_switches_to_visual_task():
    for order, page_type in enumerate(("warmup", "vocab_word"), start=1):
        no_image_page = _sample_page(page_type, key_suffix="-plain")
        no_image_slide = build_slide(
            "conditional-image-deck",
            "daishan",
            no_image_page,
            order=order,
            lesson_label="第1课",
        )
        assert _image_placeholders(no_image_slide) == []

        image_page = _sample_page(page_type, key_suffix="-visual")
        image_page.update(
            {
                "needsImage": True,
                "imageTeachingPurpose": "观察情境线索并说出目标表达",
                "imageCriticality": "supporting",
            }
        )
        image_slide = build_slide(
            "conditional-image-deck",
            "daishan",
            image_page,
            order=order + 2,
            lesson_label="第1课",
        )
        placeholders = _image_placeholders(image_slide)
        assert len(placeholders) == 1
        assert placeholders[0]["placeholder"]["teachingPurpose"] == (
            "观察情境线索并说出目标表达"
        )
        assert placeholders[0]["placeholder"]["criticality"] == "supporting"

    unsupported = {
        "logicalDeckId": "bad-image-page",
        "title": "日期表达",
        "coverageRequirements": [
            {"coverageRef": "grammar:日期", "status": "required"}
        ],
        "slides": [
            {
                **_sample_page("grammar_point"),
                "coverageRefs": ["grammar:日期"],
                "needsImage": True,
                "imageTeachingPurpose": "装饰页面",
                "imageCriticality": "supporting",
            }
        ],
    }
    normalized = freeze_outline_contract(unsupported)
    grammar_page = normalized["slides"][0]
    assert grammar_page["pageType"] == "grammar_point"
    assert grammar_page["needsImage"] is False
    assert grammar_page["imageTeachingPurpose"] == ""
    assert grammar_page["imageCriticality"] == "none"

    decorative = {
        "logicalDeckId": "decorative-image",
        "title": "日期表达",
        "coverageRequirements": [
            {"coverageRef": "comm:日期", "status": "required"}
        ],
        "slides": [
            {
                **_sample_page("warmup"),
                "coverageRefs": ["comm:日期"],
                "needsImage": True,
                "imageTeachingPurpose": "美化页面",
                "imageCriticality": "supporting",
            }
        ],
    }
    # 图片用途不再要求命中固定关键词白名单；用途文本只服务生成，
    # 不充当整份大纲的发布门。
    decorative_contract = freeze_outline_contract(decorative)
    decorative_page = decorative_contract["slides"][0]
    assert decorative_page["needsImage"] is True
    assert decorative_page["imageTeachingPurpose"] == "美化页面"


def test_d_same_page_type_reuse_keeps_independent_slide_ids_without_new_templates():
    assert len(set(TEMPLATES) - {"dynamic"}) == 24
    assert TEMPLATES["dynamic"]["type"] == "content"
    first = build_slide(
        "repeat-page-type",
        "molan",
        _sample_page("grammar_example", key_suffix="-one"),
        order=1,
        lesson_label="第1课",
    )
    second = build_slide(
        "repeat-page-type",
        "molan",
        _sample_page("grammar_example", key_suffix="-two"),
        order=2,
        lesson_label="第1课",
    )
    assert first["content"]["template"]["id"] == "grammar_example"
    assert second["content"]["template"]["id"] == "grammar_example"
    assert first["id"] != second["id"]
    assert {
        element["id"]
        for element in first["content"]["canvas"]["elements"]
    }.isdisjoint(
        {
            element["id"]
            for element in second["content"]["canvas"]["elements"]
        }
    )


def test_e_capacity_policy_never_shrinks_font_or_invents_layout():
    assert DEFAULT_OVERFLOW_POLICY == (
        "rewrite_shorter",
        "switch_template",
        "split_slide",
        "reject",
    )
    manual = template_selection_manual()
    assert "压缩措辞 → 换预设页型 → 拆成两页 → 停止说明" in manual
    assert "禁止缩小字号" in manual
    assert "同一页型可以重复使用" in manual
    assert "不得改 pageType、不得新增页面、不得用缩小字号" in _SLOTS_SYSTEM_PROMPT
    assert "同一 pageType 可多页复用" in _OUTLINE_SYSTEM_PROMPT

    slide = build_slide(
        "fixed-font-policy",
        "dunhuang",
        _sample_page("summary"),
        order=1,
        lesson_label="第1课",
    )
    for element in slide["content"]["canvas"]["elements"]:
        if element.get("type") != "text":
            continue
        policy = element["slotPolicy"]
        assert policy["preferredFontPt"] == element["fontSizePt"]
        assert policy["minimumFontPt"] <= policy["preferredFontPt"]
        assert policy["overflowPolicy"] == list(DEFAULT_OVERFLOW_POLICY)


def test_f_any_image_failure_degrades_without_blocking_the_deck(
    tmp_path,
):
    supporting_page = _sample_page("warmup", key_suffix="-supporting")
    supporting_page.update(
        {
            "needsImage": True,
            "imageTeachingPurpose": "帮助学生进入日期询问情境",
            "imageCriticality": "supporting",
        }
    )
    supporting_slide = build_slide(
        "media-failure-policy",
        "daishan",
        supporting_page,
        order=1,
        lesson_label="第1课",
    )
    degraded, report = ppt_media_filler.fill_slide_media(
        supporting_slide,
        slide_number=1,
        deck_title="日期表达",
        generate_image=_broken_image,
        generate_tts=_ok_tts,
    )
    assert report.images_degraded == 1
    assert report.images_filled == 0
    assert "没有标记为已嵌入图片" in report.warnings[0]
    assert _image_placeholders(degraded) == []
    assert (
        degraded["content"]["template"]["imageRequirement"]["status"]
        == "degraded_unavailable"
    )

    cover = _sample_page("cover")
    warmup = _sample_page("warmup", key_suffix="-core")
    warmup.update(
        {
            "needsImage": True,
            "imageTeachingPurpose": "学生必须观察日历后回答日期问题",
            "imageCriticality": "core",
            "coverageRefs": ["comm:date"],
        }
    )
    contract = freeze_outline_contract(
        {
            "logicalDeckId": "core-image-checkpoint",
            "title": "日期表达",
            "lessonLabel": "第1课",
            "coverageRequirements": [
                {"coverageRef": "comm:date", "status": "required"}
            ],
            "slides": [{**cover, "coverageRefs": []}, warmup],
        }
    )
    first = ppt_template_pipeline.run_template_generation(
        contract,
        checkpoint_dir=tmp_path / "checkpoint",
        media_output_dir=tmp_path / "media",
        ppt_task_id="core-image-task",
        image_generator=_broken_image,
        tts_generator=_ok_tts,
    )
    assert first.status == "complete"
    assert first.completed_pages == first.planned_pages == 2
    assert first.failure_reason == ""
    assert not any(
        element.get("type") == "image"
        for slide in first.deck["slides"]
        for element in slide["content"]["canvas"]["elements"]
    )
    # 核心配图失败过去会抛异常中断整页媒体步骤，这一页若还有朗读也会
    # 一并丢失（例：第 3 页“各国人物”被图片服务的内容安全层
    # 拒绝）。现在改为保留未解析占位框、如实写明缺的是什么用途的图，
    # 然后继续本页其余媒体子任务。教师看得见缺图，也拿得到朗读。
    assert any("配图没有完成" in item for item in first.warnings)
    assert any("用途" in item for item in first.warnings), (
        "必须说清缺的是哪一张、什么教学用途"
    )
    assert not Path(first.checkpoint_path).exists()


def test_objectives_missing_vocab_body_still_builds_the_function_page():
    page = {
        "slideKey": "objectives-without-vocab",
        "pageType": "objectives",
        "title": "教学目标",
        "teachingPurpose": "明确本课语言与交际目标",
        "screenContent": {
            "title": "本课学习目标",
            "grammarHead": "语法",
            "grammarBody": "掌握“有”字句",
            "textHead": "交际",
            "textBody": "能介绍自己的家庭",
            "goal": "完成一次家庭介绍",
        },
        "teacherNotes": "",
        "needsImage": False,
        "imageTeachingPurpose": "",
        "imageCriticality": "none",
    }

    slide = build_slide(
        "objectives-missing-vocab",
        "molan",
        page,
        order=1,
        lesson_label="第五课",
    )

    assert slide["content"]["template"]["id"] == "objectives"
    template_slots = {
        element["templateSlot"]
        for element in slide["content"]["canvas"]["elements"]
    }
    assert "obj.grammar.body" in template_slots
    assert "obj.text.body" in template_slots
    assert "obj.vocab.body" not in template_slots


def test_image_failure_does_not_kill_audio_on_the_same_page(tmp_path):
    """图片被拒不能顺手干掉同一页的朗读——两者是独立子任务。

    例：第 3 页要画“各国人物”，被图片服务的内容安全层拒绝，
    异常抛出后整页媒体步骤中断。只要
    一页同时需要配图和朗读，教师就会连朗读一起失去。
    """

    from pptkit import ppt_media_filler

    slide = build_slide(
        "deck-media-isolation",
        "daishan",
        {
            "slideKey": "vocab-shi",
            "pageType": "vocab_word",
            "title": "生词：是",
            "contentBrief": "生词是",
            "needsImage": True,
            "imageTeachingPurpose": "图片帮助理解词义",
            "imageCriticality": "core",
            "screenContent": {
                "hanzi": "是",
                "pinyin": "shì",
                "pos": "动词",
                "meaning": "表示判断",
                "gloss": "to be",
                "examples": [{"zh": "我是老师。", "pinyin": "wǒ shì lǎoshī"}],
                "imagePrompt": "课堂插图",
            },
        },
        order=5,
        lesson_label="第二课",
    )

    def _refuse_image(_prompt, _ratio):
        return "", "qwen-image", "qwen-image-2.0", "内容安全层拒绝了生成请求"

    def _ok_tts(_speech, _hint):
        return "data:audio/wav;base64,UklGRg==", "tts", "m", "ok"

    page, report = ppt_media_filler.fill_slide_media(
        slide,
        slide_number=5,
        deck_title="你是哪国人",
        generate_image=_refuse_image,
        generate_tts=_ok_tts,
        require_media=False,
    )

    elements = ((page.get("content") or {}).get("canvas") or {}).get("elements") or []
    assert report.audios_filled == report.audios_total >= 1, "朗读必须照做"
    assert any(
        isinstance(item, dict) and item.get("type") == "audio"
        for item in elements
    ), "小喇叭必须真的挂上去"
    assert any("配图没有完成" in item for item in report.warnings), "缺图要如实说"
