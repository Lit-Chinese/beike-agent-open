"""Canonical language cues for the staged audio workflow.

The workspace safety gate, unified supervisor, and audio runtime all need to
recognize the same teacher confirmation. Keeping that vocabulary here avoids
three subtly different copies while leaving state transitions in their owning
layers.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any


SYNTHESIZE_DRAFT_RE = re.compile(
    r"生成音频|开始合成|开始录音|"
    r"按(?:这一|这|当前|现在)版(?:脚本)?(?:分角色)?(?:生成|合成|录音)|"
    r"就按(?:这一|这|这个|当前|现在)(?:版)?(?:分角色)?(?:生成|合成|录音)|"
    r"文字(?:稿)?没问题.{0,12}(?:生成|合成|录音)",
)
CONTEXTUAL_SYNTHESIS_RE = re.compile(
    r"^(?=.{1,48}$)(?=.*(?:合适|挺好|很好|满意|可以|确认|需要|没问题))"
    r"(?=.*(?:生成|合成|录音)).*$"
)
SYNTHESIS_DENIAL_RE = re.compile(
    r"不需要|不要|先别|暂时别|别(?:再)?(?:生成|合成|录音)"
)
BARE_CONFIRMATION_RE = re.compile(
    r"^(?:可以|行|好的?|就这样|没问题|确认|确定|嗯+)[。！!，,\s]*$"
)
CONFIRMATION_PROMPT_RE = re.compile(r"需要按这版脚本生成音频吗[？?]")
ACTIVE_DRAFT_STATES = frozenset({"draft_text", "confirmed", "synthesizing"})
_DIRECT_AUDIO_TEXT_PREFIX_RE = re.compile(
    r"(?:朗读|读出|念出)|"
    r"(?:课文|文字|内容|句子|文本).{0,32}"
    r"(?:录成|合成|生成|制作).{0,20}(?:音频|录音)|"
    r"(?:录成|合成|生成|制作).{0,20}"
    r"(?:一句|一段|整段)?(?:单人|慢速)?(?:朗读)?(?:音频|录音)|"
    r"(?:一句|一段|整段).{0,20}(?:朗读|音频|录音)",
    re.IGNORECASE,
)


def extract_explicit_audio_text(value: Any) -> str:
    """Extract text that the teacher explicitly placed after an audio command.

    This only separates a visible command envelope from a verbatim payload. It
    does not decide routing or grant write permission; question and no-write
    handling remain in the intent gate.
    """

    text = str(value or "").strip()
    delimiter = re.search(r"[：:]", text)
    if delimiter is None:
        return ""
    prefix = text[: delimiter.start()].strip()
    payload = text[delimiter.end() :].strip()
    if not payload or not _DIRECT_AUDIO_TEXT_PREFIX_RE.search(prefix):
        return ""
    return payload[:42_000]


def requests_draft_synthesis(value: Any) -> bool:
    """Return whether the teacher explicitly authorized frozen-draft TTS."""

    text = str(value or "").strip()
    if SYNTHESIS_DENIAL_RE.search(text):
        return False
    return bool(
        SYNTHESIZE_DRAFT_RE.search(text)
        or CONTEXTUAL_SYNTHESIS_RE.fullmatch(text)
    )


def is_bare_confirmation(value: Any) -> bool:
    """A context-free acknowledgement is not sufficient TTS authorization."""

    return bool(BARE_CONFIRMATION_RE.fullmatch(str(value or "").strip()))


def latest_audio_draft(
    artifacts: Sequence[Mapping[str, Any]],
    *,
    active_only: bool = False,
) -> dict[str, Any] | None:
    """Return the version-chain tip, never an older apparently active row.

    States belong to a monotonic version chain. Once the newest draft reaches
    a terminal state, an older ``draft_text`` row cannot become current again
    merely because its historical status was never rewritten.
    """

    drafts = [
        dict(item)
        for item in artifacts
        if str(item.get("artifact_type") or "") == "audio_script_draft"
    ]
    if not drafts:
        return None
    latest = max(drafts, key=lambda item: int(item.get("version") or 0))
    if (
        active_only
        and str(latest.get("status") or "") not in ACTIVE_DRAFT_STATES
    ):
        return None
    return latest


def draft_synthesis_protocol_action(
    teacher_text: Any,
    artifacts: Sequence[Mapping[str, Any]],
) -> dict[str, Any] | None:
    """Resolve an explicit confirmation against the latest active draft.

    This is the text equivalent of the audio-card confirmation button: it is
    deterministic only when the command is explicit and a real active draft
    exists. The audio runtime still freezes the id/version/hash transactionally
    before TTS, so this helper grants no authority to rewrite draft content.
    """

    if not requests_draft_synthesis(teacher_text):
        return None
    current = latest_audio_draft(artifacts, active_only=True)
    if current is None:
        return None
    has_existing_audio = any(
        str(item.get("artifact_type") or "") == "audio"
        and str(item.get("status") or "") in {"ready", "accepted"}
        for item in artifacts
    )
    metadata = (
        dict(current.get("metadata") or {})
        if isinstance(current.get("metadata"), Mapping)
        else {}
    )
    return {
        "action": "synthesize_draft",
        "operation": "revise" if has_existing_audio else "create",
        "authorization_source": "audio_draft_state_machine",
        "artifact_id": str(current.get("artifact_id") or ""),
        "version": int(current.get("version") or 0),
        "content_hash": str(metadata.get("script_content_hash") or ""),
    }


__all__ = [
    "BARE_CONFIRMATION_RE",
    "CONFIRMATION_PROMPT_RE",
    "ACTIVE_DRAFT_STATES",
    "SYNTHESIZE_DRAFT_RE",
    "draft_synthesis_protocol_action",
    "extract_explicit_audio_text",
    "is_bare_confirmation",
    "latest_audio_draft",
    "requests_draft_synthesis",
]
