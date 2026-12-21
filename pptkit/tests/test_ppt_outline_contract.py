"""PPT 大纲确认与冻结合同测试。"""

from __future__ import annotations

import copy
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from pptkit.ppt_outline_contract import (
    DEFAULT_PAGE_COUNT,
    freeze_outline_contract,
    validate_outline_contract,
)


def _outline():
    return {
        "deckKey": "lesson-001",
        "title": "日期表达",
        "createdAt": "2026-07-30T09:00:00+08:00",
        "coverageRequirements": [
            {"coverageRef": "goal_01", "status": "required"},
            {"coverageRef": "grammar_date", "status": "required"},
            {
                "coverageRef": "grammar_serial_verb",
                "status": "omitted",
                "reason": "教师确认本课不展开",
            },
        ],
        "pages": [
            {
                "key": "cover",
                "template": "cover",
                "title": "封面",
                "slots": {"title": "日期表达"},
                "coverageRefs": [],
            },
            {
                "key": "grammar",
                "template": "grammar_point",
                "title": "日期怎么说",
                "slots": {"title": "先说月，再说号"},
                "coverageRefs": ["goal_01", "grammar_date"],
            },
        ],
    }


def test_freeze_contract_records_default_and_confirmed_page_count():
    contract = freeze_outline_contract(_outline())

    assert contract["defaultPageCount"] == DEFAULT_PAGE_COUNT == 22
    assert contract["confirmedPageCount"] == 2
    assert contract["pageCountSource"] == "default"
    assert validate_outline_contract(contract) == contract


def test_teacher_page_count_has_priority_but_must_match_frozen_slides():
    contract = freeze_outline_contract(
        _outline(),
        confirmed_page_count=2,
        page_count_source="teacher",
    )
    assert contract["pageCountSource"] == "teacher"

    with pytest.raises(ValueError, match="教师确认 12 页"):
        freeze_outline_contract(
            _outline(),
            confirmed_page_count=12,
            page_count_source="teacher",
        )


def test_required_teaching_point_without_page_is_assigned_not_release_gate():
    outline = _outline()
    outline["pages"][1]["coverageRefs"].remove("grammar_date")

    contract = freeze_outline_contract(outline)

    warning = next(
        item
        for item in contract["normalizationWarnings"]
        if item["code"] == "REQUIRED_COVERAGE_ASSIGNED"
    )
    assert warning["coverage_refs"] == ["grammar_date"]
    assert "grammar_date" in contract["slides"][1]["coverageRefs"]
    assert validate_outline_contract(contract) == contract


def test_omitted_teaching_point_without_reason_is_restored_not_rejected():
    outline = _outline()
    outline["coverageRequirements"][2]["reason"] = ""

    contract = freeze_outline_contract(outline)

    restored = next(
        item
        for item in contract["coverageRequirements"]
        if item["coverageRef"] == "grammar_serial_verb"
    )
    assert restored == {
        "coverageRef": "grammar_serial_verb",
        "status": "required",
        "reason": "",
    }
    assert any(
        item["code"] == "OMISSION_WITHOUT_REASON_RESTORED"
        for item in contract["normalizationWarnings"]
    )


def test_missing_coverage_list_and_repeated_page_metadata_are_normalized():
    outline = _outline()
    outline.pop("coverageRequirements")
    outline["pages"][0].pop("key")
    outline["pages"][0].pop("template")
    outline["pages"][1]["coverageRefs"] = ["goal_01", "goal_01"]

    contract = freeze_outline_contract(outline)

    assert contract["slides"][0]["slideKey"] == "slide-01"
    assert contract["slides"][0]["pageType"] == "dynamic"
    assert contract["slides"][1]["coverageRefs"] == ["goal_01"]
    assert contract["coverageRequirements"] == [
        {"coverageRef": "goal_01", "status": "required", "reason": ""}
    ]
    assert {
        warning["code"] for warning in contract["normalizationWarnings"]
    } >= {
        "COVERAGE_REQUIREMENTS_MISSING",
        "SLIDE_KEY_GENERATED",
        "PAGE_TYPE_FALLBACK",
        "SLIDE_COVERAGE_DEDUPED",
        "UNDECLARED_COVERAGE_ADDED",
    }


def test_image_task_switches_unsupported_function_page_to_visual_prompt():
    outline = _outline()
    outline["pages"][1].update(
        {
            "pageType": "activity",
            "needsImage": True,
            "imageTeachingPurpose": "看全家福说出家庭成员",
            "imageCriticality": "core",
        }
    )

    contract = freeze_outline_contract(outline)
    visual = contract["slides"][1]

    assert visual["pageType"] == "visual_prompt"
    assert visual["requestedPageType"] == "activity"
    assert visual["needsImage"] is True
    assert visual["screenContent"] == {}
    assert any(
        warning["code"] == "IMAGE_PAGE_SWITCHED_TO_VISUAL_PROMPT"
        for warning in contract["normalizationWarnings"]
    )


def test_vocab_word_over_capacity_uses_catalogued_visual_page_before_freeze():
    outline = _outline()
    outline["pages"][1].update(
        {
            "pageType": "vocab_word",
            "contentBrief": "教'家'、'爸爸'和'妈妈'，每个词配对应人物大图。",
            "coverageRefs": ["vocab:家", "vocab:爸爸", "vocab:妈妈"],
            "needsImage": True,
            "imageTeachingPurpose": "看图认读家庭成员称谓",
            "imageCriticality": "core",
        }
    )

    contract = freeze_outline_contract(outline)
    visual = contract["slides"][1]

    assert visual["pageType"] == "visual_prompt"
    assert visual["requestedPageType"] == "vocab_word"
    assert visual["needsImage"] is True
    assert visual["screenContent"] == {}
    warnings = contract["normalizationWarnings"]
    assert any(
        warning["code"] == "PAGE_TYPE_CAPACITY_NORMALIZED"
        and warning["slide_key"] == "grammar"
        and warning["covered_items"] == 3
        for warning in warnings
    )
    assert not any(
        warning["code"] == "IMAGE_PAGE_SWITCHED_TO_VISUAL_PROMPT"
        for warning in warnings
    )


def test_vocab_word_over_capacity_fails_when_no_safe_image_page_exists():
    outline = _outline()
    outline["pages"][1].update(
        {
            "pageType": "vocab_word",
            "coverageRefs": [f"vocab:词{index}" for index in range(1, 6)],
            "needsImage": True,
            "imageTeachingPurpose": "每个词都要用图片认读",
            "imageCriticality": "core",
        }
    )

    with pytest.raises(ValueError, match="5 个教学点.*没有.*安全替代页型"):
        freeze_outline_contract(outline)


def test_supporting_images_do_not_erase_structural_page_types():
    outline = _outline()
    for page in outline["pages"]:
        page.update(
            {
                "needsImage": True,
                "imageTeachingPurpose": "风格辅助大图",
                "imageCriticality": "supporting",
            }
        )

    contract = freeze_outline_contract(outline)

    assert [page["pageType"] for page in contract["slides"]] == [
        "cover",
        "grammar_point",
    ]
    assert all(page["needsImage"] is False for page in contract["slides"])
    assert sum(
        warning["code"] == "UNSUPPORTED_IMAGE_DROPPED_FOR_FUNCTION_PAGE"
        for warning in contract["normalizationWarnings"]
    ) == 2


def test_core_images_cannot_erase_narrow_function_page_types():
    outline = _outline()
    for page in outline["pages"]:
        page.update(
            {
                "needsImage": True,
                "imageTeachingPurpose": "作为本页主视觉",
                "imageCriticality": "core",
            }
        )

    contract = freeze_outline_contract(outline)

    assert [page["pageType"] for page in contract["slides"]] == [
        "cover",
        "grammar_point",
    ]
    assert all(page["needsImage"] is False for page in contract["slides"])


def test_confirmed_contract_tampering_is_rejected():
    contract = freeze_outline_contract(_outline())
    changed = copy.deepcopy(contract)
    changed["slides"][1]["title"] = "生成器擅自改写的标题"

    with pytest.raises(ValueError, match="哈希不一致"):
        validate_outline_contract(changed)
