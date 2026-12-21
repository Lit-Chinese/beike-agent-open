"""PPT 局部修订的教师交付投影。

完整课件快照是版本、回滚和下一轮修订的事实源；教师本轮下载与预览则只
包含真实发生变化的页面。两者必须从同一份前后快照确定性派生，不能靠再次
生成，也不能为了单页交付破坏完整版本链。
"""

from __future__ import annotations

import copy
import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

DELIVERY_PROJECTION_SCHEMA = "v8.ppt-local-delivery.1"


class PPTDeliveryProjectionError(ValueError):
    """服务声明的局部变更与真实页面差异不一致。"""


@dataclass(frozen=True, slots=True)
class PPTDeliveryProjection:
    deck: dict[str, Any]
    page_numbers: tuple[int, ...]
    slide_ids: tuple[str, ...]
    canonical_slide_count: int

    @property
    def delivered_slide_count(self) -> int:
        return len(self.page_numbers)

    def metadata(self) -> dict[str, Any]:
        return {
            "schema_version": DELIVERY_PROJECTION_SCHEMA,
            "scope": "local_revision",
            "page_numbers": list(self.page_numbers),
            "slide_ids": list(self.slide_ids),
            "canonical_slide_count": self.canonical_slide_count,
            "delivered_slide_count": self.delivered_slide_count,
        }


def _canonical(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )


def _slides(deck: Mapping[str, Any]) -> list[dict[str, Any]]:
    raw = deck.get("slides")
    if not isinstance(raw, list) or not raw:
        raise PPTDeliveryProjectionError("PPT 快照没有可核对的页面。")
    if any(not isinstance(item, Mapping) for item in raw):
        raise PPTDeliveryProjectionError("PPT 页面不是可核对的结构化对象。")
    return [copy.deepcopy(dict(item)) for item in raw]


def _stable_ids(slides: list[dict[str, Any]]) -> tuple[str, ...]:
    ids = tuple(str(slide.get("id") or "").strip() for slide in slides)
    if any(not slide_id for slide_id in ids) or len(set(ids)) != len(ids):
        raise PPTDeliveryProjectionError("PPT 页面缺少唯一稳定 ID。")
    return ids


def _declared_changed_pages(deck: Mapping[str, Any]) -> tuple[int, ...]:
    revision = deck.get("revision")
    if not isinstance(revision, Mapping) or "changedPages" not in revision:
        return ()
    raw = revision.get("changedPages")
    if not isinstance(raw, list):
        raise PPTDeliveryProjectionError("PPT 修订回执中的变更页不是数组。")
    pages: list[int] = []
    for value in raw:
        if not isinstance(value, int) or isinstance(value, bool) or value < 1:
            raise PPTDeliveryProjectionError("PPT 修订回执包含无效变更页码。")
        if value not in pages:
            pages.append(value)
    return tuple(sorted(pages))


def project_local_revision_delivery(
    before: Mapping[str, Any] | None,
    after: Mapping[str, Any],
) -> PPTDeliveryProjection | None:
    """从真实前后快照派生局部交付；整套变化返回 ``None``。

    返回 ``None`` 表示应按完整课件交付：首次生成、页面增删/重排、没有可见
    页面变化，或每一页都发生了变化。服务若显式声明 ``changedPages``，其值
    必须与逐页真实差异完全一致，否则失败关闭。
    """

    if before is None:
        return None
    before_slides = _slides(before)
    after_slides = _slides(after)
    if len(before_slides) != len(after_slides):
        return None
    before_ids = _stable_ids(before_slides)
    after_ids = _stable_ids(after_slides)
    if before_ids != after_ids:
        return None

    changed_pages = tuple(
        index
        for index, (old, new) in enumerate(
            zip(before_slides, after_slides, strict=True),
            start=1,
        )
        if _canonical(old) != _canonical(new)
    )
    declared = _declared_changed_pages(after)
    if declared and declared != changed_pages:
        raise PPTDeliveryProjectionError(
            "PPT 服务声明的变更页与真实页面差异不一致。"
        )
    if not changed_pages or len(changed_pages) == len(after_slides):
        return None

    projected = copy.deepcopy(dict(after))
    selected: list[dict[str, Any]] = []
    selected_ids: list[str] = []
    for page_number in changed_pages:
        slide = copy.deepcopy(after_slides[page_number - 1])
        slide["deliveryOriginalPageNumber"] = page_number
        selected.append(slide)
        selected_ids.append(after_ids[page_number - 1])
    projected["slides"] = selected
    projected["deliveryProjection"] = {
        "schemaVersion": DELIVERY_PROJECTION_SCHEMA,
        "scope": "local-revision",
        "canonicalSlideCount": len(after_slides),
        "deliveredSlideCount": len(selected),
        "pageNumbers": list(changed_pages),
        "slideIds": selected_ids,
    }
    return PPTDeliveryProjection(
        deck=projected,
        page_numbers=changed_pages,
        slide_ids=tuple(selected_ids),
        canonical_slide_count=len(after_slides),
    )


def read_local_revision_delivery(
    deck: Mapping[str, Any],
) -> PPTDeliveryProjection | None:
    """读取并完整校验局部交付投影；普通完整课件返回 ``None``。"""

    raw = deck.get("deliveryProjection")
    if raw is None:
        return None
    if not isinstance(raw, Mapping):
        raise PPTDeliveryProjectionError("PPT 局部交付元数据不是结构化对象。")
    if (
        raw.get("schemaVersion") != DELIVERY_PROJECTION_SCHEMA
        or raw.get("scope") != "local-revision"
    ):
        raise PPTDeliveryProjectionError("PPT 局部交付元数据版本或范围无效。")

    slides = _slides(deck)
    slide_ids = _stable_ids(slides)
    delivered = raw.get("deliveredSlideCount")
    canonical = raw.get("canonicalSlideCount")
    page_numbers = raw.get("pageNumbers")
    declared_slide_ids = raw.get("slideIds")
    if (
        not isinstance(delivered, int)
        or isinstance(delivered, bool)
        or delivered != len(slides)
        or not isinstance(canonical, int)
        or isinstance(canonical, bool)
        or canonical <= delivered
        or not isinstance(page_numbers, list)
        or not isinstance(declared_slide_ids, list)
    ):
        raise PPTDeliveryProjectionError("PPT 局部交付页数元数据不一致。")
    pages = tuple(page_numbers)
    if (
        len(pages) != delivered
        or any(
            not isinstance(page, int)
            or isinstance(page, bool)
            or page < 1
            or page > canonical
            for page in pages
        )
        or len(set(pages)) != delivered
        or tuple(str(value or "").strip() for value in declared_slide_ids)
        != slide_ids
    ):
        raise PPTDeliveryProjectionError("PPT 局部交付页面身份元数据不一致。")
    return PPTDeliveryProjection(
        deck=copy.deepcopy(dict(deck)),
        page_numbers=pages,
        slide_ids=slide_ids,
        canonical_slide_count=canonical,
    )


def delivery_page_numbers(deck: Mapping[str, Any]) -> tuple[int, ...]:
    """读取投影中的原页码；普通完整课件返回 1..N。"""

    slides = deck.get("slides")
    count = len(slides) if isinstance(slides, list) else 0
    projection = read_local_revision_delivery(deck)
    if projection is None:
        return tuple(range(1, count + 1))
    return projection.page_numbers


def canonical_slide_count(deck: Mapping[str, Any]) -> int:
    projection = read_local_revision_delivery(deck)
    if projection is not None:
        return projection.canonical_slide_count
    slides = deck.get("slides")
    return len(slides) if isinstance(slides, list) else 0


__all__ = [
    "DELIVERY_PROJECTION_SCHEMA",
    "PPTDeliveryProjection",
    "PPTDeliveryProjectionError",
    "canonical_slide_count",
    "delivery_page_numbers",
    "project_local_revision_delivery",
    "read_local_revision_delivery",
]
