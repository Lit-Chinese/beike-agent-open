"""PPT 三套预设主题的确定性入口策略。"""

from __future__ import annotations

import re
from dataclasses import dataclass


THEME_MARKERS: dict[str, tuple[str, ...]] = {
    "daishan": ("黛山", "水墨远黛", "水墨主题"),
    "molan": ("墨蓝", "沉稳雅正", "墨蓝主题"),
    "dunhuang": ("敦煌", "暖沙石彩", "敦煌主题"),
}

_FREEFORM_THEME_REQUEST_RE = re.compile(
    r"(?:PPT|ppt|课件|幻灯片|整套|页面)?"
    r"[^\n，。；;!！?？]{0,18}"
    r"(?:主题色|配色|视觉风格|界面风格|版式风格|"
    r"(?:儿童|可爱|活泼|商务|极简|科技|卡通|清新|"
    r"简约|现代|古典|国风)风)"
)


@dataclass(frozen=True, slots=True)
class ThemeRequest:
    status: str
    theme_ids: tuple[str, ...] = ()

    @property
    def theme_id(self) -> str | None:
        return self.theme_ids[0] if self.status == "supported" else None


def classify_theme_request(text: str) -> ThemeRequest:
    """区分未指定、单一预设、多预设和自由风格。"""

    value = str(text or "")
    matches = tuple(
        theme_id
        for theme_id, markers in THEME_MARKERS.items()
        if any(marker in value for marker in markers)
    )
    if len(matches) > 1:
        return ThemeRequest("multiple", matches)
    if len(matches) == 1:
        return ThemeRequest("supported", matches)
    if _FREEFORM_THEME_REQUEST_RE.search(value):
        return ThemeRequest("unsupported")
    return ThemeRequest("unspecified")


__all__ = ["THEME_MARKERS", "ThemeRequest", "classify_theme_request"]
