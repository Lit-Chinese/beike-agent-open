"""配图配音的几处约定：搜图描述不带“图片占位”、云端配音失败不拿本机语音顶替、不探测 OpenMAIC。"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from pptkit import audio_agent, image_agent, ppt_media_filler
from pptkit.audio_agent import AudioGenerationRequest, generate_audio, load_tts_config
from pptkit.image_agent import ImageGenerationRequest, QwenImageConfig, generate_image
from pptkit.media_common import MediaGenerationError
from pptkit.ppt_template_engine import build_deck
from pptkit.sample_jintianjihao import OUTLINE_CONTRACT

PNG = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUg=="


def _slide_with_image(deck):
    for slide in deck["slides"]:
        if any(e.get("placeholder") for e in slide["content"]["canvas"]["elements"]):
            return slide
    raise AssertionError("样张里没有配图框")


def test_image_description_drops_the_placeholder_label():
    """搜图、生图拿到的若是“图片占位主人打开门……”，图库几乎查不到：只取描述本身。"""
    slide = _slide_with_image(build_deck(OUTLINE_CONTRACT, "molan"))
    prompts = []

    def record(prompt, ratio):
        prompts.append(prompt)
        return PNG, "qwen-image", "qwen-image-2.0", "ok"

    ppt_media_filler.fill_slide_media(slide, slide_number=6, deck_title="今天几号", generate_image=record,
                                      generate_tts=lambda speech, hint: (None, "", "", "跳过"))
    assert prompts, "没有调生图"
    assert "图片占位" not in prompts[0]
    caption = next(e for e in slide["content"]["canvas"]["elements"] if str(e.get("templateSlot", "")).endswith(".caption"))
    description = caption["content"].split("<br>", 1)[1].split("<", 1)[0]   # 说明文字第二行起是配图描述
    assert description and description in prompts[0]


class _DownCloud:
    """云端配音服务不可用：任何请求都失败，并记下请求去了哪里。"""

    def __init__(self):
        self.urls = []

    def post_json(self, url, payload, *, headers=None, timeout=None, **_):
        self.urls.append(url)
        raise MediaGenerationError("云端配音服务不可用（测试）")

    def download(self, url, *, timeout=None, max_bytes=None, **_):
        self.urls.append(url)
        raise MediaGenerationError("下载失败（测试）")

    def get_json(self, url, *, headers=None, timeout=None, **_):
        self.urls.append(url)
        raise MediaGenerationError("不该探测（测试）")


def test_cloud_tts_failure_is_reported_not_faked(tmp_path):
    """云端配音失败就如实失败：服务器没有 macOS say，Mac 上测试也不能拿本机语音掩盖。"""
    transport = _DownCloud()
    result = generate_audio(AudioGenerationRequest(prompt="请进。", output_dir=tmp_path, exact_text=True),
                            config=load_tts_config(environ={"DASHSCOPE_API_KEY": "test"}), transport=transport)
    assert result.status != "ready"
    assert result.provider != "macos-say"
    assert not result.audio_path or not Path(result.audio_path).exists()


def test_tts_and_image_do_not_probe_openmaic(tmp_path, monkeypatch):
    """生图、配音前不探 OpenMAIC（127.0.0.1:3000），直接调百炼。"""
    def boom(*_, **__):
        raise AssertionError("不该再读 OpenMAIC 配置")

    monkeypatch.setattr(audio_agent, "load_openmaic_config", boom)
    monkeypatch.setattr(image_agent, "load_openmaic_config", boom)
    transport = _DownCloud()
    generate_audio(AudioGenerationRequest(prompt="请进。", output_dir=tmp_path, exact_text=True),
                   config=load_tts_config(environ={"DASHSCOPE_API_KEY": "test"}), transport=transport)
    generate_image(ImageGenerationRequest(prompt="小狗喝水", output_dir=tmp_path),
                   config=QwenImageConfig(api_key="test"), transport=transport, use_prompt_planner=False)
    assert transport.urls and not any("3000" in u or "/api/health" in u for u in transport.urls)
    assert all("dashscope" in u for u in transport.urls)


def test_spec_line_goes_away_with_the_frame():
    """配上图后“建议比例 520:400 · 至少 1200x800”不能还压在图片上；辅助图降级后也不能悬在页面上。"""
    slide = _slide_with_image(build_deck(OUTLINE_CONTRACT, "molan"))
    ok, _ = ppt_media_filler.fill_slide_media(
        slide, slide_number=3, deck_title="今天几号",
        generate_image=lambda p, r: (PNG, "qwen-image", "qwen-image-2.0", "ok"),
        generate_tts=lambda s, h: (None, "", "", "跳过"))
    slots = [str(e.get("templateSlot", "")) for e in ok["content"]["canvas"]["elements"]]
    assert not any(s.endswith((".spec", ".caption", ".frame")) for s in slots)
    mapped = sorted(i for ids in ok["content"]["canvas"]["semanticMap"]["byRole"].values() for i in ids)
    assert mapped == sorted(e["id"] for e in ok["content"]["canvas"]["elements"])


# ── 配音带课堂朗读指令，只发给 Instruct 系列模型 ─────────
class _RecordingCloud:
    def __init__(self):
        self.payloads = []

    def post_json(self, url, *, headers, payload, timeout):
        self.payloads.append(payload)
        return {"output": {"audio": {"url": "https://example.aliyuncs.com/a.wav"}}}

    def download(self, url, *, timeout, max_bytes):
        import io
        import wave
        target = io.BytesIO()
        with wave.open(target, "wb") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(8000)
            out.writeframes(b"\x00\x00" * 80)
        return target.getvalue(), "audio/wav"


@pytest.mark.parametrize("model, sent", [("qwen3-tts-instruct-flash", True), ("qwen3-tts-flash", False)])
def test_reading_instructions_only_go_to_instruct_models(tmp_path, model, sent):
    cloud = _RecordingCloud()
    result = generate_audio(
        AudioGenerationRequest(prompt="今天几号？", output_dir=tmp_path, exact_text=True, instructions="语速稍慢，句间停顿。"),
        config=audio_agent.QwenTTSConfig(api_key="test-key", model=model), transport=cloud)
    assert result.status == "ready"
    body = cloud.payloads[0]["input"]
    assert body["text"] == "今天几号？" and body["voice"] == "Cherry"
    assert (body.get("instructions") == "语速稍慢，句间停顿。") is sent
    assert ("instructions" in result.metadata) is sent


def test_each_audio_slot_gets_a_classroom_reading_instruction():
    word = ppt_media_filler.reading_instructions("word")
    assert "生词" in word and "声调" in word and word.startswith(ppt_media_filler.READING_BASE)
    assert "停顿" in ppt_media_filler.reading_instructions("dialogue")
    assert ppt_media_filler.reading_instructions("没见过的") == ppt_media_filler.reading_instructions("reading")
    styled = ppt_media_filler.reading_instructions("word", "每个词读两遍")
    assert styled.endswith("每个词读两遍") and "优先" in styled


def test_default_tts_generator_passes_the_page_instruction(tmp_path, monkeypatch):
    seen = []

    def fake_generate_audio(request, **_):
        seen.append(request)
        return audio_agent.AudioGenerationResult(status="failed", audio_path=None, script_path=None, provider="qwen-tts",
                                                 model="m", script="", message="测试不真调", version=1, voice="Cherry", speed=1.0)

    monkeypatch.setattr(audio_agent, "generate_audio", fake_generate_audio)
    generate = ppt_media_filler._default_tts_generator(tmp_path, "再慢一点")
    generate("请", "word")
    assert seen[0].exact_text and seen[0].prompt == "请"
    assert seen[0].instructions == ppt_media_filler.reading_instructions("word", "再慢一点")


def _contrast_slide():
    deck = build_deck(OUTLINE_CONTRACT, "daishan")
    return next(s for s in deck["slides"] if s["content"]["template"]["id"] == "phonetics_contrast")


def test_tone_contrast_reads_the_hanzi_hint():
    """样张辨音页 pairs 是拼音、cue 是“买 / 卖”：朗读读汉字，声调才对。"""
    slide = _contrast_slide()
    spoken = []
    ppt_media_filler.fill_slide_media(slide, slide_number=23, deck_title="今天几号", generate_image=lambda p, r: (PNG, "", "", ""),
                                      generate_tts=lambda speech, hint: (spoken.append((speech, hint)) or (None, "", "", "跳过")))
    assert spoken == [("买，卖；讲，降；五，误", "pronunciation-contrast")]


def test_pinyin_only_speech_is_not_sent_to_the_voice():
    slide = _contrast_slide()
    for spec in slide["content"]["template"]["audioSlots"]:
        spec["speech"] = "mǎi，mài；jiǎng，jiàng"
    calls = []
    _, report = ppt_media_filler.fill_slide_media(slide, slide_number=23, deck_title="今天几号",
                                                  generate_image=lambda p, r: (PNG, "", "", ""),
                                                  generate_tts=lambda speech, hint: calls.append(speech))
    assert calls == []
    assert report.audios_filled == 0 and "只有拼音" in report.warnings[-1]


# ── 生图要快：小尺寸、配图描述不带课名、可以不先用 DeepSeek 整理提示词 ─────────
def test_image_size_can_be_capped(monkeypatch):
    monkeypatch.setenv("QWEN_IMAGE_MAX_SIDE", "1024")
    assert image_agent.output_size("16:9") == (1024, 576)
    assert image_agent.output_size("3:4") == (768, 1024)
    monkeypatch.delenv("QWEN_IMAGE_MAX_SIDE")
    assert image_agent.output_size("16:9") == (1664, 928)


def test_image_prompt_leaves_out_the_lesson_title():
    prompt = ppt_media_filler._image_prompt("教室墙上的日历特写", "今天几号")
    assert "今天几号" not in prompt and "日历特写" in prompt


def test_prompt_planner_can_be_switched_off(tmp_path, monkeypatch):
    seen = []

    def fake_generate(request, **kwargs):
        seen.append(kwargs)
        return image_agent.ImageGenerationResult(status="failed", path=None, provider="qwen-image", model="m",
                                                 prompt="", message="测试不真调", version=1)

    monkeypatch.setattr(image_agent, "generate_image", fake_generate)
    monkeypatch.setattr(ppt_media_filler.image_library, "find_image", lambda **_: None)
    generate = ppt_media_filler._default_image_generator(tmp_path)
    monkeypatch.setenv("PPT_IMAGE_PLANNER", "off")
    generate("国际中文课堂教学配图：日历。", "16:9")
    monkeypatch.delenv("PPT_IMAGE_PLANNER")
    generate("国际中文课堂教学配图：日历。", "16:9")
    assert seen == [{"use_prompt_planner": False}, {}]
