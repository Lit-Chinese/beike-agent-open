"""教师确认后的 PPT 大纲冻结合同。

大模型可以在确认前自由提出页面方案；确认后，模板引擎只读取本合同，不再
重新解释普通文字大纲。合同哈希同时锁定页数、页型、槽位内容、教师备注、
素材需求和教学点覆盖关系。
"""

from __future__ import annotations

import copy
import hashlib
import json
from typing import Any, Mapping

from pptkit import ppt_theme_policy


OUTLINE_CONTRACT_SCHEMA_VERSION = "beike-ppt-outline-contract/1.0"
DEFAULT_PAGE_COUNT = 22
IMAGE_SLOT_BY_PAGE_TYPE = {
    "warmup": "warm.img",
    "vocab_word": "word.img",
    "visual_prompt": "visual.img",
}
# 只有任务型页面可以在保持教学意图的前提下升级成视觉任务。封面、目标、
# 生词、语法、课文呈现、角色结构与总结都有窄槽位语义，自动换页型会丢失
# 已选功能；模型若确实要视觉任务，必须在大纲里直接选择 visual_prompt。
VISUAL_PROMPT_UPGRADE_PAGE_TYPES = {
    "activity",
    "assessment",
    "culture_compare",
    "drill",
    "semi_open_practice",
    "text_comprehension",
}
IMAGE_CRITICALITIES = {"none", "supporting", "core"}

# 页型容量属于模板能力，不属于某节课的语义。冻结前只在目录声明的安全
# 替代页型之间切换；图片是核心证据时，替代页型也必须拥有真实图片槽。
PAGE_TYPE_COVERAGE_CAPACITY_POLICIES: dict[str, dict[str, Any]] = {
    "vocab_word": {
        "coverage_prefix": "vocab:",
        "max_items": 1,
        "overflow": (
            {"min_items": 3, "max_items": 8, "page_type": "vocab_overview"},
            {"min_items": 2, "max_items": 60, "page_type": "dynamic"},
        ),
        "core_image_overflow": (
            {"min_items": 2, "max_items": 4, "page_type": "visual_prompt"},
        ),
    },
}


def _warning(
    warnings: list[dict[str, Any]],
    code: str,
    message: str,
    **details: Any,
) -> None:
    warnings.append(
        {
            "code": code,
            "message": message,
            **{key: value for key, value in details.items() if value is not None},
        }
    )


def _normalize_page_type_capacity(
    *,
    page_type: str,
    requested_page_type: str,
    coverage_refs: list[str],
    needs_image: bool,
    image_criticality: str,
    slide_key: str,
    warnings: list[dict[str, Any]],
) -> tuple[str, str, bool]:
    """Apply declarative template capacity policy before the outline freezes."""

    policy = PAGE_TYPE_COVERAGE_CAPACITY_POLICIES.get(page_type)
    if not policy:
        return page_type, requested_page_type, False
    prefix = str(policy.get("coverage_prefix") or "")
    covered = [ref for ref in coverage_refs if ref.startswith(prefix)]
    if len(covered) <= int(policy.get("max_items") or 0):
        return page_type, requested_page_type, False
    choice_key = (
        "core_image_overflow"
        if needs_image and image_criticality == "core"
        else "overflow"
    )
    choices = policy.get(choice_key)
    if not isinstance(choices, tuple):
        choices = ()
    replacement = next(
        (
            str(choice.get("page_type") or "")
            for choice in choices
            if isinstance(choice, Mapping)
            and int(choice.get("min_items") or 0) <= len(covered)
            <= int(choice.get("max_items") or 0)
        ),
        "",
    )
    if not replacement:
        raise ValueError(
            f"页面 {slide_key} 的 {len(covered)} 个教学点超过 {page_type} "
            "容量，且目前没有能保留全部教学要求的安全替代页型。"
        )
    original = page_type
    requested_page_type = requested_page_type or original
    _warning(
        warnings,
        "PAGE_TYPE_CAPACITY_NORMALIZED",
        f"页面 {slide_key} 的教学点数量超过 {original} 容量，已切换为 {replacement}。",
        slide_key=slide_key,
        requested_page_type=original,
        page_type=replacement,
        covered_items=len(covered),
    )
    return replacement, requested_page_type, True


def _canonical_json_bytes(value: Mapping[str, Any]) -> bytes:
    return json.dumps(
        dict(value),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def _contract_hash(contract_without_hash: Mapping[str, Any]) -> str:
    return hashlib.sha256(_canonical_json_bytes(contract_without_hash)).hexdigest()


def _normalized_coverage_requirements(
    source: Mapping[str, Any],
    *,
    warnings: list[dict[str, Any]] | None = None,
) -> list[dict[str, str]]:
    warning_sink = warnings if warnings is not None else []
    raw = source.get("coverageRequirements")
    if not isinstance(raw, list):
        _warning(
            warning_sink,
            "COVERAGE_REQUIREMENTS_MISSING",
            "模型没有声明教学覆盖清单；已从页面内容中自动补齐可识别项目。",
        )
        raw = []
    requirements: list[dict[str, str]] = []
    seen: dict[str, dict[str, str]] = {}
    for index, item in enumerate(raw, start=1):
        if isinstance(item, str):
            coverage_ref = item.strip()
            status = "required"
            reason = ""
        elif isinstance(item, Mapping):
            coverage_ref = str(
                item.get("coverageRef") or item.get("coverage_ref") or ""
            ).strip()
            status = str(item.get("status") or "required").strip().casefold()
            reason = str(item.get("reason") or "").strip()
        else:
            _warning(
                warning_sink,
                "COVERAGE_REQUIREMENT_DROPPED",
                f"第 {index} 个教学覆盖项格式无效，已忽略。",
                index=index,
            )
            continue
        if not coverage_ref:
            _warning(
                warning_sink,
                "COVERAGE_REQUIREMENT_EMPTY",
                f"第 {index} 个教学覆盖项没有标识，已忽略。",
                index=index,
            )
            continue
        if status not in {"required", "omitted"}:
            _warning(
                warning_sink,
                "COVERAGE_STATUS_NORMALIZED",
                f"教学覆盖 {coverage_ref} 的状态无效，已按 required 处理。",
                coverage_ref=coverage_ref,
            )
            status = "required"
        if status == "omitted" and not reason:
            _warning(
                warning_sink,
                "OMISSION_WITHOUT_REASON_RESTORED",
                f"教学覆盖 {coverage_ref} 没有教师确认的不展开理由，已恢复为 required。",
                coverage_ref=coverage_ref,
            )
            status = "required"
        normalized = {
            "coverageRef": coverage_ref,
            "status": status,
            "reason": reason if status == "omitted" else "",
        }
        previous = seen.get(coverage_ref)
        if previous is not None:
            _warning(
                warning_sink,
                "COVERAGE_REQUIREMENT_DEDUPED",
                f"教学覆盖 {coverage_ref} 重复，已合并。",
                coverage_ref=coverage_ref,
            )
            if previous["status"] == "required" or status == "required":
                previous["status"] = "required"
                previous["reason"] = ""
            elif not previous["reason"] and reason:
                previous["reason"] = reason
            continue
        seen[coverage_ref] = normalized
        requirements.append(normalized)
    return requirements


def _normalized_slides(
    source: Mapping[str, Any],
    *,
    warnings: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    warning_sink = warnings if warnings is not None else []
    raw_slides = source.get("slides")
    if not isinstance(raw_slides, list):
        raw_slides = source.get("pages")
    if not isinstance(raw_slides, list) or not raw_slides:
        raise ValueError("PPT 大纲至少需要一页。")
    slides: list[dict[str, Any]] = []
    seen_keys: set[str] = set()
    for index, raw in enumerate(raw_slides, start=1):
        if not isinstance(raw, Mapping):
            _warning(
                warning_sink,
                "SLIDE_OBJECT_NORMALIZED",
                f"第 {index} 页不是结构化对象，已转为通用内容页。",
                page=index,
            )
            raw = {
                "title": f"第 {index} 页",
                "contentBrief": str(raw or "").strip() or "待补充内容",
                "pageType": "dynamic",
            }
        slide_key = str(raw.get("slideKey") or raw.get("key") or "").strip()
        page_type = str(raw.get("pageType") or raw.get("template") or "").strip()
        requested_page_type = str(
            raw.get("requestedPageType")
            or raw.get("requested_page_type")
            or ""
        ).strip()
        title = str(raw.get("title") or slide_key).strip()
        if not slide_key:
            slide_key = f"slide-{index:02d}"
            _warning(
                warning_sink,
                "SLIDE_KEY_GENERATED",
                f"第 {index} 页缺少稳定标识，已生成 {slide_key}。",
                page=index,
                slide_key=slide_key,
            )
        if slide_key in seen_keys:
            original_key = slide_key
            suffix = 2
            while f"{original_key}-{suffix}" in seen_keys:
                suffix += 1
            slide_key = f"{original_key}-{suffix}"
            _warning(
                warning_sink,
                "SLIDE_KEY_DEDUPED",
                f"页面稳定标识 {original_key} 重复，已改为 {slide_key}。",
                page=index,
                slide_key=slide_key,
            )
        if not page_type:
            page_type = "dynamic"
            _warning(
                warning_sink,
                "PAGE_TYPE_FALLBACK",
                f"页面 {slide_key} 没有功能页型，已使用当前主题的通用版式。",
                slide_key=slide_key,
            )
        coverage_refs_raw = raw.get("coverageRefs")
        if not isinstance(coverage_refs_raw, list):
            coverage_refs_raw = raw.get("coverage_refs")
        coverage_refs: list[str] = []
        for value in coverage_refs_raw or []:
            normalized_ref = str(value).strip()
            if normalized_ref and normalized_ref not in coverage_refs:
                coverage_refs.append(normalized_ref)
        if len(coverage_refs) != len(
            [value for value in (coverage_refs_raw or []) if str(value).strip()]
        ):
            _warning(
                warning_sink,
                "SLIDE_COVERAGE_DEDUPED",
                f"页面 {slide_key} 的重复教学覆盖已去重。",
                slide_key=slide_key,
            )
        teaching_purpose = str(
            raw.get("teachingPurpose")
            or raw.get("teaching_purpose")
            or ""
        ).strip()
        content_brief = str(
            raw.get("contentBrief") or raw.get("content_brief") or ""
        ).strip()
        screen_content = raw.get("screenContent")
        if not isinstance(screen_content, Mapping):
            screen_content = raw.get("slots")
        screen_content = copy.deepcopy(dict(screen_content or {}))
        raw_needs_image = raw.get("needsImage", raw.get("needs_image"))
        # Backward-compatible frozen fixtures may already carry an explicit
        # imagePrompt in screenContent. That is an explicit page-level request,
        # not the removed "every page gets an image" rule.
        legacy_image_prompt = str(screen_content.get("imagePrompt") or "").strip()
        if isinstance(raw_needs_image, bool):
            needs_image = raw_needs_image
        elif raw_needs_image is None:
            needs_image = bool(legacy_image_prompt)
        else:
            # 图片字段来自模型时偶尔会返回“是/否”或 true/false 字符串。
            # 这是生成提示，不应成为整份大纲的合同失败原因。
            normalized_image_flag = str(raw_needs_image).strip().casefold()
            needs_image = normalized_image_flag in {
                "1",
                "true",
                "yes",
                "y",
                "是",
                "需要",
            }
        image_teaching_purpose = str(
            raw.get("imageTeachingPurpose")
            or raw.get("image_teaching_purpose")
            or (legacy_image_prompt if needs_image else "")
        ).strip()
        image_criticality = str(
            raw.get("imageCriticality")
            or raw.get("image_criticality")
            or ("supporting" if needs_image else "none")
        ).strip().casefold()
        (
            page_type,
            requested_page_type,
            capacity_switched,
        ) = _normalize_page_type_capacity(
            page_type=page_type,
            requested_page_type=requested_page_type,
            coverage_refs=coverage_refs,
            needs_image=needs_image,
            image_criticality=image_criticality,
            slide_key=slide_key,
            warnings=warning_sink,
        )
        if capacity_switched:
            screen_content = {}
        if not needs_image:
            image_teaching_purpose = ""
            image_criticality = "none"
            # A model may still emit imagePrompt out of habit. The frozen
            # page-level decision wins; the generator must not turn it into a
            # hidden request.
            screen_content.pop("imagePrompt", None)
        elif (
            page_type in VISUAL_PROMPT_UPGRADE_PAGE_TYPES
            and image_criticality == "core"
        ):
            # 教师确认图片承担教学任务时，不能因为原功能页没有媒体槽就
            # 静默降成无图页。统一切到通用视觉任务页，同时保留原页型，
            # 让后续修改和研究记录仍知道教师原先要的是哪类教学动作。
            requested_page_type = requested_page_type or page_type
            page_type = "visual_prompt"
            screen_content = {}
            _warning(
                warning_sink,
                "IMAGE_PAGE_SWITCHED_TO_VISUAL_PROMPT",
                f"页面 {slide_key} 的图片承担教学任务，已切换为通用视觉任务页。",
                slide_key=slide_key,
                requested_page_type=requested_page_type,
            )
        elif page_type not in IMAGE_SLOT_BY_PAGE_TYPE:
            # 没有真实媒体槽时保持原功能页，删除无法兑现的图片请求。
            # supporting 不足以推翻页型；core 也只有任务型页面能安全升级。
            # 结构/知识呈现页若真以图片为任务，应由大纲直接选 visual_prompt，
            # 归一化器不替模型重解释教学语义。
            needs_image = False
            image_teaching_purpose = ""
            image_criticality = "none"
            screen_content.pop("imagePrompt", None)
            _warning(
                warning_sink,
                "UNSUPPORTED_IMAGE_DROPPED_FOR_FUNCTION_PAGE",
                f"页面 {slide_key} 保留原教学页型，未承诺无槽位的图片。",
                slide_key=slide_key,
                page_type=page_type,
            )
        elif not image_teaching_purpose:
            # 图片用途属于生成提示，不是发布资格。模型漏写时从本页已有
            # 教学信息补一个可执行说明，不能要求它命中固定中文词表。
            image_teaching_purpose = (
                teaching_purpose
                or content_brief
                or f"辅助呈现“{title}”的课堂内容"
            )
        if image_criticality not in IMAGE_CRITICALITIES:
            image_criticality = "supporting" if needs_image else "none"
        if needs_image and image_criticality == "none":
            image_criticality = "supporting"
        slides.append(
            {
                "slideKey": slide_key,
                "pageType": page_type,
                "requestedPageType": requested_page_type,
                "title": title,
                "teachingPurpose": teaching_purpose,
                "module": str(raw.get("module") or "").strip(),
                # 逐页事务原则：合同只锁结构与教学覆盖。screenContent 可以
                # 为空（由逐页管线在执行期填槽），contentBrief 是给填槽模型
                # 的内容提要。合同哈希同样覆盖这两个字段。
                "contentBrief": content_brief,
                "screenContent": screen_content,
                "teacherNotes": str(
                    raw.get("teacherNotes") or raw.get("notes") or ""
                ).strip(),
                "assetRequirements": copy.deepcopy(
                    (
                        list(raw.get("assetRequirements"))
                        if isinstance(raw.get("assetRequirements"), list)
                        else [dict(raw.get("assetRequirements"))]
                        if isinstance(raw.get("assetRequirements"), Mapping)
                        else []
                    )
                ),
                "needsImage": needs_image,
                "imageTeachingPurpose": image_teaching_purpose,
                "imageCriticality": image_criticality,
                "coverageRefs": coverage_refs,
            }
        )
        seen_keys.add(slide_key)
    return slides


def _reconcile_coverage(
    slides: list[dict[str, Any]],
    requirements: list[dict[str, str]],
    *,
    warnings: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """把教学覆盖矛盾归一化并留下警告，不再拒绝整份大纲。"""

    declared = {str(item["coverageRef"]): item for item in requirements}
    for slide in slides:
        for coverage_ref in slide.get("coverageRefs") or []:
            value = str(coverage_ref)
            item = declared.get(value)
            if item is None:
                item = {"coverageRef": value, "status": "required", "reason": ""}
                requirements.append(item)
                declared[value] = item
                _warning(
                    warnings,
                    "UNDECLARED_COVERAGE_ADDED",
                    f"页面 {slide.get('slideKey')} 引用了未声明教学点 {value}，已补入清单。",
                    slide_key=slide.get("slideKey"),
                    coverage_ref=value,
                )
            elif item["status"] == "omitted":
                item["status"] = "required"
                item["reason"] = ""
                _warning(
                    warnings,
                    "OMITTED_COVERAGE_RESTORED",
                    f"教学点 {value} 已实际出现在页面中，已恢复为 required。",
                    coverage_ref=value,
                )

    covered = {
        str(coverage_ref)
        for slide in slides
        for coverage_ref in (slide.get("coverageRefs") or [])
    }
    missing = [
        str(item["coverageRef"])
        for item in requirements
        if item["status"] == "required" and item["coverageRef"] not in covered
    ]
    if missing:
        page_type_hints = {
            "vocab": ("vocab_", "objectives"),
            "grammar": ("grammar_", "objectives"),
            "text": ("text_", "role_play"),
            "phonetics": ("phonetics_", "drill"),
        }
        fallback_indices = [
            index
            for index, slide in enumerate(slides)
            if str(slide.get("pageType") or "")
            not in {"cover", "section", "summary"}
        ] or list(range(len(slides)))
        prefix_offsets: dict[str, int] = {}
        for fallback_offset, coverage_ref in enumerate(missing):
            prefix, _, label = coverage_ref.partition(":")
            hints = page_type_hints.get(prefix, ())
            candidate_indices = [
                index
                for index, slide in enumerate(slides)
                if any(
                    str(slide.get("pageType") or "").startswith(hint)
                    for hint in hints
                )
            ] or fallback_indices
            offset = prefix_offsets.get(prefix, fallback_offset)
            target_index = candidate_indices[offset % len(candidate_indices)]
            prefix_offsets[prefix] = offset + 1
            target = slides[target_index]
            refs = list(target.get("coverageRefs") or [])
            refs.append(coverage_ref)
            target["coverageRefs"] = refs
            content_brief = str(target.get("contentBrief") or "").strip()
            supplement = f"补充教学点：{label or coverage_ref}"
            target["contentBrief"] = (
                f"{content_brief}；{supplement}" if content_brief else supplement
            )
        _warning(
            warnings,
            "REQUIRED_COVERAGE_ASSIGNED",
            "部分教材教学点原本未分配到页面，已补入最相关页面并保留待教师核对。",
            coverage_refs=missing,
        )
    return slides, requirements


def _validate_image_policy(slides: list[Mapping[str, Any]]) -> None:
    """图片字段只描述生成计划，不再承担大纲发布门。

    新合同会在 ``_normalized_slides`` 中把无媒体槽、缺用途或未知重要性
    归一化。这里保留入口是为了兼容旧合同校验调用，但不因图片语义或
    模型措辞拒绝整份课件。
    """

    del slides


def freeze_outline_contract(
    outline: Mapping[str, Any],
    *,
    confirmed_page_count: int | None = None,
    page_count_source: str | None = None,
    confirmed_at: str | None = None,
) -> dict[str, Any]:
    """规范化并冻结教师确认的大纲，返回带 SHA-256 的可持久化合同。"""

    warnings: list[dict[str, Any]] = []
    slides = _normalized_slides(outline, warnings=warnings)
    requirements = _normalized_coverage_requirements(outline, warnings=warnings)
    slides, requirements = _reconcile_coverage(
        slides,
        requirements,
        warnings=warnings,
    )
    _validate_image_policy(slides)
    explicit_count = confirmed_page_count
    if explicit_count is None and outline.get("confirmedPageCount") is not None:
        explicit_count = int(outline["confirmedPageCount"])
    actual_count = len(slides)
    confirmed_count = explicit_count if explicit_count is not None else actual_count
    if not 1 <= confirmed_count <= 60:
        raise ValueError("教师确认的 PPT 页数必须在 1-60 页之间。")
    if confirmed_count != actual_count:
        raise ValueError(
            f"教师确认 {confirmed_count} 页，但冻结大纲实际为 {actual_count} 页。"
        )
    source = str(
        page_count_source
        or outline.get("pageCountSource")
        or ("teacher" if explicit_count is not None else "default")
    ).casefold()
    if source not in {"default", "teacher", "negotiated"}:
        source = "teacher" if explicit_count is not None else "default"
        _warning(
            warnings,
            "PAGE_COUNT_SOURCE_NORMALIZED",
            f"页数来源字段无效，已按 {source} 处理。",
        )
    template_theme: dict[str, str] | None = None
    raw_theme = outline.get("templateTheme")
    if raw_theme is not None:
        if not isinstance(raw_theme, Mapping):
            raise ValueError("PPT 大纲模板主题合同格式不正确。")
        theme_id = str(raw_theme.get("theme_id") or "").strip()
        if theme_id not in ppt_theme_policy.THEME_MARKERS:
            raise ValueError("PPT 大纲模板主题不在正式预设范围内。")
        selection = str(raw_theme.get("theme_selection") or "automatic").strip()
        if selection not in {"automatic", "manual"}:
            raise ValueError("PPT 大纲模板主题的选择方式无效。")
        template_theme = {
            "theme_id": theme_id,
            "theme_version": str(raw_theme.get("theme_version") or "1.0").strip(),
            "theme_seed": str(raw_theme.get("theme_seed") or "").strip(),
            "theme_selection": selection,
        }
    base: dict[str, Any] = {
        "schemaVersion": OUTLINE_CONTRACT_SCHEMA_VERSION,
        "status": "confirmed",
        "logicalDeckId": str(
            outline.get("logicalDeckId") or outline.get("deckKey") or ""
        ).strip(),
        "title": str(outline.get("title") or "综合课课件").strip(),
        "lessonLabel": str(
            outline.get("lessonLabel") or outline.get("title") or ""
        ).strip(),
        "requirement": str(outline.get("requirement") or "").strip(),
        "createdAt": str(
            outline.get("createdAt") or "2026-07-30T00:00:00+08:00"
        ),
        "confirmedAt": str(
            confirmed_at
            or outline.get("confirmedAt")
            or outline.get("createdAt")
            or "2026-07-30T00:00:00+08:00"
        ),
        "defaultPageCount": DEFAULT_PAGE_COUNT,
        "confirmedPageCount": confirmed_count,
        "pageCountSource": source,
        "coverageRequirements": requirements,
        "slides": slides,
        "normalizationWarnings": warnings,
    }
    if template_theme is not None:
        base["templateTheme"] = template_theme
    if not base["logicalDeckId"]:
        raise ValueError("PPT 大纲缺少 logicalDeckId。")
    base["contractSha256"] = _contract_hash(base)
    return base


def validate_outline_contract(contract: Mapping[str, Any]) -> dict[str, Any]:
    """验证冻结合同未被篡改，并返回可安全交给模板引擎的副本。"""

    candidate = copy.deepcopy(dict(contract))
    supplied_hash = str(candidate.pop("contractSha256", "")).strip()
    if candidate.get("schemaVersion") != OUTLINE_CONTRACT_SCHEMA_VERSION:
        raise ValueError("PPT 大纲合同版本不受支持。")
    if candidate.get("status") != "confirmed":
        raise ValueError("PPT 大纲尚未由教师确认，不能开始生成。")
    expected_hash = _contract_hash(candidate)
    if supplied_hash != expected_hash:
        raise ValueError("PPT 大纲合同哈希不一致；确认后内容可能被改动。")
    slides = candidate.get("slides")
    requirements = candidate.get("coverageRequirements")
    if not isinstance(slides, list) or not isinstance(requirements, list):
        raise ValueError("PPT 大纲合同缺少页面或覆盖要求。")
    if int(candidate.get("confirmedPageCount") or 0) != len(slides):
        raise ValueError("PPT 大纲合同页数与冻结页面数量不一致。")
    template_theme = candidate.get("templateTheme")
    if template_theme is not None:
        if not isinstance(template_theme, Mapping):
            raise ValueError("PPT 大纲模板主题合同格式不正确。")
        if str(template_theme.get("theme_id") or "") not in ppt_theme_policy.THEME_MARKERS:
            raise ValueError("PPT 大纲模板主题不在正式预设范围内。")
        if str(template_theme.get("theme_selection") or "") not in {
            "automatic",
            "manual",
        }:
            raise ValueError("PPT 大纲模板主题的选择方式无效。")
    _validate_image_policy(slides)
    candidate["contractSha256"] = supplied_hash
    return candidate


def revise_slide(
    contract: Mapping[str, Any],
    *,
    slide_key: str,
    content_brief: str,
    page_type: str | None = None,
) -> dict[str, Any]:
    """只改一页的内容提要/预设页型，并重新冻结整份合同哈希。"""

    candidate = validate_outline_contract(contract)
    wanted_key = str(slide_key or "").strip()
    new_brief = str(content_brief or "").strip()
    if not wanted_key:
        raise ValueError("教师改页缺少稳定 slideKey。")
    if not new_brief:
        raise ValueError("教师改页要求不能为空。")
    matches = [
        row
        for row in candidate["slides"]
        if str(row.get("slideKey") or "").strip() == wanted_key
    ]
    if len(matches) != 1:
        raise ValueError(f"大纲合同中没有唯一页面 {wanted_key}。")
    matches[0]["contentBrief"] = new_brief
    requested_page_type = str(page_type or "").strip()
    if requested_page_type:
        matches[0]["pageType"] = requested_page_type
        # 不把旧页型的已填槽位带进新页型；执行期会按新模板重新填槽。
        matches[0]["screenContent"] = {}
        if requested_page_type not in IMAGE_SLOT_BY_PAGE_TYPE:
            matches[0]["needsImage"] = False
            matches[0]["imageTeachingPurpose"] = ""
            matches[0]["imageCriticality"] = "none"
    candidate.pop("contractSha256", None)
    candidate["contractSha256"] = _contract_hash(candidate)
    return validate_outline_contract(candidate)


def revise_slide_content_brief(
    contract: Mapping[str, Any],
    *,
    slide_key: str,
    content_brief: str,
) -> dict[str, Any]:
    """兼容入口：只改一页 contentBrief。"""

    return revise_slide(
        contract,
        slide_key=slide_key,
        content_brief=content_brief,
    )


__all__ = [
    "DEFAULT_PAGE_COUNT",
    "IMAGE_CRITICALITIES",
    "IMAGE_SLOT_BY_PAGE_TYPE",
    "OUTLINE_CONTRACT_SCHEMA_VERSION",
    "freeze_outline_contract",
    "revise_slide",
    "revise_slide_content_brief",
    "validate_outline_contract",
]
