import pytest

from pptkit import llm


@pytest.fixture(autouse=True)
def isolate_model_environment(monkeypatch):
    for name in (
        "API_KEY",
        "OPENAI_API_KEY",
        "DEEPSEEK_API_KEY",
        "QWEN_API_KEY",
        "DASHSCOPE_API_KEY",
        "VISION_API_KEY",
        "SUPERVISOR_MODEL",
        "TEXT_MODEL",
        "OPENAI_MODEL",
        "DEFAULT_MODEL_NAME",
        "DEEPSEEK_MODEL",
        "VISION_MODEL",
        "OPENAI_VISION_MODEL",
        "QWEN_VISION_MODEL",
        "OPENAI_BASE_URL",
        "API_BASE_URL",
        "DEEPSEEK_BASE_URL",
        "QWEN_BASE_URL",
        "DASHSCOPE_BASE_URL",
        "VISION_BASE_URL",
        "SUPERVISOR_TIMEOUT",
    ):
        monkeypatch.delenv(name, raising=False)


def test_qwen_vision_config_is_independent_from_text_model(tmp_path):
    env_path = tmp_path / ".env"
    env_path.write_text(
        "DEEPSEEK_API_KEY=text-secret\n"
        "DEEPSEEK_MODEL=deepseek-chat\n"
        "QWEN_API_KEY=vision-secret\n"
        "QWEN_VISION_MODEL=qwen-vl-max\n",
        encoding="utf-8",
    )

    text_config = llm.get_config(env_path)
    vision_config = llm.get_vision_config(env_path)

    assert text_config.api_key == "text-secret"
    assert text_config.text_model == "deepseek-chat"
    assert vision_config.api_key == "vision-secret"
    assert vision_config.vision_model == "qwen-vl-max"
    assert vision_config.base_url == llm.DEFAULT_QWEN_BASE_URL


def test_supervisor_config_is_independent_from_deepseek_text_model(tmp_path):
    env_path = tmp_path / ".env"
    env_path.write_text(
        "DEEPSEEK_API_KEY=text-secret\n"
        "TEXT_MODEL=deepseek-v4-flash\n"
        "DEEPSEEK_BASE_URL=https://deepseek.example.invalid/v1\n"
        "QWEN_API_KEY=supervisor-secret\n"
        "SUPERVISOR_MODEL=qwen3.7-plus-2026-05-26\n"
        "QWEN_BASE_URL=https://dashscope.example.invalid/v1\n",
        encoding="utf-8",
    )

    text_config = llm.get_config(env_path)
    supervisor_config = llm.get_supervisor_config(env_path)

    assert text_config.api_key == "text-secret"
    assert text_config.text_model == "deepseek-v4-flash"
    assert text_config.base_url == "https://deepseek.example.invalid/v1"
    assert supervisor_config.api_key == "supervisor-secret"
    assert supervisor_config.text_model == "qwen3.7-plus-2026-05-26"
    assert supervisor_config.base_url == "https://dashscope.example.invalid/v1"


def test_supervisor_config_does_not_fall_back_to_deepseek_credentials(tmp_path):
    env_path = tmp_path / ".env"
    env_path.write_text(
        "DEEPSEEK_API_KEY=text-secret\n"
        "TEXT_MODEL=deepseek-v4-flash\n",
        encoding="utf-8",
    )

    with pytest.raises(llm.LLMError, match="QWEN_API_KEY"):
        llm.get_supervisor_config(env_path)


def test_vision_config_does_not_silently_reuse_text_only_model(tmp_path):
    env_path = tmp_path / ".env"
    env_path.write_text(
        "DEEPSEEK_API_KEY=text-secret\nDEEPSEEK_MODEL=deepseek-chat\n",
        encoding="utf-8",
    )

    assert llm.is_configured(env_path) is True
    assert llm.vision_is_configured(env_path) is False


def test_explicit_vision_model_can_share_openai_compatible_provider(tmp_path):
    env_path = tmp_path / ".env"
    env_path.write_text(
        "API_KEY=shared-secret\n"
        "TEXT_MODEL=text-model\n"
        "VISION_MODEL=vision-model\n"
        "OPENAI_BASE_URL=https://example.invalid/v1\n",
        encoding="utf-8",
    )

    vision_config = llm.get_vision_config(env_path)

    assert vision_config.api_key == "shared-secret"
    assert vision_config.vision_model == "vision-model"
    assert vision_config.base_url == "https://example.invalid/v1"


def test_connection_errors_are_wrapped_in_readable_llm_error(monkeypatch):
    class FakeRequests:
        class Timeout(Exception):
            pass

        class RequestException(Exception):
            pass

        @classmethod
        def post(cls, *args, **kwargs):
            raise cls.RequestException("network unavailable")

    monkeypatch.setattr(llm, "_requests_module", lambda: FakeRequests)
    config = llm.LLMConfig(
        api_key="secret",
        text_model="test-model",
        vision_model="test-model",
        base_url="https://example.invalid/v1",
    )
    try:
        llm.chat_completion([{"role": "user", "content": "test"}], config=config)
    except llm.LLMError as exc:
        assert "无法连接模型服务" in str(exc)
    else:
        raise AssertionError("连接失败必须转换为 LLMError")


def test_chat_completion_records_observation_when_transport_fails(monkeypatch):
    config = llm.LLMConfig(
        api_key="secret",
        text_model="test-model",
        vision_model="vision",
        base_url="https://example.invalid/v1",
        timeout=10,
        source="test",
    )

    def post(_payload, _config, **kwargs):
        kwargs["transport_observation"].update({
            "request_attempt_count": 3,
            "retry_count": 2,
            "timeout_retry_count": 2,
            "rate_limit_retry_count": 0,
        })
        raise llm.LLMError("模型服务连续超时，请稍后再试。")

    monkeypatch.setattr(llm, "_post_chat_completion", post)
    observation = {}
    with pytest.raises(llm.LLMError, match="连续超时"):
        llm.chat_completion(
            [{"role": "user", "content": "test"}],
            config=config,
            observation=observation,
        )

    assert observation["finish_reason"] == "transport_error"
    assert observation["request_attempt_count"] == 3
    assert observation["retry_count"] == 2
    assert observation["provider_usage"] == {}
    assert observation["request"]["messages"][0]["content"] == "test"


def test_chat_completion_can_disable_thinking_for_short_visible_json(monkeypatch):
    captured = {}
    config = llm.LLMConfig(
        api_key="secret", text_model="deepseek-v4-flash", vision_model="vision",
        base_url="https://api.deepseek.com/v1", timeout=10, source="test",
    )

    def post(payload, _config, **_kwargs):
        captured.update(payload)
        return {"choices": [{"message": {"content": '{"ok":true}'}}]}

    monkeypatch.setattr(llm, "_post_chat_completion", post)
    content = llm.chat_completion(
        [{"role": "user", "content": "只返回 JSON"}],
        json_mode=True, thinking=False, config=config,
    )

    assert content == '{"ok":true}'
    assert captured["thinking"] == {"type": "disabled"}


def test_flash_model_disables_thinking_by_default_but_can_be_overridden(
    monkeypatch,
):
    captured = []
    config = llm.LLMConfig(
        api_key="secret", text_model="deepseek-v4-flash", vision_model="vision",
        base_url="https://api.deepseek.com/v1", timeout=10, source="test",
    )

    def post(payload, _config, **_kwargs):
        captured.append(dict(payload))
        return {"choices": [{"message": {"content": "ok"}}]}

    monkeypatch.setattr(llm, "_post_chat_completion", post)

    assert llm.chat_completion(
        [{"role": "user", "content": "test"}],
        config=config,
    ) == "ok"
    assert llm.chat_completion(
        [{"role": "user", "content": "test"}],
        thinking=True,
        config=config,
    ) == "ok"

    assert captured[0]["thinking"] == {"type": "disabled"}
    assert captured[1]["thinking"] == {"type": "enabled"}
