"""VR 场景课件的“互动积木”（光点击、出声太单薄，要有弹窗这类交互；
老师在提示词里要什么互动，智能体就用这些积木搭）。

不让模型现写网页代码：每种互动是网页模板里写好、测好的一块，智能体只填内容；这里校验内容、给每句中文标拼音
（pinyin_std），网页按顺序一块块往下走。积木：

  observe    观察：点齐场景里的圆点，看词卡（汉字、拼音、英文、朗读）
  explore    探索：点挂了句子的圆点，听句子
  dialogue   对话：点某个圆点（如老板）弹出对话，一句句播；学生演的那个角色的句子由学生自己说，可以录音回放对比
  quiz       选择题：点某个圆点弹出（at），或者按顺序一道道弹；答对加星，答错给提示
  order      连词成句：把打乱的词块按顺序点（或拖）进句子
  fill       选词填空：句子里一个空，从几个词里选
  shopping   购物：按清单去对应的摊位买（选数量放进购物篮），篮子里自动算钱，结账时说出一共多少钱
  challenge  挑战：听读音、看拼音，转视角找到对应的东西

另外有“设置”：显不显示拼音、英文，投影用大字，计不计时，要不要镜头自动转到下一个要点的地方。
"""
from __future__ import annotations

import re
import unicodedata

import pinyin_std

TYPES = ("observe", "explore", "dialogue", "quiz", "order", "fill", "shopping", "challenge")
NAMES = {"observe": "观察", "explore": "探索", "dialogue": "对话", "quiz": "小测", "order": "连词成句", "fill": "选词填空",
         "shopping": "购物", "challenge": "挑战"}
MAX_ACTIVITIES = 8
BLANK = re.compile(r"（\s*）|\(\s*\)|_{2,}")
SETTINGS = {"show_pinyin": True, "show_english": True, "big_text": False, "timer": False, "guide": True,
            "effects": True}   # effects：纵深晃动、飘云、光点（老电脑卡就关）


class ActivityError(ValueError):
    """给老师、给智能体看的：说清楚哪里不对、怎么改。"""


def _text(value, limit: int, what: str, *, need: bool = True) -> str:
    text = re.sub(r"\s+", " ", unicodedata.normalize("NFC", str(value if value is not None else ""))).strip()
    if need and not text:
        raise ActivityError(f"{what}是空的。")
    if len(text) > limit:
        raise ActivityError(f"{what}太长了（{len(text)} 个字），最多 {limit} 个字。")
    return text


def _list(value, low: int, high: int, what: str) -> list:
    if not isinstance(value, list) or not low <= len(value) <= high:
        count = len(value) if isinstance(value, list) else 0
        raise ActivityError(f"{what}要有 {low}—{high} 项，现在是 {count} 项。")
    return value


def _at(raw, places: dict, what: str, *, need: bool = False) -> str:
    """活动挂在哪个圆点上：要是场景里放了、而且找到了位置的东西。"""
    name = _text(raw, 8, what, need=need)
    if not name:
        return ""
    if name not in places:
        raise ActivityError(f"{what}“{name}”不在场景里放的东西里（放了：{'、'.join(places) or '无'}）。")
    if not places[name]:
        raise ActivityError(f"{what}“{name}”在图里没找到位置，挂不上；先用 positions 给它位置，或换一样东西。")
    return name


def _number(raw, what: str, low: float, high: float) -> float:
    try:
        value = float(raw)
    except (TypeError, ValueError):
        raise ActivityError(f"{what}要写数字。") from None
    if not low <= value <= high:
        raise ActivityError(f"{what}要在 {low:g}—{high:g} 之间（现在是 {value:g}）。")
    return round(value, 2)


def read_settings(raw) -> dict:
    raw = raw if isinstance(raw, dict) else {}
    return {key: bool(raw[key]) if key in raw and raw[key] is not None else default for key, default in SETTINGS.items()}


def read_activities(raw, items: list[dict]) -> list[dict]:
    """items 是放好位置的东西 [{hz, x, ...}]。raw 不给：观察 →（有句子就）探索 →（够 3 个圆点就）挑战。"""
    places = {item["hz"]: item.get("x") is not None for item in items}
    shown = sum(places.values())
    if not raw:
        out = [{"type": "observe"}]
        if any(item.get("sentences") for item in items if item.get("x") is not None):
            out.append({"type": "explore"})
        if shown >= 3:
            out.append({"type": "challenge", "count": min(5, shown)})
        return [{**a, "title": NAMES[a["type"]]} for a in out]
    _list(raw, 1, MAX_ACTIVITIES, "活动")
    out = []
    for n, act in enumerate(raw, 1):
        if not isinstance(act, dict) or act.get("type") not in TYPES:
            raise ActivityError(f"第 {n} 个活动的种类不对：只有 {'、'.join(f'{t}（{NAMES[t]}）' for t in TYPES)}。")
        kind = act["type"]
        where = f"第 {n} 个活动（{NAMES[kind]}）"
        title = _text(act.get("title"), 10, f"{where}的标题", need=False) or NAMES[kind]
        out.append({"type": kind, "title": title, **READERS[kind](act, places, items, where)})
    return out


def _observe(act, places, items, where):
    return {}


def _explore(act, places, items, where):
    if not any(item.get("sentences") for item in items if item.get("x") is not None):
        raise ActivityError(f"{where}：场景里的东西都没挂句子（sentences），没什么可听的。")
    return {}


def _dialogue(act, places, items, where):
    lines = []
    for i, line in enumerate(_list(act.get("lines"), 2, 12, f"{where}的对话"), 1):
        line = line if isinstance(line, dict) else {}
        lines.append({"who": _text(line.get("who"), 6, f"{where}第 {i} 句是谁说的"),
                      "text": _text(line.get("text"), 40, f"{where}第 {i} 句")})
    roles = list(dict.fromkeys(line["who"] for line in lines))
    student = _text(act.get("student"), 6, f"{where}学生演谁", need=False)
    if student and student not in roles:
        raise ActivityError(f"{where}：学生演的“{student}”不是对话里的角色（有：{'、'.join(roles)}）。")
    return {"at": _at(act.get("at"), places, f"{where}挂在", need=True), "lines": lines, "student": student}


def _quiz(act, places, items, where):
    questions = []
    for i, q in enumerate(_list(act.get("questions"), 1, 10, f"{where}的题"), 1):
        q = q if isinstance(q, dict) else {}
        label = f"{where}第 {i} 题"
        options = [_text(o, 20, f"{label}的选项") for o in _list(q.get("options"), 2, 4, f"{label}的选项")]
        if len(set(options)) != len(options):
            raise ActivityError(f"{label}有重复的选项。")
        answer = _text(q.get("answer"), 20, f"{label}的答案")
        if answer not in options:
            raise ActivityError(f"{label}的答案“{answer}”要和某个选项一模一样。")
        questions.append({"at": _at(q.get("at"), places, f"{label}挂在"), "ask": _text(q.get("ask"), 40, f"{label}的题目"),
                          "options": options, "answer": answer, "explain": _text(q.get("explain"), 60, f"{label}的讲解", need=False)})
    return {"questions": questions}


def _order(act, places, items, where):
    sentences = []
    for i, raw in enumerate(_list(act.get("sentences"), 1, 6, f"{where}的句子"), 1):
        text = _text(raw, 30, f"{where}第 {i} 句")
        if "/" in text or "／" in text:   # 老师自己切好了：我/要/两斤/苹果
            tokens = [t.strip() for t in re.split(r"[/／]", text) if t.strip()]
        else:                             # 按《等级标准》词表切词，标点不算一块
            tokens = [w["text"] for w in pinyin_std.standard_pinyin(text)["words"] if pinyin_std.HANZI.search(w["text"]) or w["text"].isalnum()]
        if not 3 <= len(tokens) <= 10:
            raise ActivityError(f"{where}第 {i} 句切成了 {len(tokens)} 块，要 3—10 块（可以用“/”自己切，如“我/要/两斤/苹果”）。")
        if len(set(tokens)) == 1:
            raise ActivityError(f"{where}第 {i} 句的词块都一样，排不了顺序。")
        sentences.append({"tokens": tokens, "text": "".join(tokens)})
    return {"sentences": sentences}


def _fill(act, places, items, where):
    out = []
    for i, it in enumerate(_list(act.get("items"), 1, 8, f"{where}的题"), 1):
        it = it if isinstance(it, dict) else {}
        label = f"{where}第 {i} 题"
        text = _text(it.get("text"), 40, label)
        if len(BLANK.findall(text)) != 1:
            raise ActivityError(f"{label}要正好有一个空，写成“（）”或“___”，如“苹果多少钱一（）？”。")
        answer = _text(it.get("answer"), 8, f"{label}的答案")
        choices = [_text(c, 8, f"{label}的备选词") for c in _list(it.get("choices"), 2, 5, f"{label}的备选词")]
        if answer not in choices:
            choices.append(answer)
        if len(set(choices)) != len(choices):
            raise ActivityError(f"{label}的备选词有重复。")
        out.append({"text": BLANK.sub("（）", text), "answer": answer, "choices": choices})
    return {"items": out}


def _shopping(act, places, items, where):
    unit = _text(act.get("unit") or "块", 2, f"{where}的钱的单位")
    wanted = []
    for i, it in enumerate(_list(act.get("list"), 1, 6, f"{where}的购物清单"), 1):
        it = it if isinstance(it, dict) else {}
        label = f"{where}清单第 {i} 项"
        wanted.append({"at": _at(it.get("at"), places, f"{label}要买的", need=True),
                       "qty": int(_number(it.get("qty", 1), f"{label}的数量", 1, 9)),
                       "measure": _text(it.get("measure") or "个", 2, f"{label}的量词"),
                       "price": _number(it.get("price"), f"{label}每{it.get('measure') or '个'}多少钱", 0.1, 999)})
    if len({w["at"] for w in wanted}) != len(wanted):
        raise ActivityError(f"{where}：清单里同一样东西写了两次，合成一项写数量。")
    total = round(sum(w["qty"] * w["price"] for w in wanted), 2)
    budget = _number(act["budget"], f"{where}带的钱", 1, 9999) if act.get("budget") not in (None, "") else None
    if budget is not None and budget < total:
        raise ActivityError(f"{where}：清单一共要 {total:g}{unit}，带的 {budget:g}{unit} 不够。")
    return {"list": wanted, "unit": unit, "total": total, "budget": budget, "ask_total": act.get("ask_total") is not False}


def _challenge(act, places, items, where):
    shown = sum(places.values())
    if shown < 3:
        raise ActivityError(f"{where}：要至少 3 个圆点才能做“听读音找东西”。")
    count = int(_number(act.get("count", min(5, shown)), f"{where}的题数", 1, 10))
    return {"count": min(count, shown)}


READERS = {"observe": _observe, "explore": _explore, "dialogue": _dialogue, "quiz": _quiz, "order": _order, "fill": _fill,
           "shopping": _shopping, "challenge": _challenge}


def chinese_texts(activities: list[dict]) -> list[str]:
    """活动里所有要显示的中文（每一句都要有拼音）。"""
    out = []
    for act in activities:
        out.append(act["title"])
        for line in act.get("lines", []):
            out += [line["who"], line["text"]]
        for q in act.get("questions", []):
            out += [q["ask"], *q["options"]] + ([q["explain"]] if q["explain"] else [])
        for s in act.get("sentences", []):
            out += [s["text"], *s["tokens"]]
        for it in act.get("items", []):
            out += [it["text"].replace("（）", "＿＿"), *it["choices"]]
        for w in act.get("list", []):
            out += [w["measure"]]
        if act["type"] == "shopping":
            out.append(act["unit"])
    return [t for t in dict.fromkeys(out) if pinyin_std.HANZI.search(t)]


def pinyin_map(texts: list[str], overrides: dict) -> tuple[dict, list[str]]:
    """{中文: 拼音}；第二项是要老师核对的多音字。"""
    table, check = {}, []
    for text in dict.fromkeys(texts):
        if not pinyin_std.HANZI.search(text):
            continue
        out = pinyin_std.standard_pinyin(text, overrides)
        table[text] = out["pinyin"]
        check += [f"{p}（{text}）" for p in out.get("polyphones", [])]
    return table, check
