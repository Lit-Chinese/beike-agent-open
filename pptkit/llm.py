"""Thin OpenAI-compatible LLM client."""

from __future__ import annotations

import base64
import copy
import json
import os
import re
import socket
import time
from contextvars import ContextVar
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any
from urllib import error as urllib_error
from urllib import request as urllib_request


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_ENV_PATH = PROJECT_ROOT / ".env"
DEFAULT_BASE_URL = "https://api.openai.com/v1"
DEFAULT_QWEN_BASE_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1"
DEFAULT_QWEN_VISION_MODEL = "qwen3-vl-flash"
DEFAULT_SUPERVISOR_MODEL = "qwen3.7-plus-2026-05-26"


class LLMError(RuntimeError):
    """Raised when the model service cannot return a usable response."""


@dataclass(frozen=True)
class LLMConfig:
    api_key: str
    text_model: str
    vision_model: str
    base_url: str = DEFAULT_BASE_URL
    timeout: float = 60.0
    source: str = "environment"


def load_env_file(path: str | Path = DEFAULT_ENV_PATH) -> dict[str, str]:
    env_path = Path(path)
    if not env_path.exists():
        return {}

    values: dict[str, str] = {}
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip("'\"")
    return values


def _env_value(name: str, file_values: dict[str, str]) -> str:
    return os.environ.get(name) or file_values.get(name, "")


def _configuration_values(env_path: str | Path) -> tuple[dict[str, str], list[Path]]:
    """只读取明确指定的私密配置。"""

    requested = Path(env_path)
    paths = [requested] if requested.exists() else []

    values: dict[str, str] = {}
    for path in paths:
        values.update(load_env_file(path))
    return values, paths


def _config_source(paths: list[Path], key_names: tuple[str, ...]) -> str:
    for path in reversed(paths):
        values = load_env_file(path)
        if any(values.get(name) for name in key_names):
            try:
                return str(path.relative_to(PROJECT_ROOT.parent))
            except ValueError:
                return str(path)
    return "environment"


def get_config(env_path: str | Path = DEFAULT_ENV_PATH) -> LLMConfig:
    file_values, source_paths = _configuration_values(env_path)
    openai_key = _env_value("API_KEY", file_values) or _env_value("OPENAI_API_KEY", file_values)
    deepseek_key = _env_value("DEEPSEEK_API_KEY", file_values)
    api_key = openai_key or deepseek_key

    if openai_key:
        text_model = (
            _env_value("TEXT_MODEL", file_values)
            or _env_value("OPENAI_MODEL", file_values)
            or _env_value("DEFAULT_MODEL_NAME", file_values)
        )
        base_url = (
            _env_value("OPENAI_BASE_URL", file_values)
            or _env_value("API_BASE_URL", file_values)
            or DEFAULT_BASE_URL
        )
        source = _config_source(source_paths, ("API_KEY", "OPENAI_API_KEY"))
    else:
        text_model = (
            _env_value("TEXT_MODEL", file_values)
            or _env_value("DEEPSEEK_MODEL", file_values)
            or "deepseek-chat"
        )
        base_url = (
            _env_value("DEEPSEEK_BASE_URL", file_values)
            or _env_value("API_BASE_URL", file_values)
            or "https://api.deepseek.com/v1"
        )
        source = _config_source(source_paths, ("DEEPSEEK_API_KEY",))

    vision_model = (
        _env_value("VISION_MODEL", file_values)
        or _env_value("OPENAI_VISION_MODEL", file_values)
        or text_model
    )
    timeout_raw = _env_value("LLM_TIMEOUT", file_values)
    try:
        # 教案等长产出单次可达上万 token，60 秒会把正常生成掐死在半路。
        timeout = float(timeout_raw) if timeout_raw else 180.0
    except ValueError:
        timeout = 180.0

    missing = []
    if not api_key:
        missing.append("API_KEY")
    if not text_model:
        missing.append("TEXT_MODEL")
    if not vision_model:
        missing.append("VISION_MODEL")
    if missing:
        raise LLMError(f"缺少模型配置：{', '.join(missing)}。请在 .env 中补齐后重试。")

    return LLMConfig(
        api_key=api_key,
        text_model=text_model,
        vision_model=vision_model,
        base_url=base_url.rstrip("/"),
        timeout=timeout,
        source=source,
    )


def get_supervisor_config(env_path: str | Path = DEFAULT_ENV_PATH) -> LLMConfig:
    """返回统一 Supervisor 的独立 Qwen 配置，不复用教师本轮文本模型。"""

    file_values, source_paths = _configuration_values(env_path)
    qwen_key = (
        _env_value("QWEN_API_KEY", file_values)
        or _env_value("DASHSCOPE_API_KEY", file_values)
    )
    model = (
        _env_value("SUPERVISOR_MODEL", file_values)
        or DEFAULT_SUPERVISOR_MODEL
    )
    base_url = (
        _env_value("QWEN_BASE_URL", file_values)
        or _env_value("DASHSCOPE_BASE_URL", file_values)
        or DEFAULT_QWEN_BASE_URL
    )
    timeout_raw = (
        _env_value("SUPERVISOR_TIMEOUT", file_values)
        or _env_value("LLM_TIMEOUT", file_values)
    )
    try:
        timeout = float(timeout_raw) if timeout_raw else 180.0
    except ValueError:
        timeout = 180.0

    if not qwen_key:
        raise LLMError(
            "尚未配置统一意图裁决模型。请设置 QWEN_API_KEY 或 DASHSCOPE_API_KEY 后重试。"
        )

    return LLMConfig(
        api_key=qwen_key,
        text_model=model,
        vision_model=model,
        base_url=base_url.rstrip("/"),
        timeout=timeout,
        source=_config_source(
            source_paths,
            ("QWEN_API_KEY", "DASHSCOPE_API_KEY"),
        ),
    )


def get_vision_config(env_path: str | Path = DEFAULT_ENV_PATH) -> LLMConfig:
    """返回独立的视觉模型配置，避免把教材图片误发给纯文本模型。"""

    file_values, source_paths = _configuration_values(env_path)
    qwen_key = (
        _env_value("QWEN_API_KEY", file_values)
        or _env_value("DASHSCOPE_API_KEY", file_values)
        or _env_value("VISION_API_KEY", file_values)
    )
    timeout_raw = _env_value("VISION_TIMEOUT", file_values) or _env_value("LLM_TIMEOUT", file_values)
    try:
        timeout = float(timeout_raw) if timeout_raw else 90.0
    except ValueError:
        timeout = 90.0

    if qwen_key:
        model = (
            _env_value("QWEN_VISION_MODEL", file_values)
            or _env_value("VISION_MODEL", file_values)
            or DEFAULT_QWEN_VISION_MODEL
        )
        base_url = (
            _env_value("QWEN_BASE_URL", file_values)
            or _env_value("DASHSCOPE_BASE_URL", file_values)
            or _env_value("VISION_BASE_URL", file_values)
            or DEFAULT_QWEN_BASE_URL
        )
        source = _config_source(
            source_paths,
            ("QWEN_API_KEY", "DASHSCOPE_API_KEY", "VISION_API_KEY"),
        )
        return LLMConfig(
            api_key=qwen_key,
            text_model=model,
            vision_model=model,
            base_url=base_url.rstrip("/"),
            timeout=timeout,
            source=source,
        )

    explicit_model = _env_value("VISION_MODEL", file_values) or _env_value("OPENAI_VISION_MODEL", file_values)
    if not explicit_model:
        raise LLMError(
            "尚未配置视觉模型。请设置 QWEN_API_KEY；也可以同时设置 QWEN_VISION_MODEL 和 QWEN_BASE_URL。"
        )

    text_config = get_config(env_path)
    return LLMConfig(
        api_key=text_config.api_key,
        text_model=explicit_model,
        vision_model=explicit_model,
        base_url=(
            _env_value("VISION_BASE_URL", file_values)
            or text_config.base_url
        ).rstrip("/"),
        timeout=timeout,
        source=text_config.source,
    )


# ---------------------------------------------------------------------------
# 教师按轮选择模型（P11）：spec 形如 "deepseek:deepseek-v4-flash" / "qwen:qwen-plus"
# ---------------------------------------------------------------------------

_TURN_MODEL_SPEC: ContextVar[str] = ContextVar("beike_turn_model_spec", default="")
_MODEL_SPEC_RE = re.compile(r"^(deepseek|qwen)\s*:\s*([\w.\-]{2,64})$", re.IGNORECASE)
_NON_CHAT_MODEL_HINTS = ("embedding", "tts", "asr", "ocr", "rerank", "wanx", "image", "video", "audio")


def parse_model_spec(spec: str) -> tuple[str, str] | None:
    match = _MODEL_SPEC_RE.match(str(spec or "").strip())
    if not match:
        return None
    provider, model_name = match.group(1).lower(), match.group(2)
    # 教师入口只开放 Qwen Plus；Max 成本过高，Flash 也按产品要求下架。
    # 这里在服务端拦截，避免只隐藏前端后仍可手工构造 API 请求。
    if provider == "qwen" and any(
        tier in model_name.casefold() for tier in ("max", "flash")
    ):
        return None
    return provider, model_name


def set_turn_model(spec: str):
    """设定本轮教师选择的模型；返回 token 供 reset。非法 spec 视为不设置。"""

    parsed = parse_model_spec(spec)
    return _TURN_MODEL_SPEC.set(f"{parsed[0]}:{parsed[1]}" if parsed else "")


def reset_turn_model(token) -> None:
    _TURN_MODEL_SPEC.reset(token)


def current_turn_model() -> str:
    return _TURN_MODEL_SPEC.get()


def _provider_credentials(provider: str, file_values: dict[str, str]) -> tuple[str, str]:
    if provider == "deepseek":
        base = (
            _env_value("DEEPSEEK_BASE_URL", file_values)
            or "https://api.deepseek.com/v1"
        )
        key = _env_value("DEEPSEEK_API_KEY", file_values)
    else:
        base = (
            _env_value("QWEN_BASE_URL", file_values)
            or DEFAULT_QWEN_BASE_URL
        )
        key = (
            _env_value("QWEN_API_KEY", file_values)
            or _env_value("DASHSCOPE_API_KEY", file_values)
        )
    return base.rstrip("/"), key


def _turn_override_config(cfg: LLMConfig) -> tuple[LLMConfig, str] | None:
    parsed = parse_model_spec(_TURN_MODEL_SPEC.get())
    if not parsed:
        return None
    provider, model_name = parsed
    file_values, _ = _configuration_values(DEFAULT_ENV_PATH)
    base_url, api_key = _provider_credentials(provider, file_values)
    if not api_key:
        return None
    return (
        replace(cfg, api_key=api_key, base_url=base_url, text_model=model_name, source=f"turn_override:{provider}"),
        model_name,
    )


_MODELS_CACHE: dict[str, Any] = {"at": 0.0, "data": None}
_MODELS_CACHE_TTL = 600.0


def list_provider_models(*, force: bool = False, timeout: float = 8.0) -> dict[str, Any]:
    """用已配置的 Key 实时拉取 DeepSeek/Qwen 的可用模型清单（10 分钟缓存）。"""

    now = time.time()
    if not force and _MODELS_CACHE["data"] and now - _MODELS_CACHE["at"] < _MODELS_CACHE_TTL:
        return _MODELS_CACHE["data"]
    file_values, _ = _configuration_values(DEFAULT_ENV_PATH)
    providers: dict[str, Any] = {}
    for provider in ("deepseek", "qwen"):
        base_url, api_key = _provider_credentials(provider, file_values)
        entry: dict[str, Any] = {"status": "unavailable", "models": []}
        if api_key:
            try:
                request = urllib_request.Request(
                    f"{base_url}/models",
                    headers={"Authorization": f"Bearer {api_key}"},
                )
                with urllib_request.urlopen(request, timeout=timeout) as response:
                    payload = json.loads(response.read().decode("utf-8"))
                ids = sorted(
                    str(item.get("id") or "")
                    for item in (payload.get("data") or [])
                    if str(item.get("id") or "")
                    and not any(hint in str(item.get("id")).lower() for hint in _NON_CHAT_MODEL_HINTS)
                )
                if provider == "qwen":
                    # 教师入口同时保留已开通的 Qwen Plus 与 Qwen3.7 Plus，
                    # 方便按账户中的不同额度选择；Max/Flash 仍不开放。
                    ids = [
                        item for item in ("qwen3.7-plus", "qwen-plus")
                        if item in ids
                    ]
                entry = {"status": "ok", "models": ids[:60]}
            except (OSError, ValueError, KeyError) as exc:
                entry = {"status": "error", "models": [], "message": type(exc).__name__}
        providers[provider] = entry
    default_spec = _env_value("DEFAULT_MODEL", file_values)
    if not default_spec:
        try:
            default_spec = f"deepseek:{get_config().text_model}"
        except LLMError:
            default_spec = ""
    data = {"providers": providers, "default": default_spec, "fetched_at": now}
    if any(entry.get("status") == "ok" for entry in providers.values()):
        _MODELS_CACHE.update({"at": now, "data": data})
    return data


def is_configured(env_path: str | Path = DEFAULT_ENV_PATH) -> bool:
    try:
        get_config(env_path)
    except LLMError:
        return False
    return True


def vision_is_configured(env_path: str | Path = DEFAULT_ENV_PATH) -> bool:
    try:
        get_vision_config(env_path)
    except LLMError:
        return False
    return True


def config_summary(env_path: str | Path = DEFAULT_ENV_PATH) -> dict[str, Any]:
    """返回可安全展示的模型状态，绝不返回密钥。"""

    try:
        config = get_config(env_path)
    except LLMError as exc:
        return {"configured": False, "message": str(exc)}
    host = config.base_url.split("://", 1)[-1].split("/", 1)[0]
    try:
        vision = get_vision_config(env_path)
    except LLMError as exc:
        vision = None
        vision_message = str(exc)
    else:
        vision_message = ""
    return {
        "configured": True,
        "text_model": config.text_model,
        "vision_configured": vision is not None,
        "vision_model": vision.vision_model if vision else None,
        "vision_endpoint": (
            vision.base_url.split("://", 1)[-1].split("/", 1)[0]
            if vision
            else None
        ),
        "vision_message": vision_message,
        "endpoint": host,
        "source": config.source,
    }


def _requests_module():
    try:
        import requests
    except ImportError:
        return None
    return requests


def _remaining_request_timeout(
    configured_timeout: float,
    deadline_monotonic: float | None,
) -> float:
    if deadline_monotonic is None:
        return configured_timeout
    remaining = deadline_monotonic - time.monotonic()
    if remaining <= 0:
        raise LLMError("模型处理超过本轮总等待时间，已停止继续请求。")
    return max(0.1, min(configured_timeout, remaining))


def _bounded_retry_sleep(seconds: float, deadline_monotonic: float | None) -> None:
    if deadline_monotonic is None:
        time.sleep(seconds)
        return
    remaining = deadline_monotonic - time.monotonic()
    if remaining <= 0:
        raise LLMError("模型处理超过本轮总等待时间，已停止继续请求。")
    time.sleep(min(seconds, remaining))


def _post_with_urllib(
    payload: dict[str, Any],
    config: LLMConfig,
    *,
    deadline_monotonic: float | None = None,
    transport_observation: dict[str, Any] | None = None,
) -> dict[str, Any]:
    url = f"{config.base_url}/chat/completions"
    data = json.dumps(payload).encode("utf-8")
    req = urllib_request.Request(
        url,
        data=data,
        headers={
            "Authorization": f"Bearer {config.api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )

    timeout_retries = 0
    rate_limit_retries = 0
    attempt = 0
    while True:
        try:
            timeout = _remaining_request_timeout(
                config.timeout,
                deadline_monotonic,
            )
            if transport_observation is not None:
                transport_observation.update({
                    "request_attempt_count": attempt + 1,
                    "retry_count": attempt,
                    "timeout_retry_count": timeout_retries,
                    "rate_limit_retry_count": rate_limit_retries,
                })
            with urllib_request.urlopen(req, timeout=timeout) as response:
                result = json.loads(response.read().decode("utf-8"))
                return result
        except (TimeoutError, socket.timeout):
            if timeout_retries >= 2:
                raise LLMError("模型服务连续超时，请稍后再试。")
            timeout_retries += 1
            attempt += 1
            _bounded_retry_sleep(min(2**attempt, 8), deadline_monotonic)
        except urllib_error.HTTPError as exc:
            if exc.code == 429 and rate_limit_retries < 2:
                rate_limit_retries += 1
                attempt += 1
                _bounded_retry_sleep(min(2**attempt, 8), deadline_monotonic)
                continue
            detail = exc.read().decode("utf-8", errors="ignore")[:300]
            raise LLMError(f"模型服务返回错误 {exc.code}：{detail}") from exc
        except urllib_error.URLError as exc:
            raise LLMError(f"无法连接模型服务：{exc.reason}") from exc


def _post_chat_completion(
    payload: dict[str, Any],
    config: LLMConfig,
    *,
    deadline_monotonic: float | None = None,
    transport_observation: dict[str, Any] | None = None,
) -> dict[str, Any]:
    requests = _requests_module()
    if requests is None:
        return _post_with_urllib(
            payload,
            config,
            deadline_monotonic=deadline_monotonic,
            transport_observation=transport_observation,
        )

    url = f"{config.base_url}/chat/completions"
    headers = {
        "Authorization": f"Bearer {config.api_key}",
        "Content-Type": "application/json",
    }

    timeout_retries = 0
    rate_limit_retries = 0
    attempt = 0
    while True:
        try:
            timeout = _remaining_request_timeout(
                config.timeout,
                deadline_monotonic,
            )
            if transport_observation is not None:
                transport_observation.update({
                    "request_attempt_count": attempt + 1,
                    "retry_count": attempt,
                    "timeout_retry_count": timeout_retries,
                    "rate_limit_retry_count": rate_limit_retries,
                })
            response = requests.post(url, headers=headers, json=payload, timeout=timeout)
        except requests.Timeout:
            if timeout_retries >= 2:
                raise LLMError("模型服务连续超时，请稍后再试。")
            timeout_retries += 1
            attempt += 1
            _bounded_retry_sleep(min(2**attempt, 8), deadline_monotonic)
            continue
        except requests.RequestException as exc:
            raise LLMError(f"无法连接模型服务：{exc}") from exc

        if response.status_code == 429:
            if rate_limit_retries >= 2:
                raise LLMError("模型服务当前限流，请稍后再试。")
            rate_limit_retries += 1
            attempt += 1
            _bounded_retry_sleep(min(2**attempt, 8), deadline_monotonic)
            continue

        if response.status_code >= 400:
            try:
                detail = response.json()
            except ValueError:
                detail = response.text[:300]
            raise LLMError(f"模型服务返回错误 {response.status_code}：{detail}")

        try:
            result = response.json()
        except ValueError as exc:
            raise LLMError("模型服务返回的内容不是有效 JSON。") from exc
        return result


def chat_completion(
    messages: list[dict[str, Any]],
    *,
    model: str | None = None,
    temperature: float = 0.0,
    max_tokens: int | None = None,
    json_mode: bool = False,
    thinking: bool | None = None,
    config: LLMConfig | None = None,
    deadline_monotonic: float | None = None,
    observation: dict[str, Any] | None = None,
) -> str:
    cfg = config or get_config()
    if config is None and model is None:
        override = _turn_override_config(cfg)
        if override is not None:
            cfg, model = override
    effective_model = model or cfg.text_model
    payload: dict[str, Any] = {
        "model": effective_model,
        "messages": messages,
        "temperature": temperature,
    }
    if max_tokens is not None:
        payload["max_tokens"] = max_tokens
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    # Flash 是产品默认的低延迟执行模型；若不显式关闭思考，并发下偶尔
    # 会把 token 预算全部消耗在 reasoning_content，content 为空，游戏、
    # Supervisor 等随后误报失败。调用方仍可传 thinking=True 主动开启。
    if thinking is None and "deepseek-v4-flash" in effective_model.casefold():
        thinking = False
    if thinking is not None:
        payload["thinking"] = {"type": "enabled" if thinking else "disabled"}

    started_monotonic_ns = time.monotonic_ns()
    transport_observation: dict[str, Any] = {}
    try:
        data = _post_chat_completion(
            payload,
            cfg,
            deadline_monotonic=deadline_monotonic,
            transport_observation=transport_observation,
        )
    except Exception:
        if observation is not None:
            observation.clear()
            observation.update({
                "origin": "chat_completion",
                "started_monotonic_ns": started_monotonic_ns,
                "wall_clock_ms": max(
                    0,
                    round(
                        (time.monotonic_ns() - started_monotonic_ns)
                        / 1_000_000
                    ),
                ),
                "request": copy.deepcopy(payload),
                "provider_usage": {},
                "finish_reason": "transport_error",
                **transport_observation,
            })
        raise
    choices = data.get("choices") or []
    if not choices:
        if observation is not None:
            observation.clear()
            observation.update({
                "origin": "chat_completion",
                "started_monotonic_ns": started_monotonic_ns,
                "wall_clock_ms": max(
                    0,
                    round(
                        (time.monotonic_ns() - started_monotonic_ns)
                        / 1_000_000
                    ),
                ),
                "request": copy.deepcopy(payload),
                "provider_usage": copy.deepcopy(data.get("usage") or {}),
                "finish_reason": "provider_protocol_error",
                **transport_observation,
            })
        raise LLMError("模型服务没有返回候选结果。")
    choice = choices[0]
    if observation is not None:
        observation.clear()
        observation.update({
            "origin": "chat_completion",
            "started_monotonic_ns": started_monotonic_ns,
            "wall_clock_ms": max(
                0,
                round((time.monotonic_ns() - started_monotonic_ns) / 1_000_000),
            ),
            "request": copy.deepcopy(payload),
            "provider_usage": copy.deepcopy(data.get("usage") or {}),
            "finish_reason": str(choice.get("finish_reason") or ""),
            **transport_observation,
        })
    if str(choice.get("finish_reason") or "").casefold() in {
        "length",
        "max_tokens",
    }:
        raise LLMError("模型输出达到长度上限，结果不完整，本轮没有采用。")
    content = choice.get("message", {}).get("content")
    if not isinstance(content, str) or not content.strip():
        # 事后只有这条错误信息可查（空响应否则无从取证），
        # 所以把判断"供应商到底返回了什么"所需的最小事实带在错误里：
        # finish_reason、usage、message 里实际出现的字段。
        message = choice.get("message") or {}
        present_keys = ",".join(
            sorted(
                key
                for key, value in message.items()
                if isinstance(value, str) and value.strip()
            )
        ) or "无"
        usage = data.get("usage") or {}
        raise LLMError(
            "模型服务返回了空内容"
            f"（finish_reason={choice.get('finish_reason') or '无'}；"
            f"非空字段：{present_keys}；"
            f"completion_tokens={usage.get('completion_tokens', '未知')}）。"
        )
    return content


def complete_text(
    prompt: str,
    *,
    system: str = "你是严谨的国际中文教育备课助手，只输出用户要求的内容。",
    json_mode: bool = False,
    temperature: float = 0.0,
    config: LLMConfig | None = None,
) -> str:
    return chat_completion(
        [
            {"role": "system", "content": system},
            {"role": "user", "content": prompt},
        ],
        temperature=temperature,
        json_mode=json_mode,
        config=config,
    )


def image_to_data_url(path: str | Path) -> str:
    image_path = Path(path)
    suffix = image_path.suffix.lower().lstrip(".")
    mime = {
        "jpg": "image/jpeg",
        "jpeg": "image/jpeg",
        "png": "image/png",
        "webp": "image/webp",
        "gif": "image/gif",
        "bmp": "image/bmp",
    }.get(suffix, "image/png")
    encoded = base64.b64encode(image_path.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{encoded}"


def complete_vision(
    prompt: str,
    image_paths: list[str | Path],
    *,
    system: str = "你是严谨的国际中文教材解析助手，只输出用户要求的 JSON。",
    json_mode: bool = False,
    temperature: float = 0.0,
    config: LLMConfig | None = None,
) -> str:
    cfg = config or get_vision_config()
    content: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
    for image_path in image_paths:
        content.append({"type": "image_url", "image_url": {"url": image_to_data_url(image_path)}})

    return chat_completion(
        [
            {"role": "system", "content": system},
            {"role": "user", "content": content},
        ],
        model=cfg.vision_model,
        temperature=temperature,
        json_mode=json_mode,
        config=cfg,
    )


def parse_json_object(text: str) -> dict[str, Any]:
    stripped = text.strip()
    if stripped.startswith("```"):
        lines = stripped.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].startswith("```"):
            lines = lines[:-1]
        stripped = "\n".join(lines).strip()

    try:
        parsed = json.loads(stripped)
    except json.JSONDecodeError:
        start = stripped.find("{")
        end = stripped.rfind("}")
        if start == -1 or end == -1 or end <= start:
            raise
        parsed = json.loads(stripped[start : end + 1])

    if not isinstance(parsed, dict):
        raise ValueError("模型输出必须是 JSON 对象。")
    return parsed
