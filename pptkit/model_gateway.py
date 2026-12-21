"""意图模型的统一、安全、可审计调用网关。

这里记录的只有调用事实，不记录密钥、原始异常、提示词全文或模型的隐藏推理。
``pptkit.llm`` 负责实际的供应商兼容与重试，本模块负责给意图理解补上
统一的元数据和安全失败边界。
"""

from __future__ import annotations

import json
import math
import re
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Protocol
from urllib.parse import urlparse

from pptkit import llm


INTENT_PROMPT_VERSION = "v4.intent-interpreter.2026-07-29.4"


@dataclass(frozen=True, slots=True)
class ModelCallMetadata:
    """可以写入研究事件的安全模型调用元数据。"""

    attempted: bool
    provider: str
    model: str
    prompt_version: str
    latency_ms: int
    outcome: str
    safe_error: str | None = None
    retry_observation: str = "由底层客户端管理，未暴露实际重试次数"

    def as_dict(self) -> dict[str, Any]:
        return {
            "attempted": self.attempted,
            "provider": self.provider,
            "model": self.model,
            "prompt_version": self.prompt_version,
            "latency_ms": self.latency_ms,
            "outcome": self.outcome,
            "safe_error": self.safe_error,
            "retry_observation": self.retry_observation,
        }


@dataclass(frozen=True, slots=True)
class ModelGatewayResponse:
    content: str | dict[str, Any]
    metadata: ModelCallMetadata


class IntentModelGateway(Protocol):
    def complete(
        self,
        system: str,
        prompt: str,
        *,
        prompt_version: str,
    ) -> ModelGatewayResponse:
        ...


_SAFE_ERROR_MESSAGES = {
    "configuration_missing": "意图模型尚未完成配置。",
    "timeout": "意图模型响应超时。",
    "rate_limited": "意图模型当前请求较多。",
    "network_unavailable": "暂时无法连接意图模型。",
    "invalid_response": "意图模型返回了不可用的内容。",
    "model_failed": "意图模型本轮调用失败。",
}
_SENSITIVE_IDENTIFIER = re.compile(
    r"(?i)bearer|authorization|basic\s+|cookie|api[_-]?key|"
    r"access[_-]?token|password|secret|://|"
    r"(?:^|[^a-z0-9])sk-[a-z0-9_-]{6,}|"
    r"\beyJ[A-Za-z0-9_-]{6,}\.[A-Za-z0-9_-]{6,}\."
    r"[A-Za-z0-9_-]{6,}\b"
)
_SENSITIVE_FIELD = re.compile(
    r"(?i)^(?:"
    r"api[_-]?key|authorization|password|passwd|cookie|secret|"
    r"credential|credentials|private[_-]?key|access[_-]?token|"
    r"refresh[_-]?token|id[_-]?token|dsn|connection|connection[_-]?string|"
    r"file[_-]?path|file[_-]?paths|local[_-]?path|absolute[_-]?path|"
    r"storage[_-]?path|upload[_-]?path"
    r")$"
)
_SENSITIVE_OUTBOUND_TEXT = (
    re.compile(r"(?i)\bBearer\s+[^\s,;，；。！？]+"),
    re.compile(r"(?i)\bsk-[A-Za-z0-9_-]{8,}"),
    re.compile(
        r"""(?ix)
        (?:"|')?
        (?:api[_-]?key|access[_-]?token|refresh[_-]?token|
        authorization|password|passwd|secret)
        (?:"|')?
        \s*[:=]\s*
        (?:"[^"\r\n]*"|'[^'\r\n]*'|[^\s,;，；。！？]+)
        """
    ),
    re.compile(
        r"(?i)\b(?:postgres(?:ql)?|mysql|mariadb|mongodb(?:\+srv)?|redis)"
        r"://[^/\s:@]+:[^/\s@]+@"
    ),
    re.compile(
        r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----.*?"
        r"-----END (?:RSA |EC |OPENSSH )?PRIVATE KEY-----",
        re.I | re.S,
    ),
    re.compile(r"(?i)\bAuthorization\s*:\s*[^\r\n,;，；。！？]+"),
    re.compile(r"(?i)\b(?:Cookie|Set-Cookie)\s*:\s*[^\r\n]+"),
    re.compile(
        r"\beyJ[A-Za-z0-9_-]{6,}\.[A-Za-z0-9_-]{6,}\."
        r"[A-Za-z0-9_-]{6,}\b"
    ),
    re.compile(r"(?i)(?:/Users|/home|/private)/[^\s,;，；。！？]+"),
    re.compile(r"(?i)\b[A-Z]:\\(?:Users|Documents and Settings)\\[^\r\n,;，；。！？]+"),
)
_MAX_OUTBOUND_DEPTH = 8
_MAX_OUTBOUND_FIELDS = 256
_MAX_OUTBOUND_ITEMS = 200
_MAX_OUTBOUND_STRING = 12_000


class SafeModelGatewayError(RuntimeError):
    """只向上层暴露安全错误码和中文说明。"""

    def __init__(self, metadata: ModelCallMetadata) -> None:
        self.metadata = metadata
        code = metadata.safe_error or "model_failed"
        super().__init__(_SAFE_ERROR_MESSAGES.get(code, _SAFE_ERROR_MESSAGES["model_failed"]))


def _provider_name(base_url: str) -> str:
    host = (urlparse(base_url).hostname or "").casefold()
    if host.endswith("openai.com"):
        return "openai"
    if "deepseek" in host:
        return "deepseek"
    if "dashscope" in host or "aliyuncs" in host:
        return "qwen"
    if "moonshot" in host:
        return "moonshot"
    if "bigmodel" in host or "zhipu" in host:
        return "zhipu"
    return "openai_compatible"


def safe_model_identifier(value: Any, *, fallback: str) -> str:
    """只保留可审计的模型标识，避免误把凭证当模型名写入事件。"""

    clean = str(value or "").strip()
    if not clean or _SENSITIVE_IDENTIFIER.search(clean):
        return fallback
    return clean[:160]


def is_sensitive_outbound_key(value: Any) -> bool:
    """判断结构化上下文中的字段名是否属于凭证或连接信息。"""

    clean = str(value or "").strip()
    return bool(
        _SENSITIVE_FIELD.fullmatch(clean)
        or _SENSITIVE_IDENTIFIER.search(clean)
    )


def sanitize_outbound_text(
    value: Any,
    *,
    max_length: int = _MAX_OUTBOUND_STRING,
) -> str:
    """脱敏一段即将发给外部模型的文字，并限制单段长度。"""

    clean = str(value or "").strip()
    for index, pattern in enumerate(_SENSITIVE_OUTBOUND_TEXT):
        replacement = (
            "[已脱敏]@"
            if index == 3
            else ("[私钥已脱敏]" if index == 4 else "[已脱敏]")
        )
        clean = pattern.sub(replacement, clean)
    limit = max(0, int(max_length))
    if len(clean) > limit:
        return clean[:limit] + "…"
    return clean


def sanitize_outbound_value(
    value: Any,
    *,
    allowed_keys: set[str] | frozenset[str] | None = None,
    max_depth: int = _MAX_OUTBOUND_DEPTH,
    max_fields: int = _MAX_OUTBOUND_FIELDS,
    max_items: int = _MAX_OUTBOUND_ITEMS,
    max_string: int = _MAX_OUTBOUND_STRING,
    _depth: int = 0,
) -> Any:
    """递归清理模型上下文，同时保留正常的国际中文教学字段。"""

    if _depth > max(0, int(max_depth)):
        return None
    if isinstance(value, Mapping):
        result: dict[str, Any] = {}
        field_limit = max(1, int(max_fields))
        for raw_key, raw_value in list(value.items())[: field_limit * 2]:
            key = str(raw_key or "").strip()
            if (
                not key
                or is_sensitive_outbound_key(key)
                or (allowed_keys is not None and key not in allowed_keys)
            ):
                continue
            sanitized = sanitize_outbound_value(
                raw_value,
                allowed_keys=allowed_keys,
                max_depth=max_depth,
                max_fields=max_fields,
                max_items=max_items,
                max_string=max_string,
                _depth=_depth + 1,
            )
            if sanitized is not None:
                result[key] = sanitized
            if len(result) >= field_limit:
                break
        return result or None
    if isinstance(value, (list, tuple)):
        result = []
        for item in value[: max(0, int(max_items))]:
            sanitized = sanitize_outbound_value(
                item,
                allowed_keys=allowed_keys,
                max_depth=max_depth,
                max_fields=max_fields,
                max_items=max_items,
                max_string=max_string,
                _depth=_depth + 1,
            )
            if sanitized is not None:
                result.append(sanitized)
        return result
    if isinstance(value, str):
        return sanitize_outbound_text(value, max_length=max_string) or None
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    return None


def serialize_outbound_context(
    value: Any,
    *,
    max_chars: int,
    allowed_keys: set[str] | frozenset[str] | None = None,
) -> str:
    """把已脱敏的教学上下文序列化为有界 JSON。"""

    sanitized = sanitize_outbound_value(value, allowed_keys=allowed_keys)
    text = json.dumps(
        sanitized if sanitized is not None else {},
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
    )
    limit = max(0, int(max_chars))
    return text[:limit] + ("…" if len(text) > limit else "")


def sanitize_attachment_names(
    values: list[str] | tuple[str, ...],
    *,
    max_items: int = 20,
) -> list[str]:
    """附件只向模型发送安全文件名，不发送本机目录或用户目录。"""

    names: list[str] = []
    for value in values[: max(0, int(max_items))]:
        name = Path(str(value or "").replace("\\", "/")).name
        # 文件名里的凭证值后面可能紧跟中文标题；不能用普通“直到标点”
        # 规则把整个标题一起吃掉，因此逐项替换并保留安全的教学文件名部分。
        clean = _SENSITIVE_OUTBOUND_TEXT[0].sub("[已脱敏]", name)
        clean = _SENSITIVE_OUTBOUND_TEXT[1].sub("[已脱敏]", clean)
        clean = _SENSITIVE_OUTBOUND_TEXT[3].sub("[已脱敏]@", clean)
        clean = _SENSITIVE_OUTBOUND_TEXT[4].sub("[私钥已脱敏]", clean)
        for pattern in _SENSITIVE_OUTBOUND_TEXT[5:]:
            clean = pattern.sub("[已脱敏]", clean)
        clean = re.sub(
            r"(?i)\b(?:api[_-]?key|access[_-]?token|refresh[_-]?token|"
            r"authorization|password|passwd|secret)\s*[:=]\s*",
            "凭证=",
            clean,
        )
        clean = clean.strip()[:180]
        if clean:
            names.append(clean)
    return names


def safe_model_error_code(exc: BaseException) -> str:
    """把任意底层异常归一成固定错误码；绝不返回原始异常文本。"""

    if isinstance(exc, (TimeoutError, ConnectionError)):
        return "timeout" if isinstance(exc, TimeoutError) else "network_unavailable"
    text = str(exc).casefold()
    if "配置" in text or "api_key" in text or "缺少" in text:
        return "configuration_missing"
    if "429" in text or "限流" in text or "rate limit" in text:
        return "rate_limited"
    if "超时" in text or "timeout" in text:
        return "timeout"
    if "连接" in text or "network" in text or "dns" in text:
        return "network_unavailable"
    if "json" in text or "空内容" in text or "候选结果" in text:
        return "invalid_response"
    return "model_failed"


ConfigLoader = Callable[[], llm.LLMConfig]
CompletionClient = Callable[..., str]


class SafeIntentModelGateway:
    """复用 ``pptkit.llm``，并补齐安全审计信息。"""

    def __init__(
        self,
        *,
        config_loader: ConfigLoader = llm.get_config,
        completion_client: CompletionClient = llm.complete_text,
    ) -> None:
        self._config_loader = config_loader
        self._completion_client = completion_client

    def complete(
        self,
        system: str,
        prompt: str,
        *,
        prompt_version: str = INTENT_PROMPT_VERSION,
    ) -> ModelGatewayResponse:
        started = time.monotonic()
        provider = "unconfigured"
        model = "unconfigured"
        try:
            config = self._config_loader()
            provider = _provider_name(config.base_url)
            model = safe_model_identifier(config.text_model, fallback="unconfigured")
            content = self._completion_client(
                prompt,
                system=system,
                json_mode=True,
                temperature=0.0,
                config=config,
            )
        except Exception as exc:
            metadata = ModelCallMetadata(
                attempted=True,
                provider=provider,
                model=model,
                prompt_version=prompt_version,
                latency_ms=max(0, round((time.monotonic() - started) * 1000)),
                outcome="failed",
                safe_error=safe_model_error_code(exc),
            )
            raise SafeModelGatewayError(metadata) from None
        return ModelGatewayResponse(
            content=content,
            metadata=ModelCallMetadata(
                attempted=True,
                provider=provider,
                model=model,
                prompt_version=prompt_version,
                latency_ms=max(0, round((time.monotonic() - started) * 1000)),
                outcome="success",
            ),
        )


class InjectedCompletionGateway:
    """兼容既有测试和调用方注入的两参数 completion。"""

    def __init__(self, completion: Callable[[str, str], str | dict[str, Any]]) -> None:
        self._completion = completion

    def complete(
        self,
        system: str,
        prompt: str,
        *,
        prompt_version: str = INTENT_PROMPT_VERSION,
    ) -> ModelGatewayResponse:
        started = time.monotonic()
        try:
            content = self._completion(system, prompt)
        except Exception as exc:
            metadata = ModelCallMetadata(
                attempted=True,
                provider="injected",
                model="injected-completion",
                prompt_version=prompt_version,
                latency_ms=max(0, round((time.monotonic() - started) * 1000)),
                outcome="failed",
                safe_error=safe_model_error_code(exc),
                retry_observation="注入调用器未声明重试策略",
            )
            raise SafeModelGatewayError(metadata) from None
        return ModelGatewayResponse(
            content=content,
            metadata=ModelCallMetadata(
                attempted=True,
                provider="injected",
                model="injected-completion",
                prompt_version=prompt_version,
                latency_ms=max(0, round((time.monotonic() - started) * 1000)),
                outcome="success",
                retry_observation="注入调用器未声明重试策略",
            ),
        )
