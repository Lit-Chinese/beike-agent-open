from __future__ import annotations

import io
import json
from urllib.parse import parse_qs, urlparse

from PIL import Image

from pptkit import ppt_media_filler, wikimedia_commons


def _jpeg(width: int = 1200, height: int = 900) -> bytes:
    stream = io.BytesIO()
    Image.new("RGB", (width, height), "#d9e7f3").save(stream, format="JPEG")
    return stream.getvalue()


class FakeWikimediaTransport:
    def __init__(self):
        self.urls: list[str] = []

    def post_json(self, url, *, headers, payload, timeout):
        raise AssertionError("Wikimedia Commons 读取链路不应发送 POST")

    def download(self, url, *, timeout, max_bytes):
        self.urls.append(url)
        if "w/api.php?" in url:
            query = parse_qs(urlparse(url).query)
            assert query["action"] == ["query"]
            assert query["generator"] == ["search"]
            assert query["gsrnamespace"] == ["6"]
            assert query["iiprop"] == ["url|size|mime|extmetadata"]
            payload = {
                "query": {
                    "pages": [
                        {
                            "title": "File:Rejected person.jpg",
                            "imageinfo": [
                                {
                                    "url": "https://upload.example/rejected.jpg",
                                    "width": 1600,
                                    "height": 1000,
                                    "mime": "image/jpeg",
                                    "descriptionurl": "https://commons.example/rejected",
                                    "extmetadata": {
                                        "LicenseShortName": {"value": "CC BY-NC 4.0"},
                                        "Artist": {"value": "Bad license"},
                                    },
                                }
                            ],
                        },
                        {
                            "title": "File:Great Wall.jpg",
                            "imageinfo": [
                                {
                                    "url": "https://upload.example/great-wall-original.jpg",
                                    "thumburl": "https://upload.example/great-wall-1024.jpg",
                                    "width": 2400,
                                    "height": 1600,
                                    "mime": "image/jpeg",
                                    "descriptionurl": "https://commons.wikimedia.org/wiki/File:Great_Wall.jpg",
                                    "extmetadata": {
                                        "LicenseShortName": {"value": "CC BY-SA 4.0"},
                                        "Artist": {"value": "<b>Example Author</b>"},
                                        "ImageDescription": {"value": "The Great Wall"},
                                    },
                                }
                            ],
                        },
                    ]
                }
            }
            return json.dumps(payload).encode("utf-8"), "application/json"
        assert url.endswith("great-wall-1024.jpg")
        return _jpeg(), "image/jpeg"


def test_wikimedia_search_filters_license_and_keeps_author():
    transport = FakeWikimediaTransport()
    matches = wikimedia_commons.search_images(
        "Great Wall China",
        transport=transport,
    )
    assert len(matches) == 1
    assert matches[0]["author"] == "Example Author"
    assert matches[0]["license"] == "CC BY-SA 4.0"


def test_wikimedia_retrieve_downloads_and_builds_attribution(tmp_path):
    transport = FakeWikimediaTransport()
    asset = wikimedia_commons.retrieve_image(
        "Great Wall China",
        output_dir=tmp_path,
        version=1,
        transport=transport,
    )
    assert asset is not None
    assert asset.path.is_file()
    assert asset.width >= 800
    assert asset.author == "Example Author"
    assert "CC BY-SA 4.0" in asset.attribution
    assert "Wikimedia Commons" in asset.ppt_attribution
    assert asset.metadata["source_url"].endswith("File:Great_Wall.jpg")


def test_wikimedia_rejects_missing_author_watermark_and_small_image():
    base_info = {
        "url": "https://upload.example/a.jpg",
        "width": 1600,
        "height": 1000,
        "mime": "image/jpeg",
        "descriptionurl": "https://commons.example/a",
        "extmetadata": {
            "LicenseShortName": {"value": "CC BY 4.0"},
            "Artist": {"value": "Author"},
        },
    }
    assert wikimedia_commons._safe_page(
        {"title": "File:A.jpg", "imageinfo": [{**base_info, "width": 799}]},
        minimum_width=800,
    ) is None
    no_author = {
        **base_info,
        "extmetadata": {
            "LicenseShortName": {"value": "CC BY 4.0"},
            "Artist": {"value": ""},
        },
    }
    assert wikimedia_commons._safe_page(
        {"title": "File:A.jpg", "imageinfo": [no_author]},
        minimum_width=800,
    ) is None
    watermarked = {
        **base_info,
        "extmetadata": {
            **base_info["extmetadata"],
            "ImageDescription": {"value": "Watermarked preview"},
        },
    }
    assert wikimedia_commons._safe_page(
        {"title": "File:A.jpg", "imageinfo": [watermarked]},
        minimum_width=800,
    ) is None


def test_ppt_wikimedia_photo_has_exact_visible_attribution(tmp_path):
    deck = {
        "title": "长城",
        "slides": [
            {
                "content": {
                    "canvas": {
                        "viewportSize": 1000,
                        "elements": [
                            {
                                "id": "frame-1",
                                "type": "shape",
                                "left": 100,
                                "top": 100,
                                "width": 500,
                                "height": 300,
                                "name": "长城真实照片",
                                "templateSlot": "hero.frame",
                                "placeholder": {
                                    "kind": "image",
                                    "status": "unresolved",
                                },
                            },
                            {
                                "id": "caption-1",
                                "type": "text",
                                "left": 100,
                                "top": 100,
                                "width": 500,
                                "height": 300,
                                "content": "AI配图位 · 长城真实照片",
                                "fontSizePt": 24,
                                "semanticRole": "content.prompt",
                                "templateSlot": "hero.caption",
                            },
                        ],
                    },
                    "template": {"audioSlots": []},
                }
            }
        ],
    }
    metadata = {
        "origin": "licensed_external",
        "provider": "Wikimedia Commons",
        "license": "CC BY-SA 4.0",
        "attribution": (
            "Example Author · CC BY-SA 4.0 · Wikimedia Commons · "
            "https://commons.example/great-wall"
        ),
        "ppt_attribution": (
            "照片：Wikimedia Commons · Example Author · CC BY-SA 4.0"
        ),
        "source_url": "https://commons.example/great-wall",
        "noncommercial_only": False,
        "share_alike": True,
    }
    filled, report = ppt_media_filler.fill_deck_media(
        deck,
        output_dir=tmp_path,
        image_generator=lambda _prompt, _ratio: (
            "data:image/jpeg;base64,abc",
            "wikimedia_commons",
            "wikimedia-commons:File:Great Wall.jpg",
            "ok",
            metadata,
        ),
        tts_generator=lambda _speech, _hint: ("", "", "", ""),
    )
    elements = filled["slides"][0]["content"]["canvas"]["elements"]
    credit = next(
        item
        for item in elements
        if item.get("name") == "Wikimedia Commons图片署名"
    )
    assert "Example Author" in credit["content"]
    assert report.catalog[0]["sourceUrl"] == "https://commons.example/great-wall"
    assert report.catalog[0]["license"] == "CC BY-SA 4.0"


def test_ppt_rejects_wikimedia_without_attribution(tmp_path):
    deck = {
        "title": "照片",
        "slides": [
            {
                "content": {
                    "canvas": {
                        "elements": [
                            {
                                "id": "frame-1",
                                "type": "shape",
                                "left": 0,
                                "top": 0,
                                "width": 500,
                                "height": 300,
                                "name": "照片",
                                "semanticRole": "visual.placeholder",
                                "templateSlot": "hero.frame",
                                "placeholder": {
                                    "kind": "image",
                                    "status": "unresolved",
                                },
                            }
                        ]
                    },
                    "template": {"audioSlots": []},
                }
            }
        ],
    }
    filled, report = ppt_media_filler.fill_deck_media(
        deck,
        output_dir=tmp_path,
        image_generator=lambda _prompt, _ratio: (
            "data:image/jpeg;base64,abc",
            "wikimedia_commons",
            "wikimedia-commons:File:Unknown.jpg",
            "ok",
        ),
        tts_generator=lambda _speech, _hint: ("", "", "", ""),
    )
    assert report.images_filled == 0
    assert "缺少作者、许可或来源页" in report.warnings[0]
    # 不依赖该图的页面允许带已知警告降级交付；
    # 缺失授权信息的素材仍然不得嵌入。
    assert filled.get("qualityStage") == "final"
    assert filled.get("media") == []
