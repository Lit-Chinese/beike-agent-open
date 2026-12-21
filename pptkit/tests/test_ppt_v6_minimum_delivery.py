"""PPT 最小必要交付门：不做媒体逐项二次验收。"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from pptx import Presentation
from pptx.util import Inches

from pptkit.acceptance import (
    build_runtime_minimum_acceptance_report,
)


def _deck(
    count: int,
    *,
    status: str = "complete",
    planned: int | None = None,
    completed: int | None = None,
    visible: int | None = None,
) -> dict:
    planned_pages = int(planned or count)
    slides = []
    for index in range(count):
        elements = [
            {
                "id": f"text-{index + 1}",
                "type": "text",
                "content": f"第{index + 1}页",
            }
        ]
        if index == 0:
            # 故意声明一个未进入 PPTX 的媒体：最终文件门
            # 不应对其做第二次逐项嵌入比对。
            elements.append(
                {
                    "id": "declared-audio-not-rechecked",
                    "type": "audio",
                    "src": "data:audio/wav;base64,AAAA",
                }
            )
        slides.append(
            {
                "id": f"slide-{index + 1}",
                "content": {"canvas": {"elements": elements}},
            }
        )
    generation = {
        "status": status,
        "plannedPages": planned_pages,
        "completedPages": count if completed is None else completed,
    }
    if visible is not None:
        generation["visiblePages"] = visible
    return {
        "deckId": "v6-minimum-delivery",
        "version": 1,
        "slides": slides,
        "templateGeneration": generation,
        "outlineContract": {"confirmedPageCount": planned_pages},
    }


def _editable_pptx(path: Path, count: int) -> None:
    presentation = Presentation()
    # python-pptx 默认带一套母版但没有幻灯片。
    for index in range(count):
        slide = presentation.slides.add_slide(
            presentation.slide_layouts[6]
        )
        box = slide.shapes.add_textbox(
            Inches(1), Inches(1), Inches(4), Inches(1)
        )
        box.text_frame.text = f"第{index + 1}页可编辑文字"
    presentation.save(path)


def test_a_missing_declared_media_does_not_trigger_second_acceptance_gate(
    tmp_path,
):
    path = tmp_path / "editable.pptx"
    _editable_pptx(path, 2)

    report = build_runtime_minimum_acceptance_report(_deck(2), path)

    assert report["success"] is True
    assert report["runtimeDownload"]["requiredChecks"] == {
        "filePresent": "passed",
        "packageReadable": "passed",
        "basicReadback": "passed",
        "pageCountMatches": "passed",
        "editablePptx": "passed",
    }
    assert "media" not in " ".join(
        report["runtimeDownload"]["requiredChecks"]
    ).casefold()


def test_b_missing_or_empty_file_is_rejected(tmp_path):
    missing = build_runtime_minimum_acceptance_report(
        _deck(1), tmp_path / "missing.pptx"
    )
    empty_path = tmp_path / "empty.pptx"
    empty_path.write_bytes(b"")
    empty = build_runtime_minimum_acceptance_report(_deck(1), empty_path)

    assert missing["success"] is False
    assert empty["success"] is False
    assert missing["runtimeDownload"]["requiredChecks"]["filePresent"] == "failed"
    assert empty["runtimeDownload"]["requiredChecks"]["filePresent"] == "failed"


def test_c_actual_page_count_must_match_complete_frozen_outline(tmp_path):
    path = tmp_path / "wrong-count.pptx"
    _editable_pptx(path, 1)

    report = build_runtime_minimum_acceptance_report(_deck(2), path)

    assert report["success"] is False
    assert report["runtimeDownload"]["requiredChecks"]["pageCountMatches"] == "failed"


def test_d_honest_partial_x_of_y_is_downloadable_as_partial(tmp_path):
    path = tmp_path / "partial.pptx"
    _editable_pptx(path, 2)

    report = build_runtime_minimum_acceptance_report(
        _deck(2, status="partial", planned=4),
        path,
    )

    assert report["success"] is True
    assert report["runtimeDownload"]["delivery"] == {
        "status": "partial",
        "plannedPages": 4,
        "completedPages": 2,
    }


def test_e_visible_inflight_page_is_downloadable_but_not_counted_complete(
    tmp_path,
):
    path = tmp_path / "partial-with-inflight.pptx"
    _editable_pptx(path, 3)

    report = build_runtime_minimum_acceptance_report(
        _deck(
            3,
            status="partial",
            planned=4,
            completed=2,
            visible=3,
        ),
        path,
    )

    assert report["success"] is True
    assert report["runtimeDownload"]["delivery"] == {
        "status": "partial",
        "plannedPages": 4,
        "completedPages": 2,
        "visiblePages": 3,
    }
