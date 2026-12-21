from __future__ import annotations

import base64
import json

from pptkit import image_library, openmoji, ppt_media_filler


PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


class FakeOpenMojiTransport:
    def __init__(self):
        self.urls: list[str] = []

    def post_json(self, url, *, headers, payload, timeout):
        raise AssertionError("OpenMoji 只读取静态素材")

    def download(self, url, *, timeout, max_bytes):
        self.urls.append(url)
        if url.endswith("/data/openmoji.json"):
            return (
                json.dumps(
                    [
                        {
                            "emoji": "🍎",
                            "hexcode": "1F34E",
                            "annotation": "red apple",
                            "tags": "apple, fruit, red",
                            "openmoji_tags": "food",
                        },
                        {
                            "emoji": "🍌",
                            "hexcode": "1F34C",
                            "annotation": "banana",
                            "tags": "banana, fruit",
                            "openmoji_tags": "food",
                        },
                    ]
                ).encode("utf-8"),
                "application/json",
            )
        return PNG_1X1, "image/png"


def test_short_vocab_and_explicit_icon_select_openmoji():
    assert openmoji.select_emoji("香蕉") == ("香蕉", "🍌")
    assert openmoji.select_emoji("请放一个天气图标") == ("天气", "🌤️")
    assert openmoji.select_emoji("水果摊上的香蕉情境图") is None


def test_emoji_hexcode_removes_simple_variation_selector():
    assert openmoji.emoji_hexcode("🍎") == "1F34E"
    assert openmoji.emoji_hexcode("✈️") == "2708"
    assert openmoji.emoji_hexcode("🧑‍🏫") == "1F9D1-200D-1F3EB"
    assert openmoji.select_emoji("使用🧑‍🏫图标") == ("🧑‍🏫", "🧑‍🏫")


def test_retrieve_openmoji_uses_pinned_release_png(tmp_path):
    transport = FakeOpenMojiTransport()
    config = openmoji.OpenMojiConfig(cache_dir=tmp_path / "cache")
    asset = openmoji.retrieve_icon(
        "苹果",
        query_en="apple",
        output_dir=tmp_path,
        version=1,
        config=config,
        transport=transport,
    )
    assert asset is not None
    assert asset.path.read_bytes() == PNG_1X1
    assert asset.hexcode == "1F34E"
    assert any(
        "/17.0.0/color/618x618/1F34E.png" in url
        for url in transport.urls
    )
    assert asset.source_url.endswith("/17.0.0/color/618x618/1F34E.png")


def test_openmoji_index_is_cached_for_offline_search(tmp_path):
    transport = FakeOpenMojiTransport()
    config = openmoji.OpenMojiConfig(cache_dir=tmp_path / "cache")
    first = openmoji.search_icons(
        "banana",
        config=config,
        transport=transport,
    )
    assert first[0]["hexcode"] == "1F34C"

    class OfflineTransport:
        def download(self, *args, **kwargs):
            raise AssertionError("已有缓存时不应再次联网")

    second = openmoji.search_icons(
        "banana",
        config=config,
        transport=OfflineTransport(),
    )
    assert second == first


def test_bundled_openmoji_index_avoids_first_request_download(
    tmp_path,
    monkeypatch,
):
    bundled = tmp_path / "bundled"
    bundled.mkdir()
    (bundled / "openmoji-17.0.0.json").write_text(
        '[{"emoji":"🍎","hexcode":"1F34E","annotation":"apple"}]',
        encoding="utf-8",
    )
    monkeypatch.setattr(openmoji, "BUNDLED_INDEX_DIR", bundled)

    result = openmoji.search_icons(
        "apple",
        config=openmoji.OpenMojiConfig(cache_dir=tmp_path / "empty-cache"),
    )

    assert result[0]["hexcode"] == "1F34E"


def test_default_ppt_generator_prefers_openmoji_for_icon_prompt(
    tmp_path,
    monkeypatch,
):
    icon_path = tmp_path / "apple.png"
    icon_path.write_bytes(PNG_1X1)
    asset = image_library.LibraryAsset(
        provider="OpenMoji",
        path=icon_path,
        attribution=openmoji.ATTRIBUTION,
        license=openmoji.LICENSE,
        source_url=(
            "https://github.com/hfg-gmuend/openmoji/blob/"
            "17.0.0/color/618x618/1F34E.png"
        ),
        noncommercial_only=False,
        width=618,
        height=618,
        model="openmoji-17.0.0:1F34E",
        ppt_attribution=openmoji.PPT_ATTRIBUTION,
        share_alike=True,
    )
    monkeypatch.setattr(
        ppt_media_filler.image_library,
        "find_image",
        lambda *args, **kwargs: asset,
    )
    monkeypatch.setattr(
        ppt_media_filler.image_agent,
        "generate_image",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("OpenMoji 命中时不应调用生成图服务")
        ),
    )

    data_uri, provider, model, message, metadata = (
        ppt_media_filler._default_image_generator(tmp_path)(
            "苹果图标",
            "1:1",
        )
    )

    assert data_uri.startswith("data:image/png;base64,")
    assert provider == "openmoji"
    assert model == "openmoji-17.0.0:1F34E"
    assert "OpenMoji" in message
    assert metadata["license"] == "CC BY-SA 4.0"


def test_ppt_openmoji_icon_is_contained_and_credited(tmp_path):
    deck = {
        "title": "水果",
        "slides": [
            {
                "content": {
                    "canvas": {
                        "elements": [
                            {
                                "id": "frame-1",
                                "type": "shape",
                                "left": 100,
                                "top": 100,
                                "width": 400,
                                "height": 260,
                                "name": "苹果",
                                "templateSlot": "hero.frame",
                                "placeholder": {"kind": "image", "status": "unresolved"},
                            },
                            {
                                "id": "caption-1",
                                "type": "text",
                                "left": 100,
                                "top": 100,
                                "width": 400,
                                "height": 260,
                                "content": "AI配图位 · 苹果",
                                "fontSizePt": 24,
                                "semanticRole": "content.prompt",
                                "templateSlot": "hero.caption",
                            },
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
            "data:image/png;base64,abc",
            "openmoji",
            "openmoji-17.0.0:1F34E",
            "ok",
        ),
        tts_generator=lambda _speech, _hint: ("", "", "", ""),
    )
    elements = filled["slides"][0]["content"]["canvas"]["elements"]
    picture = next(item for item in elements if item["type"] == "image")
    credit = next(item for item in elements if item.get("name") == "OpenMoji图片署名")
    assert picture["fit"] == "contain"
    assert "OpenMoji" in credit["content"]
    assert report.catalog[0]["license"] == "CC BY-SA 4.0"
    assert report.catalog[0]["shareAlike"] is True
    assert report.catalog[0]["sourceUrl"].endswith(
        "/17.0.0/color/618x618/1F34E.png"
    )
