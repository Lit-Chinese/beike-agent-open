"""从教师原话中提取音频成品必须满足的硬规格。

这里不调用模型，也不改写教师原话。系统只做确定性的字段复制和数值归一化，
供音频规划器、TTS 和发布前验收共同读取，避免同一要求在不同环节各猜一次。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from typing import Any, Mapping, Sequence


_NUMBER_TOKEN = r"\d{1,3}|[零一二两三四五六七八九十]{1,3}"
_BARE_AUTHORIZATION_RE = re.compile(
    r"^(?:就这样|按这个|按刚才说的|不用改了|可以了|确认|好的|好|行|"
    r"开始|生成|生成吧|做吧|开始做|现在做)(?:吧|了|，|。|！|\s)*$"
)
_MULTI_ROLE_RE = re.compile(
    r"听力练习包|多角色对话|多角色|分角色|双人|两人|三人|四人|多人|"
    r"(?:对话|会话|情景).{0,10}(?:录音|音频|听力)|"
    r"(?:录音|音频|听力).{0,10}(?:对话|会话|情景)"
)
_SINGLE_ROLE_RE = re.compile(
    r"单人|一个人(?:朗读|配音|录音)|独白|旁白朗读"
)
_REVISION_RE = re.compile(
    r"改|换|加|新增|删|去掉|调整|语速|题|角色|第.{0,4}句|重做|重新"
)
_EXERCISE_PACKAGE_RE = re.compile(
    r"听力(?:理解)?练习(?:包|题)?|听力(?:理解)?测验|练习题|题目和答案|附(?:上|带)?题|附答案|"
    r"没(?:有)?出题|没有题目|缺少题目|补(?:上|充)?题目|出题"
)
_EXERCISE_PACKAGE_REMOVAL_RE = re.compile(
    r"(?:不要|不需要|别)(?:再)?(?:出|加|附|带)?(?:听力)?(?:练习)?(?:题目|题)|"
    r"(?:去掉|删除|删掉)(?:所有|全部|这些|当前)?(?:听力)?(?:练习)?(?:题目|题)|"
    r"(?:不要|不需要|别)(?:再)?(?:做|生成|制作)?(?:听力)?(?:理解)?(?:练习|测验)(?:包|题)?|"
    r"(?:只要|改成|改为)(?:单人)?(?:朗读|独白)"
)
_SPEAKER_PATTERNS = (
    re.compile(
        rf"(?P<count>{_NUMBER_TOKEN})\s*(?:个|名|位)?\s*"
        r"(?:角色|说话人|配音角色)"
    ),
    re.compile(
        rf"(?P<count>{_NUMBER_TOKEN})\s*(?:个|名|位)?人"
        r"(?:的)?(?:对话|会话|录音|音频|听力)"
    ),
)
_QUESTION_RE = re.compile(
    rf"(?P<count>{_NUMBER_TOKEN})\s*(?:道|个)?\s*"
    r"(?:听力)?(?:题目|问题|题)"
)
_QUESTION_PREFIX_RE = re.compile(
    rf"(?:听力)?(?:题目|问题|题)\s*(?:还是|改成|改为|要|设为|保留)?\s*"
    rf"(?P<count>{_NUMBER_TOKEN})\s*(?:道|个)?"
)
_QUESTION_DELTA_RE = re.compile(
    rf"(?:再?加|增加|新增|补充|再来)\s*"
    rf"(?P<count>{_NUMBER_TOKEN})\s*(?:道|个)?\s*(?:听力)?(?:题目|问题|题)"
)
_QUESTION_ABSOLUTE_RE = re.compile(
    rf"(?:改成|改为|一共|总共|共|还是|保留|要)\s*"
    rf"(?P<count>{_NUMBER_TOKEN})\s*(?:道|个)?\s*(?:听力)?(?:题目|问题|题)"
)
_TURN_RE = re.compile(
    rf"(?P<count>{_NUMBER_TOKEN})\s*(?:个)?\s*(?:话轮|轮对话)"
)
_EACH_SAYS_RE = re.compile(
    rf"(?:每人|双方|每个角色|各个角色)?\s*各?说\s*"
    rf"(?P<count>{_NUMBER_TOKEN})\s*句"
)
_AUDIO_FILE_RE = re.compile(
    rf"(?P<count>{_NUMBER_TOKEN})\s*(?:个|份|条)?\s*"
    r"(?:音频文件|录音文件|条录音)"
)
_EXACT_SPEED_RE = re.compile(r"每分钟\s*(?:约)?\s*(\d{2,3})\s*字")
_SPEED_WORDS: tuple[tuple[str, float, tuple[str, ...]], ...] = (
    ("very_slow", 0.6, ("非常慢", "特别慢", "很慢", "最慢", "零起点语速")),
    (
        "slow",
        0.75,
        ("慢一点", "慢点", "慢一些", "放慢", "再慢", "稍慢", "较慢", "慢速"),
    ),
    (
        "fast",
        1.2,
        ("快一点", "快点", "快一些", "加快", "再快", "稍快", "较快", "快速"),
    ),
    (
        "normal",
        1.0,
        ("正常语速", "自然语速", "标准语速", "常速", "正常速度"),
    ),
)


def _small_int(value: str) -> int | None:
    text = str(value or "").strip()
    if not text:
        return None
    if text.isdigit():
        return int(text)
    digits = {
        "零": 0,
        "一": 1,
        "二": 2,
        "两": 2,
        "三": 3,
        "四": 4,
        "五": 5,
        "六": 6,
        "七": 7,
        "八": 8,
        "九": 9,
    }
    if text == "十":
        return 10
    if "十" in text:
        left, right = text.split("十", 1)
        tens = digits.get(left, 1) if left else 1
        ones = digits.get(right, 0) if right else 0
        return tens * 10 + ones
    if len(text) == 1:
        return digits.get(text)
    return None


def speed_from_text(text: Any) -> tuple[str, float] | None:
    """从教师一句原话读取语速；没有明确要求时返回 ``None``。"""

    value = str(text or "")
    match = _EXACT_SPEED_RE.search(value)
    if match:
        rate = int(match.group(1)) / 240.0
        if 0.3 <= rate <= 2.0:
            return ("custom", round(rate, 2))
    for label, rate, words in _SPEED_WORDS:
        if any(word in value for word in words):
            return (label, rate)
    return None


def _last_count(patterns: Sequence[re.Pattern[str]], text: str) -> int | None:
    found: int | None = None
    for pattern in patterns:
        for match in pattern.finditer(text):
            value = _small_int(match.group("count"))
            if value is not None:
                found = value
    return found


def _teacher_texts(
    teacher_text: str,
    history: Sequence[Mapping[str, Any]] | None,
) -> list[str]:
    values: list[str] = []
    for item in list(history or [])[-12:]:
        if not isinstance(item, Mapping):
            continue
        if str(item.get("role") or "").casefold() != "user":
            continue
        content = str(item.get("content") or "").strip()
        if content:
            values.append(content)
    current = str(teacher_text or "").strip()
    if current:
        values.append(current)
    return values


@dataclass(frozen=True, slots=True)
class AudioHardRequirements:
    """音频生成和验收共用的确定性规格。"""

    multi_role: bool = False
    speaker_count: int | None = None
    turn_count: int | None = None
    question_count: int | None = None
    question_count_delta: int = 0
    audio_file_count: int | None = None
    speed_label: str | None = None
    speed_rate: float | None = None
    source_quotes: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            "multi_role": self.multi_role,
            "speaker_count": self.speaker_count,
            "turn_count": self.turn_count,
            "question_count": self.question_count,
            "audio_file_count": self.audio_file_count,
            "speed_label": self.speed_label,
            "speed_rate": self.speed_rate,
            "source_quotes": list(self.source_quotes),
        }

    def with_current_content(
        self,
        content: Mapping[str, Any] | None,
    ) -> "AudioHardRequirements":
        """修订轮没重提的规格，以当前真实作品为默认值。"""

        current = dict(content or {})
        speakers = list(current.get("speakers") or [])
        utterances = list(current.get("utterances") or [])
        questions = list(current.get("questions") or [])
        speed = current.get("speed") if isinstance(current.get("speed"), Mapping) else {}
        return replace(
            self,
            multi_role=self.multi_role or len(speakers) >= 2,
            speaker_count=(
                self.speaker_count
                if self.speaker_count is not None
                else len(speakers) or None
            ),
            turn_count=(
                self.turn_count
                if self.turn_count is not None
                else len(utterances) or None
            ),
            question_count=(
                (
                    self.question_count
                    if self.question_count is not None
                    else len(questions)
                )
                + self.question_count_delta
            ),
            question_count_delta=0,
            audio_file_count=(
                self.audio_file_count
                if self.audio_file_count is not None
                else 1
            ),
            speed_label=(
                self.speed_label
                if self.speed_label is not None
                else str(speed.get("label") or "normal")
            ),
            speed_rate=(
                self.speed_rate
                if self.speed_rate is not None
                else float(speed.get("rate") or 1.0)
            ),
        )


def collect_audio_requirements(
    teacher_text: str,
    history: Sequence[Mapping[str, Any]] | None = None,
) -> AudioHardRequirements:
    """按教师发言的时间顺序收集规格，后说的覆盖先说的。"""

    multi_role: bool | None = None
    speaker_count: int | None = None
    turn_count: int | None = None
    question_count: int | None = None
    question_count_delta = 0
    audio_file_count: int | None = None
    speed_label: str | None = None
    speed_rate: float | None = None
    quotes: list[str] = []

    for text in _teacher_texts(teacher_text, history):
        contributed = False
        if _SINGLE_ROLE_RE.search(text):
            multi_role = False
            speaker_count = 1
            contributed = True
        elif _MULTI_ROLE_RE.search(text):
            multi_role = True
            contributed = True

        count = _last_count(_SPEAKER_PATTERNS, text)
        if "双人" in text:
            count = 2
        if count is not None and 1 <= count <= 20:
            speaker_count = count
            multi_role = count >= 2
            contributed = True

        relative_question_count = _last_count((_QUESTION_DELTA_RE,), text)
        absolute_question_count = _last_count((_QUESTION_ABSOLUTE_RE,), text)
        if (
            relative_question_count is not None
            and absolute_question_count is None
            and 0 <= relative_question_count <= 30
        ):
            if question_count is not None:
                question_count += relative_question_count
            else:
                question_count_delta += relative_question_count
            contributed = True
        else:
            count = _last_count((_QUESTION_RE, _QUESTION_PREFIX_RE), text)
            if count is not None and 0 <= count <= 30:
                question_count = count
                question_count_delta = 0
                contributed = True

        count = _last_count((_TURN_RE,), text)
        if count is not None and 1 <= count <= 100:
            turn_count = count
            contributed = True

        each_says = _last_count((_EACH_SAYS_RE,), text)
        if (
            each_says is not None
            and 1 <= each_says <= 50
            and speaker_count is not None
        ):
            turn_count = each_says * speaker_count
            contributed = True

        count = _last_count((_AUDIO_FILE_RE,), text)
        if count is not None and 1 <= count <= 20:
            audio_file_count = count
            contributed = True

        speed = speed_from_text(text)
        if speed is not None:
            speed_label, speed_rate = speed
            contributed = True

        if contributed and text not in quotes:
            quotes.append(text)

    return AudioHardRequirements(
        multi_role=bool(multi_role),
        speaker_count=speaker_count,
        turn_count=turn_count,
        question_count=question_count,
        question_count_delta=question_count_delta,
        audio_file_count=audio_file_count,
        speed_label=speed_label,
        speed_rate=speed_rate,
        source_quotes=tuple(quotes[-6:]),
    )


def is_multi_role_audio_request(
    teacher_text: str,
    history: Sequence[Mapping[str, Any]] | None = None,
) -> bool:
    """判断本轮是否应走多角色链路，支持“生成吧”承接前文规格。"""

    current = str(teacher_text or "").strip()
    current_requirements = collect_audio_requirements(current)
    if _SINGLE_ROLE_RE.search(current):
        return False
    if current_requirements.multi_role:
        return True
    if _BARE_AUTHORIZATION_RE.fullmatch(current):
        return collect_audio_requirements(current, history).multi_role
    if _REVISION_RE.search(current):
        return collect_audio_requirements(current, history).multi_role
    return False


def requests_exercise_package(
    teacher_text: str,
    history: Sequence[Mapping[str, Any]] | None = None,
) -> bool:
    """Return the latest explicit decision about a question-bearing audio draft.

    A listening exercise is a structured draft capability, not a chat-only
    flourish.  The latest teacher statement wins so revisions can add or
    remove the question package without binding the decision to one prompt.
    """

    requested: bool | None = None
    for text in _teacher_texts(teacher_text, history):
        if _EXERCISE_PACKAGE_REMOVAL_RE.search(text):
            requested = False
        elif _EXERCISE_PACKAGE_RE.search(text):
            requested = True
    return bool(requested)


def validate_listening_plan_requirements(
    plan: Mapping[str, Any],
    requirements: AudioHardRequirements | Mapping[str, Any] | None,
) -> None:
    """逐项对比规划结果；不一致时在开始 TTS 前停止。"""

    if requirements is None:
        return
    expected = (
        requirements.as_dict()
        if isinstance(requirements, AudioHardRequirements)
        else dict(requirements)
    )
    checks = (
        ("speaker_count", "角色", len(list(plan.get("roles") or []))),
        ("turn_count", "话轮", len(list(plan.get("turns") or []))),
        ("question_count", "听力题", len(list(plan.get("questions") or []))),
    )
    mismatches: list[str] = []
    for key, label, actual in checks:
        wanted = expected.get(key)
        if wanted is not None and int(wanted) != actual:
            mismatches.append(f"{label}要求 {int(wanted)}，实际规划 {actual}")
    if int(expected.get("audio_file_count") or 1) != 1:
        mismatches.append(
            f"音频文件要求 {int(expected['audio_file_count'])}，"
            "当前一次听力包只能交付 1 条合并录音"
        )

    roles = [
        item for item in list(plan.get("roles") or []) if isinstance(item, Mapping)
    ]
    voices = [str(item.get("voice") or "") for item in roles]
    if expected.get("multi_role") and len(voices) != len(set(voices)):
        mismatches.append("多角色要求不同音色，但规划中有角色共用同一音色")
    if mismatches:
        raise ValueError("；".join(mismatches) + "。本轮未开始合成音频。")


__all__ = [
    "AudioHardRequirements",
    "collect_audio_requirements",
    "is_multi_role_audio_request",
    "requests_exercise_package",
    "speed_from_text",
    "validate_listening_plan_requirements",
]
