"""Wikimedia Commons 真实照片适配器。

只读取官方 MediaWiki API，不需要密钥。许可、作者或来源页缺任一项即拒绝；
同时硬性过滤非开放许可、低分辨率、动图、SVG 与水印素材。
"""

from __future__ import annotations

import html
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


DEFAULT_API_URL = "https://commons.wikimedia.org/w/api.php"
LICENSE_WHITELIST = ("PD", "CC0", "CC BY", "CC BY-SA")
PPT_ATTRIBUTION_PREFIX = "照片：Wikimedia Commons"


@dataclass(frozen=True)
class WikimediaConfig:
    enabled: bool = True
    timeout: float = 10.0
    api_url: str = DEFAULT_API_URL


@dataclass(frozen=True)
class WikimediaAsset:
    path: Path
    title: str
    author: str
    license: str
    attribution: str
    source_url: str
    image_url: str
    width: int
    height: int

    @property
    def model(self) -> str:
        return f"wikimedia-commons:{self.title}"

    @property
    def ppt_attribution(self) -> str:
        return f"{PPT_ATTRIBUTION_PREFIX} · {self.author} · {self.license}"

    @property
    def metadata(self) -> dict[str, Any]:
        return {
            "origin": "licensed_external",
            "provider_route": "wikimedia_commons",
            "provider": "Wikimedia Commons",
            "source_ref": self.source_url,
            "source_url": self.source_url,
            "image_url": self.image_url,
            "license": self.license,
            "license_notice": self.attribution,
            "attribution": self.attribution,
            "ppt_attribution": self.ppt_attribution,
            "noncommercial_only": False,
            "quality_gate": {
                "status": "official-library-asset",
                "minimum_width_px": 800,
            },
        }


def _as_bool(value: str, *, default: bool) -> bool:
    normalized = str(value or "").strip().casefold()
    if not normalized:
        return default
    return normalized not in {"0", "false", "off", "no"}


def load_wikimedia_config(
    env_path: str | Path | None = None,
    *,
    environ: Mapping[str, str] | None = None,
) -> WikimediaConfig:
    values = configuration_values(env_path, environ=environ)
    timeout_raw = first_value(values, "WIKIMEDIA_TIMEOUT")
    try:
        timeout = float(timeout_raw) if timeout_raw else 10.0
    except ValueError:
        timeout = 10.0
    return WikimediaConfig(
        enabled=_as_bool(
            str(values.get("WIKIMEDIA_ENABLED") or ""),
            default=True,
        ),
        timeout=max(1.0, min(timeout, 30.0)),
        api_url=(
            first_value(values, "WIKIMEDIA_API_URL") or DEFAULT_API_URL
        ),
    )


_HTML_TAG_RE = re.compile(r"<[^>]+>")
_SPACE_RE = re.compile(r"\s+")


def _plain_text(value: Any) -> str:
    text = html.unescape(_HTML_TAG_RE.sub(" ", str(value or "")))
    return _SPACE_RE.sub(" ", text).strip()


def _metadata_value(metadata: Mapping[str, Any], key: str) -> str:
    raw = metadata.get(key)
    if isinstance(raw, Mapping):
        raw = raw.get("value")
    return _plain_text(raw)


def _allowed_license(value: str) -> bool:
    normalized = _SPACE_RE.sub(" ", value.upper().replace("_", " ")).strip()
    if normalized in {"PD", "PUBLIC DOMAIN"} or normalized.startswith("PUBLIC DOMAIN "):
        return True
    if normalized == "CC0" or normalized.startswith("CC0 "):
        return True
    return bool(
        re.fullmatch(r"CC BY(?:-SA)?(?: \d+(?:\.\d+)?)?", normalized)
    )


def _source_url(title: str, image_info: Mapping[str, Any]) -> str:
    direct = str(
        image_info.get("descriptionurl")
        or image_info.get("descriptionshorturl")
        or ""
    ).strip()
    if direct:
        return direct
    return (
        "https://commons.wikimedia.org/wiki/"
        + urllib_parse.quote(title.replace(" ", "_"), safe="():_-")
    )


def _safe_page(
    page: Mapping[str, Any],
    *,
    minimum_width: int,
) -> dict[str, Any] | None:
    title = str(page.get("title") or "").strip()
    info_items = page.get("imageinfo")
    info = info_items[0] if isinstance(info_items, list) and info_items else None
    if not title or not isinstance(info, Mapping):
        return None
    mime = str(info.get("mime") or "").casefold()
    suffix = Path(title).suffix.casefold()
    if mime not in {"image/jpeg", "image/png"}:
        return None
    if suffix not in {".jpg", ".jpeg", ".png"}:
        return None
    width = int(info.get("width") or 0)
    height = int(info.get("height") or 0)
    if width < max(800, int(minimum_width)) or height <= 0:
        return None
    metadata = info.get("extmetadata")
    if not isinstance(metadata, Mapping):
        return None
    license_name = _metadata_value(metadata, "LicenseShortName")
    author = _metadata_value(metadata, "Artist")
    source_url = _source_url(title, info)
    if not license_name or not author or not source_url:
        return None
    if not _allowed_license(license_name):
        return None
    watermark_text = " ".join(
        [
            title,
            _metadata_value(metadata, "ImageDescription"),
            _metadata_value(metadata, "ObjectName"),
            _metadata_value(metadata, "Categories"),
        ]
    ).casefold()
    if any(marker in watermark_text for marker in ("watermark", "watermarked", "水印")):
        return None
    image_url = str(info.get("thumburl") or info.get("url") or "").strip()
    if not image_url:
        return None
    return {
        "title": title,
        "author": author,
        "license": license_name,
        "source_url": source_url,
        "image_url": image_url,
        "width": width,
        "height": height,
    }


def search_images(
    query: str,
    *,
    min_width: int = 800,
    config: WikimediaConfig | None = None,
    transport: MediaTransport | None = None,
    limit: int = 8,
) -> list[dict[str, Any]]:
    cfg = config or load_wikimedia_config()
    if not cfg.enabled:
        return []
    safe_query = sanitize_media_text(query, max_chars=160).strip()
    if not safe_query:
        return []
    params = {
        "action": "query",
        "format": "json",
        "formatversion": "2",
        "generator": "search",
        "gsrsearch": safe_query,
        "gsrnamespace": "6",
        "gsrlimit": str(max(1, min(int(limit), 20))),
        "prop": "imageinfo",
        "iiprop": "url|size|mime|extmetadata",
        "iiurlwidth": str(max(1024, int(min_width))),
        "iiextmetadatafilter": (
            "LicenseShortName|Artist|ImageDescription|ObjectName|Categories"
        ),
    }
    url = f"{cfg.api_url}?{urllib_parse.urlencode(params)}"
    client = transport or UrllibMediaTransport(retries=0)
    body, _ = client.download(
        url,
        timeout=cfg.timeout,
        max_bytes=8 * 1024 * 1024,
    )
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise MediaGenerationError("Wikimedia Commons 返回的检索结果无法读取。") from exc
    pages = ((payload.get("query") or {}).get("pages") or []) if isinstance(payload, Mapping) else []
    if not isinstance(pages, list):
        raise MediaGenerationError("Wikimedia Commons 返回的检索结构不正确。")
    return [
        accepted
        for page in pages
        if isinstance(page, Mapping)
        and (
            accepted := _safe_page(
                page,
                minimum_width=max(800, int(min_width)),
            )
        )
        is not None
    ]


def retrieve_image(
    query: str,
    *,
    output_dir: str | Path,
    version: int,
    min_width: int = 800,
    config: WikimediaConfig | None = None,
    transport: MediaTransport | None = None,
) -> WikimediaAsset | None:
    cfg = config or load_wikimedia_config()
    if not cfg.enabled:
        return None
    client = transport or UrllibMediaTransport(retries=0)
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
    if width < max(800, int(min_width)):
        return None
    target = next_version_path(
        output_dir,
        "teaching-image",
        version,
        f".{suffix}",
    )
    atomic_write(target, data)
    attribution = (
        f"{best['author']} · {best['license']} · Wikimedia Commons · "
        f"{best['source_url']}"
    )
    return WikimediaAsset(
        path=target,
        title=str(best["title"]),
        author=str(best["author"]),
        license=str(best["license"]),
        attribution=attribution,
        source_url=str(best["source_url"]),
        image_url=str(best["image_url"]),
        width=width,
        height=height,
    )


__all__ = [
    "DEFAULT_API_URL",
    "LICENSE_WHITELIST",
    "PPT_ATTRIBUTION_PREFIX",
    "WikimediaAsset",
    "WikimediaConfig",
    "load_wikimedia_config",
    "retrieve_image",
    "search_images",
]
