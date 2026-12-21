"""综合课 PPT 蓝图智能体：轻量大纲 + 逐页填槽（模板引擎负责排版）。

逐页事务原则：
- 大纲合同只锁"页型序列 + 页数 + 教学覆盖 + 每页内容提要"，一次轻量
  LLM 调用完成并冻结；
- 槽位内容一页一页生成（fill_page_slots）；先保证模型返回可解析的
  JSON，再由独立 Critic 对照冻结大纲审查漏项与越界；Critic 只否决，
  需要修正仍交回本页 Worker；
- 本模块绝不做"整份原子生成"。逐页循环、检查点与部分交付由
  pptkit/ppt_template_pipeline.py 负责。
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any, Callable

from pptkit import llm
from pptkit.ppt_outline_contract import (
    IMAGE_SLOT_BY_PAGE_TYPE,
    freeze_outline_contract,
)
from pptkit.ppt_template_engine import TEMPLATES, build_slide
from pptkit.ppt_template_quality import text_overflow_issues

ModelCall = Callable[[list[dict[str, Any]]], str]
LOGGER = logging.getLogger(__name__)


class BlueprintError(RuntimeError):
    """教师可读的蓝图失败原因。"""


class PageSemanticReviewError(BlueprintError):
    """单页结构可用，但没有通过冻结大纲的发布前语义审查。

    ``candidate`` 带上最后一次结构合法的槽位。这一页并不是做不出来，
    只是没把冻结大纲要求的内容覆盖全——把它连同审查意见交给上层，
    好过让一页的覆盖不全杀死整份课件。
    """

    def __init__(
        self,
        message: str,
        *,
        candidate: dict[str, Any] | None = None,
        review_notes: tuple[str, ...] = (),
    ) -> None:
        super().__init__(message)
        self.candidate = candidate
        self.review_notes = tuple(review_notes)


# 每个页型的槽位说明书（模型可见）。键集合必须与 TEMPLATES 完全一致，
# 由 tests/test_ppt_blueprint_agent.py 强制对齐，防止两边漂移。
TEMPLATE_SLOT_SPECS: dict[str, str] = {
    "cover": (
        "封面。screenContent：title(课题，2-8字)、titleEn(拼音或英文辅助标题，可选)、"
        "kicker(眉题，默认'国际中文 · 综合课 · 第N课')、byline(可选)。"
    ),
    "objectives": (
        "教学内容与目标。screenContent：vocabBody(生词列表，用\\n分行，每行≤10字)、"
        "grammarBody(语法点列表，≤3行)、textBody(课文说明，≤2行)、"
        "goal(一句'学完你能…'，≤28字)；vocabHead/grammarHead/textHead 可选。"
    ),
    "warmup": (
        "情境导入。screenContent：questions(1-3个口头问题，每个≤14字，"
        "楷体大字显示)；仅当冻结大纲 needsImage=true 时再提供 "
        "imagePrompt(与 imageTeachingPurpose 对应的配图描述)。"
    ),
    "section": (
        "章节过渡页。screenContent：module(vocab/grammar/text/activity 四选一)、"
        "part(如'第一部分 · PART 1')、title(章节名，2-4字)、titleEn(英文名)。"
    ),
    "vocab_overview": (
        "生词总览表。screenContent：words(3-8项)，每项 "
        "{hanzi, pinyin(带声调), pos(词性单字如'动'), gloss(英文释义)}。"
    ),
    "vocab_word": (
        "单个生词或专名页（田字格大字）。screenContent：hanzi(通常1-4个汉字，含三、四字人名)、"
        "pinyin、pos(单字词性)、meaning(中文释义≤12字)、gloss(英文释义)、"
        "examples(1-2项{zh(≤8字), pinyin})；仅当冻结大纲 needsImage=true "
        "时再提供 imagePrompt(与 imageTeachingPurpose 对应的配图描述)。"
    ),
    "vocab_example": (
        "生词例句页。screenContent：hanzi(本词)、pinyin、"
        "examples(2-3项{zh(≤16字), pinyin})，由易到难。"
    ),
    "vocab_review": (
        "生词复习。screenContent：instruction(活动指令≤20字，可选)、"
        "words(4-6项{hanzi, pinyin})。"
    ),
    "grammar_point": (
        "语法结构页。screenContent：title(语法点名≤18字)、titleEn(可选)、"
        "formulas(1-2条公式，每条是字符串数组如 [\"月\",\"＋\",\"日／号\"])、"
        "explain(白话解释，用\\n分行，≤2行，每行≤22字)。"
    ),
    "grammar_example": (
        "语法例句页。screenContent：point(语法点名)、"
        "examples(2-3项{zh(≤18字), pinyin})。"
    ),
    "grammar_check": (
        "正误辨析。screenContent：title(可选)、good(1-2个正确句)、"
        "bad(1-2个错误句)，句子≤14字。"
    ),
    "phonetics_focus": (
        "语音要点。screenContent：title(语音点名≤14字)、symbol(声调符号或音节≤8字符)、"
        "symbolLabel(可选)、rule(发音规律≤24字)、articulationTip(口腔/音高提示≤30字)、"
        "examples(2-4项{pinyin,hanzi}，每项汉字≤6字)。"
    ),
    "phonetics_contrast": (
        "辨音操练。screenContent：title(≤14字)、instruction(可选)、"
        "pairs(2-4项{left,right,cue}，left/right是对比音节，cue是词义或汉字提示≤10字)、"
        "outputPrompt(学生最后要完成的口头任务≤24字)。"
    ),
    "text_dialogue": (
        "课文对话。screenContent：lines(2-4项{speaker(如A/B), zh(≤14字), pinyin})，"
        "按角色分行。"
    ),
    "text_reading": (
        "课文整段呈现（非对话短文）。screenContent：title(≤16字)、"
        "paragraphs(1-3个短段落，每段≤55字)、keywords(2-4个阅读关键词，每项≤8字)、"
        "keywordLabel(可选)。"
    ),
    "text_comprehension": (
        "课文理解。screenContent：title(≤16字)、instruction(可选)、"
        "questions(3-4个理解问题，每题≤22字)、"
        "evidencePrompt(要求学生回到课文找依据的一句话≤28字)。"
    ),
    "drill": (
        "控制性操练（替换练习）。screenContent：instruction(可选)、"
        "pattern1Q(问句)、pattern1A(带____的答句)、substitutions1(≤4个替换词)、"
        "pattern2(第二个带____的句型)、substitutions2(≤6个替换词)。"
    ),
    "semi_open_practice": (
        "半开放操练。screenContent：title(≤16字)、instruction(≤24字)、"
        "model(一个完整示例≤28字)、prompts(正好3个信息提示，每项≤16字)、"
        "outputLine(学生要补全或产出的句子≤28字)。"
    ),
    "assessment": (
        "课堂检测。screenContent：title(≤16字)、instruction(≤22字)、"
        "items(2-3项{prompt,choices}，每题2-3个选项，prompt≤20字、选项≤8字)、"
        "checkPrompt(可选；答案写进teacherNotes，不在学生页面显示)。"
    ),
    "activity": (
        "交际活动。screenContent：title(任务名≤14字)、minutes(用时分钟数)、"
        "steps(2-3步，每步≤22字)、reportLine(带____的汇报句)。"
    ),
    "visual_prompt": (
        "视觉任务页（图片是看图表达、观察比较或任务完成的重要依据）。"
        "screenContent：title(≤16字)、instruction(≤28字)、"
        "prompts(1-4个观察或表达提示，每项≤18字)、"
        "outputLine(学生要说出的句子或完成的任务≤30字)、"
        "imagePrompt(与冻结的 imageTeachingPurpose 一致)。"
    ),
    "role_play": (
        "角色扮演。screenContent：title(≤14字)、scenario(情境句≤28字)、minutes、"
        "roles(正好2项{name,task,mustUse}，task≤24字，mustUse≤20字)、"
        "outcome(两人最终要完成的成果≤28字)。"
    ),
    "culture_compare": (
        "文化比较。screenContent：title(≤16字)、leftTitle、rightTitle、"
        "leftPoints/rightPoints(两栏各2-3项，每项≤18字)、"
        "discussionQuestion(不预设优劣的讨论问题≤28字)。"
    ),
    "summary": (
        "总结与退出卡。screenContent：title(可选，默认'今天我学会了')、"
        "vocabLine(生词回顾一行)、grammarLine(语法回顾一行)、"
        "commLine(交际能力一行)、exitLine(带____的退出卡句子)。"
    ),
    "dynamic": (
        "动态主题页。现成功能模板不能表达本页时使用。screenContent："
        "title、subtitle(可选)、body(本页核心说明)、"
        "keyPoints(0-4条要点，可选)、prompt(课堂任务或思考问题，可选)。"
    ),
}

PAGE_TYPE_FAMILIES: dict[str, tuple[str, ...]] = {
    "课程骨架": ("cover", "objectives", "warmup", "section"),
    "生词与汉字": (
        "vocab_overview",
        "vocab_word",
        "vocab_example",
        "vocab_review",
    ),
    "语音": ("phonetics_focus", "phonetics_contrast"),
    "语法": ("grammar_point", "grammar_example", "grammar_check"),
    "课文": ("text_reading", "text_dialogue", "text_comprehension"),
    "操练与评价": ("drill", "semi_open_practice", "assessment"),
    "交际与文化": ("activity", "visual_prompt", "role_play", "culture_compare"),
    "收束": ("summary",),
    "动态兜底": ("dynamic",),
}

_FAMILY_SELECTION_RULES: dict[str, str] = {
    "课程骨架": "按需要选择；章节过渡页只在长课件确实需要切换模块时使用。",
    "生词与汉字": "总览用于成组呈现；单词或单字精讲统一复用 vocab_word，不新增重复汉字页。",
    "语音": "只有材料或教师要求存在明确语音点时才使用；规则讲解后可接辨音。",
    "语法": "结构、例句、偏误辨析按教学需要组合，不要求每个语法点机械占三页。",
    "课文": "非对话选 text_reading，对话选 text_dialogue；需要找信息或证据时再接理解页。",
    "操练与评价": "固定答案选 drill，允许替换信息选 semi_open_practice，独立检测选 assessment。",
    "交际与文化": "一般任务选 activity；图片是完成任务的重要依据时选 visual_prompt；双方角色与目标不同选 role_play；明确文化内容才选 culture_compare。",
    "收束": "通常放在末尾，用总结和退出卡留下可检查的学习证据。",
    "动态兜底": "只有现成功能页都不适合时使用；仍须写清教学目的和本页内容。",
}


def slot_manual() -> str:
    lines = ["可用页型与槽位（pageType → 用法）："]
    for template_id in sorted(TEMPLATE_SLOT_SPECS):
        lines.append(f"- {template_id}：{TEMPLATE_SLOT_SPECS[template_id]}")
    return "\n".join(lines)


def _page_type_menu() -> str:
    lines = ["可用页型（pageType，只能从中选择）："]
    for template_id in sorted(TEMPLATE_SLOT_SPECS):
        summary = TEMPLATE_SLOT_SPECS[template_id].split("。", 1)[0]
        lines.append(f"- {template_id}：{summary}")
    return "\n".join(lines)


def template_selection_manual() -> str:
    """给大纲模型的确定性选型说明；页型集合与模板引擎必须完全一致。"""

    lines = [
        "预设模板选择逻辑：",
        "- 先列教学覆盖，再拆成逐页教学动作；每页只承担一个主要动作。",
        "- 每个动作只能从下面的功能族选择预设页型，同一页型可以重复使用。",
        "- 找不到合适功能页时使用 dynamic，由系统按当前主题参数现场生成通用页。",
    ]
    for family, page_types in PAGE_TYPE_FAMILIES.items():
        lines.append(
            f"- {family}（{' / '.join(page_types)}）："
            f"{_FAMILY_SELECTION_RULES[family]}"
        )
    lines.extend(
        [
            "- 22页和30页都只是覆盖样板，不是生成合同；教师页数约束优先。",
            "- 内容超过槽位容量时依次：压缩措辞 → 换预设页型 → 拆成两页 → 停止说明；禁止缩小字号或自由排版。",
            "- 图片是教学任务的重要依据时必须 needsImage=true 且 imageCriticality=core；warmup、vocab_word 和 visual_prompt 提供图片槽。任务离开图片无法完成时，大纲必须直接选 visual_prompt；不要先选封面、生词、语法、课文呈现、角色或总结页再要求系统改页型。仅装饰或辅助的图片不得推翻原页型。",
            "- needsImage=true 时尽量写明 imageTeachingPurpose；措辞不命中固定词表也不得阻断大纲。",
            "- 图片是题目本身、看图表达或观察比较不可缺少的依据时 imageCriticality=core；去掉图片仍可完成教学时为 supporting；不需要时为 none。",
            "- 图片和音频只能进入模板预设媒体槽；答案和操作提示只进入教师备注。",
        ]
    )
    return "\n".join(lines)


_OUTLINE_SYSTEM_PROMPT = """你是国际中文综合课的课件大纲设计师。本步只设计"每页教什么、用哪个页型"，不写具体页面内容；页面内容之后会一页一页单独生成。

输出一个 JSON 对象（不要任何其他文字），字段：
{
  "title": "课题（2-8字）",
  "lessonLabel": "如：第1课 · 今天几号",
  "coverageRequirements": [
    {"coverageRef": "vocab:请", "status": "required"},
    {"coverageRef": "grammar:日期的表达", "status": "required"}
  ],
  "slides": [
    {
      "slideKey": "cover",
      "pageType": "cover",
      "title": "封面",
      "teachingPurpose": "本页教学目的一句话",
      "contentBrief": "本页要放的具体内容提要（写清楚教什么词/什么句，给后续填内容的模型看）",
      "needsImage": false,
      "imageTeachingPurpose": "",
      "imageCriticality": "none",
      "teacherNotes": "给教师的操作提示一句话",
      "coverageRefs": ["本页覆盖的教学点，可为空数组"]
    }
  ]
}

硬规则：
1. 按真实教学流程从预设功能页中选择，不得自造页型。没有对应教学内容时可以省略该类页，教师明确要求的顺序优先。
2. coverageRequirements 先从教师要求和材料里列全教学点（生词用 vocab:词、语法用 grammar:点名、课文用 text:名、交际用 comm:目标）。每个 required 教学点必须出现在至少一页的 coverageRefs 里；教师明说不讲的标 "status":"omitted" 并写 reason。
3. slideKey 用小写英文和连字符，全局唯一（如 word-qing、gp-date）。
4. contentBrief 必须具体到词和句（如"教'请'：请进/请坐两个例句"），不能写空话。
5. 内容只能来自教师要求和上传材料；材料里没有的课文、生词、语法点一律不得编造。
6. 每页必须明确 needsImage。图片是看图表达、观察比较或完成任务不可缺少的题目/证据时必须为 true，并写 imageTeachingPurpose，且标 imageCriticality=core；这类页面优先用 warmup、vocab_word 或 visual_prompt。仅装饰或辅助的图片不得把封面、目标、语法、课文、检测、总结等原功能页改成视觉任务页；这些无真实图片槽的页面为 false/空字符串/none。
7. 同一 pageType 可多页复用，但 slideKey 必须各自唯一。容量超限时在冻结前依次压缩措辞、换已有页型、拆页复用已有页型、停止说明；不得缩字号硬塞，也不得新增页型。

{TEMPLATE_SELECTION_LOGIC}

{PAGE_TYPE_MENU}
"""

_SLOTS_SYSTEM_PROMPT = """你是国际中文综合课的单页内容作者。大纲已由教师确认冻结，本步只为其中一页填写槽位内容；坐标、字号、颜色、字体全部由模板引擎锁死，与你无关。

输出一个 JSON 对象（不要任何其他文字），直接输出槽位字段本身，例如 {"title": "你好", "titleEn": "Hello"}——不要再包一层 screenContent 或 slots 外壳。字段严格按下面的槽位说明书。

硬规则：
1. 按槽位说明填写结构化内容，表达简洁、适合课堂投屏。
2. 拼音必须带声调符号且与汉字对应；例句难度符合零基础/初级。
3. 内容只能来自教师要求、上传材料和本页内容提要；不得编造材料里没有的内容。
4. 图片需求由冻结大纲决定。needsImage=false 时不得输出 imagePrompt；true 时 imagePrompt 必须直接服务于给定 imageTeachingPurpose，不得添加装饰图。
5. 页型与页数已经冻结；本步不得改 pageType、不得新增页面、不得用缩小字号；实际字号由模板引擎按内容自适应。
6. contentBrief 里用引号点名的学生可见文字必须逐条出现；可分配到不同可见槽位，不得藏进 imagePrompt 或改写后漏项。
7. 本页页型的槽位说明书：
{SLOT_SPEC}
"""


def _parse_model_json(raw: str) -> dict[str, Any]:
    parsed = llm.parse_json_object(raw)
    if not isinstance(parsed, dict):
        raise ValueError("模型输出必须是一个 JSON 对象。")
    return parsed


def _unwrap_slots(parsed: dict[str, Any]) -> dict[str, Any]:
    """容忍模型把槽位包进 screenContent/slots 外壳（
    deepseek 会按提示词字面'输出 screenContent'包了一层壳，导致封面拿不到
    title、整轮失败）。"""

    for wrapper in ("screenContent", "slots"):
        inner = parsed.get(wrapper)
        if isinstance(inner, dict) and inner:
            return inner
    return parsed


def _normalize_word_item(value: Any) -> dict[str, str] | None:
    """把常见的生词字段别名收敛成模板的四列。"""

    if not isinstance(value, dict):
        return None
    hanzi = str(
        value.get("hanzi")
        or value.get("word")
        or value.get("term")
        or ""
    ).strip()
    if not hanzi:
        return None
    raw_pos = str(
        value.get("pos")
        or value.get("partOfSpeech")
        or value.get("part_of_speech")
        or ""
    ).strip()
    pos_map = {
        "n.": "名",
        "noun": "名",
        "v.": "动",
        "verb": "动",
        "adj.": "形",
        "adjective": "形",
        "adv.": "副",
        "adverb": "副",
        "pron.": "代",
        "pronoun": "代",
        "part.": "助",
        "particle": "助",
    }
    return {
        "hanzi": hanzi,
        "pinyin": str(value.get("pinyin") or value.get("py") or "").strip(),
        "pos": pos_map.get(raw_pos.casefold(), raw_pos or "—"),
        "gloss": str(
            value.get("gloss")
            or value.get("meaning")
            or value.get("translation")
            or value.get("definition")
            or ""
        ).strip(),
    }


def _normalize_slots(page_type: str, parsed: dict[str, Any]) -> dict[str, Any]:
    """兼容模型常见字段别名，但不改变模板的正式输出合同。"""

    slots = _unwrap_slots(parsed)
    if page_type not in {"vocab_overview", "vocab_review"}:
        return slots
    if not isinstance(slots.get("words"), list):
        for alias in (
            "vocab",
            "vocabulary",
            "vocabList",
            "wordList",
            "items",
        ):
            if isinstance(slots.get(alias), list):
                slots = {**slots, "words": slots[alias]}
                break
    if isinstance(slots.get("words"), list):
        words = [
            normalized
            for value in slots["words"]
            if (normalized := _normalize_word_item(value)) is not None
        ]
        slots = {**slots, "words": words}
    return slots


_BRIEF_LITERAL_RE = re.compile(
    r"“([^”]{1,200})”|‘([^’]{1,200})’|\"([^\"]{1,200})\"|'([^']{1,200})'"
)


def _semantic_literal_text(value: Any) -> str:
    return re.sub(r"[\W_]+", "", str(value or "").casefold(), flags=re.UNICODE)


def _visible_slot_text(value: Any, *, key: str = "") -> list[str]:
    """Collect only student-visible strings from screenContent.

    ``imagePrompt`` is a generation/specification field.  Counting it would
    let a Worker appear complete while hiding required classroom language in
    metadata that students never see.
    """

    if key == "imagePrompt":
        return []
    if isinstance(value, dict):
        return [
            text
            for child_key, child in value.items()
            for text in _visible_slot_text(child, key=str(child_key))
        ]
    if isinstance(value, list):
        return [
            text
            for child in value
            for text in _visible_slot_text(child, key=key)
        ]
    return [str(value)] if isinstance(value, (str, int, float)) else []


def _missing_brief_literals(
    slide_row: dict[str, Any],
    candidate: dict[str, Any],
) -> list[str]:
    """Find quoted, frozen screen strings absent from visible candidate slots."""

    brief = str(slide_row.get("contentBrief") or "")
    required = list(
        dict.fromkeys(
            next(value for value in match.groups() if value is not None)
            for match in _BRIEF_LITERAL_RE.finditer(brief)
        )
    )
    visible = _semantic_literal_text("\n".join(_visible_slot_text(candidate)))
    return [
        literal
        for literal in required
        if (needle := _semantic_literal_text(literal)) and needle not in visible
    ]


# 冻结提要里点名的课堂用语，最终不该靠模型多抄几次碰运气。模型没抄全
# 时由代码把原文补进可见槽位——但补完必须重新过一遍完整校验，因为版式
# 有字数与行数上限，硬塞可能撑破排版。让校验器当裁判，不靠假设。
# 冻结提要里点名的课堂用语，最终不该靠模型多抄几次碰运气。模型没抄全时
# 由代码补进去——但必须补在这一页教学上真正承载它的槽位，而不是"缺什么
# 就遍历列表找地方塞"。把句型框架拼进最后一道问题，技术校验会过，页面的
# 教学结构却变形了。
#
# 因此只为能明确说清归属的页型建立映射，其余页型一律不猜：
#   append_item —— 作为独立一行加入，绝不并进已有条目
#   fill_output —— 冻结句型就是"学生要说出的句子"，冻结合同优先于模型
_FROZEN_SENTENCE_TARGETS: dict[str, tuple[str, str]] = {
    "warmup": ("questions", "append_item"),
    "text_comprehension": ("questions", "append_item"),
    "visual_prompt": ("outputLine", "fill_output"),
    "semi_open_practice": ("outputLine", "fill_output"),
}


def _repair_missing_literals(
    *,
    page_type: str,
    slide_row: dict[str, Any],
    candidate: dict[str, Any],
    theme_id: str,
    deck_key: str,
    order: int,
    lesson_label: str,
) -> dict[str, Any] | None:
    """把冻结提要点名的课堂用语确定性补进本页型承载它的槽位。

    补完必须重新过一遍完整校验：版式有字数与行数上限，硬塞可能撑破排版。
    校验器是唯一裁判，不靠假设。补不进去就返回 None，交给上层降级。
    """

    missing = _missing_brief_literals(slide_row, candidate)
    if not missing:
        return None
    target = _FROZEN_SENTENCE_TARGETS.get(page_type)
    if target is None:
        return None
    slot, mode = target
    sentence = "　".join(missing)

    if mode == "append_item":
        current = candidate.get(slot)
        if not isinstance(current, list) or not all(
            isinstance(item, str) for item in current
        ):
            return None
        repaired = {**candidate, slot: [*current, sentence]}
    elif mode == "fill_output":
        # 冻结合同点名的句型，本就该出现在"学生要说出的句子"上；
        # 模型写的与冻结不一致时，以冻结为准。
        repaired = {**candidate, slot: sentence}
    else:  # pragma: no cover - 映射表里只有这两种
        return None

    try:
        _validate_page_candidate(
            page_type=page_type,
            slide_row=slide_row,
            candidate=repaired,
            theme_id=theme_id,
            deck_key=deck_key,
            order=order,
            lesson_label=lesson_label,
        )
    except (ValueError, KeyError, TypeError):
        return None
    return repaired


def _validate_page_candidate(
    *,
    page_type: str,
    slide_row: dict[str, Any],
    candidate: dict[str, Any],
    theme_id: str,
    deck_key: str,
    order: int,
    lesson_label: str,
) -> None:
    missing = _missing_brief_literals(slide_row, candidate)
    if missing:
        raise ValueError(
            "冻结内容提要中以引号点名的可见文字未完整保留："
            + "、".join(missing[:8])
        )
    slide = build_slide(
        deck_key,
        theme_id,
        {**slide_row, "screenContent": candidate, "pageType": page_type},
        order=order,
        lesson_label=lesson_label,
    )
    layout_warnings = list(
        slide.get("content", {}).get("template", {}).get("layoutWarnings") or []
    )
    if layout_warnings:
        raise ValueError(str(layout_warnings[0]))
    overflow = [
        issue
        for issue in text_overflow_issues({"slides": [slide]})
        if {
            "horizontal",
            "vertical",
            "unexpectedWrap",
        }
        & set(issue.get("detail", {}).get("overflowTypes") or [])
    ]
    if overflow:
        issue = overflow[0]
        slot = str(issue.get("templateSlot") or "文字区域")
        kinds = "、".join(issue.get("detail", {}).get("overflowTypes") or [])
        raise ValueError(f"页面文字容量超过 {slot} 的可见边界（{kinds or '溢出'}）")


def _review_page_slot_semantics(
    *,
    contract: dict[str, Any],
    slide_row: dict[str, Any],
    order: int,
    candidate: dict[str, Any],
    review_call: ModelCall,
) -> tuple[list[str], list[str]]:
    """Critic 只作否决，不直接写页槽，修正仍交回单页 Worker。"""

    messages = [
        {
            "role": "system",
            "content": (
                "你是PPT单页发布前语义审查者，不负责生成、润色或改写。"
                "只判断候选screenContent是否完整落实冻结大纲中本页明确要求，"
                "且没有加入材料和教师要求之外的事实。允许压缩措辞、合并同义表达，"
                "但编号列出的不同目标、不同问题、否定条件和教师点名内容不得遗漏或偷换。"
                "teacherNotes是教师操作提示，不要求显示在学生页面。若needsImage=true，"
                "当前阶段只要求候选保留与imageTeachingPurpose一致的imagePrompt；"
                "总合同不要求自动嵌入图片二进制。"
                "输出严格JSON：approved为布尔值；missing_requirements和"
                "unauthorized_changes为简短字符串数组。只有两个数组都为空时"
                "approved才能为true。不要输出修正稿。"
            ),
        },
        {
            "role": "user",
            "content": json.dumps(
                {
                    "teacher_requirement": str(
                        contract.get("requirement") or ""
                    )[:8_000],
                    "page_number": order,
                    "page_contract": {
                        "pageType": slide_row.get("pageType"),
                        "requestedPageType": slide_row.get(
                            "requestedPageType"
                        ),
                        "title": slide_row.get("title"),
                        "teachingPurpose": slide_row.get("teachingPurpose"),
                        "contentBrief": slide_row.get("contentBrief"),
                        "needsImage": bool(slide_row.get("needsImage")),
                        "imageTeachingPurpose": slide_row.get(
                            "imageTeachingPurpose"
                        ),
                        "coverageRefs": list(
                            slide_row.get("coverageRefs") or []
                        ),
                    },
                    "candidate_screen_content": candidate,
                },
                ensure_ascii=False,
                separators=(",", ":"),
            ),
        },
    ]
    raw = review_call(messages)
    try:
        parsed = _parse_model_json(raw)
    except (ValueError, TypeError, json.JSONDecodeError) as exc:
        raise PageSemanticReviewError(
            f"第 {order} 页发布前语义审查没有返回可读取的 JSON。"
        ) from exc

    def _issues(value: Any) -> list[str]:
        if isinstance(value, str):
            return [value] if value.strip() else []
        if isinstance(value, list):
            return [str(item).strip() for item in value if str(item).strip()]
        return []

    missing = _issues(parsed.get("missing_requirements"))
    unauthorized = _issues(parsed.get("unauthorized_changes"))
    if parsed.get("approved") is True and not missing and not unauthorized:
        return [], []
    return missing or ["审查者未确认本页完整落实冻结大纲"], unauthorized


def _apply_frozen_image_policy(
    page_type: str,
    slide_row: dict[str, Any],
    slots: dict[str, Any],
) -> dict[str, Any]:
    """Keep imagePrompt iff the frozen outline authorized a real image slot."""

    normalized = dict(slots)
    needs_image = bool(slide_row.get("needsImage"))
    if not needs_image or page_type not in IMAGE_SLOT_BY_PAGE_TYPE:
        # 槽位内容属于当前页已经生成的真实阶段结果，断点必须逐字段保留；
        # 是否实际发起图片请求由冻结大纲的 imageRequirement 决定。过去
        # 在这里删除 imagePrompt 会让 slots_ready 断点不再等于模型结果，
        # 页内续做时无法精确恢复。
        return normalized
    prompt = str(normalized.get("imagePrompt") or "").strip()
    if not prompt:
        prompt = str(
            slide_row.get("imageTeachingPurpose")
            or slide_row.get("contentBrief")
            or slide_row.get("teachingPurpose")
            or slide_row.get("title")
            or "课堂教学配图"
        ).strip()
    normalized["imagePrompt"] = prompt
    return normalized


def _structured_materials(materials_text: str) -> dict[str, Any]:
    """读取已经脱敏并序列化的课堂材料；解析失败时安静退回模型链路。"""

    try:
        value = json.loads(str(materials_text or "").strip())
    except (json.JSONDecodeError, TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _structured_vocab_items(materials_text: str) -> list[dict[str, str]]:
    """从材料合同的两种兼容位置读取生词，只在此处做字段归一化。"""

    payload = _structured_materials(materials_text)
    raw_vocab = payload.get("vocab_list")
    if not isinstance(raw_vocab, list):
        teaching = payload.get("teaching_content")
        raw_vocab = (
            teaching.get("vocab_list")
            if isinstance(teaching, dict)
            else None
        )
    if not isinstance(raw_vocab, list):
        return []
    return [
        word
        for value in raw_vocab
        if (word := _normalize_word_item(value)) is not None
    ]


def _material_objective_slots(
    page_type: str,
    slide_row: dict[str, Any],
    materials_text: str,
) -> dict[str, Any] | None:
    """教材有显式学习目标时直接填充目标页，避免模型改写冻结文本。

    只有教材中的每条中文目标都能在已确认的 ``contentBrief`` 中找到时
    才启用；教师改过目标或教材没有稳定的编号目标段时，安静退回
    Worker + Critic。这样教材原文只是可验证的结构化来源，不会反过来
    覆盖教师已经确认的页面合同。
    """

    if page_type != "objectives":
        return None
    payload = _structured_materials(materials_text)
    lesson_text = payload.get("lesson_text")
    if not isinstance(lesson_text, str):
        teaching = payload.get("teaching_content")
        lesson_text = (
            teaching.get("lesson_text")
            if isinstance(teaching, dict)
            else None
        )
    if not isinstance(lesson_text, str) or not lesson_text.strip():
        return None

    start = re.search(
        r"(?mi)^\s*(?:学习目标(?:\s+Learning objectives)?|Learning objectives)\s*$",
        lesson_text,
    )
    if start is None:
        return None
    following = lesson_text[start.end():]
    lines = [line.strip() for line in following.splitlines() if line.strip()]
    objectives: list[dict[str, str]] = []
    index = 0
    while index < len(lines):
        match = re.match(r"^(\d{1,2})\s*[.．、]\s*(.+?)\s*$", lines[index])
        if match is None:
            # 目标是紧跟标题的连续编号段。后面教材即使还有其他
            # 编号练习，也不能跨过中间的非编号内容把它们并入目标。
            break
        number = match.group(1)
        zh = match.group(2).strip()
        en = ""
        if index + 1 < len(lines) and not re.match(
            r"^\d{1,2}\s*[.．、]", lines[index + 1]
        ):
            en = lines[index + 1].strip()
            index += 1
        objectives.append({"number": number, "zh": zh, "en": en})
        index += 1

    if not 1 <= len(objectives) <= 3:
        return None

    def semantic_text(value: str) -> str:
        return re.sub(r"[\s。；;，,：:、.!！?？'\"“”‘’]", "", value)

    frozen_brief = semantic_text(str(slide_row.get("contentBrief") or ""))
    if not frozen_brief or any(
        semantic_text(item["zh"]) not in frozen_brief for item in objectives
    ):
        return None

    brief = str(slide_row.get("contentBrief") or "")
    include_english = bool(
        re.search(r"英文|英语|英译|中英|English|bilingual", brief, re.I)
    )
    slots: dict[str, Any] = {
        "title": str(slide_row.get("title") or "教学目标"),
        "goal": str(
            slide_row.get("teachingPurpose")
            or "完成以上学习目标"
        ),
    }
    prefixes = ("vocab", "grammar", "text")
    for prefix, objective in zip(prefixes, objectives):
        slots[f"{prefix}Head"] = f"目标 {objective['number']}"
        body = objective["zh"]
        if include_english and objective["en"]:
            body = f"{body}\n{objective['en']}"
        slots[f"{prefix}Body"] = body
    return slots


def _material_vocab_slots(
    page_type: str,
    slide_row: dict[str, Any],
    materials_text: str,
) -> dict[str, Any] | None:
    """生词表已有结构化材料时直接填槽，避免模型改名或漏掉 ``words``。"""

    if page_type not in {"vocab_overview", "vocab_review"}:
        return None
    normalized = _structured_vocab_items(materials_text)
    if not normalized:
        return None
    requested = [
        str(ref).split(":", 1)[1]
        for ref in slide_row.get("coverageRefs") or []
        if str(ref).startswith("vocab:") and ":" in str(ref)
    ]
    by_hanzi = {word["hanzi"]: word for word in normalized}
    selected = [by_hanzi[word] for word in requested if word in by_hanzi]
    if not selected:
        selected = normalized
    if page_type == "vocab_overview":
        selected = selected[:8]
        if len(selected) < 3:
            return None
        return {"words": selected}
    selected = selected[:6]
    if len(selected) < 4:
        return None
    return {
        "instruction": "看字读词：两人一组，互相检查",
        "words": [
            {"hanzi": word["hanzi"], "pinyin": word["pinyin"]}
            for word in selected
        ],
    }


def _material_visual_vocab_slots(
    page_type: str,
    slide_row: dict[str, Any],
    materials_text: str,
) -> dict[str, Any] | None:
    """Fill a visual vocabulary page from structured, teacher-provided material."""

    coverage_refs = [
        str(ref).strip()
        for ref in slide_row.get("coverageRefs") or []
        if str(ref).strip()
    ]
    if (
        page_type != "visual_prompt"
        or not bool(slide_row.get("needsImage"))
        or not 2 <= len(coverage_refs) <= 4
        or not all(ref.startswith("vocab:") for ref in coverage_refs)
    ):
        return None
    normalized = _structured_vocab_items(materials_text)
    if not normalized:
        return None
    by_hanzi = {word["hanzi"]: word for word in normalized}
    requested = [ref.split(":", 1)[1] for ref in coverage_refs]
    if any(word not in by_hanzi for word in requested):
        return None
    selected = [by_hanzi[word] for word in requested]
    return {
        "title": str(slide_row.get("title") or "看图认读"),
        "instruction": "看图认读下面的词语",
        "prompts": [
            " ".join(
                value
                for value in (word["hanzi"], word["pinyin"])
                if value
            )
            for word in selected
        ],
        "outputLine": "请看图读出这些词语。",
        "imagePrompt": str(
            slide_row.get("imageTeachingPurpose")
            or slide_row.get("contentBrief")
            or slide_row.get("teachingPurpose")
            or "课堂教学配图"
        ),
    }


def _material_dialogue_slots(
    page_type: str,
    slide_row: dict[str, Any],
    materials_text: str,
) -> dict[str, Any] | None:
    """课文材料已有角色台词时直接填槽，避免模型漏写 ``lines``。

    对话模板一次最多容纳四行。较长台词按句号拆开后取本页开头四行，
    内容和角色均来自上传材料；拼音仅做确定性转写，不再消耗模型调用。
    """

    if page_type != "text_dialogue":
        return None
    payload = _structured_materials(materials_text)
    lesson_text = payload.get("lesson_text")
    if not isinstance(lesson_text, str):
        teaching = payload.get("teaching_content")
        lesson_text = (
            teaching.get("lesson_text")
            if isinstance(teaching, dict)
            else None
        )
    if not isinstance(lesson_text, str) or not lesson_text.strip():
        return None

    target = ""
    for ref in slide_row.get("coverageRefs") or []:
        text = str(ref).strip()
        if text.startswith("text:"):
            target = text.split(":", 1)[1].strip()
            break
    if not target:
        match = re.search(r"课文\s*\d+", str(slide_row.get("title") or ""))
        target = match.group(0).replace(" ", "") if match else ""

    section = lesson_text
    if target:
        marker = re.search(
            rf"(?m)^\s*{re.escape(target)}\s*[：:]?\s*$",
            lesson_text,
        )
        if marker:
            following = lesson_text[marker.end():]
            next_marker = re.search(r"(?m)^\s*课文\s*\d+\s*[：:]?\s*$", following)
            section = following[: next_marker.start()] if next_marker else following

    parsed_lines: list[dict[str, str]] = []
    for raw_line in section.splitlines():
        match = re.match(r"^\s*([^：:\n]{1,12})[：:]\s*(.+?)\s*$", raw_line)
        if not match:
            continue
        speaker, utterance = match.group(1).strip(), match.group(2).strip()
        pieces = [
            piece.strip()
            for piece in re.findall(r"[^。！？!?]+[。！？!?]?", utterance)
            if piece.strip()
        ]
        for piece in pieces or [utterance]:
            parsed_lines.append({"speaker": speaker, "zh": piece})
    if len(parsed_lines) < 2:
        return None

    try:
        from pypinyin import Style, lazy_pinyin
    except ImportError:
        return None

    lines = []
    for item in parsed_lines[:4]:
        lines.append(
            {
                **item,
                "pinyin": " ".join(
                    lazy_pinyin(
                        item["zh"],
                        style=Style.TONE,
                        neutral_tone_with_five=False,
                    )
                ),
            }
        )
    return {"lines": lines}


def _describe_slot_error(exc: BaseException) -> str:
    """把 KeyError('title') 这类裸异常翻译成模型能读懂的修复指令。"""

    if isinstance(exc, KeyError):
        return f"缺少必填槽位字段 {exc}，请按槽位说明书补齐该字段"
    return str(exc)


def _fit_slides_to_exact_count(
    slides: list[dict[str, Any]],
    target_count: int,
) -> list[dict[str, Any]]:
    """模型两次仍不遵守明确页数时，确定性压缩/扩展为教师要求的页数。

    这是待确认文字大纲的兜底，不是最终页面生成器。压缩时按原顺序合并
    相邻页面并汇总教学覆盖；扩展时在总结页前加入基于现有教学点的动态
    操练页。这样页数偏差不会让整轮归零，教师仍能看到并继续修改大纲。
    """

    wanted = int(target_count)
    source = [dict(item) for item in slides if isinstance(item, dict)]
    if wanted <= 0 or not source or len(source) == wanted:
        return source

    def unique_text(values: list[Any]) -> list[str]:
        result: list[str] = []
        for value in values:
            text = str(value or "").strip()
            if text and text not in result:
                result.append(text)
        return result

    if len(source) > wanted:
        fitted: list[dict[str, Any]] = []
        source_count = len(source)
        for index in range(wanted):
            start = index * source_count // wanted
            end = (index + 1) * source_count // wanted
            group = source[start:end]
            primary = dict(group[0])
            if len(group) == 1:
                fitted.append(primary)
                continue
            titles = unique_text([item.get("title") for item in group])
            purposes = unique_text(
                [item.get("teachingPurpose") for item in group]
            )
            briefs = unique_text(
                [
                    item.get("contentBrief") or item.get("title")
                    for item in group
                ]
            )
            coverage_refs = unique_text(
                [
                    ref
                    for item in group
                    for ref in (item.get("coverageRefs") or [])
                ]
            )
            teacher_notes = unique_text(
                [item.get("teacherNotes") for item in group]
            )
            primary.update(
                {
                    "slideKey": (
                        f"{str(group[0].get('slideKey') or f'page-{start + 1}')}"
                        f"-merged-{index + 1}"
                    ),
                    # 合并页内容容量不可再假装仍符合某个窄槽位；交给主题锁
                    # 下的动态页生成器现场排版。
                    "pageType": "dynamic",
                    "requestedPageType": str(
                        group[0].get("pageType")
                        or group[0].get("requestedPageType")
                        or ""
                    ),
                    "title": (
                        " / ".join(titles)
                        if len(titles) <= 2
                        else f"{titles[0]} / … / {titles[-1]}"
                    ),
                    "teachingPurpose": "；".join(purposes),
                    "contentBrief": "；".join(briefs),
                    "screenContent": {},
                    "teacherNotes": "；".join(teacher_notes),
                    "assetRequirements": [
                        requirement
                        for item in group
                        for requirement in (
                            item.get("assetRequirements") or []
                        )
                    ],
                    "needsImage": False,
                    "imageTeachingPurpose": "",
                    "imageCriticality": "none",
                    "coverageRefs": coverage_refs,
                }
            )
            fitted.append(primary)
        return fitted

    fitted = list(source)
    required_refs = unique_text(
        [
            ref
            for item in source
            for ref in (item.get("coverageRefs") or [])
        ]
    )
    insert_at = (
        len(fitted) - 1
        if str(fitted[-1].get("pageType") or "") in {"summary", "assessment"}
        else len(fitted)
    )
    seed_pool = fitted[:insert_at] or fitted
    extension_index = 1
    while len(fitted) < wanted:
        seed = seed_pool[(extension_index - 1) % len(seed_pool)]
        seed_title = str(seed.get("title") or "本课核心内容")
        fitted.insert(
            insert_at,
            {
                "slideKey": f"auto-extension-{extension_index}",
                "pageType": "dynamic",
                "requestedPageType": str(seed.get("pageType") or ""),
                "title": f"巩固与应用 {extension_index}：{seed_title}",
                "teachingPurpose": "围绕本课核心语言点增加一次可观察输出。",
                "module": str(seed.get("module") or "practice"),
                "contentBrief": (
                    f"基于“{seed_title}”设计递进操练、反馈与简短迁移任务。"
                ),
                "screenContent": {},
                "teacherNotes": "页数兜底生成的待确认操练页，可由教师继续修改。",
                "assetRequirements": [],
                "needsImage": False,
                "imageTeachingPurpose": "",
                "imageCriticality": "none",
                "coverageRefs": required_refs,
            },
        )
        insert_at += 1
        extension_index += 1
    return fitted


def draft_outline(
    *,
    requirement: str,
    materials_text: str,
    deck_key: str,
    title_hint: str = "",
    lesson_label_hint: str = "",
    page_count: int | None = None,
    page_spec: Any = None,
    created_at: str,
    model_call: ModelCall | None = None,
) -> dict[str, Any]:
    """一次轻量 LLM 调用产出大纲并冻结成合同（不含具体槽位内容）。

    合同校验失败时带错误反馈重试一次；两次失败抛 BlueprintError。
    """

    call = model_call or _default_model_call
    system = (
        _OUTLINE_SYSTEM_PROMPT
        .replace("{TEMPLATE_SELECTION_LOGIC}", template_selection_manual())
        .replace("{PAGE_TYPE_MENU}", _page_type_menu())
    )
    # 页数约束保真：区间/上下界/约数不许压成"正好N页"（例：
    # "20到22页"被强行锁成22）。exact 之外的语义由大纲阶段如实转述。
    if page_spec is not None and getattr(page_spec, "kind", "none") not in {
        "none", "exact",
    }:
        kind = page_spec.kind
        if kind == "range":
            page_directive = (
                f"教师要求 {page_spec.low} 到 {page_spec.high} 页之间，"
                f"slides 数组页数必须落在该区间。"
            )
        elif kind == "min":
            page_directive = (
                f"教师要求至少 {page_spec.low} 页，"
                f"slides 数组不得少于 {page_spec.low} 页。"
            )
        elif kind == "max":
            page_directive = (
                f"教师要求不超过 {page_spec.high} 页，"
                f"slides 数组不得多于 {page_spec.high} 页。"
            )
        else:  # approx
            page_directive = (
                f"教师要求约 {page_spec.value} 页（允许 ±2 页），"
                f"以教学流程完整为先。"
            )
    elif page_count:
        page_directive = (
            f"教师明确要求 {page_count} 页，slides 数组必须正好 {page_count} 页。"
        )
    else:
        page_directive = "教师没有指定页数：按教学流程决定，一般 14-24 页。"
    user = (
        f"教师要求：\n{requirement.strip()}\n\n"
        f"{page_directive}\n\n"
        f"本课上传材料（未提供则按教师要求设计，不得编造材料内容）：\n"
        f"{materials_text.strip() or '（无）'}"
    )
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]
    last_error = ""
    for attempt in (1, 2):
        # 文本模型即使声明 JSON mode，仍可能返回缺逗号的长 JSON。
        # 第二次带着合同错误交给同一文本模型修复；视觉模型只处理图片，
        # 不得作为文本生成的备用模型。
        active_call = (
            _default_repair_model_call
            if attempt == 2 and call is _default_model_call
            else call
        )
        raw = active_call(messages)
        try:
            parsed = _parse_model_json(raw)
            parsed_slides = parsed.get("slides") or parsed.get("pages")
            if isinstance(parsed_slides, list):
                normalized_slides: list[Any] = []
                for raw_slide in parsed_slides:
                    if not isinstance(raw_slide, dict):
                        normalized_slides.append(raw_slide)
                        continue
                    slide = dict(raw_slide)
                    requested_page_type = str(
                        slide.get("pageType") or slide.get("template") or ""
                    ).strip()
                    if requested_page_type and requested_page_type not in TEMPLATES:
                        slide["requestedPageType"] = requested_page_type
                        slide["pageType"] = "dynamic"
                    normalized_slides.append(slide)
                parsed_slides = normalized_slides
                # 第一次仍把页数偏差反馈给同一文本模型修复；第二次若模型
                # 继续无视明确页数，则不能让整轮归零。先把它已经设计出的
                # 内容按原顺序确定性收敛为教师要求的待确认大纲。
                if (
                    attempt == 2
                    and page_count is not None
                    and len(parsed_slides) != int(page_count)
                ):
                    parsed_slides = _fit_slides_to_exact_count(
                        parsed_slides,
                        int(page_count),
                    )
            outline = {
                "logicalDeckId": deck_key,
                "title": str(parsed.get("title") or title_hint or "综合课课件").strip(),
                "lessonLabel": str(
                    parsed.get("lessonLabel")
                    or lesson_label_hint
                    or parsed.get("title")
                    or ""
                ).strip(),
                "requirement": requirement,
                "createdAt": created_at,
                "coverageRequirements": parsed.get("coverageRequirements"),
                "slides": parsed_slides,
            }
            contract = freeze_outline_contract(
                outline,
                confirmed_page_count=page_count,
                page_count_source="teacher" if page_count else None,
                confirmed_at=created_at,
            )
            return contract
        except (ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
            last_error = _describe_slot_error(exc)
            LOGGER.warning(
                "PPT outline contract validation failed on attempt %s: %s",
                attempt,
                last_error[:1_500],
            )
            if attempt == 1:
                messages = [
                    *messages,
                    {"role": "assistant", "content": raw[:20_000]},
                    {
                        "role": "user",
                        "content": (
                            "上面的大纲没有通过合同校验，请修正后重新输出完整 JSON"
                            f"（只输出 JSON）。校验错误：{last_error[:1_500]}"
                        ),
                    },
                ]
    raise BlueprintError(
        f"课件大纲两次都没有通过合同校验，本轮未生成任何版本。最后错误：{last_error[:600]}"
    )


def fill_page_slots(
    *,
    contract: dict[str, Any],
    slide_row: dict[str, Any],
    materials_text: str,
    theme_id: str,
    deck_key: str,
    order: int,
    model_call: ModelCall | None = None,
    semantic_review_call: ModelCall | None = None,
    on_semantic_shortfall: Callable[[tuple[str, ...]], None] | None = None,
) -> dict[str, Any]:
    """为合同中的一页生成槽位内容。

    合同里已带 screenContent 的页面直接返回（零 LLM 调用）。
    模型页先做 JSON 可解析检查，再由独立 Critic 对照冻结大纲审查
    是否漏项或擅自扩写。Critic 只有否决权；需要修正时仍交回本页
    Worker 重写，不能自己越权改槽位。
    """

    page_type = str(slide_row["pageType"])
    lesson_label = str(contract.get("lessonLabel") or contract.get("title") or "")
    preset = slide_row.get("screenContent")
    if isinstance(preset, dict) and preset:
        normalized_preset = _apply_frozen_image_policy(
            page_type,
            slide_row,
            dict(preset),
        )
        return normalized_preset

    material_slots = _material_objective_slots(
        page_type,
        slide_row,
        materials_text,
    )
    if material_slots is None:
        material_slots = _material_vocab_slots(page_type, slide_row, materials_text)
    if material_slots is None:
        material_slots = _material_visual_vocab_slots(
            page_type,
            slide_row,
            materials_text,
        )
    if material_slots is None:
        material_slots = _material_dialogue_slots(
            page_type,
            slide_row,
            materials_text,
        )
    if material_slots is not None:
        normalized_material_slots = _apply_frozen_image_policy(
            page_type,
            slide_row,
            material_slots,
        )
        try:
            _validate_page_candidate(
                page_type=page_type,
                slide_row=slide_row,
                candidate=normalized_material_slots,
                theme_id=theme_id,
                deck_key=deck_key,
                order=order,
                lesson_label=lesson_label,
            )
        except (ValueError, KeyError, TypeError) as exc:
            raise BlueprintError(
                f"第 {order} 页（{slide_row.get('title')}）的材料直接填充"
                f"没有通过冻结页型容量校验：{str(exc)[:800]}"
            ) from exc
        return normalized_material_slots

    call = model_call or _default_model_call
    review_call = semantic_review_call
    if review_call is None and model_call is None:
        review_call = _default_semantic_review_call
    spec = TEMPLATE_SLOT_SPECS.get(page_type)
    if spec is None:
        raise BlueprintError(f"未知页型：{page_type}")
    system = _SLOTS_SYSTEM_PROMPT.replace("{SLOT_SPEC}", f"{page_type}：{spec}")
    user = (
        f"课题：{contract.get('title')}（{lesson_label}）\n"
        f"教师要求：\n{str(contract.get('requirement') or '').strip()}\n\n"
        f"本页（第 {order} 页 / 共 {len(contract['slides'])} 页）：\n"
        f"- 页面标题：{slide_row.get('title')}\n"
        f"- 教学目的：{slide_row.get('teachingPurpose') or '（未写）'}\n"
        f"- 内容提要：{slide_row.get('contentBrief') or '（未写，按标题与教学目的设计）'}\n"
        f"- 是否需要图片：{'是' if slide_row.get('needsImage') else '否'}\n"
        f"- 图片教学作用：{slide_row.get('imageTeachingPurpose') or '（无，不得配图）'}\n"
        f"- 图片重要性：{slide_row.get('imageCriticality') or 'none'}\n"
        f"- 覆盖教学点：{'、'.join(slide_row.get('coverageRefs') or []) or '（无）'}\n\n"
        f"本课上传材料节选：\n{materials_text.strip()[:6_000] or '（无）'}"
    )
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]
    last_error = ""
    # 三次，不是两次。冻结提要里带引号的可见文字必须逐字重现；遇到
    # “他是/她是……人”这类含斜杠与省略号的句子，模型两次抄不全就会
    # 让整页失败，一份课件会因此丢掉大半的页。每次都
    # 把具体错处回灌给模型，多给一次机会的成本远低于教师拿不到课件。
    for attempt in (1, 2, 3):
        raw = call(messages)
        try:
            parsed = _parse_model_json(raw)
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            last_error = _describe_slot_error(exc)
            if attempt < 3:
                messages = [
                    *messages,
                    {"role": "assistant", "content": raw[:12_000]},
                    {
                        "role": "user",
                        "content": (
                            "上一次输出不是可读取的 JSON 对象，请重新输出"
                            "本页槽位 JSON（只输出槽位字段本身，不要包 "
                            "screenContent 外壳）。"
                            f"解析错误：{last_error[:1_200]}"
                        ),
                    },
                ]
            continue
        candidate = _apply_frozen_image_policy(
            page_type,
            slide_row,
            _normalize_slots(page_type, parsed),
        )
        try:
            # 结构验收必须早于语义 Critic。否则“语义完整但数组数量/必填槽位
            # 不可排版”的候选会先被 Critic 放行，直到逐页管线才降级成另一
            # 个页型，甚至丢失冻结的图片任务。
            _validate_page_candidate(
                page_type=page_type,
                slide_row=slide_row,
                candidate=candidate,
                theme_id=theme_id,
                deck_key=deck_key,
                order=order,
                lesson_label=lesson_label,
            )
        except (ValueError, KeyError, TypeError) as exc:
            last_error = str(exc)[:1_200]
            # 只差冻结提要里点名的课堂用语时，代码直接补进可见槽位，
            # 不再让模型多抄一次碰运气。补完仍要过完整校验才算数。
            repaired = _repair_missing_literals(
                page_type=page_type,
                slide_row=slide_row,
                candidate=candidate,
                theme_id=theme_id,
                deck_key=deck_key,
                order=order,
                lesson_label=lesson_label,
            )
            if repaired is not None:
                candidate = repaired
            else:
                if attempt < 3:
                    messages = [
                        *messages,
                        {"role": "assistant", "content": raw[:12_000]},
                        {
                            "role": "user",
                            "content": (
                                "上一次 JSON 可以读取，但没有通过当前冻结页型的"
                                "槽位结构校验。请保持本页内容与页型不变，按槽位"
                                "说明书补齐或修正字段后，重新输出完整screenContent。"
                                f"结构错误：{last_error}"
                            ),
                        },
                    ]
                    continue
                raise BlueprintError(
                    f"第 {order} 页（{slide_row.get('title')}）三次都没有通过"
                    f"冻结页型槽位结构校验：{last_error}"
                ) from exc
        if review_call is None:
            return candidate
        missing, unauthorized = _review_page_slot_semantics(
            contract=contract,
            slide_row=slide_row,
            order=order,
            candidate=candidate,
            review_call=review_call,
        )
        if not missing and not unauthorized:
            return candidate
        last_error = "；".join([*missing, *unauthorized])[:1_200]
        if attempt < 3:
            messages = [
                *messages,
                {"role": "assistant", "content": raw[:12_000]},
                {
                    "role": "user",
                    "content": (
                        "发布前语义审查发现上一稿漏项或越界。请仍按同一页型的"
                        "槽位说明重新输出完整screenContent，只修正本页，不新增页面、"
                        "不改变教师确认内容。审查意见："
                        f"{last_error}"
                    ),
                },
            ]
            continue
        notes = tuple(dict.fromkeys((*missing, *unauthorized)))
        if on_semantic_shortfall is not None:
            # 这一页结构合法，只是没把冻结大纲要求的内容覆盖全。保留模型
            # 这一版并让上层如实告诉教师少了什么，好过让一页的覆盖不全
            # 杀死整份课件（例：第 2 页少列两条目标，
            # 19 页停在 1/19）。
            on_semantic_shortfall(notes)
            return candidate
        raise PageSemanticReviewError(
            f"第 {order} 页（{slide_row.get('title')}）三次都没有通过"
            f"冻结大纲语义审查：{last_error}",
            candidate=candidate,
            review_notes=notes,
        )
    raise BlueprintError(
        f"第 {order} 页（{slide_row.get('title')}）三次都没有返回可读取的 JSON："
        f"{last_error[:400]}"
    )


def _default_model_call(messages: list[dict[str, Any]]) -> str:
    try:
        return llm.chat_completion(
            messages, temperature=0.3, max_tokens=16_000, json_mode=True
        )
    except llm.LLMError as exc:
        raise BlueprintError(
            f"文本模型本轮没有完成课件蓝图，系统未生成任何版本：{exc}"
        ) from exc


def _default_semantic_review_call(messages: list[dict[str, Any]]) -> str:
    try:
        return llm.chat_completion(
            messages,
            temperature=0.0,
            max_tokens=1_500,
            json_mode=True,
        )
    except llm.LLMError as exc:
        raise PageSemanticReviewError(
            f"单页发布前语义审查本轮没有完成：{exc}"
        ) from exc


def _default_repair_model_call(messages: list[dict[str, Any]]) -> str:
    """大纲合同失败后，交给同一文本模型带错误信息修复一次。"""

    try:
        return llm.chat_completion(
            messages,
            temperature=0.2,
            max_tokens=16_000,
            json_mode=True,
        )
    except llm.LLMError as exc:
        raise BlueprintError(
            f"文本模型本轮没有完成课件蓝图修复，系统未生成任何版本：{exc}"
        ) from exc


__all__ = [
    "BlueprintError",
    "PageSemanticReviewError",
    "PAGE_TYPE_FAMILIES",
    "TEMPLATE_SLOT_SPECS",
    "draft_outline",
    "fill_page_slots",
    "slot_manual",
    "template_selection_manual",
]
