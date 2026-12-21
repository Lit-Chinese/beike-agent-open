"""课件交付的最低验收：PPTX 是真文件、能打开、能读回、有可编辑内容、页数对得上。

只有运行时交付门（build_runtime_minimum_acceptance_report 和它用到的几个小函数），不带三层视觉验收。
不查配图和朗读是否齐全（媒体缺了只提醒、照样交付），也不调视觉模型。
"""
from __future__ import annotations

import re
import zipfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from pptkit.ppt_delivery_projection import (
    PPTDeliveryProjectionError,
    read_local_revision_delivery,
)

RUNTIME_DOWNLOAD_SCHEMA_VERSION = "beike-pptx-runtime-download/1.0"


def build_runtime_minimum_acceptance_report(
    source: Mapping[str, Any],
    pptx_path: str | Path,
) -> dict[str, Any]:
    """教师交付门：只验证 PPTX 是真文件且可编辑。

    图片/音频的生成失败仍由逐页管线诚实记录，但导出后不再
    进行逐媒体二次验收，也不调用视觉模型作为下载门。
    """

    deck = dict(source)
    path = Path(pptx_path)
    issues: list[dict[str, Any]] = []
    checks = {
        "filePresent": "failed",
        "packageReadable": "failed",
        "basicReadback": "failed",
        "pageCountMatches": "failed",
        "editablePptx": "failed",
    }
    package_count = 0
    readback_count = 0
    editable_count = 0

    if path.is_file() and path.stat().st_size > 0:
        checks["filePresent"] = "passed"
    else:
        issues.append(_issue("PPTX_FILE_UNAVAILABLE", "PPTX 文件不存在或为空。"))

    if checks["filePresent"] == "passed":
        try:
            with zipfile.ZipFile(path) as archive:
                names = set(archive.namelist())
                required = {"[Content_Types].xml", "ppt/presentation.xml"}
                bad_member = archive.testzip()
                package_count = len(_slide_part_names(names))
                if required <= names and bad_member is None:
                    checks["packageReadable"] = "passed"
                else:
                    issues.append(
                        _issue(
                            "PPTX_PACKAGE_INCOMPLETE",
                            "PPTX 包缺少必要文件或压缩包校验失败。",
                        )
                    )
        except (OSError, zipfile.BadZipFile):
            issues.append(_issue("PPTX_PACKAGE_UNREADABLE", "PPTX 压缩包无法打开。"))

    if checks["packageReadable"] == "passed":
        try:
            from pptx import Presentation
            from pptx.enum.shapes import MSO_SHAPE_TYPE

            presentation = Presentation(str(path))
            readback_count = len(presentation.slides)
            checks["basicReadback"] = "passed"
            for slide in presentation.slides:
                for shape in slide.shapes:
                    if (
                        getattr(shape, "has_text_frame", False)
                        or shape.shape_type
                        not in {MSO_SHAPE_TYPE.PICTURE, MSO_SHAPE_TYPE.MEDIA}
                    ):
                        editable_count += 1
            if editable_count > 0:
                checks["editablePptx"] = "passed"
            else:
                issues.append(
                    _issue(
                        "PPTX_NOT_EDITABLE",
                        "PPTX 没有读回到可编辑的文字或形状对象。",
                    )
                )
        except (ImportError, OSError, ValueError, KeyError, TypeError):
            issues.append(_issue("PPTX_READBACK_FAILED", "PPTX 无法完成基本读回。"))

    scene_count = len(_scene_slides(deck))
    raw_generation = deck.get("templateGeneration")
    generation = (
        dict(raw_generation) if isinstance(raw_generation, Mapping) else {}
    )
    delivery_status = str(generation.get("status") or "complete")
    completed = int(generation.get("completedPages") or scene_count)
    # 中断时当前半页可以作为临时页进入真实 PPTX，但它仍不属于完整页。
    # 因而文件页数必须对齐 visiblePages，进度仍只按 completedPages 计算。
    visible = int(generation.get("visiblePages") or completed)
    planned = int(generation.get("plannedPages") or scene_count)
    raw_outline = deck.get("outlineContract")
    outline = dict(raw_outline) if isinstance(raw_outline, Mapping) else {}
    confirmed_is_explicit = outline.get("confirmedPageCount") is not None
    confirmed = int(outline.get("confirmedPageCount") or planned)
    local_delivery = None
    delivery_projection_invalid = False
    try:
        local_delivery = read_local_revision_delivery(deck)
    except PPTDeliveryProjectionError as exc:
        delivery_projection_invalid = True
        issues.append(
            _issue(
                "PPTX_DELIVERY_PROJECTION_INVALID",
                "PPTX 局部交付元数据没有通过一致性校验。",
                detail={"reason": str(exc)},
            )
        )
    complete_count_match = bool(
        delivery_status == "complete"
        and visible == completed == planned
        and (
            (
                local_delivery is not None
                and planned == scene_count
                and (
                    not confirmed_is_explicit
                    or local_delivery.canonical_slide_count == confirmed
                )
            )
            or (
                local_delivery is None
                and planned == confirmed
            )
        )
    )
    counts_match = bool(
        not delivery_projection_invalid
        and scene_count > 0
        and package_count == readback_count == scene_count == visible
        and (
            complete_count_match
            or (
                local_delivery is None
                and delivery_status in {"partial", "stopped"}
                and 0 <= completed <= visible <= planned
                and confirmed == planned
            )
        )
    )
    if counts_match:
        checks["pageCountMatches"] = "passed"
    else:
        issues.append(
            _issue(
                "PPTX_PAGE_COUNT_MISMATCH",
                "PPTX 实际页数与冻结大纲或当前完成状态不一致。",
                detail={
                    "status": delivery_status,
                    "planned": planned,
                    "completed": completed,
                    "visible": visible,
                    "scene": scene_count,
                    "package": package_count,
                    "readback": readback_count,
                },
            )
        )

    success = all(value == "passed" for value in checks.values())
    delivery = {
        "status": delivery_status,
        "plannedPages": planned,
        "completedPages": completed,
    }
    if generation.get("visiblePages") is not None:
        delivery["visiblePages"] = visible
    runtime_download = {
        "schemaVersion": RUNTIME_DOWNLOAD_SCHEMA_VERSION,
        "status": "accepted" if success else "rejected",
        "success": success,
        "requiredChecks": checks,
        "delivery": delivery,
        "powerpointCompatibility": {
            "phase": "release-time",
            "status": "not-runtime-checked",
            "requiredForRuntimeDownload": False,
        },
        "issues": issues,
    }
    return {
        "analysisVersion": "v6-pptx-runtime-minimum/1.0",
        "deckId": str(deck.get("deckId") or ""),
        "deckVersion": int(deck.get("version") or 0),
        "status": "accepted" if success else "rejected",
        "success": success,
        "layers": {
            "package": {
                "status": checks["packageReadable"],
                "slideCount": package_count,
            },
            "readback": {
                "status": checks["basicReadback"],
                "slideCount": readback_count,
                "editableObjectCount": editable_count,
            },
        },
        "runtimeDownload": runtime_download,
    }


def _issue(
    code: str,
    message: str,
    *,
    slide_id: str | None = None,
    element_id: str | None = None,
    detail: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    issue: dict[str, Any] = {"code": code, "message": message}
    if slide_id:
        issue["slideId"] = slide_id
    if element_id:
        issue["elementId"] = element_id
    if detail:
        issue["detail"] = dict(detail)
    return issue


def _scene_slides(deck: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    slides = deck.get("slides")
    return [slide for slide in slides if isinstance(slide, Mapping)] if isinstance(slides, list) else []



def _slide_part_names(names: set[str]) -> list[str]:
    slide_names = [
        name for name in names if re.fullmatch(r"ppt/slides/slide[0-9]+\.xml", name)
    ]
    return sorted(
        slide_names,
        key=lambda name: int(re.search(r"slide([0-9]+)\.xml$", name).group(1)),  # type: ignore[union-attr]
    )

