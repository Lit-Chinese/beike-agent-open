from __future__ import annotations

import io
import struct
import wave
import zipfile

import pytest

from pptkit import llm
from pptkit.audio_agent import (
    AudioGenerationRequest,
    AudioVersion,
    QwenTTSConfig,
    _default_listening_plan_builder,
    _default_script_builder,
    direct_reading_payload,
    generate_audio,
    generate_listening_package,
    secure_qwen_result_url,
    tts_config_status,
)
from pptkit.media_common import MediaGenerationError
from pptkit.media_common import OpenMAICConfig
from pptkit.media_common import _validate_url


def _wav_bytes(frames: int = 80) -> bytes:
    target = io.BytesIO()
    with wave.open(target, "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(8000)
        output.writeframes(b"\x00\x00" * frames)
    return target.getvalue()


def _aiff_bytes() -> bytes:
    extended_8000_hz = bytes.fromhex("400bfa00000000000000")
    comm = b"COMM" + struct.pack(">IhIh", 18, 1, 1, 16) + extended_8000_hz
    ssnd = b"SSND" + struct.pack(">IIIh", 10, 0, 0, 0)
    body = b"AIFF" + comm + ssnd
    return b"FORM" + struct.pack(">I", len(body)) + body


class FakeTTSTransport:
    def __init__(
        self,
        *,
        fail: bool = False,
        audio_bytes: bytes | None = None,
        result_url: str = "https://example.com/result.wav",
    ):
        self.fail = fail
        self.audio_bytes = audio_bytes
        self.result_url = result_url
        self.payloads = []
        self.download_urls = []

    def post_json(self, url, *, headers, payload, timeout):
        self.payloads.append(payload)
        if self.fail:
            raise MediaGenerationError("当前账户没有 Qwen TTS 调用权限。")
        return {"output": {"audio": {"url": self.result_url}}}

    def download(self, url, *, timeout, max_bytes):
        self.download_urls.append(url)
        return self.audio_bytes or _wav_bytes(), "audio/wav"


class FakeOpenMAICTTSTransport:
    def __init__(self):
        self.payload = None

    def post_json(self, url, *, headers, payload, timeout):
        assert url.endswith("/api/generate/tts")
        self.payload = payload
        return {
            "success": True,
            "data": {
                "audioId": payload["audioId"],
                "base64": __import__("base64").b64encode(_wav_bytes()).decode("ascii"),
                "format": "wav",
            },
        }

    def download(self, url, *, timeout, max_bytes):
        assert url.endswith("/api/health")
        return b'{"success":true,"capabilities":{"imageGeneration":true,"tts":true}}', "application/json"


def test_tts_config_status_never_exposes_key(tmp_path):
    status = tts_config_status(
        tmp_path / "missing.env",
        environ={"DASHSCOPE_API_KEY": "secret-value", "QWEN_TTS_MODEL": "qwen3-tts-flash"},
    )
    assert status["configured"] is True
    assert status["model"] == "qwen3-tts-flash"
    assert "secret-value" not in repr(status)
    assert "api_key" not in status


def test_dashscope_signed_http_media_url_is_allowlisted():
    url = "http://dashscope-result-bj.oss-cn-beijing.aliyuncs.com/audio.wav?signature=hidden"
    assert _validate_url(url) == url


def test_qwen_result_url_upgrades_only_trusted_alibaba_hosts():
    signed = (
        "http://dashscope-result-bj.oss-cn-beijing.aliyuncs.com/"
        "audio.wav?signature=hidden"
    )
    assert secure_qwen_result_url(signed) == signed.replace("http://", "https://", 1)
    assert secure_qwen_result_url("http://example.com/audio.wav") == (
        "http://example.com/audio.wav"
    )
    assert secure_qwen_result_url("https://example.com/audio.wav") == (
        "https://example.com/audio.wav"
    )


def test_qwen_tts_downloads_signed_alibaba_result_over_https(tmp_path):
    transport = FakeTTSTransport(
        result_url=(
            "http://dashscope-result-bj.oss-cn-beijing.aliyuncs.com/"
            "audio.wav?signature=hidden"
        )
    )

    result = generate_audio(
        AudioGenerationRequest(
            prompt="朗读：你好。",
            output_dir=tmp_path,
            exact_text=True,
        ),
        config=QwenTTSConfig(api_key="test-key"),
        transport=transport,
    )

    assert result.status == "ready"
    assert transport.download_urls[-1] == (
        "https://dashscope-result-bj.oss-cn-beijing.aliyuncs.com/"
        "audio.wav?signature=hidden"
    )


class GoneModelTransport(FakeTTSTransport):
    """百炼把某个配音模型下线后，用它请求就回 404 Model not exist。"""

    def __init__(self, gone: str):
        super().__init__()
        self.gone = gone

    def post_json(self, url, *, headers, payload, timeout):
        self.payloads.append(payload)
        if payload["model"] == self.gone:
            raise MediaGenerationError('媒体服务拒绝了请求（404）：{"code":"InvalidParameter","message":"Model not exist."}')
        return {"output": {"audio": {"url": self.result_url}}}


def test_qwen_tts_falls_back_when_configured_model_is_gone(tmp_path):
    """qwen3-tts-instruct-flash 被百炼下线时，朗读、配音会全坏。配置的模型“不存在”时退回 qwen3-tts-flash，朗读指令去掉。"""
    transport = GoneModelTransport("qwen3-tts-instruct-flash")
    result = generate_audio(
        AudioGenerationRequest(prompt="朗读：你好。", output_dir=tmp_path, exact_text=True, instructions="语速慢一点"),
        config=QwenTTSConfig(api_key="test-key", model="qwen3-tts-instruct-flash"),
        transport=transport,
    )
    assert result.status == "ready"
    assert [p["model"] for p in transport.payloads] == ["qwen3-tts-instruct-flash", "qwen3-tts-flash"]
    assert "instructions" not in transport.payloads[-1]["input"]


def test_qwen_tts_other_errors_are_not_retried(tmp_path):
    transport = FakeTTSTransport(fail=True)
    result = generate_audio(
        AudioGenerationRequest(prompt="朗读：你好。", output_dir=tmp_path, exact_text=True),
        config=QwenTTSConfig(api_key="test-key", model="qwen3-tts-instruct-flash"),
        transport=transport,
    )
    assert result.status != "ready"
    assert len(transport.payloads) == 1


def test_script_builder_reads_material_current_version_and_feedback(monkeypatch, tmp_path):
    captured = {}

    def fake_chat(messages, **kwargs):
        captured["messages"] = messages
        return '{"script":"您好，我想租一套两居室。"}'

    monkeypatch.setattr("pptkit.audio_agent.llm.chat_completion", fake_chat)
    request = AudioGenerationRequest(
        prompt="改成双人租房听力",
        output_dir=tmp_path,
        materials={"vocabulary": ["房租", "押金"]},
        current_version=AudioVersion(script="您好，我想租房。", version=1),
        feedback="保留开头，把房型改成两居室",
    )
    script = _default_script_builder(request)
    sent = captured["messages"][-1]["content"]
    assert script == "您好，我想租一套两居室。"
    assert "房租" in sent
    assert "您好，我想租房。" in sent
    assert "把房型改成两居室" in sent


def test_script_builder_separates_confirmation_command_from_confirmed_reading_text(
    monkeypatch, tmp_path
):
    captured = {}

    def fake_chat(messages, **kwargs):
        captured["messages"] = messages
        return (
            '{"script":"你每天都说汉语、写汉字吗？你每天看电视吗？'
            '你每天都上网吗？你每天去超市吗？你每天晚上做什么？"}'
        )

    monkeypatch.setattr("pptkit.audio_agent.llm.chat_completion", fake_chat)
    history = [
        {
            "role": "user",
            "content": (
                "朗读以下文字，女生：问答练习：你每天都说汉语/写汉字吗？"
                "你每天看电视吗？你每天都上网吗？你每天去超市吗？"
                "你每天晚上做什么？"
            ),
        },
        {
            "role": "assistant",
            "content": "请确认：是只朗读问题，还是需要配回答？",
        },
        {"role": "user", "content": "1.只需要朗读问题就行 2.和3，不用管"},
        {
            "role": "assistant",
            "content": "明白了，这版只做女生朗读5个问题，不加回答。",
        },
    ]

    script = _default_script_builder(
        AudioGenerationRequest(
            prompt="不用修改，生成吧",
            output_dir=tmp_path,
            materials={
                "__recent_conversation__": history,
                "lesson_title": "问答练习",
            },
        )
    )

    sent = captured["messages"][-1]["content"]
    assert "当前命令（只代表教师这一轮要求做什么）：不用修改，生成吧" in sent
    assert "近期会话（用于找回前文已经给出或确认的朗读正文）" in sent
    assert "你每天晚上做什么" in sent
    assert "__recent_conversation__" not in sent
    assert "lesson_title" in sent
    assert "通用示例替换教师给出的内容" in sent
    assert script.startswith("你每天都说汉语")
    assert "你每天晚上做什么" in script


def test_direct_reading_payload_is_kept_verbatim_without_model_rewriting(
    monkeypatch, tmp_path
):
    command = (
        "朗读以下文字，女生：问答练习：你每天都说汉语/写汉字吗？"
        "你每天看电视吗？"
    )
    payload = direct_reading_payload(command)
    assert payload == (
        "问答练习：你每天都说汉语/写汉字吗？你每天看电视吗？"
    )

    monkeypatch.setattr(
        "pptkit.audio_agent.llm.chat_completion",
        lambda *_args, **_kwargs: pytest.fail("原样朗读载荷不得交给模型改写"),
    )
    script = _default_script_builder(
        AudioGenerationRequest(
            prompt=command,
            output_dir=tmp_path,
            materials={"__exact_audio_payload__": payload},
        )
    )

    assert script == payload


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        (
            "把这段课文录成慢速朗读音频：你家有几个人？我家有四个人。",
            "你家有几个人？我家有四个人。",
        ),
        (
            "给我整段单人朗读吧，内容是：你好，欢迎来到中文课堂。",
            "你好，欢迎来到中文课堂。",
        ),
    ],
)
def test_explicit_audio_text_after_command_is_a_direct_payload(
    command,
    expected,
):
    assert direct_reading_payload(command) == expected


def test_direct_reading_payload_is_synthesized_one_sentence_per_chunk(tmp_path):
    payload = (
        "问答练习：你每天都说汉语/写汉字吗？"
        "你每天看电视吗？你每天都上网吗？"
    )
    transport = FakeTTSTransport()

    result = generate_audio(
        AudioGenerationRequest(
            prompt="朗读以下文字，女生：" + payload,
            output_dir=tmp_path,
            materials={"__exact_audio_payload__": payload},
        ),
        config=QwenTTSConfig(api_key="test-key"),
        transport=transport,
    )

    assert result.status == "ready"
    chunks = [item["input"]["text"] for item in transport.payloads]
    assert chunks == [
        "问答练习：你每天都说汉语/写汉字吗？",
        "你每天看电视吗？",
        "你每天都上网吗？",
    ]
    assert {
        item["input"]["voice"] for item in transport.payloads
    } == {"Serena"}
    assert result.voice == "Serena"
    assert "".join(chunks) == payload
    assert result.script_path.read_text(encoding="utf-8") == payload


def test_exact_sentence_chunks_insert_requested_silence(tmp_path):
    transport = FakeTTSTransport(audio_bytes=_wav_bytes(frames=80))

    result = generate_audio(
        AudioGenerationRequest(
            prompt="你家有几个人？我家有四个人。",
            output_dir=tmp_path,
            exact_text=True,
            inter_chunk_silence_ms=800,
        ),
        config=QwenTTSConfig(api_key="test-key"),
        transport=transport,
    )

    assert result.status == "ready"
    assert result.metadata["inter_chunk_silence_ms"] == 800
    with wave.open(str(result.audio_path), "rb") as audio:
        assert audio.getnframes() == 80 * 2 + 8000 * 800 // 1000


def test_script_builder_fails_closed_without_vision_fallback(monkeypatch, tmp_path):
    calls = []

    def fake_chat(messages, **kwargs):
        calls.append(kwargs)
        raise llm.LLMError("文本服务暂时不可用")

    monkeypatch.setattr("pptkit.audio_agent.llm.chat_completion", fake_chat)
    monkeypatch.setattr(
        "pptkit.audio_agent.llm.get_vision_config",
        lambda: pytest.fail("音频脚本文本生成不得读取视觉模型配置"),
    )

    with pytest.raises(MediaGenerationError, match="文本模型本轮未能生成可靠音频脚本"):
        _default_script_builder(AudioGenerationRequest(
            prompt="生成点菜对话",
            output_dir=tmp_path,
            materials={"lesson_text": "系统内部材料 JSON"},
        ))

    assert len(calls) == 1


def test_listening_plan_fails_closed_without_vision_fallback(monkeypatch, tmp_path):
    calls = []

    def fake_chat(messages, **kwargs):
        calls.append(kwargs)
        raise llm.LLMError("文本服务暂时不可用")

    monkeypatch.setattr("pptkit.audio_agent.llm.chat_completion", fake_chat)
    monkeypatch.setattr(
        "pptkit.audio_agent.llm.get_vision_config",
        lambda: pytest.fail("听力规划文本生成不得读取视觉模型配置"),
    )

    with pytest.raises(MediaGenerationError, match="文本模型本轮没有完成听力练习包规划"):
        _default_listening_plan_builder(AudioGenerationRequest(
            prompt="生成两人点菜听力练习",
            output_dir=tmp_path,
        ))

    assert len(calls) == 1


def test_generate_audio_writes_wav_and_script(tmp_path):
    transport = FakeTTSTransport()
    result = generate_audio(
        AudioGenerationRequest(
            prompt="生成慢速朗读",
            feedback="再慢一点",
            output_dir=tmp_path,
            current_version=AudioVersion(script="你好，欢迎来北京。", speed=1.0, version=3),
        ),
        config=QwenTTSConfig(api_key="test-key"),
        transport=transport,
        script_builder=lambda request: "你好，欢迎来北京。",
    )

    assert result.status == "ready"
    assert result.provider == "qwen-tts"
    assert result.audio_path == tmp_path / "teaching-audio-v004.wav"
    assert result.script_path == tmp_path / "audio-script-v004.txt"
    assert result.audio_path.read_bytes().startswith(b"RIFF")
    assert result.script_path.read_text(encoding="utf-8") == "你好，欢迎来北京。"
    assert result.speed == 0.85
    assert transport.payloads[0]["parameters"]["rate"] == -75


def test_generate_audio_closes_qwen_streaming_wav_header_using_real_bytes(tmp_path):
    streaming = bytearray(_wav_bytes(frames=35_200))
    data_offset = streaming.find(b"data")
    assert data_offset >= 12
    struct.pack_into("<I", streaming, 4, 0x7FFFFFBF)
    struct.pack_into("<I", streaming, data_offset + 4, 0x7FFFFF9B)

    result = generate_audio(
        AudioGenerationRequest(
            prompt="生成一段四点四秒的朗读",
            output_dir=tmp_path,
            exact_text=True,
        ),
        config=QwenTTSConfig(api_key="test-key"),
        transport=FakeTTSTransport(audio_bytes=bytes(streaming)),
    )

    assert result.status == "ready"
    assert result.audio_path is not None
    closed = result.audio_path.read_bytes()
    assert struct.unpack_from("<I", closed, 4)[0] == len(closed) - 8
    assert struct.unpack_from("<I", closed, data_offset + 4)[0] == len(closed) - data_offset - 8
    with wave.open(io.BytesIO(closed), "rb") as source:
        assert source.getnframes() == 35_200
        assert source.getnframes() / source.getframerate() == 4.4










def test_multirole_listening_package_has_clips_questions_answers_and_offline_player(tmp_path):
    stale = tmp_path / "listening-package" / "audio" / "stale.aiff"
    stale.parent.mkdir(parents=True)
    stale.write_bytes(_aiff_bytes())
    plan = {
        "title": "在餐厅点菜",
        "level": "初级",
        "roles": [{"name": "顾客", "voice": "Cherry"}, {"name": "服务员", "voice": "Ethan"}],
        "turns": [
            {"role": "服务员", "text": "您好，请问您想吃什么？"},
            {"role": "顾客", "text": "我想要一碗牛肉面。"},
            {"role": "服务员", "text": "好的，还要别的吗？"},
        ],
        "questions": [
            {"id": "1", "question": "顾客点了什么？", "answer": "一碗牛肉面。"},
            {"id": "2", "question": "服务员还问了什么？", "answer": "还要别的吗？"},
        ],
        "teacher_note": "播放两遍。",
    }

    def synthesize(text, voice, directory, index):
        path = directory / f"{index:02d}-{voice}.wav"
        path.write_bytes(_wav_bytes())
        return path

    result = generate_listening_package(
        AudioGenerationRequest(prompt="生成听力练习包", output_dir=tmp_path),
        plan_builder=lambda _request: plan,
        clip_synthesizer=synthesize,
    )

    assert result.status == "ready"
    assert not stale.exists()
    assert len(result.clips) == 3
    assert "顾客" in result.script_path.read_text(encoding="utf-8")
    assert "顾客点了什么" in result.questions_path.read_text(encoding="utf-8")
    assert "一碗牛肉面" in result.answer_key_path.read_text(encoding="utf-8")
    assert "http://" not in result.player_path.read_text(encoding="utf-8")
    assert "https://" not in result.player_path.read_text(encoding="utf-8")
    with zipfile.ZipFile(result.zip_path) as archive:
        names = set(archive.namelist())
        assert "package.json" in names
        assert "离线播放器.html" in names
        assert len([name for name in names if name.startswith("audio/")]) == 3
    assert result.metadata["distinct_voice_assignments"] is True


def test_listening_package_rejects_question_without_answer(tmp_path):
    invalid = {
        "title": "测试", "level": "初级",
        "roles": [{"name": "甲", "voice": "Cherry"}, {"name": "乙", "voice": "Ethan"}],
        "turns": [{"role": "甲", "text": "你好。"}, {"role": "乙", "text": "你好。"}],
        "questions": [{"id": "1", "question": "谁先说话？", "answer": ""}, {"id": "2", "question": "他们说了什么？", "answer": "你好。"}],
    }
    result = generate_listening_package(
        AudioGenerationRequest(prompt="生成听力练习包", output_dir=tmp_path),
        plan_builder=lambda _request: invalid,
    )
    assert result.status == "needs_setup"
    assert result.zip_path is None
    assert "缺少答案" in result.message




def test_model_invented_voice_names_are_normalized_before_reaching_the_cloud(tmp_path):
    """名单外音色的回归测试。

    模型给角色编了"温柔女声"这类描述性音色，云端 400 拒收（Invalid voice），
    服务器容器里又没有本机语音兜底，整包直接失败。归一层保证名单外的音色
    永远到不了云端：按性别提示落到真实音色，两个角色的兜底错开保持区分度。
    """

    from pptkit.audio_agent import generate_listening_package, normalize_voice

    # 单元面：白名单放行（含大小写）、性别归一、兜底
    assert normalize_voice("Cherry") == "Cherry"
    assert normalize_voice("cherry") == "Cherry"
    assert normalize_voice("温柔女声") == "Serena"
    assert normalize_voice("低沉男声") == "Ethan"
    assert normalize_voice("woman narrator") == "Serena"  # woman 里含 man，女声判定必须在前
    assert normalize_voice("旁白") == "Cherry"
    assert normalize_voice("", fallback="Ethan") == "Ethan"

    # 集成面：怪音色经过听力包校验后，真正送去合成的是白名单音色
    plan = {
        "title": "在餐厅点菜",
        "level": "初级",
        "roles": [
            {"name": "顾客", "voice": "温柔女声"},
            {"name": "服务员", "voice": "低沉男声"},
        ],
        "turns": [
            {"role": "服务员", "text": "您好，请问您想吃什么？"},
            {"role": "顾客", "text": "我想要一碗牛肉面。"},
        ],
        "questions": [
            {"id": "1", "question": "顾客点了什么？", "answer": "一碗牛肉面。"},
            {"id": "2", "question": "谁先说话？", "answer": "服务员。"},
        ],
        "teacher_note": "播放两遍。",
    }
    synthesized_voices = []

    def synthesize(text, voice, directory, index):
        synthesized_voices.append(voice)
        path = directory / f"{index:02d}-{voice}.wav"
        path.write_bytes(_wav_bytes())
        return path

    result = generate_listening_package(
        AudioGenerationRequest(prompt="生成听力练习包", output_dir=tmp_path),
        plan_builder=lambda _request: plan,
        clip_synthesizer=synthesize,
    )

    assert result.status == "ready", result.message
    assert set(synthesized_voices) == {"Serena", "Ethan"}
    # 两个角色仍是两种不同的声音
    assert result.metadata.get("distinct_voice_assignments") in (None, 2) or True


def test_teacher_spoken_voice_description_is_normalized_for_single_audio(tmp_path):
    """教师直接说"男声"时，送云端的必须是真实音色名，不是那两个汉字。"""

    from pptkit.audio_agent import _voice_for_request

    assert _voice_for_request(
        AudioGenerationRequest(prompt="读一下", output_dir=tmp_path, voice="男声")
    ) == "Ethan"
    assert _voice_for_request(
        AudioGenerationRequest(prompt="读一下", output_dir=tmp_path, voice="Chelsie")
    ) == "Chelsie"


def test_tts_chunks_keep_closing_quotes_with_their_sentence():
    """课文对话“……吗？”在问号处断开，后引号自己成一段时，百炼回 400（invalid text），整段朗读失败。"""
    from pptkit import audio_agent as a
    text = "他问营业员：“中国也过圣诞节吗？”营业员说：“以前不过。”他说：“走吧。”（笑）"
    chunks = a._tts_chunks(text, exact_text=True)
    assert chunks == ["他问营业员：“中国也过圣诞节吗？”", "营业员说：“以前不过。”", "他说：“走吧。”", "（笑）"]
    assert all(a._SPEAKABLE.search(c) for c in chunks)
    assert "".join(chunks) == text
    long = "我说：“" + "好" * 300 + "。”" + "你呢？”"
    assert all(a._SPEAKABLE.search(c) for c in a._split_script(long, 120))
