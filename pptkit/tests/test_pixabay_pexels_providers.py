"""Pixabay / Pexels 照片库适配器。

背景：服务器在大陆时，Wikimedia 整域不可达——photo 风格
只查 Wikimedia 等于照片检索永远失败。这两家库从大陆访问 API
与图片 CDN 全通。条款合规要点写在各适配器模块 docstring 里；这里钉住：
无密钥静默停用、命中即下载落盘（不盗链）、署名与来源完整、照片顺序
先走大陆可达的两家。
"""

import json

from pptkit import pexels, pixabay
from pptkit.image_library import provider_order


def _png(width: int, height: int) -> bytes:
    return (
        b"\x89PNG\r\n\x1a\n"
        + b"\x00\x00\x00\rIHDR"
        + width.to_bytes(4, "big")
        + height.to_bytes(4, "big")
        + b"\x00" * 8
    )


class _FakeTransport:
    def __init__(self, search_body: bytes, image_body: bytes):
        self.search_body = search_body
        self.image_body = image_body
        self.urls: list[str] = []

    def post_json(self, url, *, headers, payload, timeout):
        raise AssertionError("图库读取链路不应发送 POST")

    def download(self, url, *, timeout, max_bytes):
        self.urls.append(url)
        if url.endswith(".png") or "images" in url or "cdn" in url:
            return self.image_body, "image/png"
        return self.search_body, "application/json"


def test_pixabay_downloads_hit_and_keeps_attribution(tmp_path):
    transport = _FakeTransport(
        json.dumps({
            "hits": [{
                "type": "photo",
                "tags": "fruit, apple",
                "user": "photog",
                "pageURL": "https://pixabay.com/photos/fruit-123/",
                "largeImageURL": "https://cdn.pixabay.com/photo/fruit-123.png",
                "imageWidth": 1280,
                "imageHeight": 960,
            }]
        }).encode(),
        _png(1280, 960),
    )
    asset = pixabay.retrieve_image(
        "水果",
        output_dir=tmp_path,
        version=1,
        min_width=800,
        config=pixabay.PixabayConfig(api_key="k"),
        transport=transport,
    )

    assert asset is not None
    assert asset.path.is_file(), "命中必须下载到本地，不允许盗链"
    assert asset.author == "photog"
    assert "pixabay.com" in asset.source_url
    assert "lang=zh" in transport.urls[0], "中文主题应使用中文检索"
    assert "safesearch=true" in transport.urls[0]


def test_pixabay_without_key_is_silently_disabled(tmp_path):
    asset = pixabay.retrieve_image(
        "水果",
        output_dir=tmp_path,
        version=1,
        config=pixabay.PixabayConfig(api_key=""),
        transport=_FakeTransport(b"{}", b""),
    )
    assert asset is None


def test_pexels_downloads_hit_and_keeps_attribution(tmp_path):
    transport = _FakeTransport(
        json.dumps({
            "photos": [{
                "url": "https://www.pexels.com/photo/fruit-9/",
                "photographer": "someone",
                "alt": "fresh fruit",
                "width": 2000,
                "height": 1500,
                "src": {"large2x": "https://images.pexels.com/photos/9.png"},
            }]
        }).encode(),
        _png(2000, 1500),
    )
    asset = pexels.retrieve_image(
        "水果",
        output_dir=tmp_path,
        version=1,
        min_width=800,
        config=pexels.PexelsConfig(api_key="k"),
        transport=transport,
    )

    assert asset is not None
    assert asset.path.is_file()
    assert asset.author == "someone"
    assert "pexels.com" in asset.source_url
    assert "locale=zh-CN" in transport.urls[0], "中文主题应使用中文检索"


def test_pexels_without_key_is_silently_disabled(tmp_path):
    asset = pexels.retrieve_image(
        "水果",
        output_dir=tmp_path,
        version=1,
        config=pexels.PexelsConfig(api_key=""),
        transport=_FakeTransport(b"{}", b""),
    )
    assert asset is None


def test_small_images_are_rejected(tmp_path):
    transport = _FakeTransport(
        json.dumps({
            "hits": [{
                "type": "photo",
                "tags": "tiny",
                "user": "x",
                "pageURL": "https://pixabay.com/photos/t-1/",
                "largeImageURL": "https://cdn.pixabay.com/photo/t-1.png",
                "imageWidth": 400,
                "imageHeight": 300,
            }]
        }).encode(),
        _png(400, 300),
    )
    asset = pixabay.retrieve_image(
        "水果",
        output_dir=tmp_path,
        version=1,
        min_width=800,
        config=pixabay.PixabayConfig(api_key="k"),
        transport=transport,
    )
    assert asset is None, "低于清晰度门槛的图不交付"


def test_photo_order_prefers_mainland_reachable_providers():
    assert provider_order("找一张真实照片") == ("pixabay", "pexels", "wikimedia")
    assert provider_order("随便一个主题") == (
        "openmoji", "arasaac", "pixabay", "pexels", "wikimedia",
    )
