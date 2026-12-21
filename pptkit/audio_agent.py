# 不探测 OpenMAIC，直接调百炼；不用 macOS say 本机语音降级（服务器没有；在 Mac 上测试会掩盖失败）；
# 请求可带朗读指令 instructions，只发给 Instruct 系列模型。
"""Independent audio agent with Qwen TTS and an honest local fallback."""

from __future__ import annotations

import base64
import binascii
import html
import io
import json
import re
import shutil
import subprocess
import wave
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping
from urllib.parse import urlsplit

from pptkit import llm
from pptkit.audio_lifecycle import extract_explicit_audio_text
from pptkit.audio_requirements import validate_listening_plan_requirements
from pptkit.media_common import (
    MediaGenerationError,
    MediaTransport,
    OpenMAICConfig,
    UrllibMediaTransport,
    atomic_write,
    audio_format,
    configuration_values,
    first_value,
    load_openmaic_config,
    next_version_path,
    openmaic_capability,
    sanitize_media_text,
    serialize_context,
)
from pptkit.wav_integrity import WavIntegrityError, finalize_streaming_wav


DEFAULT_BASE_URL = "https://dashscope.aliyuncs.com/api/v1"
DEFAULT_MODEL = "qwen3-tts-flash"
DEFAULT_VOICE = "Cherry"
FEMALE_VOICE = "Serena"

# 云端只认这份音色白名单（逐一试过）。听力计划的
# 角色音色由模型现场生成，教师也会直接说"男声""温柔女声"；名单外的字符串
# 会被云端 400 拒收（Invalid voice），而服务器容器里没有本机语音兜底，
# 一个怪音色就会让整包失败。所有音色入口先归一再上云。
_SUPPORTED_VOICES = {
    "cherry": "Cherry",
    "ethan": "Ethan",
    "serena": "Serena",
    "chelsie": "Chelsie",
    "dylan": "Dylan",
}
_FEMALE_VOICE_HINT = re.compile(r"女|female|girl|woman|阿姨|奶奶|妈|姐", re.I)
_MALE_VOICE_HINT = re.compile(r"男|male|boy|man|叔|爷|先生|爸", re.I)
_QWEN_RESULT_HOST_SUFFIX = ".aliyuncs.com"


def supports_instructions(model: str) -> bool:
    """qwen3-tts-instruct-flash 这类 Instruct 模型才认 input.instructions（见百炼文档）。"""
    return "instruct" in str(model or "").casefold()


def secure_qwen_result_url(value: Any) -> str:
    """Upgrade only trusted Alibaba result URLs to HTTPS.

    DashScope currently returns a signed ``http`` OSS URL for Qwen TTS even
    though the same object is available over TLS.  Keep the signed path and
    query intact, and do not rewrite arbitrary third-party URLs.
    """

    url = str(value or "").strip()
    parsed = urlsplit(url)
    hostname = (parsed.hostname or "").casefold()
    if (
        parsed.scheme.casefold() == "http"
        and hostname.endswith(_QWEN_RESULT_HOST_SUFFIX)
    ):
        return parsed._replace(scheme="https").geturl()
    return url


def normalize_voice(value: Any, *, fallback: str = DEFAULT_VOICE) -> str:
    """把任意音色描述归一到云端真实支持的音色。

    白名单内（不分大小写）原样放行；名单外按性别提示归到女声/男声；
    什么都认不出时用 fallback。女声判定在前——"woman"里也含"man"。
    """

    text = str(value or "").strip()
    if not text:
        return fallback
    canonical = _SUPPORTED_VOICES.get(text.casefold())
    if canonical:
        return canonical
    if _FEMALE_VOICE_HINT.search(text):
        return FEMALE_VOICE
    if _MALE_VOICE_HINT.search(text):
        return MALE_VOICE
    return fallback
MALE_VOICE = "Ethan"
MAX_TTS_CHARS = 3500
@dataclass(frozen=True)
class QwenTTSConfig:
    api_key: str
    model: str = DEFAULT_MODEL
    base_url: str = DEFAULT_BASE_URL
    timeout: float = 120.0


@dataclass(frozen=True)
class AudioVersion:
    path: str | Path | None = None
    script: str = ""
    voice: str = DEFAULT_VOICE
    speed: float = 1.0
    version: int = 0


@dataclass(frozen=True)
class AudioGenerationRequest:
    prompt: str
    output_dir: str | Path
    materials: Any = None
    recent_history: Any = None
    hard_requirements: Any = None
    current_version: AudioVersion | None = None
    feedback: str = ""
    voice: str = ""
    speed: float | None = None
    exact_text: bool = False
    inter_chunk_silence_ms: int = 0
    # 朗读指令：怎么读，如“语速稍慢、句间停顿”。只有 Instruct 系列模型收，其他模型不发。
    instructions: str = ""


@dataclass(frozen=True)
class AudioGenerationResult:
    status: str
    audio_path: Path | None
    script_path: Path | None
    provider: str
    model: str
    script: str
    message: str
    version: int
    voice: str
    speed: float
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ListeningPackageResult:
    status: str
    zip_path: Path | None
    script_path: Path | None
    questions_path: Path | None
    answer_key_path: Path | None
    manifest_path: Path | None
    player_path: Path | None
    clips: tuple[Path, ...]
    message: str
    metadata: dict[str, Any] = field(default_factory=dict)


ListeningPlanBuilder = Callable[[AudioGenerationRequest], dict[str, Any]]
ClipSynthesizer = Callable[[str, str, Path, int], Path]
ClipReuser = Callable[[str, str, float, Path, int], Path | None]


def direct_reading_payload(text: str) -> str:
    """Return the verbatim payload of an explicit “read this text” command.

    The supervisor has already decided whether this turn may create an audio
    work.  This helper only separates the command envelope from the quoted
    payload; it does not grant write permission or reinterpret the payload.
    """

    payload = extract_explicit_audio_text(text)
    if not payload:
        return ""
    return sanitize_media_text(
        payload,
        max_chars=MAX_TTS_CHARS * 12,
    )


def load_tts_config(
    env_path: str | Path | None = None,
    *,
    environ: Mapping[str, str] | None = None,
) -> QwenTTSConfig:
    values = configuration_values(env_path, environ=environ)
    api_key = first_value(
        values,
        "TTS_QWEN_API_KEY",
        "QWEN_TTS_API_KEY",
        "QWEN_API_KEY",
        "DASHSCOPE_API_KEY",
    )
    if not api_key:
        raise MediaGenerationError(
            "音频智能体尚未配置 Qwen TTS。请设置 DASHSCOPE_API_KEY 或 QWEN_TTS_API_KEY。"
        )
    timeout_raw = first_value(values, "QWEN_TTS_TIMEOUT", "MEDIA_TIMEOUT")
    try:
        timeout = float(timeout_raw) if timeout_raw else 120.0
    except ValueError:
        timeout = 120.0
    return QwenTTSConfig(
        api_key=api_key,
        model=first_value(values, "QWEN_TTS_MODEL", "TTS_QWEN_MODEL") or DEFAULT_MODEL,
        base_url=(
            first_value(values, "QWEN_TTS_BASE_URL", "DASHSCOPE_TTS_BASE_URL") or DEFAULT_BASE_URL
        ).rstrip("/"),
        timeout=timeout,
    )


def tts_config_status(
    env_path: str | Path | None = None,
    *,
    environ: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    try:
        config = load_tts_config(env_path, environ=environ)
    except MediaGenerationError as exc:
        return {
            "configured": False,
            "provider": "qwen-tts",
            "local_fallback": bool(shutil.which("say")),
            "message": str(exc),
        }
    return {
        "configured": True,
        "provider": "qwen-tts",
        "model": config.model,
        "endpoint": config.base_url.split("://", 1)[-1].split("/", 1)[0],
        "local_fallback": bool(shutil.which("say")),
    }


def _default_script_builder(request: AudioGenerationRequest) -> str:
    if request.exact_text:
        script = sanitize_media_text(request.prompt, max_chars=MAX_TTS_CHARS * 12)
        if not script:
            raise MediaGenerationError("精确朗读模式下，请提供需要朗读的文字。")
        return script

    current_script = (
        sanitize_media_text(
            request.current_version.script,
            max_chars=MAX_TTS_CHARS * 12,
        )
        if request.current_version
        else ""
    )
    if request.current_version and not current_script:
        raise MediaGenerationError("当前音频没有配套脚本，无法在不误改内容的前提下继续修改。")
    material_context = request.materials
    context_history: Any = None
    exact_payload = ""
    if isinstance(material_context, Mapping):
        material_context = dict(material_context)
        context_history = material_context.pop("__recent_conversation__", None)
        exact_payload = sanitize_media_text(
            material_context.pop("__exact_audio_payload__", None),
            max_chars=MAX_TTS_CHARS * 12,
        )
    if exact_payload:
        return exact_payload
    material_text = serialize_context(material_context, max_chars=16_000)
    recent_dialogue: list[dict[str, str]] = []
    for item in list(request.recent_history or context_history or [])[-12:]:
        if not isinstance(item, Mapping):
            continue
        role = str(item.get("role") or "").casefold()
        content = sanitize_media_text(item.get("content"), max_chars=8_000)
        if role in {"user", "assistant"} and content:
            recent_dialogue.append({"role": role, "content": content})
    dialogue_text = serialize_context(recent_dialogue, max_chars=32_000)
    teacher_prompt = sanitize_media_text(request.prompt, max_chars=12_000)
    teacher_feedback = sanitize_media_text(request.feedback, max_chars=12_000)
    prompt = f"""请为国际中文教师生成本轮可直接合成语音的最终脚本。

当前命令（只代表教师这一轮要求做什么）：{teacher_prompt}
近期会话（用于找回前文已经给出或确认的朗读正文）：{dialogue_text or '没有近期会话'}
本轮材料（教材、附件和已确认事实）：{material_text or '未提供'}
当前版本脚本：{current_script or '没有当前版本'}
教师反馈：{teacher_feedback or '没有额外反馈'}

要求：
1. 严格区分“当前命令”和“近期会话中的朗读正文”。“生成吧、就这样、不用修改”
   只表示确认执行，必须从近期会话找回已经给出或确认的正文，不能把短命令当正文。
2. 教师直接提供或粘贴的文字优先级最高。不得用“你好，欢迎来到中文课堂”等
   通用示例替换教师给出的内容，也不得补写与原文无关的新内容。
3. 有当前版本时只修改教师点名的内容，未点名内容保持不变。
4. 只保留真正需要被朗读的内容；不要朗读标题说明、角色标签、括号内舞台提示或答案解析。
5. 国际中文听力材料使用自然、准确、适合学习者的中文。
6. 只输出 JSON：{{"script":"最终朗读文本"}}。
"""
    messages = [
        {
            "role": "system",
            "content": build_agent_system_prompt(
                "audio",
                task_addendum=(
                    "本调用编辑最终可朗读脚本，只输出可解析 JSON，不讲述"
                    "内部思考过程。"
                ),
            ),
        },
        {"role": "user", "content": prompt},
    ]
    try:
        raw = llm.chat_completion(
            messages,
            temperature=0.1,
            max_tokens=5000,
            json_mode=True,
        )
        script = str(llm.parse_json_object(raw).get("script") or "").strip()
    except Exception as exc:
        raise MediaGenerationError(
            "文本模型本轮未能生成可靠音频脚本，系统没有合成不确定内容。"
        ) from exc
    if not script:
        raise MediaGenerationError("音频脚本模型没有返回可朗读文字。")
    return script


def _speed_for_request(request: AudioGenerationRequest) -> float:
    if request.speed is not None:
        return min(2.0, max(0.5, float(request.speed)))
    speed = request.current_version.speed if request.current_version else 1.0
    direction = f"{request.prompt} {request.feedback}"
    if any(word in direction for word in ("更慢", "慢一点", "放慢")):
        speed *= 0.85
    elif "慢速" in direction:
        speed = min(speed, 0.85)
    if any(word in direction for word in ("更快", "快一点", "加快")):
        speed *= 1.15
    elif "快速" in direction:
        speed = max(speed, 1.15)
    return round(min(2.0, max(0.5, speed)), 2)


def _voice_for_request(request: AudioGenerationRequest) -> str:
    explicit = sanitize_media_text(request.voice, max_chars=80)
    if explicit:
        # 教师或上游可能给"男声"这类描述而非真实音色名，先归一再上云。
        return normalize_voice(explicit)
    if request.current_version:
        current = sanitize_media_text(
            request.current_version.voice,
            max_chars=80,
        )
        if current:
            return normalize_voice(current)
    direction = f"{request.prompt} {request.feedback}"
    if re.search(r"(?:女生|女声|女性)(?:朗读|配音|音色)?", direction):
        return FEMALE_VOICE
    if re.search(r"(?:男生|男声|男性)(?:朗读|配音|音色)?", direction):
        return MALE_VOICE
    return DEFAULT_VOICE


def _validate_listening_plan(raw: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise MediaGenerationError("听力包规划必须是 JSON 对象。")
    forbidden = re.compile(r"(?:https?://|<script|javascript:|fetch\()", re.IGNORECASE)

    def clean(value: Any, label: str, limit: int = 500) -> str:
        text = str(value or "").strip()
        if not text:
            raise MediaGenerationError(f"听力包缺少{label}。")
        if len(text) > limit or forbidden.search(text):
            raise MediaGenerationError(f"听力包的{label}包含过长或不安全内容。")
        return text

    roles_raw = raw.get("roles")
    if not isinstance(roles_raw, list) or not 2 <= len(roles_raw) <= 4:
        raise MediaGenerationError("多角色听力包必须有 2 到 4 个角色。")
    roles: list[dict[str, str]] = []
    role_names: set[str] = set()
    for index, role in enumerate(roles_raw):
        if not isinstance(role, dict):
            raise MediaGenerationError("角色定义格式不正确。")
        name = clean(role.get("name"), "角色名", 24)
        if name in role_names:
            raise MediaGenerationError("听力包角色名不能重复。")
        role_names.add(name)
        roles.append({
            "name": name,
            # 模型现场编的音色（如"温柔女声"）必须归一到白名单；两个角色的
            # 兜底值按奇偶错开，保证多角色仍然听得出是不同的声音。
            "voice": normalize_voice(
                clean(
                    role.get("voice") or ("Cherry" if index % 2 == 0 else "Ethan"),
                    "角色音色",
                    40,
                ),
                fallback=("Cherry" if index % 2 == 0 else "Ethan"),
            ),
        })

    turns_raw = raw.get("turns")
    if not isinstance(turns_raw, list) or not 2 <= len(turns_raw) <= 30:
        raise MediaGenerationError("听力对话必须有 2 到 30 轮。")
    turns: list[dict[str, str]] = []
    used_roles: set[str] = set()
    for turn in turns_raw:
        if not isinstance(turn, dict):
            raise MediaGenerationError("听力对话轮次格式不正确。")
        role = clean(turn.get("role"), "轮次角色", 24)
        if role not in role_names:
            raise MediaGenerationError(f"听力轮次引用了不存在的角色“{role}”。")
        used_roles.add(role)
        turns.append({"role": role, "text": clean(turn.get("text"), "朗读文本", 600)})
    if used_roles != role_names:
        raise MediaGenerationError("每个角色都必须至少说一句话。")

    questions_raw = raw.get("questions")
    if not isinstance(questions_raw, list) or not 0 <= len(questions_raw) <= 12:
        raise MediaGenerationError("听力练习包必须包含 0 到 12 道题。")
    questions: list[dict[str, str]] = []
    for index, item in enumerate(questions_raw, start=1):
        if not isinstance(item, dict):
            raise MediaGenerationError("听力题目格式不正确。")
        questions.append({
            "id": clean(item.get("id") or str(index), "题号", 20),
            "question": clean(item.get("question"), "题目", 300),
            "answer": clean(item.get("answer"), "答案", 300),
        })
    return {
        "schema_version": 1,
        "title": clean(raw.get("title") or "国际中文听力练习", "标题", 80),
        "level": clean(raw.get("level") or "初级", "等级", 30),
        "roles": roles,
        "turns": turns,
        "questions": questions,
        "teacher_note": clean(raw.get("teacher_note") or "播放两遍；第一遍听大意，第二遍完成题目。", "教师说明", 500),
    }


def _default_listening_plan_builder(request: AudioGenerationRequest) -> dict[str, Any]:
    materials = serialize_context(request.materials, max_chars=16_000)
    recent_history = serialize_context(
        list(request.recent_history or [])[-12:],
        max_chars=24_000,
    )
    hard_requirements = serialize_context(
        request.hard_requirements,
        max_chars=8_000,
    )
    teacher_prompt = sanitize_media_text(request.prompt, max_chars=12_000)
    prompt = f"""为国际中文教师规划一份多角色听力练习包。
教师本轮原话：{teacher_prompt}
近期会话原文：{recent_history or '没有近期会话'}
必须逐项满足的硬规格：{hard_requirements or '没有额外硬规格'}
本轮材料：{materials or '未提供'}

只输出 JSON：
{{"title":"...","level":"...","roles":[{{"name":"顾客","voice":"Cherry"}},{{"name":"服务员","voice":"Ethan"}}],"turns":[{{"role":"顾客","text":"..."}}],"questions":[{{"id":"1","question":"...","answer":"..."}}],"teacher_note":"..."}}
要求：2到4个角色，每个角色至少一句；硬规格中的角色数、话轮数和题数必须精确满足；
不同角色必须使用不同音色；语言自然准确并符合教师指定等级；题目答案只能依据音频文本；
角色标签和答案不得写进朗读文本；不要输出代码、URL 或 Markdown。"""
    if request.current_version or "current_listening_package" in materials:
        prompt += "\n这是修订轮：只修改教师本轮点名的内容，未点名的角色、台词、题目和答案保持不变。"
    messages = [
        {
            "role": "system",
            "content": build_agent_system_prompt(
                "audio",
                task_addendum="本调用规划多角色听力材料，只输出可解析 JSON。",
            ),
        },
        {"role": "user", "content": prompt},
    ]
    try:
        raw = llm.chat_completion(messages, temperature=0.1, max_tokens=7000, json_mode=True)
    except llm.LLMError as exc:
        raise MediaGenerationError(
            "文本模型本轮没有完成听力练习包规划，系统没有生成不确定内容。"
        ) from exc
    return _validate_listening_plan(llm.parse_json_object(raw))


def generate_listening_package(
    request: AudioGenerationRequest,
    *,
    plan_builder: ListeningPlanBuilder | None = None,
    clip_synthesizer: ClipSynthesizer | None = None,
    clip_reuser: ClipReuser | None = None,
    config: QwenTTSConfig | None = None,
    transport: MediaTransport | None = None,
    openmaic: OpenMAICConfig | None = None,
) -> ListeningPackageResult:
    """Create a versionable offline package with role clips, tasks and answers."""

    output_dir = Path(request.output_dir)
    package_dir = output_dir / "listening-package"
    clips_dir = package_dir / "audio"
    if package_dir.exists():
        shutil.rmtree(package_dir)
    clips_dir.mkdir(parents=True, exist_ok=True)
    try:
        plan = _validate_listening_plan((plan_builder or _default_listening_plan_builder)(request))
        validate_listening_plan_requirements(plan, request.hard_requirements)
    except Exception as exc:
        return ListeningPackageResult(
            "needs_setup", None, None, None, None, None, None, (),
            f"本轮没有生成听力包。脚本规划未通过校验：{exc}",
        )

    role_voice = {item["name"]: item["voice"] for item in plan["roles"]}
    clips: list[Path] = []
    providers: list[str] = []
    reused_clip_count = 0
    try:
        for index, turn in enumerate(plan["turns"], start=1):
            voice = role_voice[turn["role"]]
            try:
                reusable_path = (
                    clip_reuser(
                        turn["text"],
                        voice,
                        float(request.speed or 1.0),
                        clips_dir,
                        index,
                    )
                    if clip_reuser
                    else None
                )
            except Exception:
                # A stale/corrupt cache is never a reason to fail synthesis;
                # regenerate only that clip through the normal provider chain.
                reusable_path = None
            reused = Path(reusable_path) if reusable_path else None
            if reused is not None:
                if not reused.is_file():
                    raise MediaGenerationError(
                        f"第 {index} 段复用音频没有写入文件。"
                    )
                audio_format(reused.read_bytes())
                clip = reused
                provider = "reused"
                reused_clip_count += 1
            elif clip_synthesizer:
                clip = Path(clip_synthesizer(turn["text"], voice, clips_dir, index))
                if not clip.is_file():
                    raise MediaGenerationError(f"第 {index} 段音频没有写入文件。")
                audio_format(clip.read_bytes())
                provider = "injected"
            else:
                result = generate_audio(
                    AudioGenerationRequest(
                        prompt=turn["text"], output_dir=clips_dir,
                        voice=voice, speed=request.speed, exact_text=True,
                    ),
                    config=config, transport=transport, openmaic=openmaic,
                )
                if result.status != "ready" or not result.audio_path:
                    raise MediaGenerationError(result.message)
                suffix = result.audio_path.suffix.casefold()
                clip = clips_dir / f"{index:02d}-{turn['role']}{suffix}"
                shutil.move(str(result.audio_path), clip)
                if result.script_path and result.script_path.exists():
                    result.script_path.unlink()
                provider = result.provider
            clips.append(clip)
            providers.append(provider)
    except Exception as exc:
        return ListeningPackageResult(
            "needs_setup", None, None, None, None, None, None, tuple(clips),
            f"本轮没有完成听力包音频：{exc}", {"plan": plan},
        )

    script_path = package_dir / "分角色脚本.md"
    questions_path = package_dir / "学生题目.md"
    answer_path = package_dir / "教师答案.md"
    manifest_path = package_dir / "package.json"
    player_path = package_dir / "离线播放器.html"
    script_lines = [f"# {plan['title']}", "", f"等级：{plan['level']}", ""]
    for index, turn in enumerate(plan["turns"], start=1):
        script_lines.append(f"{index}. **{turn['role']}**：{turn['text']}")
    script_lines.extend(["", "## 教师说明", "", plan["teacher_note"]])
    script_path.write_text("\n".join(script_lines) + "\n", encoding="utf-8")
    questions_path.write_text(
        f"# {plan['title']} · 学生题目\n\n" + "\n\n".join(
            f"{item['id']}. {item['question']}" for item in plan["questions"]
        ) + "\n", encoding="utf-8",
    )
    answer_path.write_text(
        f"# {plan['title']} · 教师答案\n\n" + "\n\n".join(
            f"{item['id']}. {item['answer']}" for item in plan["questions"]
        ) + "\n", encoding="utf-8",
    )
    manifest = {
        **plan,
        "clips": [
            {"index": index, "role": turn["role"], "voice": role_voice[turn["role"]], "file": f"audio/{clip.name}", "provider": provider}
            for index, (turn, clip, provider) in enumerate(zip(plan["turns"], clips, providers), start=1)
        ],
        "quality": {
            "script_answer_alignment": "validated",
            "audio_format": "validated",
            "asr_backcheck": "not_configured",
        },
    }
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    rows = "".join(
        f'<li><strong>{index}. {html.escape(turn["role"])}</strong><span>{html.escape(turn["text"])}</span><audio controls preload="metadata" src="audio/{html.escape(clip.name, quote=True)}"></audio></li>'
        for index, (turn, clip) in enumerate(zip(plan["turns"], clips), start=1)
    )
    player_path.write_text(
        f'''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>{html.escape(plan["title"])}</title><style>body{{max-width:820px;margin:32px auto;font-family:"PingFang SC",sans-serif;color:#20211f}}li{{display:grid;grid-template-columns:120px 1fr;gap:8px 16px;padding:14px 0;border-bottom:1px solid #ddd}}audio{{grid-column:1/-1;width:100%;height:36px}}span{{line-height:1.65}}</style></head><body><h1>{html.escape(plan["title"])}</h1><ol>{rows}</ol></body></html>''',
        encoding="utf-8",
    )
    zip_path = output_dir / "听力练习包.zip"
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(package_dir.rglob("*")):
            if path.is_file():
                archive.write(path, path.relative_to(package_dir))
    distinct_voices = len(set(role_voice.values())) == len(role_voice)
    return ListeningPackageResult(
        "ready", zip_path, script_path, questions_path, answer_path, manifest_path,
        player_path, tuple(clips), "多角色听力练习包已生成，包含分角色音频、学生题目、教师答案和离线播放器。",
        {
            "role_count": len(plan["roles"]), "turn_count": len(plan["turns"]),
            "question_count": len(plan["questions"]), "voices": role_voice,
            "distinct_voice_assignments": distinct_voices,
            "providers": providers, "asr_backcheck": "not_configured",
            "reused_clip_count": reused_clip_count,
            "synthesized_clip_count": len(clips) - reused_clip_count,
        },
    )


_CLOSERS = "”’」』）)》〉】\"'"
_SPEAKABLE = re.compile(r"[\u3400-\u9fffA-Za-z0-9]")


def _split_script(text: str, limit: int = MAX_TTS_CHARS) -> list[str]:
    stripped = text.strip()
    if len(stripped) <= limit:
        return [stripped]
    chunks: list[str] = []
    remaining = stripped
    while remaining:
        if len(remaining) <= limit:
            chunks.append(remaining)
            break
        split_at = max(remaining.rfind(mark, 0, limit + 1) for mark in ("。", "！", "？", "；", "\n"))
        if split_at < limit // 2:
            split_at = limit
        else:
            split_at += 1
            while split_at < len(remaining) and remaining[split_at] in _CLOSERS:   # 句末的后引号、后括号跟着这一句
                split_at += 1
        chunks.append(remaining[:split_at].strip())
        remaining = remaining[split_at:].strip()
    return [chunk for chunk in chunks if chunk]


def _tts_chunks(
    text: str,
    *,
    exact_text: bool,
    limit: int = MAX_TTS_CHARS,
) -> list[str]:
    """Split exact reading requests at sentence boundaries.

    Qwen TTS may silently add a high-frequency function word when several
    questions are synthesized as one long chunk.  Keeping each complete
    sentence as its own request gives the provider less room to paraphrase,
    while the saved script remains byte-for-byte identical to the teacher's
    payload.
    """

    if not exact_text:
        return _split_script(text, limit)
    # 课文里的对话“……吗？”在问号处断句，后引号“””会自己成一段，
    # 百炼对只有标点的一段回 400（invalid text），整段朗读全失败。句末的后引号、后括号要跟着前一句走；
    # 万一还剩只有标点的一段，并进前一段，不单独送去读。
    sentences = [
        match.group(0).strip()
        for match in re.finditer(r".+?(?:[。！？!?；;\n]+[" + _CLOSERS + r"]*|$)", text, re.DOTALL)
        if match.group(0).strip()
    ]
    chunks: list[str] = []
    for sentence in sentences:
        for chunk in _split_script(sentence, limit):
            if chunks and not _SPEAKABLE.search(chunk):
                chunks[-1] += chunk
            else:
                chunks.append(chunk)
    return [chunk for chunk in chunks if _SPEAKABLE.search(chunk)]


def _merge_wav(parts: list[bytes], *, silence_ms: int = 0) -> bytes:
    output = io.BytesIO()
    expected: tuple[int, int, int] | None = None
    frames: list[bytes] = []
    for data in parts:
        try:
            closed = finalize_streaming_wav(data)
            with wave.open(io.BytesIO(closed), "rb") as source:
                params = (source.getnchannels(), source.getsampwidth(), source.getframerate())
                if expected is None:
                    expected = params
                elif params != expected:
                    raise MediaGenerationError("分段语音的音频参数不一致，无法安全合并。")
                frame_data = source.readframes(source.getnframes())
                expected_bytes = (
                    source.getnframes() * source.getnchannels() * source.getsampwidth()
                )
                if len(frame_data) != expected_bytes:
                    raise MediaGenerationError("分段 WAV 的实际采样字节不完整，无法安全合并。")
                frames.append(frame_data)
        except (WavIntegrityError, wave.Error, EOFError) as exc:
            raise MediaGenerationError(f"分段 WAV 不完整，无法安全合并：{exc}") from exc
    if expected is None:
        raise MediaGenerationError("语音服务没有返回可合并的音频。")
    with wave.open(output, "wb") as target:
        target.setnchannels(expected[0])
        target.setsampwidth(expected[1])
        target.setframerate(expected[2])
        silence_frames = max(0, round(expected[2] * int(silence_ms) / 1000))
        if expected[1] == 1:
            silence = b"\x80" * silence_frames * expected[0]
        else:
            silence = b"\x00" * (
                silence_frames * expected[0] * expected[1]
            )
        for index, frame_data in enumerate(frames):
            if index and silence:
                target.writeframes(silence)
            target.writeframes(frame_data)
    return output.getvalue()


def _qwen_tts(
    script: str,
    *,
    voice: str,
    speed: float,
    exact_text: bool,
    silence_ms: int,
    config: QwenTTSConfig,
    transport: MediaTransport,
    instructions: str = "",
) -> bytes:
    parts: list[bytes] = []
    rate = max(-500, min(500, round((speed - 1.0) * 500)))
    model = config.model
    body: dict[str, Any] = {"voice": voice, "language_type": "Chinese"}
    if instructions and supports_instructions(model):
        body["instructions"] = instructions
    for chunk in _tts_chunks(script, exact_text=exact_text):
        def post(model: str, body: dict[str, Any]) -> dict[str, Any]:
            return transport.post_json(
                f"{config.base_url}/services/aigc/multimodal-generation/generation",
                headers={"Authorization": f"Bearer {config.api_key}", "Content-Type": "application/json"},
                payload={
                    "model": model,
                    "input": {"text": chunk, **body},
                    "parameters": {"rate": rate},
                },
                timeout=config.timeout,
            )
        try:
            data = post(model, body)
        except MediaGenerationError as exc:
            # 百炼下线过 qwen3-tts-instruct-flash：配置里的模型一旦“不存在”，整套朗读全坏。
            # 这时退回一直在的 qwen3-tts-flash 再读一次（它不认朗读指令，指令去掉）
            if model == DEFAULT_MODEL or "Model not exist" not in str(exc):
                raise
            model = DEFAULT_MODEL
            body = {key: value for key, value in body.items() if key != "instructions"}
            data = post(model, body)
        audio_url = secure_qwen_result_url(
            (((data.get("output") or {}).get("audio") or {}).get("url"))
        )
        if not audio_url:
            detail = str(data.get("message") or data.get("code") or "服务没有返回音频地址")
            raise MediaGenerationError(f"Qwen TTS 未生成音频：{detail}")
        audio_bytes, _ = transport.download(audio_url, timeout=config.timeout, max_bytes=50 * 1024 * 1024)
        if audio_format(audio_bytes) != "wav":
            raise MediaGenerationError("Qwen TTS 本轮没有返回可合并的 WAV 音频。")
        parts.append(audio_bytes)
    return (
        parts[0]
        if len(parts) == 1
        else _merge_wav(parts, silence_ms=silence_ms)
    )


def _openmaic_tts(
    script: str,
    *,
    voice: str,
    speed: float,
    exact_text: bool,
    silence_ms: int,
    model: str,
    version: int,
    config: OpenMAICConfig,
    transport: MediaTransport,
) -> bytes:
    parts: list[bytes] = []
    chunks = _tts_chunks(script, exact_text=exact_text)
    for index, chunk in enumerate(chunks, start=1):
        headers = {"Content-Type": "application/json"}
        if config.api_key:
            headers["Authorization"] = f"Bearer {config.api_key}"
        response = transport.post_json(
            f"{config.base_url}/api/generate/tts",
            headers=headers,
            payload={
                "text": chunk,
                "audioId": f"beike-v{version:03d}-{index}",
                "ttsProviderId": "qwen-tts",
                "ttsModelId": model,
                "ttsVoice": voice,
                "ttsSpeed": speed,
            },
            timeout=config.timeout,
        )
        if response.get("success") is not True:
            raise MediaGenerationError(str(response.get("error") or "OpenMAIC TTS 接口未成功"))
        envelope = response.get("data") if isinstance(response.get("data"), dict) else response
        encoded = str((envelope or {}).get("base64") or "")
        if not encoded:
            raise MediaGenerationError("OpenMAIC TTS 没有返回音频 base64。")
        try:
            audio_bytes = base64.b64decode(encoded, validate=True)
        except (ValueError, binascii.Error) as exc:
            raise MediaGenerationError("OpenMAIC TTS 返回的音频 base64 无效。") from exc
        kind = audio_format(audio_bytes)
        if len(chunks) > 1 and kind != "wav":
            raise MediaGenerationError("OpenMAIC 分段音频不是 WAV，无法安全合并。")
        parts.append(audio_bytes)
    return (
        parts[0]
        if len(parts) == 1
        else _merge_wav(parts, silence_ms=silence_ms)
    )


def _local_say(script: str, path: Path, *, speed: float) -> None:
    raise MediaGenerationError("云端配音没成功；本机语音（macOS say）降级已关掉，如实报失败。")
    say = shutil.which("say")
    if not say:
        raise MediaGenerationError("当前服务器没有可用的本地中文语音引擎。")
    words_per_minute = max(90, min(260, round(175 * speed)))
    try:
        subprocess.run(
            [
                say,
                "-v",
                "Tingting",
                "-r",
                str(words_per_minute),
                "-o",
                str(path),
                "--file-format=WAVE",
                "--data-format=LEI16@22050",
                script,
            ],
            check=True,
            capture_output=True,
            timeout=180,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise MediaGenerationError("本地中文语音引擎本轮也未能完成合成。") from exc
    audio_format(path.read_bytes())


def generate_audio(
    request: AudioGenerationRequest,
    *,
    config: QwenTTSConfig | None = None,
    transport: MediaTransport | None = None,
    script_builder: Callable[[AudioGenerationRequest], str] | None = None,
    local_synthesizer: Callable[[str, Path, float], None] | None = None,
    openmaic: OpenMAICConfig | None = None,
) -> AudioGenerationResult:
    version = (request.current_version.version if request.current_version else 0) + 1
    voice = _voice_for_request(request)
    speed = _speed_for_request(request)
    script = ""
    script_path: Path | None = None
    try:
        script = sanitize_media_text(
            (script_builder or _default_script_builder)(request),
            max_chars=MAX_TTS_CHARS * 12,
        )
        if not script:
            raise MediaGenerationError("没有可合成的朗读文本。")
        script_path = next_version_path(request.output_dir, "audio-script", version, ".txt")
        atomic_write(script_path, script.encode("utf-8"))
    except MediaGenerationError as exc:
        return AudioGenerationResult(
            status="needs_setup",
            audio_path=None,
            script_path=script_path,
            provider="unavailable",
            model=config.model if config else DEFAULT_MODEL,
            script=script,
            message=f"本轮没有生成音频文件。{exc}",
            version=version,
            voice=voice,
            speed=speed,
        )

    qwen_error = ""
    route = "direct-qwen"
    client = transport or UrllibMediaTransport()
    exact_payload = (
        request.materials.get("__exact_audio_payload__")
        if isinstance(request.materials, Mapping)
        else None
    )
    exact_synthesis = bool(request.exact_text or exact_payload)
    instructions = sanitize_media_text(request.instructions, max_chars=600)
    try:
        maic = openmaic  # 不探测 OpenMAIC，直接调百炼
        audio_bytes = b""
        openmaic_error = ""
        if maic and openmaic_capability(maic, client, "tts"):
            try:
                audio_bytes = _openmaic_tts(
                    script,
                    voice=voice,
                    speed=speed,
                    exact_text=exact_synthesis,
                    silence_ms=request.inter_chunk_silence_ms,
                    model=config.model if config else DEFAULT_MODEL,
                    version=version,
                    config=maic,
                    transport=client,
                )
                route = "openmaic"
            except MediaGenerationError as exc:
                openmaic_error = str(exc)
        cfg = config
        if not audio_bytes:
            cfg = cfg or load_tts_config()
            route = "direct-qwen-after-openmaic" if maic else "direct-qwen"
            if maic and not openmaic_error:
                openmaic_error = "OpenMAIC 健康检查未确认 TTS 能力。"
            audio_bytes = _qwen_tts(
                script,
                voice=voice,
                speed=speed,
                exact_text=exact_synthesis,
                silence_ms=request.inter_chunk_silence_ms,
                config=cfg,
                transport=client,
                instructions=instructions,
            )
        kind = audio_format(audio_bytes)
        if kind not in {"wav", "mp3"}:
            raise MediaGenerationError(
                "语音服务返回的格式不是正式交付允许的 MP3/WAV。"
            )
        if kind == "wav":
            try:
                audio_bytes = finalize_streaming_wav(audio_bytes)
            except WavIntegrityError as exc:
                raise MediaGenerationError(
                    f"语音服务返回的 WAV 不完整，本轮没有保存音频：{exc}"
                ) from exc
        audio_path = next_version_path(request.output_dir, "teaching-audio", version, f".{kind}")
        atomic_write(audio_path, audio_bytes)
        return AudioGenerationResult(
            status="ready",
            audio_path=audio_path,
            script_path=script_path,
            provider="openmaic:qwen-tts" if route == "openmaic" else "qwen-tts",
            model=cfg.model if cfg else DEFAULT_MODEL,
            script=script,
            message=(
                "教学音频已通过 OpenMAIC 后端真实生成并完成文件格式校验。语音为 AI 合成。"
                if route == "openmaic"
                else "教学音频已由 Qwen TTS 真实生成并通过文件格式校验。语音为 AI 合成。"
            ),
            version=version,
            voice=voice,
            speed=speed,
            metadata={
                "chunks": len(
                    _tts_chunks(script, exact_text=exact_synthesis)
                ),
                "inter_chunk_silence_ms": request.inter_chunk_silence_ms,
                "ai_generated_voice": True,
                "provider_route": route,
                **({"instructions": instructions}
                   if instructions and cfg and supports_instructions(cfg.model) else {}),
                **({"openmaic_fallback_reason": openmaic_error} if openmaic_error else {}),
            },
        )
    except MediaGenerationError as exc:
        qwen_error = str(exc)

    local_path = next_version_path(request.output_dir, "teaching-audio", version, ".wav")
    try:
        if request.inter_chunk_silence_ms:
            raise MediaGenerationError(
                "云端语音不可用时，本机降级不能可靠插入指定句间静音。"
            )
        if local_synthesizer:
            local_synthesizer(script, local_path, speed)
            local_kind = audio_format(local_path.read_bytes())
        else:
            _local_say(script, local_path, speed=speed)
            local_kind = audio_format(local_path.read_bytes())
        if local_kind != "wav":
            raise MediaGenerationError(
                "本机语音结果未转成正式交付允许的 WAV。"
            )
        return AudioGenerationResult(
            status="ready",
            audio_path=local_path,
            script_path=script_path,
            provider="macos-say",
            model="Tingting",
            script=script,
            message=(
                "Qwen TTS 本轮不可用，已真实降级为本机中文语音并通过文件格式校验。"
                "语音为 AI 合成，音色质量与云端版本不同。"
            ),
            version=version,
            voice="Tingting",
            speed=speed,
            metadata={"fallback_reason": qwen_error, "ai_generated_voice": True},
        )
    except MediaGenerationError as local_exc:
        if local_path.exists():
            local_path.unlink()
        return AudioGenerationResult(
            status="needs_setup",
            audio_path=None,
            script_path=script_path,
            provider="unavailable",
            model=config.model if config else DEFAULT_MODEL,
            script=script,
            message=(
                f"本轮没有生成音频文件。云端语音失败：{qwen_error}；"
                f"本地降级也不可用：{local_exc} 音频脚本已保留。"
            ),
            version=version,
            voice=voice,
            speed=speed,
        )


def build_agent_system_prompt(role: str, *, task_addendum: str = "", **_: object) -> str:
    """系统提示词只有本任务的部分，不加对话调度的角色前言。"""
    return task_addendum
