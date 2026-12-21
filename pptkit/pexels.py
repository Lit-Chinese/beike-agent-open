"""Pexels 免费图片库适配器。

官方 API（https://www.pexels.com/api/documentation/）免费、需密钥，
Authorization 头鉴权，支持 locale=zh-CN 中文检索。从大陆访问
API 与图片 CDN 均可达。

条款合规（接入时逐条核对）：
- 禁止批量抓取、制作竞争性图库、未经许可的机器学习训练——本产品
  只做教师逐轮触发的单张检索与下载，不做任何批量或训练用途；
- Pexels License 允许免费使用；署名非强制但受鼓励——作品元数据
  始终携带摄影师姓名与来源页链接；
- 无密钥时静默停用，不影响其余图库。
"""

from __future__ import annotations

import json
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

DEFAULT_API_URL = "https://api.pexels.com/v1/search"
LICENSE = "Pexels License"
ATTRIBUTION = "Pexels (pexels.com) · Pexels License"
PPT_ATTRIBUTION_PREFIX = "照片：Pexels"


@dataclass(frozen=True)
class PexelsConfig:
    enabled: bool = True
    api_key: str = ""
    timeout: float = 10.0
    api_url: str = DEFAULT_API_URL


@dataclass(frozen=True)
class PexelsAsset:
    path: Path
    alt: str
    author: str
    source_url: str
    image_url: str
    width: int
    height: int

    @property
    def model(self) -> str:
        return "pexels-photo-library"

    @property
    def ppt_attribution(self) -> str:
        return f"{PPT_ATTRIBUTION_PREFIX} · {self.author} · {LICENSE}"


def _as_bool(value: str, *, default: bool) -> bool:
    normalized = str(value or "").strip().casefold()
    if not normalized:
        return default
    return normalized not in {"0", "false", "off", "no"}


def load_pexels_config(
    env_path: str | Path | None = None,
    *,
    environ: Mapping[str, str] | None = None,
) -> PexelsConfig:
    values = configuration_values(env_path, environ=environ)
    timeout_raw = first_value(values, "PEXELS_TIMEOUT")
    try:
        timeout = float(timeout_raw) if timeout_raw else 10.0
    except ValueError:
        timeout = 10.0
    return PexelsConfig(
        enabled=_as_bool(str(values.get("PEXELS_ENABLED") or ""), default=True),
        api_key=(first_value(values, "PEXELS_API_KEY") or "").strip(),
        timeout=max(1.0, min(timeout, 30.0)),
        api_url=(first_value(values, "PEXELS_API_URL") or DEFAULT_API_URL),
    )


def _contains_cjk(value: str) -> bool:
    return any("㐀" <= char <= "鿿" for char in value)


def _safe_photo(
    photo: Mapping[str, Any],
    *,
    minimum_width: int,
) -> dict[str, Any] | None:
    src = photo.get("src")
    if not isinstance(src, Mapping):
        return None
    image_url = str(src.get("large2x") or src.get("original") or "").strip()
    source_url = str(photo.get("url") or "").strip()
    if not image_url or not source_url:
        return None
    width = int(photo.get("width") or 0)
    height = int(photo.get("height") or 0)
    if width < minimum_width or height <= 0:
        return None
    return {
        "alt": str(photo.get("alt") or "").strip(),
        "author": str(photo.get("photographer") or "Pexels").strip() or "Pexels",
        "source_url": source_url,
        "image_url": image_url,
        "width": width,
        "height": height,
    }


def search_images(
    query: str,
    *,
    min_width: int = 800,
    config: PexelsConfig | None = None,
    transport: MediaTransport | None = None,
    limit: int = 8,
) -> list[dict[str, Any]]:
    cfg = config or load_pexels_config()
    if not cfg.enabled or not cfg.api_key:
        return []
    safe_query = sanitize_media_text(query, max_chars=100).strip()
    if not safe_query:
        return []
    params = {
        "query": safe_query,
        "per_page": str(max(3, min(int(limit), 20))),
    }
    if _contains_cjk(safe_query):
        params["locale"] = "zh-CN"
    url = f"{cfg.api_url}?{urllib_parse.urlencode(params)}"
    client = transport or UrllibMediaTransport(
        retries=0,
        extra_headers=(("Authorization", cfg.api_key),),
    )
    body, _ = client.download(url, timeout=cfg.timeout, max_bytes=4 * 1024 * 1024)
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise MediaGenerationError("Pexels 返回的检索结果无法读取。") from exc
    photos = payload.get("photos") if isinstance(payload, Mapping) else None
    if not isinstance(photos, list):
        raise MediaGenerationError("Pexels 返回的检索结构不正确。")
    return [
        accepted
        for photo in photos
        if isinstance(photo, Mapping)
        and (
            accepted := _safe_photo(photo, minimum_width=max(1, int(min_width)))
        )
        is not None
    ]


def retrieve_image(
    query: str,
    *,
    output_dir: str | Path,
    version: int,
    min_width: int = 800,
    config: PexelsConfig | None = None,
    transport: MediaTransport | None = None,
) -> PexelsAsset | None:
    cfg = config or load_pexels_config()
    if not cfg.enabled or not cfg.api_key:
        return None
    client = transport or UrllibMediaTransport(
        retries=0,
        extra_headers=(("Authorization", cfg.api_key),),
    )
    matches = search_images(
        query,
        min_width=min_width,
        config=cfg,
        transport=client,
        limit=8,
    )
    if not matches:
        return None
    best = matches[0]
    data, _ = client.download(
        str(best["image_url"]),
        timeout=cfg.timeout,
        max_bytes=25 * 1024 * 1024,
    )
    suffix, decoded_width, decoded_height = image_format(data)
    width = int(decoded_width or best["width"])
    height = int(decoded_height or best["height"])
    target = next_version_path(output_dir, "teaching-image", version, f".{suffix}")
    atomic_write(target, data)
    return PexelsAsset(
        path=target,
        alt=str(best["alt"]),
        author=str(best["author"]),
        source_url=str(best["source_url"]),
        image_url=str(best["image_url"]),
        width=width,
        height=height,
    )


__all__ = [
    "ATTRIBUTION",
    "DEFAULT_API_URL",
    "LICENSE",
    "PPT_ATTRIBUTION_PREFIX",
    "PexelsAsset",
    "PexelsConfig",
    "load_pexels_config",
    "retrieve_image",
    "search_images",
]
