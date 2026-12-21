# 不探测 OpenMAIC，直接调百炼；角色前言、提示词审计是空壳。
# 为了生图快：出图尺寸可按最长边缩小（QWEN_IMAGE_MAX_SIDE，工作区配置设 1024；qwen-image-2.0 出一张 1664 宽约 2.8 秒、1024 宽约 1.5 秒）；自动润色可以关（QWEN_IMAGE_PROMPT_EXTEND）。
"""图片智能体的定制生图能力（图库检索由 ``image_library`` 单独负责）。"""

from __future__ import annotations

import base64
import os
import binascii
import hashlib
import json
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path
from typing import Any, Callable, Mapping

from PIL import Image, UnidentifiedImageError

from pptkit import image_library, llm
from pptkit.media_common import (
    MediaGenerationError,
    MediaTransport,
    OpenMAICConfig,
    UrllibMediaTransport,
    atomic_write,
    configuration_values,
    first_value,
    image_format,
    load_openmaic_config,
    next_version_path,
    openmaic_capability,
    sanitize_media_text,
    serialize_context,
)


DEFAULT_BASE_URL = "https://dashscope.aliyuncs.com"
DEFAULT_MODEL = "qwen-image-2.0"
MAX_INPUT_IMAGE_BYTES = 10 * 1024 * 1024
SUPPORTED_RATIOS = {
    "16:9": (1664, 928),
    "4:3": (1472, 1104),
    "1:1": (1328, 1328),
    "3:4": (1104, 1472),
    "9:16": (928, 1664),
}
PromptPlanner = Callable[[str, str], str]


def prompt_extend() -> bool:
    """百炼自带的“自动润色”（出图前用大模型扩写描述，约多 2 秒）。默认开着；
    要最快就在工作区配置里设 QWEN_IMAGE_PROMPT_EXTEND=false。"""
    return os.environ.get("QWEN_IMAGE_PROMPT_EXTEND", "").strip().lower() not in {"false", "off", "0", "no"}


def output_size(ratio: str) -> tuple[int, int]:
    """出图尺寸：默认按 SUPPORTED_RATIOS 的表；设了 QWEN_IMAGE_MAX_SIDE 就按比例缩到最长边不超过它（取 16 的倍数）。
    课件里的图框只占页面一部分，1024 宽投影足够清楚，出图快一倍。"""
    width, height = SUPPORTED_RATIOS.get(ratio, SUPPORTED_RATIOS["16:9"])
    try:
        limit = int(os.environ.get("QWEN_IMAGE_MAX_SIDE") or 0)
    except ValueError:
        limit = 0
    if limit >= 512 and max(width, height) > limit:
        scale = limit / max(width, height)
        width, height = round(width * scale / 16) * 16, round(height * scale / 16) * 16
    return width, height


@dataclass(frozen=True)
class QwenImageConfig:
    api_key: str
    model: str = DEFAULT_MODEL
    base_url: str = DEFAULT_BASE_URL
    timeout: float = 120.0


@dataclass(frozen=True)
class ImageVersion:
    path: str | Path | None = None
    prompt: str = ""
    description: str = ""
    version: int = 0
    source: Mapping[str, Any] | None = None


@dataclass(frozen=True)
class ImageGenerationRequest:
    prompt: str
    output_dir: str | Path
    materials: Any = None
    current_version: ImageVersion | None = None
    feedback: str = ""
    aspect_ratio: str = "16:9"
    negative_prompt: str = ""
    style: str = "清晰、准确、适合国际中文课堂投屏"


@dataclass(frozen=True)
class ImageGenerationResult:
    status: str
    path: Path | None
    provider: str
    model: str
    prompt: str
    message: str
    version: int
    width: int | None = None
    height: int | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


def load_image_config(
    env_path: str | Path | None = None,
    *,
    environ: Mapping[str, str] | None = None,
) -> QwenImageConfig:
    values = configuration_values(env_path, environ=environ)
    api_key = first_value(
        values,
        "IMAGE_QWEN_IMAGE_API_KEY",
        "QWEN_IMAGE_API_KEY",
        "QWEN_API_KEY",
        "DASHSCOPE_API_KEY",
    )
    if not api_key:
        raise MediaGenerationError(
            "图片智能体尚未配置 Qwen Image。请设置 DASHSCOPE_API_KEY 或 QWEN_IMAGE_API_KEY。"
        )
    timeout_raw = first_value(values, "QWEN_IMAGE_TIMEOUT", "MEDIA_TIMEOUT")
    try:
        timeout = float(timeout_raw) if timeout_raw else 120.0
    except ValueError:
        timeout = 120.0
    return QwenImageConfig(
        api_key=api_key,
        model=first_value(values, "QWEN_IMAGE_MODEL", "IMAGE_QWEN_IMAGE_MODEL") or DEFAULT_MODEL,
        base_url=(
            first_value(values, "QWEN_IMAGE_BASE_URL", "DASHSCOPE_BASE_URL") or DEFAULT_BASE_URL
        ).rstrip("/"),
        timeout=timeout,
    )


def image_config_status(
    env_path: str | Path | None = None,
    *,
    environ: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    try:
        config = load_image_config(env_path, environ=environ)
    except MediaGenerationError as exc:
        library = image_library.load_image_library_config(
            env_path,
            environ=environ,
        )
        if library.enabled:
            return {
                "configured": True,
                "provider": "openmoji+arasaac+wikimedia-commons",
                "model": "three-source-open-image-library",
                "endpoint": "openmoji.org",
                "fallback_configured": False,
                "message": (
                    "三大免费开源图库已启用；未命中素材时的 AI 图片生成"
                    f"尚未配置。{exc}"
                ),
                "library_first": True,
            }
        return {"configured": False, "provider": "qwen-image", "message": str(exc)}
    return {
        "configured": True,
        "provider": "image-library+qwen-image",
        "model": config.model,
        "endpoint": config.base_url.split("://", 1)[-1].split("/", 1)[0],
        "library_first": True,
    }


def _describe_current_image(path: Path) -> str:
    if not path.is_file():
        raise MediaGenerationError("要修改的当前图片不存在，请重新选择图片。")
    try:
        return llm.complete_vision(
            "请准确描述这张教学图片的主体、场景、构图、色彩、风格、文字和应保持不变的元素。只输出描述。",
            [path],
            system="你是教学图片版本分析助手，只做忠实视觉描述，不补充图片里没有的内容。",
            temperature=0.0,
        ).strip()
    except Exception as exc:
        raise MediaGenerationError(
            "当前图片缺少版本描述，且视觉模型未能读取它；为避免误改，本轮没有重新生成。"
        ) from exc


def _supports_image_input(model: str) -> bool:
    normalized = str(model or "").strip().casefold()
    return normalized.startswith(
        (
            "qwen-image-2.0",
            "qwen-image-3.0",
            "qwen-image-edit",
        )
    )


def _inline_image_data_uri(path: str | Path) -> str:
    source = Path(path)
    if not source.is_file():
        raise MediaGenerationError("要修改或参考的图片不存在，请重新上传或选择图片。")
    data = source.read_bytes()
    if len(data) > MAX_INPUT_IMAGE_BYTES:
        raise MediaGenerationError("要修改或参考的图片超过 10MB，请压缩后重新上传。")
    suffix, _, _ = image_format(data)
    mime_type = {
        "png": "image/png",
        "jpg": "image/jpeg",
        "gif": "image/gif",
        "webp": "image/webp",
    }.get(suffix)
    if not mime_type:
        raise MediaGenerationError("要修改或参考的图片格式暂不支持，请换成 PNG、JPEG、GIF 或 WebP。")
    return f"data:{mime_type};base64,{base64.b64encode(data).decode('ascii')}"


def build_image_prompt(
    request: ImageGenerationRequest,
    *,
    describe_image: Callable[[Path], str] | None = None,
) -> tuple[str, str]:
    teacher_prompt = sanitize_media_text(request.prompt, max_chars=12_000)
    teacher_feedback = sanitize_media_text(request.feedback, max_chars=12_000)
    safe_style = sanitize_media_text(request.style, max_chars=1000)
    if not teacher_prompt and not teacher_feedback:
        raise MediaGenerationError("请说明要生成或修改什么教学图片。")
    current = request.current_version
    current_description = ""
    if current:
        current_description = sanitize_media_text(
            current.description or current.prompt,
            max_chars=12_000,
        )
        if not current_description and current.path:
            current_description = sanitize_media_text(
                (describe_image or _describe_current_image)(Path(current.path)),
                max_chars=12_000,
            )
        if not current_description:
            raise MediaGenerationError("当前图片没有可用的版本描述，无法保证按反馈修改。")

    material_text = serialize_context(request.materials)
    lines = [
        "用途：国际中文教师课堂教学图片",
        f"教师本轮需求：{teacher_prompt or '修改当前版本'}",
    ]
    if material_text:
        lines.append(f"本轮材料：\n{material_text}")
    if current_description:
        lines.append(f"当前版本：\n{current_description}")
    if teacher_feedback:
        lines.append(f"教师反馈（本轮必须落实）：\n{teacher_feedback}")
        lines.append("修改原则：只修改教师点名的部分；未点名内容尽量保持当前版本不变。")
    lines.extend(
        [
            f"视觉要求：{safe_style}",
            "准确性：人物、物品、动作、文化情境和汉字必须适合国际中文教学，不使用水印。",
            "文字原则：除非教师明确要求图片内文字，否则不要在图片内添加文字。",
        ]
    )
    negative = sanitize_media_text(
        request.negative_prompt,
        max_chars=2000,
    ) or "水印、乱码、错误汉字、模糊主体、过度装饰、幼稚卡通化"
    return "\n\n".join(lines), negative


_PROMPT_PLAN_LIST_FIELDS = (
    "required_elements",
    "preserve_elements",
    "modify_elements",
    "forbidden_elements",
)
_PROMPT_PLAN_TEXT_FIELDS = (
    "teaching_purpose",
    "subject",
    "action",
    "scene",
    "visual_style",
    "composition",
    "aspect_ratio",
    "text_policy",
    "optimized_prompt",
    "negative_prompt",
)


def _source_image_plan_context(current: ImageVersion | None) -> dict[str, Any]:
    if current is None:
        return {}
    source_path = Path(current.path) if current.path else None
    source_hash = ""
    if source_path is not None and source_path.is_file():
        source_hash = "sha256:" + hashlib.sha256(source_path.read_bytes()).hexdigest()
    return {
        "version": int(current.version or 0),
        "file_name": source_path.name if source_path is not None else "",
        "content_hash": source_hash,
        "description": sanitize_media_text(
            current.description or current.prompt,
            max_chars=12_000,
        ),
        "source": dict(current.source or {}),
        "real_image_will_be_sent_to_editor": bool(
            source_path is not None and source_path.is_file()
        ),
    }


def _normalize_prompt_plan(
    raw: Mapping[str, Any],
    *,
    expected_operation: str,
    requested_ratio: str,
) -> dict[str, Any]:
    operation = sanitize_media_text(raw.get("operation"), max_chars=32).casefold()
    if operation not in {"generate", "edit"} or operation != expected_operation:
        raise ValueError("图片规划的操作类型与本轮工作单不一致。")
    plan: dict[str, Any] = {"operation": operation}
    for key in _PROMPT_PLAN_TEXT_FIELDS:
        limit = 12_000 if key == "optimized_prompt" else 2_000
        plan[key] = sanitize_media_text(raw.get(key), max_chars=limit)
    if not plan["optimized_prompt"]:
        raise ValueError("图片规划没有返回可用的优化提示词。")
    # 画幅是 Supervisor/教师工作单的硬约束，不允许规划模型改写。
    plan["aspect_ratio"] = requested_ratio
    for key in _PROMPT_PLAN_LIST_FIELDS:
        value = raw.get(key)
        if isinstance(value, str):
            candidates = [value]
        elif isinstance(value, (list, tuple)):
            candidates = list(value)
        else:
            candidates = []
        plan[key] = [
            clean
            for item in candidates[:30]
            if (clean := sanitize_media_text(item, max_chars=500))
        ]
    return plan


def _default_prompt_planner(system: str, prompt: str) -> str:
    return llm.complete_text(
        prompt,
        system=system,
        json_mode=True,
        temperature=0.1,
    )


def plan_image_prompt(
    request: ImageGenerationRequest,
    *,
    planner: PromptPlanner | None = None,
    use_model: bool = True,
    describe_image: Callable[[Path], str] | None = None,
) -> tuple[str, str, dict[str, Any], dict[str, Any]]:
    """生成前由图片智能体的 DS 大脑优化 Prompt，失败时非阻断回退。

    这是创作规划，不是成图审查。教师原话与 Supervisor 工作单
    会分开传入；规划器不可改变已明确的主题、主体、动作和风格。
    """

    fallback_prompt, fallback_negative = build_image_prompt(
        request,
        describe_image=describe_image,
    )
    teacher_prompt = sanitize_media_text(request.prompt, max_chars=12_000)
    teacher_feedback = sanitize_media_text(request.feedback, max_chars=12_000)
    expected_operation = "edit" if request.current_version is not None else "generate"
    ratio = request.aspect_ratio if request.aspect_ratio in SUPPORTED_RATIOS else "16:9"
    try:
        text_model = llm.get_config().text_model
    except Exception:
        text_model = ""
    try:
        audit = role_prompt_metadata("image", model_effective=text_model)
    except Exception:
        # 角色目录审计字段失效也不应阻断图片生成；真正规划调用
        # 会在下方同一个非阻断 try 中尝试加载角色合同。
        audit = {
            "role_prompt_version": "",
            "catalog_digest": "",
            "model_effective": text_model,
            "professional_agent_id": "image",
        }
    fallback_plan: dict[str, Any] = {
        "operation": expected_operation,
        "teaching_purpose": "国际中文课堂教学图片",
        "subject": "",
        "action": "",
        "scene": "",
        "visual_style": sanitize_media_text(request.style, max_chars=1_000),
        "composition": "",
        "aspect_ratio": ratio,
        "required_elements": [],
        "preserve_elements": [],
        "modify_elements": [],
        "forbidden_elements": [],
        "text_policy": "除非教师明确要求，不在图片中添加文字。",
        "optimized_prompt": fallback_prompt,
        "negative_prompt": fallback_negative,
        "status": "deterministic_fallback",
    }
    if not use_model:
        return fallback_prompt, fallback_negative, fallback_plan, {
            **audit,
            "fallback_used": True,
            "fallback_reason": "prompt_planner_disabled_for_injected_transport",
        }

    material_context = serialize_context(request.materials)
    source_context = _source_image_plan_context(request.current_version)
    task_addendum = """
本调用只做图片生成前的专业 Prompt 规划，不审查成图，不决定是否发布。
教师原话是最高优先级：不得改变其明确的主题、主体、动作、场景、画幅或风格。
当教师说“你看着办”时，可以为初级中文课堂专业补全构图、光线、教学焦点和禁止项。
修图时必须区分 modify_elements 与 preserve_elements，不得把修图改写成新建图片。
只返回 JSON 对象，字段：operation(generate|edit), teaching_purpose, subject,
action, scene, visual_style, composition, aspect_ratio, required_elements[],
preserve_elements[], modify_elements[], forbidden_elements[], text_policy,
optimized_prompt, negative_prompt。
""".strip()
    planner_input = {
        "teacher_prompt": teacher_prompt,
        "teacher_feedback": teacher_feedback,
        "supervisor_work_order_and_context": material_context,
        "operation_locked_by_supervisor": expected_operation,
        "aspect_ratio_locked_by_work_order": ratio,
        "requested_style": sanitize_media_text(request.style, max_chars=1_000),
        "requested_negative_prompt": sanitize_media_text(
            request.negative_prompt,
            max_chars=2_000,
        ),
        "source_image": source_context,
    }
    active_planner = planner or _default_prompt_planner
    try:
        system = build_agent_system_prompt("image", task_addendum=task_addendum)
        raw_text = active_planner(
            system,
            json.dumps(planner_input, ensure_ascii=False, sort_keys=True),
        )
        raw_plan = llm.parse_json_object(str(raw_text))
        plan = _normalize_prompt_plan(
            raw_plan,
            expected_operation=expected_operation,
            requested_ratio=ratio,
        )
        # 不用模型的摘要替换教师原话。真正出站 Prompt 始终把原话和
        # 修改反馈作为硬约束，DS 只在其下追加专业生成方案。
        prompt_parts = [
            "教师原始要求（最高优先级，逐项落实，不得改变主题、主体、动作和明确风格）：\n"
            + (teacher_prompt or "修改当前图片"),
        ]
        if teacher_feedback:
            prompt_parts.append("教师本轮修改反馈（必须落实）：\n" + teacher_feedback)
        prompt_parts.append("图片智能体生成前专业优化方案：\n" + plan["optimized_prompt"])
        if expected_operation == "edit":
            prompt_parts.append(
                "这是对已传入真实原图的局部修改，只改 modify_elements，"
                "preserve_elements 必须保持，不得重画冒充修图。\n"
                f"modify_elements: {json.dumps(plan['modify_elements'], ensure_ascii=False)}\n"
                f"preserve_elements: {json.dumps(plan['preserve_elements'], ensure_ascii=False)}"
            )
        prompt_parts.append(
            "最终硬约束重申：不得用优化方案改写下面的教师原话；"
            "两者冲突时只执行教师原话。\n"
            + (teacher_prompt or "修改当前图片")
            + (("\n" + teacher_feedback) if teacher_feedback else "")
        )
        optimized = "\n\n".join(prompt_parts)
        negative_parts = [fallback_negative, plan.get("negative_prompt") or ""]
        optimized_negative = "、".join(
            dict.fromkeys(part for part in negative_parts if part)
        )
        plan["status"] = "model_planned"
        return optimized, optimized_negative, plan, {
            **audit,
            "fallback_used": False,
            "prompt_planner_model": text_model,
        }
    except Exception as exc:
        return fallback_prompt, fallback_negative, fallback_plan, {
            **audit,
            "fallback_used": True,
            "fallback_reason": type(exc).__name__,
            "prompt_planner_model": text_model,
        }


_PROVIDER_CONTENT_REJECTION_MARKERS = (
    "DataInspectionFailed",
    "inappropriate content",
)
_PROVIDER_AUTH_FAILURE_MARKERS = (
    "（401）",
    "（403）",
    "(401)",
    "(403)",
    "unauthorized",
    "forbidden",
    "invalid api key",
    "invalidapikey",
    "authentication",
    "鉴权",
    "未开通",
    "没有权限",
    "无权限",
)
_PROVIDER_TIMEOUT_MARKERS = (
    "timeout",
    "timed out",
    "超时",
)
_PROVIDER_CONNECTION_MARKERS = (
    "无法连接",
    "connection refused",
    "connection reset",
    "network is unreachable",
)
_PROVIDER_NO_IMAGE_MARKERS = (
    "没有返回图片地址",
    "没有返回图片 url",
    "没有返回图片 url 或 base64",
    "没有返回图片数据",
    "未生成图片",
)


def _is_provider_content_rejection(exc: Exception) -> bool:
    message = str(exc or "")
    return any(marker.casefold() in message.casefold() for marker in _PROVIDER_CONTENT_REJECTION_MARKERS)


def _failure_message_contains(exc: Exception, markers: tuple[str, ...]) -> bool:
    message = str(exc or "").casefold()
    return any(marker.casefold() in message for marker in markers)


def _teacher_safe_image_failure(exc: Exception) -> str:
    if _is_provider_content_rejection(exc):
        retried = "已按同一提示词自动重试一次" in str(exc or "")
        return (
            "图片服务的内容安全层拒绝了生成请求"
            + ("（同一提示词已自动重试一次，仍被拒绝）" if retried else "")
            + "，没有返回任何图片文件。这不是系统对成图的语义或审美复审；"
            "本轮没有可展示的图片，也没有新增版本。"
        )
    if _failure_message_contains(exc, _PROVIDER_AUTH_FAILURE_MARKERS):
        return (
            "图片服务的账号鉴权或模型权限这次没有通过，"
            "因此没有返回图片文件。本轮没有新增版本。"
        )
    if _failure_message_contains(exc, _PROVIDER_TIMEOUT_MARKERS):
        return (
            "图片服务这次超时，没有返回图片文件。"
            "本轮没有新增版本，可以稍后重试。"
        )
    if _failure_message_contains(exc, _PROVIDER_CONNECTION_MARKERS):
        return (
            "图片服务这次暂时无法连接，没有返回图片文件。"
            "本轮没有新增版本，可以稍后重试。"
        )
    if _failure_message_contains(exc, _PROVIDER_NO_IMAGE_MARKERS):
        return (
            "图片服务这次完成了请求，但没有返回可下载的图片文件。"
            "本轮没有新增版本。"
        )
    message = str(exc or "").strip()
    if "媒体服务拒绝了请求" in message or "request_id" in message or message.startswith("{"):
        return (
            "图片服务这次没有成功完成请求，"
            "且没有返回图片文件。这不表示教师的画面要求不合适；"
            "本轮没有新增版本。"
        )
    return f"本轮没有生成图片文件。{message}" if message else "本轮没有生成图片文件。"


def _decode_generated_image(data: bytes) -> tuple[str, int, int]:
    """只验证有没有真实可用的图片文件，不评价画面内容。"""

    suffix, _, _ = image_format(data)
    if not data:
        raise MediaGenerationError("图片服务没有返回图片数据。")
    try:
        with Image.open(BytesIO(data)) as opened:
            opened.verify()
        with Image.open(BytesIO(data)) as decoded:
            decoded.load()
            width, height = int(decoded.width), int(decoded.height)
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise MediaGenerationError("图片服务返回的文件无法完整解码。") from exc
    if width <= 0 or height <= 0:
        raise MediaGenerationError("图片服务返回的图片没有有效尺寸。")
    return suffix, width, height


def generate_image(
    request: ImageGenerationRequest,
    *,
    config: QwenImageConfig | None = None,
    transport: MediaTransport | None = None,
    describe_image: Callable[[Path], str] | None = None,
    openmaic: OpenMAICConfig | None = None,
    prompt_planner: PromptPlanner | None = None,
    use_prompt_planner: bool | None = None,
) -> ImageGenerationResult:
    version = (request.current_version.version if request.current_version else 0) + 1
    client = transport or UrllibMediaTransport()
    route = "direct-qwen"
    openmaic_error = ""
    reference_image_used = False
    try:
        # Production calls do not inject a transport, so planning is enabled by
        # default. Unit/transport probes can opt in with an explicit planner;
        # this prevents a fake image transport from accidentally calling a real
        # text model while preserving the production contract.
        planning_enabled = (
            transport is None if use_prompt_planner is None else use_prompt_planner
        ) or prompt_planner is not None
        prompt, negative_prompt, prompt_plan, prompt_audit = plan_image_prompt(
            request,
            planner=prompt_planner,
            use_model=planning_enabled,
            describe_image=describe_image,
        )
        safe_style = sanitize_media_text(request.style, max_chars=1000)
        ratio = request.aspect_ratio if request.aspect_ratio in SUPPORTED_RATIOS else "16:9"
        width, height = output_size(ratio)
        maic = openmaic  # 不探测 OpenMAIC，直接调百炼
        image_bytes = b""
        has_reference_image = bool(
            request.current_version is not None and request.current_version.path
        )
        # OpenMAIC 当前通道只接收文字提示；带原图的修改必须直达支持图片输入的
        # Qwen Image 2.0，避免把“重画一张”冒充为“修改当前图片”。
        if (
            maic
            and not has_reference_image
            and openmaic_capability(maic, client, "imageGeneration")
        ):
            try:
                headers = {
                    "Content-Type": "application/json",
                    "x-image-provider": "qwen-image",
                    "x-image-model": config.model if config else DEFAULT_MODEL,
                }
                if maic.api_key:
                    headers["Authorization"] = f"Bearer {maic.api_key}"
                response = client.post_json(
                    f"{maic.base_url}/api/generate/image",
                    headers=headers,
                    payload={
                        "prompt": prompt,
                        "negativePrompt": negative_prompt,
                        "width": width,
                        "height": height,
                        "aspectRatio": ratio,
                        "style": safe_style,
                    },
                    timeout=maic.timeout,
                )
                if response.get("success") is not True:
                    raise MediaGenerationError(str(response.get("error") or "OpenMAIC 图片接口未成功"))
                envelope = response.get("data") if isinstance(response.get("data"), dict) else response
                result = envelope.get("result") if isinstance(envelope, dict) else None
                if not isinstance(result, dict):
                    raise MediaGenerationError("OpenMAIC 图片接口没有返回 result。")
                if result.get("base64"):
                    try:
                        image_bytes = base64.b64decode(str(result["base64"]), validate=True)
                    except (ValueError, binascii.Error) as exc:
                        raise MediaGenerationError("OpenMAIC 返回的图片 base64 无效。") from exc
                elif result.get("url"):
                    image_bytes, _ = client.download(
                        str(result["url"]), timeout=maic.timeout, max_bytes=25 * 1024 * 1024
                    )
                else:
                    raise MediaGenerationError("OpenMAIC 没有返回图片 URL 或 base64。")
                route = "openmaic"
            except MediaGenerationError as exc:
                openmaic_error = str(exc)

        cfg = config
        if not image_bytes:
            cfg = cfg or load_image_config()
            if maic and has_reference_image:
                openmaic_error = "本轮包含参考原图，已直接使用图片编辑接口处理。"
            elif maic and not openmaic_error:
                openmaic_error = "OpenMAIC 健康检查未确认图片能力。"
            route = "direct-qwen-after-openmaic" if maic else "direct-qwen"
            direct_url = f"{cfg.base_url}/api/v1/services/aigc/multimodal-generation/generation"
            direct_headers = {
                "Authorization": f"Bearer {cfg.api_key}",
                "Content-Type": "application/json",
            }
            reference_image = ""
            if has_reference_image:
                if not _supports_image_input(cfg.model):
                    raise MediaGenerationError(
                        "当前配置的图片模型不能直接修改上传图片，请改用 qwen-image-2.0。"
                    )
                reference_image = _inline_image_data_uri(
                    request.current_version.path  # type: ignore[union-attr]
                )
                reference_image_used = True

            def request_direct(active_prompt: str) -> dict[str, Any]:
                content: list[dict[str, str]] = []
                if reference_image:
                    content.append({"image": reference_image})
                content.append({"text": active_prompt})
                return client.post_json(
                    direct_url,
                    headers=direct_headers,
                    payload={
                        "model": cfg.model,
                        "input": {"messages": [{"role": "user", "content": content}]},
                        "parameters": {
                            "n": 1,
                            "negative_prompt": negative_prompt,
                            "prompt_extend": prompt_extend(),
                            "watermark": False,
                            "size": f"{width}*{height}",
                        },
                    },
                    timeout=cfg.timeout,
                )

            # 不在教师不知情的情况下改写提示词、偷偷重画或创建第二个
            # 候选版本。内容安全拒绝允许有限
            # 重试：同一提示词原样重发一次——供应商安全层存在偶发误杀
            # （例："喝水"被拒），一次拒绝不应立即终结本轮；
            # 重试仍被拒则如实报告，绝不换词再试。
            try:
                data = request_direct(prompt)
            except MediaGenerationError as exc:
                if not _is_provider_content_rejection(exc):
                    raise
                try:
                    data = request_direct(prompt)
                except MediaGenerationError as retry_exc:
                    raise MediaGenerationError(
                        f"{retry_exc}；已按同一提示词自动重试一次，仍被拒绝"
                    ) from retry_exc
            choices = (data.get("output") or {}).get("choices") or []
            content = ((choices[0] if choices else {}).get("message") or {}).get("content") or []
            image_url = next(
                (str(item.get("image")) for item in content if isinstance(item, dict) and item.get("image")),
                "",
            )
            if not image_url:
                detail = str(data.get("message") or data.get("code") or "服务没有返回图片地址")
                raise MediaGenerationError(f"Qwen Image 未生成图片：{detail}")
            image_bytes, _ = client.download(image_url, timeout=cfg.timeout, max_bytes=25 * 1024 * 1024)
        suffix, actual_width, actual_height = _decode_generated_image(image_bytes)
        target = next_version_path(request.output_dir, "teaching-image", version, f".{suffix}")
        atomic_write(target, image_bytes)
        # Product decision: prompt/source constraints are enforced before
        # generation; a returned image is accepted through deterministic file
        # checks only.  Calling another vision/DS pass here adds cost and can
        # reject a usable teacher-visible version on a subjective judgement.
        # ``_decode_generated_image`` above already decoded the complete real
        # bytes and read size;
        # provider rejection, missing URL, failed download and damaged bytes
        # still fail before this point.  There is no semantic/visual review
        # callback on this path.
        file_validation = {
            "status": "passed",
            "exists": target.is_file(),
            "non_empty": target.is_file() and target.stat().st_size > 0,
            "decoded": True,
            "width_px": actual_width,
            "height_px": actual_height,
        }
        return ImageGenerationResult(
            status="ready",
            path=target,
            provider="qwen-image",
            model=cfg.model if cfg else DEFAULT_MODEL,
            prompt=prompt,
            message=(
                "教学图片已通过 OpenMAIC 后端真实生成，文件可读且尺寸有效。"
                if route == "openmaic"
                else "教学图片已由 Qwen Image 真实生成，文件可读且尺寸有效。"
            ),
            version=version,
            width=actual_width,
            height=actual_height,
            metadata={
                "teacher_prompt": sanitize_media_text(request.prompt, max_chars=12_000),
                "optimized_prompt": prompt,
                "prompt_plan": prompt_plan,
                "role_prompt_version": prompt_audit.get("role_prompt_version", ""),
                "catalog_digest": prompt_audit.get("catalog_digest", ""),
                "prompt_planner_model": prompt_audit.get("prompt_planner_model", ""),
                "fallback_used": bool(prompt_audit.get("fallback_used")),
                **(
                    {"fallback_reason": prompt_audit.get("fallback_reason")}
                    if prompt_audit.get("fallback_reason")
                    else {}
                ),
                "aspect_ratio": ratio,
                "revision_mode": (
                    "image-edit"
                    if reference_image_used
                    else (
                        "semantic-regeneration"
                        if request.current_version
                        else "new-generation"
                    )
                ),
                "input_mode": "image-and-text" if reference_image_used else "text",
                "provider_route": route,
                "file_validation": file_validation,
                "semantic_review": "not_run_by_product_policy",
                **({"openmaic_fallback_reason": openmaic_error} if openmaic_error else {}),
            },
        )
    except MediaGenerationError as exc:
        return ImageGenerationResult(
            status="needs_setup",
            path=None,
            provider="qwen-image",
            model=config.model if config else DEFAULT_MODEL,
            prompt=locals().get(
                "prompt",
                sanitize_media_text(request.prompt, max_chars=12_000),
            ),
            message=_teacher_safe_image_failure(exc),
            version=version,
        )


def build_agent_system_prompt(role: str, *, task_addendum: str = "", **_: object) -> str:
    """系统提示词只有本任务的部分，不加对话调度的角色前言。"""
    return task_addendum


def role_prompt_metadata(role: str, **_: object) -> dict:
    """角色提示词的版本和摘要：这里不记，返回空。"""
    return {}
