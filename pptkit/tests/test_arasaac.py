from __future__ import annotations

import io
import json

from PIL import Image
import pytest

from pptkit import arasaac, image_agent, image_library, ppt_media_filler


_PNG_STREAM = io.BytesIO()
Image.new("RGB", (600, 600), "white").save(_PNG_STREAM, format="PNG")
PNG_600 = _PNG_STREAM.getvalue()


class FakeArasaacTransport:
    def __init__(self):
        self.urls: list[str] = []

    def post_json(self, url, *, headers, payload, timeout):
        raise AssertionError("ARASAAC 读取链路不应发送 POST")

    def download(self, url, *, timeout, max_bytes):
        self.urls.append(url)
        if "bestsearch" in url:
            return (
                json.dumps(
                    [
                        {
                            "_id": 36655,
                            "violence": False,
                            "sex": False,
                            "downloads": 12,
                            "keywords": [
                                {"keyword": "准备吃饭"},
                                {"keyword": "开饭了"},
                            ],
                        }
                    ],
                    ensure_ascii=False,
                ).encode("utf-8"),
                "application/json",
            )
        assert url.endswith("/36655/36655_2500.png")
        return PNG_600, "image/png"


def test_query_from_ppt_prompt_keeps_teaching_subject():
    query = arasaac.query_from_prompt(
        "国际中文综合课《吃饭》课堂配图：准备吃饭。真实生活照片质感，不要文字。"
    )
    assert query == "准备吃饭"


def test_arasaac_404_means_no_match_instead_of_source_failure():
    class MissingTransport:
        def download(self, *args, **kwargs):
            raise arasaac.MediaGenerationError("下载媒体文件失败（404）。")

    assert arasaac.search_pictograms(
        "蓝天",
        transport=MissingTransport(),
    ) == []


@pytest.mark.parametrize(
    ("prompt", "expected"),
    [
        ("搜索“水”的图片", "水"),
        ("搜索水的图片", "水"),
        ("找“桌子”的图片", "桌子"),
        ("帮我找一张桌子图片", "桌子"),
        ("检索‘雨伞’的素材", "雨伞"),
        ("请检索雨伞图片", "雨伞"),
    ],
)
def test_query_from_search_prompt_removes_command_shell(prompt, expected):
    assert arasaac.query_from_prompt(prompt) == expected


def test_image_status_is_ready_with_free_library_only(tmp_path):
    status = image_agent.image_config_status(
        tmp_path / "missing.env",
        environ={"ARASAAC_ENABLED": "true"},
    )
    assert status["configured"] is True
    assert status["provider"] == "openmoji+arasaac+wikimedia-commons"
    assert status["library_first"] is True
    assert status["fallback_configured"] is False


def test_unified_library_can_retrieve_arasaac_without_paid_image_key(tmp_path):
    transport = FakeArasaacTransport()
    result = image_library.find_image(
        query_zh="准备吃饭动作流程教学图示",
        query_en="",
        style="diagram",
        min_width=500,
        output_dir=tmp_path,
        transport=transport,
    )
    assert result is not None
    assert result.provider == "ARASAAC"
    assert result.path.read_bytes() == PNG_600
    assert result.license == "CC BY-NC-SA"
    assert result.noncommercial_only is True
    assert "arasaac.org/pictograms/zh/36655" in result.source_url


def test_ppt_arasaac_image_uses_contain_and_visible_credit(tmp_path):
    deck = {
        "title": "吃饭",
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
                                "name": "准备吃饭",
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
                                "content": "AI配图位 · 准备吃饭",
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
            "arasaac",
            "official-pictogram-library",
            "ok",
        ),
        tts_generator=lambda _speech, _hint: ("", "", "", ""),
    )

    elements = filled["slides"][0]["content"]["canvas"]["elements"]
    picture = next(item for item in elements if item["type"] == "image")
    credit = next(item for item in elements if item.get("name") == "ARASAAC图片署名")
    assert picture["fit"] == "contain"
    assert "Sergio Palao" in credit["content"]
    assert report.catalog[0]["license"] == "CC BY-NC-SA"
    assert report.catalog[0]["noncommercialOnly"] is True
