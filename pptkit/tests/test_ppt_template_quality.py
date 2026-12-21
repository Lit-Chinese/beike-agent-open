"""课堂 PPT 模板质量报告的合同测试。"""

from __future__ import annotations

import copy
import json
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from pptkit.ppt_template_engine import build_deck
from pptkit.ppt_template_quality import build_quality_report
from pptkit.sample_jintianjihao import OUTLINE_CONTRACT
from pptkit.sample_quality_report import report_directory


def _deck():
    return build_deck(OUTLINE_CONTRACT, "daishan")


def _elements(deck):
    for slide in deck["slides"]:
        yield from slide["content"]["canvas"]["elements"]


def _first_element(deck, element_type):
    return next(
        element
        for element in _elements(deck)
        if element["type"] == element_type
    )


def test_report_contains_only_metadata_not_slide_text_or_media():
    report = build_quality_report(_deck())
    serialized = json.dumps(report, ensure_ascii=False)

    assert report["privacy"] == {
        "slideTextIncluded": False,
        "mediaDataIncluded": False,
        "absolutePathsIncluded": False,
    }
    assert "今天几号" not in serialized
    assert "data:image/" not in serialized
    assert '"content"' not in serialized


def test_outline_coverage_check_rejects_tampered_contract_without_leaking_refs():
    deck = _deck()
    deck["outlineContract"]["slides"][4]["coverageRefs"] = []

    coverage_check = build_quality_report(deck)["checks"]["outlineCoverage"]
    serialized = json.dumps(coverage_check, ensure_ascii=False)

    assert coverage_check["status"] == "failed"
    assert coverage_check["issues"][0]["code"] == "OUTLINE_CONTRACT_INVALID"
    assert "vocab_请" not in serialized


def test_role_based_font_size_and_table_font_size_are_checked():
    deck = _deck()
    text = _first_element(deck, "text")
    text["semanticRole"] = "deck.title"
    text["fontSizePt"] = 22
    text["content"] = '<p style="font-size:22pt;color:#2A2E33">甲</p>'
    table = _first_element(deck, "table")
    table["data"][0][0]["style"]["fontSizePt"] = 12

    font_check = build_quality_report(deck)["checks"]["fontSize"]
    codes = {issue["code"] for issue in font_check["issues"]}

    assert font_check["status"] == "failed"
    assert "FONT_SIZE_BELOW_ROLE_MINIMUM" in codes
    assert "TABLE_FONT_SIZE_BELOW_MINIMUM" in codes


def test_theme_color_check_covers_text_shapes_and_table_cells():
    deck = _deck()
    text = _first_element(deck, "text")
    text["content"] = text["content"].replace("#7D8288", "#123456")
    shape = _first_element(deck, "shape")
    shape["fill"] = "#654321"
    table = _first_element(deck, "table")
    table["data"][0][0]["style"]["backcolor"] = "#ABCDEF"

    color_check = build_quality_report(deck)["checks"]["themeColors"]
    offending = {
        issue["detail"]["color"]
        for issue in color_check["issues"]
        if issue["code"] == "COLOR_OUTSIDE_THEME"
    }

    assert color_check["status"] == "failed"
    assert {"#123456", "#654321", "#ABCDEF"} <= offending


def test_image_slots_are_explicit_unresolved_placeholder_graphics():
    deck = _deck()
    placeholders = [
        element
        for element in _elements(deck)
        if element.get("placeholder", {}).get("status") == "unresolved"
    ]
    placeholder_check = build_quality_report(deck)["checks"][
        "placeholderGraphics"
    ]

    assert len(placeholders) == 6
    assert all(
        element["placeholder"]["placeholderAllowed"] is True
        and element["placeholder"]["finalPlaceholderAllowed"] is False
        and element["placeholder"]["assetType"] == "image"
        and element["placeholder"]["minimumResolution"]
        for element in placeholders
    )
    assert placeholder_check["status"] == "needs_attention"
    assert placeholder_check["unresolvedCount"] == 6
    assert all(
        issue["code"] == "UNRESOLVED_VISUAL_PLACEHOLDER"
        for issue in placeholder_check["issues"]
    )


def test_final_deck_rejects_unresolved_placeholders():
    deck = _deck()
    deck["qualityStage"] = "final"

    placeholder_check = build_quality_report(deck)["checks"][
        "placeholderGraphics"
    ]

    assert placeholder_check["status"] == "failed"
    assert all(
        issue["severity"] == "error"
        for issue in placeholder_check["issues"]
    )


def test_legacy_placeholder_frame_without_metadata_is_still_detected():
    deck = _deck()
    frame = next(
        element
        for element in _elements(deck)
        if element.get("name") == "配图框"
    )
    frame.pop("placeholder")

    placeholder_check = build_quality_report(deck)["checks"][
        "placeholderGraphics"
    ]

    assert placeholder_check["unresolvedCount"] == 6


def test_text_overflow_check_flags_capacity_and_unexpected_title_wrap():
    deck = _deck()
    title = next(
        element
        for element in _elements(deck)
        if element.get("semanticRole") == "deck.title"
    )
    title["width"] = 90
    title["height"] = 30

    overflow = build_quality_report(deck)["checks"]["textOverflow"]
    title_issue = next(
        issue
        for issue in overflow["issues"]
        if issue["elementId"] == title["id"]
    )

    assert overflow["status"] == "failed"
    assert "unexpectedWrap" in title_issue["detail"]["overflowTypes"]
    assert "vertical" in title_issue["detail"]["overflowTypes"]


def test_report_input_is_not_mutated():
    deck = _deck()
    before = copy.deepcopy(deck)

    build_quality_report(deck)

    assert deck == before


def test_report_only_script_does_not_rebuild_or_overwrite_pptx(tmp_path):
    deck = _deck()
    deck_path = tmp_path / "sample.daishan.deck.json"
    deck_path.write_text(json.dumps(deck, ensure_ascii=False), encoding="utf-8")
    pptx_path = tmp_path / "sample.daishan.pptx"
    with zipfile.ZipFile(pptx_path, "w") as archive:
        for index in range(1, len(deck["slides"]) + 1):
            archive.writestr(
                f"ppt/slides/slide{index}.xml",
                "<p:sld xmlns:p='http://schemas.openxmlformats.org/presentationml/2006/main'/>",
            )
    before = pptx_path.read_bytes()

    reports = report_directory(tmp_path)

    assert pptx_path.read_bytes() == before
    assert reports == [tmp_path / "sample.daishan.quality-report.json"]
