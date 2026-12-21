# 图标缓存放在可写的临时目录（BEIKE_MEDIA_CACHE 可改）。
"""OpenMoji 免费图标素材源。

官方没有搜索接口，因此锁定发布版 ``openmoji.json``，首次读取后落到磁盘
缓存；检索只使用 annotation/tags/openmoji_tags，之后可以离线完成。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
import os
import tempfile
from pathlib import Path
from typing import Any, Mapping

from pptkit.media_common import (
    MediaGenerationError,
    MediaTransport,
    PROJECT_ROOT,
    UrllibMediaTransport,
    atomic_write,
    configuration_values,
    first_value,
    image_format,
    next_version_path,
    sanitize_media_text,
)


VERSION = "17.0.0"
LICENSE = "CC BY-SA 4.0"
ATTRIBUTION = "OpenMoji (openmoji.org) · CC BY-SA 4.0"
PPT_ATTRIBUTION = "图标：OpenMoji (openmoji.org) · CC BY-SA 4.0"
DEFAULT_ASSET_BASE_URL = (
    "https://raw.githubusercontent.com/hfg-gmuend/openmoji/"
    f"{VERSION}/color/618x618"
)
DEFAULT_INDEX_URL = (
    "https://raw.githubusercontent.com/hfg-gmuend/openmoji/"
    f"{VERSION}/data/openmoji.json"
)
DEFAULT_CACHE_DIR = Path(os.environ.get("BEIKE_MEDIA_CACHE") or tempfile.gettempdir()) / "beike-image-library" / "openmoji"  # 代码目录在容器里只读，缓存放可写处
BUNDLED_INDEX_DIR = Path(__file__).resolve().parent / "assets" / "openmoji"


@dataclass(frozen=True)
class OpenMojiConfig:
    enabled: bool = True
    version: str = VERSION
    timeout: float = 8.0
    asset_base_url: str = DEFAULT_ASSET_BASE_URL
    index_url: str = DEFAULT_INDEX_URL
    cache_dir: Path = DEFAULT_CACHE_DIR


@dataclass(frozen=True)
class OpenMojiAsset:
    path: Path
    keyword: str
    emoji: str
    hexcode: str
    version: str
    source_url: str
    image_url: str
    width: int | None
    height: int | None

    @property
    def model(self) -> str:
        return f"openmoji-{self.version}:{self.hexcode}"

    @property
    def metadata(self) -> dict[str, Any]:
        return {
            "origin": "licensed_external",
            "provider_route": "openmoji",
            "provider": "OpenMoji",
            "library_query": self.keyword,
            "source_ref": self.source_url,
            "source_url": self.source_url,
            "image_url": self.image_url,
            "license": LICENSE,
            "license_notice": ATTRIBUTION,
            "attribution": ATTRIBUTION,
            "ppt_attribution": PPT_ATTRIBUTION,
            "noncommercial_only": False,
            "share_alike": True,
            "quality_gate": {"status": "official-library-asset"},
        }


def _as_bool(value: str, *, default: bool) -> bool:
    normalized = str(value or "").strip().casefold()
    if not normalized:
        return default
    return normalized not in {"0", "false", "off", "no"}


def load_openmoji_config(
    env_path: str | Path | None = None,
    *,
    environ: Mapping[str, str] | None = None,
) -> OpenMojiConfig:
    values = configuration_values(env_path, environ=environ)
    timeout_raw = first_value(values, "OPENMOJI_TIMEOUT")
    try:
        timeout = float(timeout_raw) if timeout_raw else 8.0
    except ValueError:
        timeout = 8.0
    version = first_value(values, "OPENMOJI_VERSION") or VERSION
    return OpenMojiConfig(
        enabled=_as_bool(str(values.get("OPENMOJI_ENABLED") or ""), default=True),
        version=version,
        timeout=max(1.0, min(timeout, 30.0)),
        asset_base_url=(
            first_value(values, "OPENMOJI_ASSET_BASE_URL")
            or (
                "https://raw.githubusercontent.com/hfg-gmuend/openmoji/"
                f"{version}/color/618x618"
            )
        ).rstrip("/"),
        index_url=(
            first_value(values, "OPENMOJI_INDEX_URL")
            or (
                "https://raw.githubusercontent.com/hfg-gmuend/openmoji/"
                f"{version}/data/openmoji.json"
            )
        ),
        cache_dir=Path(
            first_value(values, "OPENMOJI_CACHE_DIR") or DEFAULT_CACHE_DIR
        ),
    )


# 高频国际中文课堂词汇与 Unicode Emoji 的确定性映射。长词优先，避免
# “公交车”先误命中“车”；不调用模型，因此同一课件每次选择一致。
_KEYWORD_TO_EMOJI = {
    "公共汽车": "🚌",
    "公交车": "🚌",
    "出租车": "🚕",
    "自行车": "🚲",
    "电动车": "🛵",
    "火车": "🚆",
    "地铁": "🚇",
    "飞机": "✈️",
    "汽车": "🚗",
    "轮船": "🚢",
    "红绿灯": "🚦",
    "老师": "🧑‍🏫",
    "学生": "🧑‍🎓",
    "医生": "🧑‍⚕️",
    "警察": "👮",
    "家人": "👪",
    "家庭": "👪",
    "朋友": "🧑‍🤝‍🧑",
    "高兴": "😀",
    "开心": "😄",
    "微笑": "🙂",
    "难过": "😢",
    "伤心": "😭",
    "生气": "😠",
    "害怕": "😨",
    "惊讶": "😲",
    "思考": "🤔",
    "喜欢": "❤️",
    "苹果": "🍎",
    "香蕉": "🍌",
    "橙子": "🍊",
    "橘子": "🍊",
    "葡萄": "🍇",
    "西瓜": "🍉",
    "草莓": "🍓",
    "桃子": "🍑",
    "梨": "🍐",
    "米饭": "🍚",
    "面条": "🍜",
    "饺子": "🥟",
    "面包": "🍞",
    "鸡蛋": "🥚",
    "蛋糕": "🍰",
    "汉堡": "🍔",
    "披萨": "🍕",
    "咖啡": "☕",
    "茶": "🍵",
    "牛奶": "🥛",
    "筷子": "🥢",
    "吃饭": "🍽️",
    "餐厅": "🍴",
    "手机": "📱",
    "电话": "☎️",
    "电脑": "💻",
    "相机": "📷",
    "书包": "🎒",
    "铅笔": "✏️",
    "钢笔": "🖊️",
    "书": "📖",
    "学校": "🏫",
    "医院": "🏥",
    "银行": "🏦",
    "商店": "🏪",
    "超市": "🛒",
    "房子": "🏠",
    "家": "🏠",
    "购物": "🛍️",
    "价格": "🏷️",
    "钱": "💰",
    "晴天": "☀️",
    "下雨": "🌧️",
    "雨天": "🌧️",
    "下雪": "🌨️",
    "雪": "❄️",
    "刮风": "🌬️",
    "阴天": "☁️",
    "天气": "🌤️",
    "太阳": "☀️",
    "月亮": "🌙",
    "春天": "🌱",
    "夏天": "☀️",
    "秋天": "🍂",
    "冬天": "❄️",
    "春节": "🧧",
    "红包": "🧧",
    "灯笼": "🏮",
    "龙": "🐉",
    "生日": "🎂",
    "礼物": "🎁",
    "时间": "⏰",
    "日历": "📅",
    "问题": "❓",
    "正确": "✅",
    "错误": "❌",
    "注意": "⚠️",
    "目标": "🎯",
    "说话": "🗣️",
    "听": "👂",
    "看": "👀",
    "写": "✍️",
    "读": "📖",
    "唱歌": "🎤",
    "音乐": "🎵",
    "足球": "⚽",
    "篮球": "🏀",
    "跑步": "🏃",
    "游泳": "🏊",
}

_SCENE_MARKERS = (
    "场景",
    "情境",
    "对话",
    "故事",
    "人物",
    "正在",
    "一家",
    "教室里",
    "餐厅里",
    "商店里",
    "街道上",
    "水果摊",
    "合影",
)
_EXPLICIT_ICON_MARKERS = ("openmoji", "emoji", "表情", "图标", "符号", "小图")
_EMOJI_RE = re.compile(
    "[\U0001F000-\U0001FAFF\u2600-\u27BF]"
    "(?:\uFE0E|\uFE0F)?"
    "(?:\u200D[\U0001F000-\U0001FAFF\u2600-\u27BF](?:\uFE0E|\uFE0F)?)*"
)
_ENGLISH_TOKEN_RE = re.compile(r"[a-z0-9]+")


def emoji_hexcode(emoji: str) -> str:
    values = [f"{ord(char):04X}" for char in emoji]
    if len(values) == 2 and values[-1] == "FE0F":
        values.pop()
    return "-".join(values)


def source_url(version: str, hexcode: str) -> str:
    """返回可追溯到固定发布版具体文件的 GitHub 来源页。"""

    return (
        "https://github.com/hfg-gmuend/openmoji/blob/"
        f"{version}/color/618x618/{hexcode}.png"
    )


def _cache_path(config: OpenMojiConfig) -> Path:
    safe_version = re.sub(r"[^A-Za-z0-9._-]", "_", config.version)
    return config.cache_dir / f"openmoji-{safe_version}.json"


def _bundled_index_path(config: OpenMojiConfig) -> Path:
    safe_version = re.sub(r"[^A-Za-z0-9._-]", "_", config.version)
    return BUNDLED_INDEX_DIR / f"openmoji-{safe_version}.json"


def _parse_index(payload: bytes) -> list[dict[str, Any]]:
    try:
        raw = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise MediaGenerationError("OpenMoji 官方索引无法读取。") from exc
    if not isinstance(raw, list):
        raise MediaGenerationError("OpenMoji 官方索引结构不正确。")
    return [
        dict(item)
        for item in raw
        if isinstance(item, Mapping)
        and str(item.get("hexcode") or "").strip()
    ]


def load_index(
    *,
    config: OpenMojiConfig | None = None,
    transport: MediaTransport | None = None,
) -> list[dict[str, Any]]:
    """读取锁定版本索引；已有有效缓存时不联网。"""

    cfg = config or load_openmoji_config()
    if not cfg.enabled:
        return []
    cache_path = _cache_path(cfg)
    if cache_path.is_file():
        try:
            return _parse_index(cache_path.read_bytes())
        except (OSError, MediaGenerationError):
            pass
    bundled_path = _bundled_index_path(cfg)
    if transport is None and bundled_path.is_file():
        try:
            return _parse_index(bundled_path.read_bytes())
        except (OSError, MediaGenerationError):
            pass
    client = transport or UrllibMediaTransport(retries=0)
    body, _ = client.download(
        cfg.index_url,
        timeout=cfg.timeout,
        max_bytes=16 * 1024 * 1024,
    )
    items = _parse_index(body)
    atomic_write(
        cache_path,
        json.dumps(items, ensure_ascii=False, separators=(",", ":")).encode(
            "utf-8"
        ),
    )
    return items


def _index_text(item: Mapping[str, Any]) -> str:
    values: list[str] = []
    for key in ("annotation", "tags", "openmoji_tags"):
        raw = item.get(key)
        if isinstance(raw, list):
            values.extend(str(value) for value in raw)
        else:
            values.append(str(raw or ""))
    return " ".join(values).casefold()


def _search_score(tokens: tuple[str, ...], item: Mapping[str, Any]) -> tuple[int, int, int]:
    annotation = str(item.get("annotation") or "").casefold().strip()
    text = _index_text(item)
    exact_annotation = int(bool(annotation) and " ".join(tokens) == annotation)
    token_hits = sum(token in text for token in tokens)
    prefix_hits = sum(
        any(word.startswith(token) for word in _ENGLISH_TOKEN_RE.findall(text))
        for token in tokens
    )
    return exact_annotation, token_hits, prefix_hits


def search_icons(
    query_en: str,
    *,
    config: OpenMojiConfig | None = None,
    transport: MediaTransport | None = None,
    limit: int = 8,
) -> list[dict[str, Any]]:
    """按 1–3 个英文关键词搜索官方索引。"""

    safe_query = sanitize_media_text(query_en, max_chars=120).casefold()
    tokens = tuple(_ENGLISH_TOKEN_RE.findall(safe_query)[:3])
    if not tokens:
        return []
    matches = [
        item
        for item in load_index(config=config, transport=transport)
        if not str(item.get("skintone") or "").strip()
        if str(item.get("group") or "").strip() != "extras-openmoji"
        if all(token in _index_text(item) for token in tokens)
    ]
    matches.sort(key=lambda item: _search_score(tokens, item), reverse=True)
    return matches[: max(1, min(int(limit), 20))]


def select_emoji(prompt: str) -> tuple[str, str] | None:
    """为短词或明确图标需求选择 Emoji；完整情境返回 ``None``。"""

    value = sanitize_media_text(prompt, max_chars=1000)
    explicit = any(marker in value.casefold() for marker in _EXPLICIT_ICON_MARKERS)
    visible_emoji = _EMOJI_RE.search(value)
    if visible_emoji:
        return visible_emoji.group(0), visible_emoji.group(0)
    if not explicit and any(marker in value for marker in _SCENE_MARKERS):
        return None
    for keyword in sorted(_KEYWORD_TO_EMOJI, key=len, reverse=True):
        if keyword in value:
            return keyword, _KEYWORD_TO_EMOJI[keyword]
    return None


def retrieve_icon(
    prompt: str,
    *,
    query_en: str = "",
    output_dir: str | Path,
    version: int,
    config: OpenMojiConfig | None = None,
    transport: MediaTransport | None = None,
) -> OpenMojiAsset | None:
    cfg = config or load_openmoji_config()
    if not cfg.enabled:
        return None
    matches = search_icons(
        query_en,
        config=cfg,
        transport=transport,
        limit=8,
    ) if query_en.strip() else []
    if matches:
        best = matches[0]
        keyword = str(best.get("annotation") or query_en).strip()
        emoji = str(best.get("emoji") or "").strip()
        hexcode = str(best["hexcode"]).strip().upper()
    else:
        selected = select_emoji(prompt)
        if selected is None:
            return None
        keyword, emoji = selected
        hexcode = emoji_hexcode(emoji)
    image_url = f"{cfg.asset_base_url}/{hexcode}.png"
    client = transport or UrllibMediaTransport(retries=0)
    data, _ = client.download(
        image_url,
        timeout=cfg.timeout,
        max_bytes=3 * 1024 * 1024,
    )
    suffix, width, height = image_format(data)
    target = next_version_path(output_dir, "ppt-openmoji", version, f".{suffix}")
    atomic_write(target, data)
    return OpenMojiAsset(
        path=target,
        keyword=keyword,
        emoji=emoji,
        hexcode=hexcode,
        version=cfg.version,
        source_url=source_url(cfg.version, hexcode),
        image_url=image_url,
        width=width,
        height=height,
    )


__all__ = [
    "ATTRIBUTION",
    "LICENSE",
    "OpenMojiAsset",
    "OpenMojiConfig",
    "PPT_ATTRIBUTION",
    "VERSION",
    "emoji_hexcode",
    "load_index",
    "load_openmoji_config",
    "retrieve_icon",
    "search_icons",
    "select_emoji",
    "source_url",
]
