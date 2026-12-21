"""三源教学图库的统一规则层。

便宜的现成素材优先；规则明确要求定制文字、连续角色或人物形象时返回
``None`` 并标记应直接生图。任何单源异常都静默降级，不报废教师整轮。
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from pptkit import arasaac, llm, openmoji, pexels, pixabay, wikimedia_commons
from pptkit.media_common import (
    MediaTransport,
    configuration_values,
    sanitize_media_text,
)

LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class ImageLibraryConfig:
    enabled: bool = True


@dataclass(frozen=True)
class LibrarySearchIssue:
    """单个图库来源的可诊断结果，不保存供应商返回的原始异常文本。"""

    provider: str
    category: str


@dataclass(frozen=True)
class ImageSearchPlan:
    """图片智能体给图库适配器的结构化检索计划。"""

    subject_zh: str
    scene_zh: str = ""
    purpose_zh: str = ""
    keywords_zh: tuple[str, ...] = ()
    keywords_en: tuple[str, ...] = ()
    exclude_keywords: tuple[str, ...] = ()
    providers: tuple[str, ...] = ()
    style: str = "auto"
    planned_by_model: bool = False

    @property
    def primary_query_zh(self) -> str:
        return next(
            (value for value in self.keywords_zh if str(value).strip()),
            self.subject_zh,
        )

    @property
    def primary_query_en(self) -> str:
        return next(
            (value for value in self.keywords_en if str(value).strip()),
            "",
        )


@dataclass(frozen=True)
class LibraryAsset:
    provider: str
    path: Path
    attribution: str
    license: str
    source_url: str
    noncommercial_only: bool
    width: int | None
    height: int | None
    model: str
    ppt_attribution: str
    share_alike: bool = False
    search_terms: tuple[str, ...] = ()

    @property
    def metadata(self) -> dict[str, Any]:
        return {
            "origin": "licensed_external",
            "provider": self.provider,
            "provider_route": self.provider.casefold().replace(" ", "_"),
            "source_ref": self.source_url,
            "source_url": self.source_url,
            "license": self.license,
            "license_notice": self.attribution,
            "attribution": self.attribution,
            "ppt_attribution": self.ppt_attribution,
            "noncommercial_only": self.noncommercial_only,
            "share_alike": self.share_alike,
            "quality_gate": {"status": "official-library-asset"},
        }


def _as_bool(value: str, *, default: bool) -> bool:
    normalized = str(value or "").strip().casefold()
    if not normalized:
        return default
    return normalized not in {"0", "false", "off", "no"}


def load_image_library_config(
    env_path: str | Path | None = None,
    *,
    environ: Mapping[str, str] | None = None,
) -> ImageLibraryConfig:
    values = configuration_values(env_path, environ=environ)
    return ImageLibraryConfig(
        enabled=_as_bool(
            str(values.get("IMAGE_LIBRARY") or ""),
            default=True,
        )
    )


_FIND_MARKERS = (
    "找图",
    "搜图",
    "查图",
    "搜索",
    "检索",
    "查找",
    "翻找",
    "帮我找",
    "找一张",
    "找个",
    "搜一张",
    "搜一个",
    "挑一张",
    "选一张",
    "挑个",
    "选个",
    "挑图",
    "选图",
    "物色",
    "搜罗",
    "淘一张",
    "搜索图片",
    "现成的",
    "现成图",
    "现成图片",
    "现成素材",
    "素材库",
    "素材网站",
    "图库",
    "图片库",
    "开源网站",
    "开源图库",
    "免费图库",
    "公共图库",
    "有没有图片",
    "有无合适的图",
)
_GENERATE_MARKERS = (
    "生成",
    "生图",
    "生一张",
    "生个",
    "AI画",
    "ai画",
    "画一张",
    "画一个",
    "画个",
    "绘制",
    "创作",
    "原创",
    "定制",
    "制作一张",
    "制作一个",
    "做一张",
    "做一个",
    "做个",
    "整一张",
    "整张",
    "修改",
    "改成",
    "修图",
)
_NEGATED_FIND_ACTION_RE = re.compile(
    r"(?:不|别|不要|无需|不用|别再|先别|先不要)"
    r"(?:再|去|从|用)?(?:找|搜|查|检索|挑|选|物色|搜罗|淘|下载)"
    r"[^\uff0c\u3002\uff1b;\uff01!\uff1f?]{0,10}(?:图|图片|插图|素材|图库)?",
    re.IGNORECASE,
)
_DISMISSED_FIND_ACTION_RE = re.compile(
    r"(?:找图|搜图|图库检索|找现成图)"
    r"(?:就)?(?:算了|作罢|不用了|不必了)",
    re.IGNORECASE,
)
_NEGATED_GENERATE_ACTION_RE = re.compile(
    r"(?:不|别|不要|无需|不用|别再|先别|先不要)"
    r"(?:再|用)?(?:AI|ai|人工智能)?\s*"
    r"(?:生成|生图|画|绘制|创作|原创|定制|制作|做|弄|整)"
    r"[^\uff0c\u3002\uff1b;\uff01!\uff1f?]{0,10}(?:图|图片|插图|素材)?",
    re.IGNORECASE,
)
_NEGATED_LIBRARY_SOURCE_RE = re.compile(
    r"(?:不|别|不要|无需|不用|别用|不从)"
    r"(?:再|去|从)?(?:图库|图片库|素材库|开源网站|"
    r"开源图库|免费图库|公共图库|现成图|现成素材)",
    re.IGNORECASE,
)
_PHOTO_MARKERS = ("照片", "真实", "实景", "写实", "摄影", "真人")
_CARTOON_MARKERS = ("卡通", "图标", "表情", "简笔", "线条画", "图示", "emoji")
_ARASAAC_MARKERS = ("动作流程", "教学图示", "AAC", "情景线条画", "情境线条画")
_PERSON_MARKERS = (
    "人物形象",
    "人物",
    "真人",
    "人像",
    "老师和学生",
    "教师和学生",
    "老师",
    "教师",
    "学生",
    "一家人",
    "全家福",
    "男孩",
    "女孩",
    "男人",
    "女人",
    "爸爸",
    "妈妈",
    "爷爷",
    "奶奶",
    "孩子",
    "顾客",
    "服务员",
)
_CONSISTENCY_MARKERS = (
    "与前页",
    "和前页",
    "与上一页",
    "和上一页",
    "角色一致",
    "人物一致",
    "同一个角色",
    "同一人物",
    "延续角色",
    "保持画风",
    "风格一致",
)
_TEXT_REQUIRED_RE = re.compile(
    r"(?:图内|图片中|画面中|画面里).{0,18}(?:必须|需要|出现|写有|写着|包含).{0,12}"
    r"(?:汉字|拼音|文字|词语)|"
    r"(?:带有|写有|写着).{0,18}(?:汉字|拼音|中文文字)"
)


_ZH_TO_EN = {
    "苹果": "apple",
    "香蕉": "banana",
    "橙子": "orange fruit",
    "葡萄": "grapes",
    "西瓜": "watermelon",
    "草莓": "strawberry",
    "饺子": "dumpling",
    "米饭": "rice bowl",
    "面条": "noodles",
    "筷子": "chopsticks",
    "茶": "tea",
    "水": "water",
    "水果": "fruit",
    "蓝天": "blue sky",
    "天空": "sky",
    "白云": "white clouds",
    # 动作词必须先于单字名词命中（词典按键长倒序匹配），否则"喝水"
    # 会被"水"截胡搜成 water，图库根本找不到课堂动作图。
    "喝水": "person drinking water",
    "吃饭": "person eating meal",
    "跑步": "person running",
    "睡觉": "person sleeping",
    "看书": "person reading book",
    "写字": "person writing",
    "上课": "classroom lesson",
    "打电话": "person talking on phone",
    "买东西": "person shopping",
    "咖啡": "coffee",
    "学校": "school",
    "医院": "hospital",
    "银行": "bank",
    "超市": "shopping cart",
    "公共汽车": "bus",
    "公交车": "bus",
    "地铁": "metro train",
    "火车": "train",
    "飞机": "airplane",
    "自行车": "bicycle",
    "汽车": "car",
    "故宫": "Forbidden City Beijing",
    "长城": "Great Wall China",
    "天坛": "Temple of Heaven Beijing",
    "兵马俑": "Terracotta Army",
    "北京": "Beijing China",
    "上海": "Shanghai China",
    "春节": "Chinese New Year",
    "灯笼": "red lantern",
    "红包": "red envelope",
    "高兴": "happy face",
    "开心": "smiling face",
    "难过": "sad face",
    "生气": "angry face",
    "天气": "weather",
    "太阳": "sun",
    "月亮": "moon",
    "下雨": "rain",
    "下雪": "snow",
    "书": "book",
    "桌子": "table",
    "桌": "table",
    "雨伞": "umbrella",
    "伞": "umbrella",
    "手机": "mobile phone",
    "电脑": "computer",
    "老师": "teacher",
    "教师": "teacher",
    "学生": "student",
    "医生": "doctor",
    "警察": "police officer",
    "朋友": "friends",
    "家庭": "family",
    "餐厅": "restaurant",
    "商店": "shop",
    "房子": "house",
    "生日": "birthday cake",
    "礼物": "gift",
    "书包": "school backpack",
    "铅笔": "pencil",
    "足球": "football",
    "篮球": "basketball",
}

_QUOTED_SUBJECT_RE = re.compile(r"[“\"‘']\s*([^”\"’']{1,80}?)\s*[”\"’']")
_SEARCH_LEAD_RE = re.compile(
    r"^(?:(?:请|麻烦|劳驾|可以|能不能|请你)\s*)?"
    r"(?:(?:帮|替|给)\s*(?:我|我们)?\s*)?"
    r"(?:(?:我|我们)\s*(?:想|要|想要)\s*)?"
    r"(?:(?:从|在)\s*[^，。；]{0,24}?(?:图库|素材库|图片库)\s*(?:里|中)?\s*)?"
    r"(?:(?:搜索|搜一下|搜一搜|搜|检索|查找|找一下|找一找|找出|找)\s*)"
)
_COUNT_AND_KIND_LEAD_RE = re.compile(
    r"^(?:(?:一|两|二|三|四|五|几|\d+)\s*)?"
    r"(?:(?:张|幅|个|组|套)\s*)?"
    r"(?:(?:现成|合适|适合|有关|关于)\s*)?"
)
_TRAILING_DEMAND_RE = re.compile(
    r"[\s,，、!！]*"
    r"(?:必须找到|一定要找到|必须要找到|务必找到|必须|一定要|务必"
    r"|尽快|快点|马上|立刻|现在就要|急用|谢谢|谢啦|拜托)+"
    r"[!！。~～\s]*$"
)
_IMAGE_KIND_SUFFIX_RE = re.compile(
    # 口语单字"图"只在带"的"时去壳（"喝水的图"→"喝水"），否则会把
    # "地图""拼音图"这类本身以"图"结尾的主题削掉（例：
    # "给我找一张喝水的图"因去壳不净，检索主题成了"喝水的图"）。
    r"\s*(?:(?:的\s*)?"
    r"(?:图片|照片|插图|图示|图标|素材图|素材|词卡|情境图|场景图)"
    r"|的\s*图)"
    r"(?:\s*(?:给我|给我们|出来|看看|看一下|用于.*|用来.*))?\s*$"
)

_EXPLICIT_RETRIEVAL_ACTION_RE = re.compile(
    r"(?:搜索|搜(?:一下|一搜)?|检索|查找|找(?:一下|一找|出)?|"
    r"挑|选择?|物色|搜罗|淘|下载)"
    r"[^，。；;！!？?]{0,36}"
    r"(?:图|图片|照片|插图|图标|素材)",
    re.IGNORECASE,
)


def extract_search_subject(prompt: str) -> str:
    """从教师的完整找图口语中提取真正用于图库检索的主题。

    该函数只做确定性去壳，不猜测或改写教师想找的内容。带引号时优先取
    引号内主题；无引号时去掉礼貌语、搜索动作、数量词和图片类型后缀。
    """

    value = sanitize_media_text(prompt, max_chars=1000).strip()
    if not value:
        return ""
    quoted = _QUOTED_SUBJECT_RE.search(value)
    if quoted and (
        any(marker in value[: quoted.start()] for marker in _FIND_MARKERS)
        or _SEARCH_LEAD_RE.match(value[: quoted.start()])
    ):
        subject = quoted.group(1)
    else:
        subject = value
        if "课堂配图：" in subject:
            subject = subject.split("课堂配图：", 1)[1]
        subject = subject.split("。", 1)[0].split("；", 1)[0].split("，", 1)[0]
        subject = _SEARCH_LEAD_RE.sub("", subject, count=1)
        subject = _COUNT_AND_KIND_LEAD_RE.sub("", subject, count=1)
        # 催促语不是主题（例："给我找一张水果的图 必须找到"的
        # 检索主题成了"水果的图 必须找到"，词典被"水"截胡搜成 water，
        # ARASAAC 拿整句去查 404——它明明有"水果"）。先剥尾部催促语，
        # 再做图片类型后缀去壳。
        subject = _TRAILING_DEMAND_RE.sub("", subject)
        subject = _IMAGE_KIND_SUFFIX_RE.sub("", subject, count=1)
    subject = re.sub(r"[“”\"'‘’【】()\[\]：:，,；;。.!！?？]+", " ", subject)
    subject = re.sub(r"\s+", " ", subject).strip(" 的地得·-")
    return subject[:80]


def is_find_request(text: str) -> bool:
    return acquisition_mode(text) == "library"


def is_explicit_retrieval_request(text: str) -> bool:
    """Return whether the teacher explicitly asks to retrieve an asset.

    ``is_find_request`` also recognizes source preferences such as "图库优先".
    The write gate needs a narrower predicate: an affirmative retrieval verb
    plus an image target.  This keeps questions about a library read-only while
    allowing real search commands to enter the artifact workflow.
    """

    value = sanitize_media_text(text, max_chars=2000)
    if acquisition_mode(value) != "library":
        return False
    affirmative = _NEGATED_FIND_ACTION_RE.sub("", value)
    affirmative = _DISMISSED_FIND_ACTION_RE.sub("", affirmative)
    affirmative = _NEGATED_LIBRARY_SOURCE_RE.sub("", affirmative)
    return bool(
        _SEARCH_LEAD_RE.match(affirmative)
        or _EXPLICIT_RETRIEVAL_ACTION_RE.search(affirmative)
    )


def acquisition_mode(text: str) -> str:
    """Return the orchestration-level find/generate decision."""

    value = sanitize_media_text(text, max_chars=2000)
    # 先擦除被教师明确否定的动作，再比较肯定动作。否则
    # “别生成，去图库挑一张”会因为字面上有“生成”而误入生图。
    affirmative = _NEGATED_FIND_ACTION_RE.sub("", value)
    affirmative = _DISMISSED_FIND_ACTION_RE.sub("", affirmative)
    affirmative = _NEGATED_GENERATE_ACTION_RE.sub("", affirmative)
    affirmative = _NEGATED_LIBRARY_SOURCE_RE.sub("", affirmative)
    folded = affirmative.casefold()
    generate_positions = [
        folded.find(marker.casefold())
        for marker in _GENERATE_MARKERS
        if marker.casefold() in folded
    ]
    find_positions = [
        folded.find(marker.casefold())
        for marker in _FIND_MARKERS
        if marker.casefold() in folded
    ]
    if _SEARCH_LEAD_RE.match(affirmative):
        find_positions.append(0)
    if generate_positions and find_positions:
        # “先找，找不到再生成”的首要任务是找现成图；本轮
        # 图库无结果时再由可见回复请教师确认是否改用生图。
        return "library" if min(find_positions) < min(generate_positions) else "generate"
    if generate_positions:
        return "generate"
    if find_positions:
        return "library"
    return "auto"


def should_search_library(text: str) -> bool:
    """明确找图，或未指定找/生时优先免费图库。"""

    return acquisition_mode(text) != "generate"


def english_keywords(query_zh: str, supplied: str = "") -> str:
    """得到最多三个英文检索词；优先使用规划阶段已经提供的字段。"""

    cefr_levels = {"a1", "a2", "b1", "b2", "c1", "c2"}
    explicit_tokens = [
        token
        for token in re.findall(r"[A-Za-z][A-Za-z0-9'-]*", supplied)
        if token.casefold() not in cefr_levels
    ]
    explicit = " ".join(explicit_tokens)[:120]
    if explicit:
        return " ".join(explicit.split()[:3])
    value = extract_search_subject(query_zh) or sanitize_media_text(
        query_zh,
        max_chars=500,
    )
    for keyword in sorted(_ZH_TO_EN, key=len, reverse=True):
        if keyword in value:
            return " ".join(_ZH_TO_EN[keyword].split()[:3])
    inline = [
        token
        for token in re.findall(r"[A-Za-z][A-Za-z0-9'-]*", value)
        if token.casefold() not in cefr_levels
    ]
    return " ".join(inline[:3])


def _short_string_list(value: Any, *, max_items: int = 5) -> tuple[str, ...]:
    raw_values = value if isinstance(value, list) else [value]
    result: list[str] = []
    for raw in raw_values:
        clean = sanitize_media_text(str(raw or ""), max_chars=80).strip()
        if clean and clean not in result:
            result.append(clean)
        if len(result) >= max_items:
            break
    return tuple(result)


def _fallback_search_plan(prompt: str) -> ImageSearchPlan:
    subject = extract_search_subject(prompt)
    query_en = english_keywords(subject)
    return ImageSearchPlan(
        subject_zh=subject,
        keywords_zh=(subject,) if subject else (),
        keywords_en=(query_en,) if query_en else (),
        providers=provider_order(prompt),
        style=classify_style(prompt),
        planned_by_model=False,
    )


def plan_image_search(
    teacher_text: str,
    *,
    supervisor_instruction: str = "",
) -> ImageSearchPlan:
    """让图片智能体的 DS Flash 规划检索词；失败时回落确定性去壳。

    模型只负责把自然语言整理成检索计划，不决定是否获得写入授权，也不直接
    调用图库。Supervisor 工作单与教师原话分栏发送，避免转述覆盖原话。
    """

    fallback = _fallback_search_plan(teacher_text)
    if not llm.is_configured():
        return fallback
    messages = [
        {
            "role": "system",
            "content": build_agent_system_prompt(
                "image",
                task_addendum=(
                "本调用只把教师的搜图需求整理成 JSON，"
                "不回答教师、不生成图片、不改变任务授权。输出字段必须是："
                "subject_zh（核心主体）、scene_zh（场景，可空）、purpose_zh"
                "（课堂用途，可空）、keywords_zh（1-3个短中文检索词）、"
                "keywords_en（1-3个自然英文检索短语）、exclude_keywords"
                "（排除词数组）、providers（从 openmoji/arasaac/pixabay/pexels/wikimedia "
                "中按适合程度排序）、style（auto/cartoon/photo/diagram）。"
                "核心主体不能包含“搜索、找、检索、图片、素材”等命令外壳。"
                "不要把 A1、PPT、课堂等用途词当成核心主体。"
                ),
            ),
        },
        {
            "role": "user",
            "content": (
                "Supervisor任务说明（仅用于消解指代）：\n"
                f"{sanitize_media_text(supervisor_instruction, max_chars=3000)}"
                "\n\n教师本轮原话（事实源）：\n"
                f"{sanitize_media_text(teacher_text, max_chars=3000)}"
            ),
        },
    ]
    try:
        raw = llm.chat_completion(
            messages,
            temperature=0.0,
            max_tokens=900,
            json_mode=True,
            thinking=False,
        )
        payload = llm.parse_json_object(raw)
    except Exception as exc:
        LOGGER.warning(
            "图片检索规划暂时不可用 error_type=%s",
            type(exc).__name__,
        )
        return fallback
    if not isinstance(payload, Mapping):
        LOGGER.warning("图片检索规划返回了非对象 JSON，已改用确定性检索词。")
        return fallback
    subject = extract_search_subject(str(payload.get("subject_zh") or ""))
    if not subject:
        return fallback
    keywords_zh = _short_string_list(payload.get("keywords_zh"), max_items=3)
    keywords_zh = tuple(
        extract_search_subject(value)
        for value in keywords_zh
        if extract_search_subject(value)
    )
    if not keywords_zh:
        keywords_zh = (subject,)
    keywords_en = tuple(
        " ".join(re.findall(r"[A-Za-z][A-Za-z0-9'-]*", value)[:5])
        for value in _short_string_list(payload.get("keywords_en"), max_items=3)
    )
    keywords_en = tuple(value for value in keywords_en if value)
    provider_values = _short_string_list(payload.get("providers"), max_items=3)
    preferred_providers = tuple(
        value.casefold()
        for value in provider_values
        if value.casefold() in {"openmoji", "arasaac", "wikimedia"}
    )
    providers = tuple(
        dict.fromkeys([*preferred_providers, *fallback.providers])
    )
    style = str(payload.get("style") or "auto").strip().casefold()
    if style not in {"auto", "cartoon", "photo", "diagram"}:
        style = "auto"
    return ImageSearchPlan(
        subject_zh=subject,
        scene_zh=sanitize_media_text(
            str(payload.get("scene_zh") or ""),
            max_chars=120,
        ).strip(),
        purpose_zh=sanitize_media_text(
            str(payload.get("purpose_zh") or ""),
            max_chars=120,
        ).strip(),
        keywords_zh=keywords_zh,
        keywords_en=keywords_en,
        exclude_keywords=_short_string_list(
            payload.get("exclude_keywords"),
            max_items=5,
        ),
        providers=providers,
        style=style,
        planned_by_model=True,
    )


def search_failure_category(issues: list[LibrarySearchIssue]) -> str:
    """把逐源诊断收敛成稳定分类，供运行时选择教师可读提示。"""

    attempted = [
        issue
        for issue in issues
        if issue.provider
        in {"openmoji", "arasaac", "wikimedia", "pixabay", "pexels"}
        and issue.category not in {"query_unusable", "not_configured"}
    ]
    if not attempted:
        return "not_found"
    unavailable = [
        issue for issue in attempted if issue.category == "source_unavailable"
    ]
    if unavailable and len(unavailable) == len(attempted):
        return "unavailable"
    if unavailable:
        return "partial_unavailable"
    return "not_found"


def generation_reason(query_zh: str) -> str:
    value = sanitize_media_text(query_zh, max_chars=2000)
    if _TEXT_REQUIRED_RE.search(value):
        return "图片内需要定制汉字、拼音或文字"
    if any(marker in value for marker in _CONSISTENCY_MARKERS):
        return "需要延续前页画风或角色"
    return ""


def ppt_generation_reason(query_zh: str) -> str:
    """PPT 额外禁用可识别人物图库照片。"""

    common_reason = generation_reason(query_zh)
    if common_reason:
        return common_reason
    value = sanitize_media_text(query_zh, max_chars=2000)
    if any(marker in value for marker in _PERSON_MARKERS):
        return "需要人物形象"
    return ""


def classify_style(query_zh: str, style: str = "auto") -> str:
    normalized = str(style or "auto").strip().casefold()
    if normalized in {"cartoon", "photo", "diagram"}:
        return normalized
    value = sanitize_media_text(query_zh, max_chars=2000)
    if any(marker.casefold() in value.casefold() for marker in _ARASAAC_MARKERS):
        return "diagram"
    if any(marker.casefold() in value.casefold() for marker in _PHOTO_MARKERS):
        return "photo"
    if any(marker.casefold() in value.casefold() for marker in _CARTOON_MARKERS):
        return "cartoon"
    return "auto"


def provider_order(query_zh: str, style: str = "auto") -> tuple[str, ...]:
    classified = classify_style(query_zh, style)
    if classified == "photo":
        # 大陆网络下 Wikimedia 整域不可达；Pixabay 与
        # Pexels 的 API 和图片 CDN 全通。照片检索先走可达的两家，
        # Wikimedia 保留殿后（海外部署仍可命中）。
        return ("pixabay", "pexels", "wikimedia")
    if classified == "diagram":
        return ("arasaac",)
    if classified == "cartoon":
        return ("openmoji", "arasaac")
    return ("openmoji", "arasaac", "pixabay", "pexels", "wikimedia")


def _from_openmoji(asset: openmoji.OpenMojiAsset) -> LibraryAsset:
    return LibraryAsset(
        provider="OpenMoji",
        path=asset.path,
        attribution=openmoji.ATTRIBUTION,
        license=openmoji.LICENSE,
        source_url=asset.source_url,
        noncommercial_only=False,
        width=asset.width,
        height=asset.height,
        model=asset.model,
        ppt_attribution=openmoji.PPT_ATTRIBUTION,
        share_alike=True,
        search_terms=(asset.keyword, asset.emoji),
    )


def _from_arasaac(asset: arasaac.ArasaacAsset) -> LibraryAsset:
    return LibraryAsset(
        provider="ARASAAC",
        path=asset.path,
        attribution=arasaac.ATTRIBUTION,
        license=arasaac.LICENSE,
        source_url=asset.source_url,
        noncommercial_only=True,
        width=asset.width,
        height=asset.height,
        model="official-pictogram-library",
        ppt_attribution=arasaac.PPT_ATTRIBUTION,
        share_alike=True,
        search_terms=(asset.query, *asset.keywords),
    )


def _from_pixabay(asset: pixabay.PixabayAsset) -> LibraryAsset:
    return LibraryAsset(
        provider="Pixabay",
        path=asset.path,
        attribution=f"{asset.author} · {pixabay.LICENSE} · Pixabay · {asset.source_url}",
        license=pixabay.LICENSE,
        source_url=asset.source_url,
        noncommercial_only=False,
        width=asset.width,
        height=asset.height,
        model=asset.model,
        ppt_attribution=asset.ppt_attribution,
        share_alike=False,
        search_terms=(asset.tags,),
    )


def _from_pexels(asset: pexels.PexelsAsset) -> LibraryAsset:
    return LibraryAsset(
        provider="Pexels",
        path=asset.path,
        attribution=f"{asset.author} · {pexels.LICENSE} · Pexels · {asset.source_url}",
        license=pexels.LICENSE,
        source_url=asset.source_url,
        noncommercial_only=False,
        width=asset.width,
        height=asset.height,
        model=asset.model,
        ppt_attribution=asset.ppt_attribution,
        share_alike=False,
        search_terms=(asset.alt,),
    )


def _from_wikimedia(
    asset: wikimedia_commons.WikimediaAsset,
) -> LibraryAsset:
    return LibraryAsset(
        provider="Wikimedia Commons",
        path=asset.path,
        attribution=asset.attribution,
        license=asset.license,
        source_url=asset.source_url,
        noncommercial_only=False,
        width=asset.width,
        height=asset.height,
        model=asset.model,
        ppt_attribution=asset.ppt_attribution,
        share_alike="BY-SA" in asset.license.upper(),
        search_terms=(asset.title,),
    )


def _matches_excluded_keyword(
    asset: LibraryAsset,
    exclude_keywords: tuple[str, ...],
) -> bool:
    if not exclude_keywords:
        return False
    searchable = " ".join(asset.search_terms).casefold()
    return any(
        keyword.casefold() in searchable
        for keyword in exclude_keywords
        if keyword.strip()
    )


_LOW_INFORMATION_SEARCH_TERMS = {
    "卡通",
    "插画",
    "图片",
    "照片",
    "图示",
    "图标",
    "素材",
    "真实",
    "写实",
    "教学",
    "课堂",
}


def _search_candidates(
    search_plan: ImageSearchPlan,
    *,
    supplied_en: str = "",
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """保留模型给出的同义词，并去掉不能独立代表主题的风格词。"""

    zh_values = [*search_plan.keywords_zh, search_plan.subject_zh]
    zh_candidates = tuple(
        dict.fromkeys(
            clean
            for raw in zh_values
            if (
                clean := extract_search_subject(str(raw or ""))
            )
            and clean.casefold() not in _LOW_INFORMATION_SEARCH_TERMS
        )
    )[:4]
    en_values = [
        *search_plan.keywords_en,
        supplied_en,
        *(english_keywords(value) for value in zh_candidates),
    ]
    en_candidates = tuple(
        dict.fromkeys(
            clean
            for raw in en_values
            if (
                clean := english_keywords("", str(raw or ""))
            )
        )
    )[:5]
    return zh_candidates, en_candidates


def find_image(
    query_zh: str,
    query_en: str,
    style: str,
    min_width: int,
    output_dir: str | Path,
    transport: MediaTransport | None = None,
    *,
    version: int = 1,
    exclude_source_urls: set[str] | None = None,
    config: ImageLibraryConfig | None = None,
    diagnostics: list[LibrarySearchIssue] | None = None,
    supervisor_instruction: str = "",
    use_model_plan: bool = False,
    search_before_generation: bool = False,
) -> LibraryAsset | None:
    """按规则依次查三源；命中即停，单源失败会留痕后进入下一家。

    ``search_before_generation`` 只供已明确采用“图库优先”合同的
    上层链路使用。它只跳过“定制文字/连续角色更适合生图”
    这个路由建议，不会跳过文件、尺寸、重复和许可信息等
    可交付底线。
    """

    cfg = config or load_image_library_config()
    if not cfg.enabled:
        if diagnostics is not None:
            diagnostics.append(LibrarySearchIssue("library", "disabled"))
        return None
    if generation_reason(query_zh) and not search_before_generation:
        if diagnostics is not None:
            diagnostics.append(
                LibrarySearchIssue("library", "generation_required")
            )
        return None
    raw_zh = sanitize_media_text(query_zh, max_chars=1000)
    search_plan = (
        plan_image_search(
            raw_zh,
            supervisor_instruction=supervisor_instruction,
        )
        if use_model_plan
        else _fallback_search_plan(raw_zh)
    )
    supplied_en = (
        search_plan.primary_query_en if use_model_plan else query_en
    )
    zh_candidates, en_candidates = _search_candidates(
        search_plan,
        supplied_en=supplied_en or query_en,
    )
    if not zh_candidates:
        if diagnostics is not None:
            diagnostics.append(LibrarySearchIssue("library", "query_unusable"))
        return None
    safe_zh = zh_candidates[0]
    excluded = exclude_source_urls or set()
    minimum = max(1, int(min_width))
    providers = (
        search_plan.providers
        if use_model_plan and search_plan.providers
        else provider_order(raw_zh, style)
    )
    for provider in providers:
        try:
            asset: LibraryAsset | None
            if provider == "openmoji":
                if not en_candidates:
                    if diagnostics is not None:
                        diagnostics.append(
                            LibrarySearchIssue(provider, "query_unusable")
                        )
                    continue
                icon = None
                for candidate_en in en_candidates:
                    icon = openmoji.retrieve_icon(
                        safe_zh,
                        query_en=candidate_en,
                        output_dir=output_dir,
                        version=version,
                        transport=transport,
                    )
                    if icon is not None:
                        break
                asset = _from_openmoji(icon) if icon else None
            elif provider == "arasaac":
                pictogram = None
                for candidate_zh in zh_candidates:
                    pictogram = arasaac.retrieve_pictogram(
                        candidate_zh,
                        output_dir=output_dir,
                        version=version,
                        transport=transport,
                    )
                    if pictogram is not None:
                        break
                asset = _from_arasaac(pictogram) if pictogram else None
            elif provider == "pixabay":
                if not pixabay.load_pixabay_config().api_key:
                    # 未配密钥不算"查过没找到"，也不能污染故障分类。
                    if diagnostics is not None:
                        diagnostics.append(
                            LibrarySearchIssue(provider, "not_configured")
                        )
                    continue
                found = None
                for search_query in (*zh_candidates, *en_candidates):
                    found = pixabay.retrieve_image(
                        search_query,
                        output_dir=output_dir,
                        version=version,
                        min_width=max(800, minimum),
                        transport=transport,
                    )
                    if found is not None:
                        break
                asset = _from_pixabay(found) if found else None
            elif provider == "pexels":
                if not pexels.load_pexels_config().api_key:
                    if diagnostics is not None:
                        diagnostics.append(
                            LibrarySearchIssue(provider, "not_configured")
                        )
                    continue
                found = None
                for search_query in (*zh_candidates, *en_candidates):
                    found = pexels.retrieve_image(
                        search_query,
                        output_dir=output_dir,
                        version=version,
                        min_width=max(800, minimum),
                        transport=transport,
                    )
                    if found is not None:
                        break
                asset = _from_pexels(found) if found else None
            else:
                photo = None
                photo_candidates = en_candidates or zh_candidates
                for search_query in photo_candidates:
                    photo = wikimedia_commons.retrieve_image(
                        search_query,
                        output_dir=output_dir,
                        version=version,
                        min_width=max(800, minimum),
                        transport=transport,
                    )
                    if photo is not None:
                        break
                asset = _from_wikimedia(photo) if photo else None
            if asset is None:
                if diagnostics is not None:
                    diagnostics.append(LibrarySearchIssue(provider, "no_match"))
                continue
            if _matches_excluded_keyword(
                asset,
                search_plan.exclude_keywords,
            ):
                if diagnostics is not None:
                    diagnostics.append(
                        LibrarySearchIssue(provider, "excluded_content")
                    )
                continue
            if asset.source_url in excluded:
                if diagnostics is not None:
                    diagnostics.append(
                        LibrarySearchIssue(provider, "duplicate_rejected")
                    )
                continue
            if asset.width is not None and asset.width < minimum:
                if diagnostics is not None:
                    diagnostics.append(
                        LibrarySearchIssue(provider, "resolution_rejected")
                    )
                continue
            return asset
        except Exception as exc:
            if diagnostics is not None:
                diagnostics.append(
                    LibrarySearchIssue(provider, "source_unavailable")
                )
            LOGGER.warning(
                "图库来源暂时不可用 provider=%s error_type=%s",
                provider,
                type(exc).__name__,
            )
            continue
    return None


__all__ = [
    "ImageLibraryConfig",
    "ImageSearchPlan",
    "LibraryAsset",
    "LibrarySearchIssue",
    "classify_style",
    "english_keywords",
    "extract_search_subject",
    "find_image",
    "generation_reason",
    "is_find_request",
    "is_explicit_retrieval_request",
    "load_image_library_config",
    "plan_image_search",
    "provider_order",
    "ppt_generation_reason",
    "search_failure_category",
    "should_search_library",
]


def build_agent_system_prompt(role: str, *, task_addendum: str = "", **_: object) -> str:
    """系统提示词只有本任务的部分，不加对话调度的角色前言。"""
    return task_addendum
