"""ARASAAC 开放图示素材源。

只读取官方公开 API，不需要密钥。ARASAAC 图示采用 CC BY-NC-SA，
因此本适配器始终保留完整署名，并明确标记为仅限非商业使用。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping
from urllib import parse as urllib_parse

from pptkit.media_common import (
    MediaGenerationError,
    MediaTransport,
    UrllibMediaTransport,
    atomic_write,
    configuration_values,
    first_value,
    image_format,
    next_version_path,
    sanitize_media_text,
)


DEFAULT_API_BASE_URL = "https://api.arasaac.org/v1"
DEFAULT_STATIC_BASE_URL = "https://static.arasaac.org/pictograms"
LICENSE = "CC BY-NC-SA"
AUTHOR = "Sergio Palao"
OWNER = "Government of Aragon (Spain)"
ATTRIBUTION = (
    "Pictograms author: Sergio Palao. Origin: ARASAAC "
    "(https://arasaac.org). License: CC BY-NC-SA. "
    "Owner: Government of Aragon (Spain)."
)
PPT_ATTRIBUTION = "图示：Sergio Palao / ARASAAC · CC BY-NC-SA"


@dataclass(frozen=True)
class ArasaacConfig:
    enabled: bool = True
    language: str = "zh"
    resolution: int = 2500
    timeout: float = 10.0
    api_base_url: str = DEFAULT_API_BASE_URL
    static_base_url: str = DEFAULT_STATIC_BASE_URL


@dataclass(frozen=True)
class ArasaacAsset:
    pictogram_id: int
    path: Path
    query: str
    keywords: tuple[str, ...]
    source_url: str
    image_url: str
    width: int | None
    height: int | None

    @property
    def metadata(self) -> dict[str, Any]:
        return {
            "origin": "licensed_external",
            "provider_route": "arasaac",
            "provider": "ARASAAC",
            "pictogram_id": self.pictogram_id,
            "library_query": self.query,
            "keywords": list(self.keywords),
            "source_ref": self.source_url,
            "image_url": self.image_url,
            "license": LICENSE,
            "license_notice": ATTRIBUTION,
            "noncommercial_only": True,
            "quality_gate": {"status": "official-library-asset"},
        }


def _as_bool(value: str, *, default: bool) -> bool:
    normalized = str(value or "").strip().casefold()
    if not normalized:
        return default
    return normalized not in {"0", "false", "off", "no"}


def load_arasaac_config(
    env_path: str | Path | None = None,
    *,
    environ: Mapping[str, str] | None = None,
) -> ArasaacConfig:
    values = configuration_values(env_path, environ=environ)
    timeout_raw = first_value(values, "ARASAAC_TIMEOUT")
    resolution_raw = first_value(values, "ARASAAC_RESOLUTION")
    try:
        timeout = float(timeout_raw) if timeout_raw else 10.0
    except ValueError:
        timeout = 10.0
    try:
        resolution = int(resolution_raw) if resolution_raw else 2500
    except ValueError:
        resolution = 2500
    if resolution not in {500, 2500}:
        resolution = 2500
    return ArasaacConfig(
        enabled=_as_bool(str(values.get("ARASAAC_ENABLED") or ""), default=True),
        language=first_value(values, "ARASAAC_LANGUAGE") or "zh",
        resolution=resolution,
        timeout=max(1.0, min(timeout, 30.0)),
        api_base_url=(
            first_value(values, "ARASAAC_API_BASE_URL") or DEFAULT_API_BASE_URL
        ).rstrip("/"),
        static_base_url=(
            first_value(values, "ARASAAC_STATIC_BASE_URL") or DEFAULT_STATIC_BASE_URL
        ).rstrip("/"),
    )


_PROMPT_PREFIXES = re.compile(
    r"^(?:请|帮我|麻烦)?"
    r"(?:(?:从|在)[^，。；]{0,24}?(?:图库|素材库|图片库)(?:里|中)?)?"
    r"(?:做|制作|生成|画|搜索|搜|找|检索|查找|插入|配)?"
    r"(?:一|1)?(?:张|幅|个)?(?:适合[^，。；]{0,24}的)?"
)
_PROMPT_NOISE = re.compile(
    r"(?:AI)?(?:课堂|教学|国际中文|中文课|综合课|PPT|课件)?"
    r"(?:配图|图片|插图|图示|图标|素材|情境图|场景图|词卡)"
)


def query_from_prompt(prompt: str) -> str:
    """从图片智能体或 PPT 的完整提示中提取 ARASAAC 中文检索词。"""

    value = sanitize_media_text(prompt, max_chars=1000)
    if "课堂配图：" in value:
        value = value.split("课堂配图：", 1)[1]
    value = value.split("。", 1)[0]
    value = re.sub(r"《[^》]{1,80}》", " ", value)
    value = _PROMPT_PREFIXES.sub("", value)
    value = _PROMPT_NOISE.sub("", value)
    value = re.sub(r"(?:不要|不需要|无需).*$", "", value)
    value = re.sub(r"[“”\"'‘’【】()\[\]：:，,；;。.!！?？]+", " ", value)
    value = re.sub(r"\s+", " ", value).strip(" 的地得·-")
    return value[:80]


def _keywords(item: Mapping[str, Any]) -> tuple[str, ...]:
    values: list[str] = []
    for raw in item.get("keywords") or []:
        if not isinstance(raw, Mapping):
            continue
        keyword = str(raw.get("keyword") or "").strip()
        if keyword and keyword not in values:
            values.append(keyword)
    return tuple(values)


def _match_score(query: str, item: Mapping[str, Any]) -> tuple[int, int, int]:
    keywords = _keywords(item)
    exact = int(query in keywords)
    overlap = max(
        (
            min(len(query), len(keyword))
            for keyword in keywords
            if query in keyword or keyword in query
        ),
        default=0,
    )
    return exact, overlap, int(item.get("downloads") or 0)


def search_pictograms(
    query: str,
    *,
    config: ArasaacConfig | None = None,
    transport: MediaTransport | None = None,
    limit: int = 8,
) -> list[dict[str, Any]]:
    cfg = config or load_arasaac_config()
    if not cfg.enabled:
        return []
    safe_query = sanitize_media_text(query, max_chars=80).strip()
    if not safe_query:
        return []
    encoded = urllib_parse.quote(safe_query, safe="")
    client = transport or UrllibMediaTransport(retries=0)
    try:
        body, _ = client.download(
            f"{cfg.api_base_url}/pictograms/{cfg.language}/bestsearch/{encoded}",
            timeout=cfg.timeout,
            max_bytes=4 * 1024 * 1024,
        )
    except MediaGenerationError as exc:
        # ARASAAC 用 HTTP 404 表示“这个检索词没有匹配项”。这不是源站
        # 故障；返回空列表后，上层会继续尝试同义词或下一家图库。
        if "（404）" in str(exc):
            return []
        raise
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise MediaGenerationError("ARASAAC 返回的检索结果无法读取。") from exc
    if not isinstance(payload, list):
        raise MediaGenerationError("ARASAAC 返回的检索结构不正确。")
    safe_items = [
        dict(item)
        for item in payload
        if isinstance(item, Mapping)
        and not bool(item.get("violence"))
        and not bool(item.get("sex"))
        and int(item.get("_id") or 0) > 0
    ]
    safe_items.sort(key=lambda item: _match_score(safe_query, item), reverse=True)
    return safe_items[: max(1, min(int(limit), 20))]


def retrieve_pictogram(
    prompt: str,
    *,
    output_dir: str | Path,
    version: int,
    config: ArasaacConfig | None = None,
    transport: MediaTransport | None = None,
) -> ArasaacAsset | None:
    """检索并下载一个官方图示；无可靠命中时返回 ``None``。"""

    cfg = config or load_arasaac_config()
    if not cfg.enabled:
        return None
    query = query_from_prompt(prompt)
    if len(query) < 1:
        return None
    client = transport or UrllibMediaTransport(retries=0)
    matches = search_pictograms(query, config=cfg, transport=client, limit=8)
    if not matches:
        return None
    best = matches[0]
    pictogram_id = int(best["_id"])
    image_url = (
        f"{cfg.static_base_url}/{pictogram_id}/"
        f"{pictogram_id}_{cfg.resolution}.png"
    )
    data, _ = client.download(
        image_url,
        timeout=cfg.timeout,
        max_bytes=8 * 1024 * 1024,
    )
    suffix, width, height = image_format(data)
    target = next_version_path(output_dir, "teaching-image", version, f".{suffix}")
    atomic_write(target, data)
    return ArasaacAsset(
        pictogram_id=pictogram_id,
        path=target,
        query=query,
        keywords=_keywords(best),
        source_url=f"https://arasaac.org/pictograms/{cfg.language}/{pictogram_id}",
        image_url=image_url,
        width=width,
        height=height,
    )


__all__ = [
    "ATTRIBUTION",
    "AUTHOR",
    "ArasaacAsset",
    "ArasaacConfig",
    "LICENSE",
    "OWNER",
    "PPT_ATTRIBUTION",
    "load_arasaac_config",
    "query_from_prompt",
    "retrieve_pictogram",
    "search_pictograms",
]
