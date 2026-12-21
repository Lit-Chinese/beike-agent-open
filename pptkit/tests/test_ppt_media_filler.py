"""媒体填充器测试：图入框、音成喇叭、ID 确定、失败保占位、阶段翻转。"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from pptkit import ppt_media_filler
from pptkit import image_agent
from pptkit.ppt_template_engine import build_deck
from pptkit.ppt_template_quality import build_quality_report
from pptkit.sample_jintianjihao import OUTLINE_CONTRACT

FAKE_IMAGE = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUg=="
FAKE_AUDIO = "data:audio/wav;base64,UklGRiQAAABXQVZF"


def _ok_image(prompt: str, ratio: str):
    assert "配图" in prompt or prompt
    assert ratio in {"16:9", "4:3", "1:1", "3:4", "9:16"}
    return FAKE_IMAGE, "qwen-image", "qwen-image-max", "ok"


def _ok_tts(speech: str, voice_hint: str):
    assert speech.strip()
    return FAKE_AUDIO, "qwen-tts", "qwen3-tts-flash", "ok"


def _fresh_deck():
    return build_deck(OUTLINE_CONTRACT, "daishan")


def _elements(deck):
    for slide in deck["slides"]:
        for element in slide["content"]["canvas"]["elements"]:
            yield slide, element


def test_fill_replaces_frames_and_creates_speakers(tmp_path):
    deck = _fresh_deck()
    filled, report = ppt_media_filler.fill_deck_media(
        deck,
        output_dir=tmp_path,
        image_generator=_ok_image,
        tts_generator=_ok_tts,
    )
    assert report.images_total == report.images_filled > 0
    assert report.audios_total == report.audios_filled > 0
    assert not report.warnings
    # 原 deck 不被就地修改
    assert any(
        isinstance(element.get("placeholder"), dict)
        for _, element in _elements(deck)
    )
    images = [element for _, element in _elements(filled) if element["type"] == "image"]
    audios = [element for _, element in _elements(filled) if element["type"] == "audio"]
    assert len(images) == report.images_filled
    assert len(audios) == report.audios_filled
    for element in images:
        assert element["src"] == FAKE_IMAGE
        assert element["fit"] == "cover"
        assert element["semanticRole"] == "visual.image"
    for element in audios:
        assert element["src"] == FAKE_AUDIO
        assert element["width"] == 44 and element["height"] == 44
    # 占位框和说明文字全部消失
    assert not any(
        isinstance(element.get("placeholder"), dict)
        and element["placeholder"].get("status") == "unresolved"
        for _, element in _elements(filled)
    )
    assert not any(
        str(element.get("templateSlot") or "").endswith(".caption")
        and "AI配图位" in str(element.get("content") or "")
        for _, element in _elements(filled)
    )
    # 媒体目录与阶段翻转
    assert len(filled["media"]) == report.images_filled + report.audios_filled
    assert filled["qualityStage"] == "final"


def test_fill_updates_semantic_map_and_is_deterministic(tmp_path):
    first, _ = ppt_media_filler.fill_deck_media(
        _fresh_deck(), output_dir=tmp_path / "a", image_generator=_ok_image, tts_generator=_ok_tts
    )
    second, _ = ppt_media_filler.fill_deck_media(
        _fresh_deck(), output_dir=tmp_path / "b", image_generator=_ok_image, tts_generator=_ok_tts
    )
    assert first == second, "同一 deck 同样媒体两次填充必须逐字节一致"
    for slide in first["slides"]:
        canvas = slide["content"]["canvas"]
        mapped = {
            element_id
            for ids in canvas["semanticMap"]["byRole"].values()
            for element_id in ids
        }
        assert mapped == {element["id"] for element in canvas["elements"]}


def test_filled_deck_passes_final_stage_quality(tmp_path):
    filled, _ = ppt_media_filler.fill_deck_media(
        _fresh_deck(), output_dir=tmp_path, image_generator=_ok_image, tts_generator=_ok_tts
    )
    report = build_quality_report(filled)
    placeholder_check = report["checks"]["placeholderGraphics"]
    assert placeholder_check["status"] == "passed"
    assert int(report["summary"]["errorCount"]) == 0


def test_supporting_image_failure_degrades_without_fake_placeholder(tmp_path):
    def broken_image(prompt: str, ratio: str):
        return "", "unavailable", "", "图片智能体尚未配置 Qwen Image"

    filled, report = ppt_media_filler.fill_deck_media(
        _fresh_deck(),
        output_dir=tmp_path,
        image_generator=broken_image,
        tts_generator=_ok_tts,
    )
    assert report.images_filled == 0
    assert report.images_degraded == report.images_total > 0
    assert report.warnings and "配图未完成" in report.warnings[0]
    assert "辅助媒体" in report.warnings[0]
    assert filled.get("qualityStage") == "final"
    assert not any(
        isinstance(element.get("placeholder"), dict)
        and element["placeholder"].get("status") == "unresolved"
        for _, element in _elements(filled)
    )
    # 音频照常成功
    assert report.audios_filled == report.audios_total > 0


def test_require_media_raises_on_failure(tmp_path):
    def broken_image(prompt: str, ratio: str):
        return "", "unavailable", "", "无密钥"

    with pytest.raises(ValueError, match="配图未完成"):
        ppt_media_filler.fill_deck_media(
            _fresh_deck(),
            output_dir=tmp_path,
            image_generator=broken_image,
            tts_generator=_ok_tts,
            require_media=True,
        )


def test_default_ppt_chain_all_library_empty_falls_back_to_generation(
    tmp_path,
    monkeypatch,
):
    generated_path = tmp_path / "generated.png"
    Image.new("RGB", (64, 64), "red").save(generated_path)
    library_calls: list[dict] = []
    generation_calls: list[str] = []
    monkeypatch.setattr(
        ppt_media_filler.image_library,
        "find_image",
        lambda *args, **kwargs: library_calls.append(kwargs) or None,
    )
    monkeypatch.setattr(
        ppt_media_filler.image_agent,
        "generate_image",
        lambda request: generation_calls.append(request.prompt) or image_agent.ImageGenerationResult(
            status="ready",
            path=generated_path,
            provider="qwen-image",
            model="qwen-image-2.0",
            prompt=request.prompt,
            message="已生图",
            version=1,
            metadata={},
        ),
    )
    result = ppt_media_filler._default_image_generator(tmp_path)(
        "国际中文课堂配图：苹果",
        "1:1",
    )
    data_uri, provider, model, message, metadata = result
    assert data_uri.startswith("data:image/png;base64,")
    assert provider == "qwen-image"
    assert model == "qwen-image-2.0"
    assert message == "已生图"
    assert metadata == {}
    assert len(library_calls) == 1
    assert library_calls[0]["search_before_generation"] is True
    assert len(generation_calls) == 1


@pytest.mark.parametrize(
    "prompt",
    (
        "国际中文课堂配图：老师和学生在教室里对话",
        "国际中文课堂配图：图内必须出现汉字‘水’",
    ),
)
def test_ppt_people_or_custom_text_still_searches_library_first(
    tmp_path,
    monkeypatch,
    prompt,
):
    library_path = tmp_path / "library-hit.png"
    Image.new("RGB", (900, 600), "blue").save(library_path)
    asset = ppt_media_filler.image_library.LibraryAsset(
        provider="Wikimedia Commons",
        path=library_path,
        attribution="Example Author · CC BY 4.0",
        license="CC BY 4.0",
        source_url="https://commons.example/library-hit",
        noncommercial_only=False,
        width=900,
        height=600,
        model="wikimedia-commons:test",
        ppt_attribution="图片：Example Author · CC BY 4.0",
    )
    calls: list[dict] = []
    monkeypatch.setattr(
        ppt_media_filler.image_library,
        "find_image",
        lambda *args, **kwargs: calls.append(kwargs) or asset,
    )
    monkeypatch.setattr(
        ppt_media_filler.image_agent,
        "generate_image",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("图库已命中时不应调用生图")
        ),
    )
    result = ppt_media_filler._default_image_generator(tmp_path)(
        prompt,
        "16:9",
    )
    assert result[1] == "wikimedia_commons"
    assert len(calls) == 1
    assert calls[0]["search_before_generation"] is True
