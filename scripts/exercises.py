"""配套练习：挖空、排序、配对。

设计思路：教师上传或粘贴材料，确认文字后选择挖空、排序、配对、对话补全等预设题型，再设置目标词、提示和答案。
预览时可以调整题目与可接受答案，分别输出学生版和教师版。需要改难度、补新内容或换练习方式时，再交给助理处理。

- 出题全是程序按规则做，不调用 AI：挖哪几个词、打乱成什么顺序都有规则，同一份材料、同样的设置出的题一模一样
  （要换一种顺序就换 seed）。改难度、换内容才交给助理。
- 内容和排版分开：先出题目内容（结构化，存进课包），再排成学生版、教师版两个 PDF。两版是同一份内容，
  题目和顺序一模一样，教师版多印答案。
- 题型：挖空（选词填空，可带选词框）；排序（对话排序、连词成句）；配对（汉字配英文，没有英文的配拼音）。
- 排完读回核对：学生版里原句确实被挖开、答案没印出来；教师版答案都在；字体装进 PDF。对不上就不交。
- 文件放“素材”：练习_<标题>_<题型>_学生版_第N版.pdf 和同名教师版，一版一对，不覆盖旧版。
- 老师直接改题目：每份练习都有一个文字版（items_text），一行一题，
  改好了按改好的重排（还是两个 PDF、还是读回核对）。写法：
    挖空      一句一行，要挖的词用【】括起来：A：你好，【苹果】多少钱一斤？
    对话排序  按正确的顺序一句一行（程序打乱）
    连词成句  一题一行，按正确的顺序用 / 隔开：我 / 想 / 买 / 两斤 / 苹果。（逗号单独一块：你好 / ， / 我 / 要 / 苹果。）
    配对      一对一行：苹果 = apple
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import random
import re
import time
import unicodedata
from pathlib import Path

import pinyin_std
import print_cards as P
import simple_tools as S

TYPES = {"挖空": "cloze", "排序": "order", "配对": "match"}
ORDER_MODES = ("对话排序", "连词成句")
MAX_TEXT = 2000
MAX_BLANKS = 30
MEASURES = set("个斤块本张只杯瓶件岁点分元角毛口位条双次天年月号")
NUMERALS = set("一二三四五六七八九十两几半")
END_PUNCT = "。！？!?."
# 连词成句：寒暄语整块不拆（《等级标准》词表里没有这几个整词，按词表切会切成“你 / 好”）
GREETINGS = ("你好", "您好", "你们好", "大家好", "老师好", "同学们好", "不用谢")
INNER_PUNCT = "，、；：,;:"   # 连词成句：句中标点不做成小块（做了等于告诉学生它在哪），答案里照常有
BLANK = re.compile(r"[【\[［]([^】\]］【\[［]*)[】\]］]")
PAIR = re.compile(r"\s*[=＝]\s*")
MIN_PIECES = 3   # 只有两块的句子排法常常不止一种（“五块一斤”“一斤五块”都说得通），不出题
A4_W, A4_H, M = 210.0, 297.0, 18.0
PT = P.PT
INK, ANSWER, SOFT, LINE = P.INK, (28, 76, 140), P.SOFT, P.LINE
INSTRUCTIONS = {
    "cloze": ("选词填空", "Fill in the blanks with the words given."),
    "lines": ("把对话排成正确的顺序，在括号里写上序号", "Put the dialogue in the right order."),
    "words": ("连词成句", "Put the words in the right order to make a sentence."),
    "match": ("连线配对：把右边的字母写在括号里", "Match the words with their meanings."),
}


class ExerciseError(ValueError):
    """给老师、给智能体看的：说清楚哪里不对、怎么改。"""


def _clean_text(text: str) -> str:
    text = unicodedata.normalize("NFC", str(text or "")).replace("\r\n", "\n").replace("\r", "\n")
    lines = [re.sub(r"[ \t　]+", " ", line).strip() for line in text.split("\n")]
    return "\n".join(line for line in lines if line)


def _lines(text: str) -> list[str]:
    """按行分；只有一大段没有换行的，按句末标点切成句子。"""
    lines = text.split("\n")
    if len(lines) == 1:
        parts = re.findall(r"[^。！？!?]+[。！？!?]?", lines[0])
        lines = [p.strip() for p in parts if p.strip()]
    return lines


def _seeded(content: str, seed: int) -> random.Random:
    return random.Random(int(hashlib.sha256(f"{seed}|{content}".encode("utf-8")).hexdigest()[:16], 16))


def _mix(items: list, order, key: str) -> list:
    """打乱。order 是一个数（seed）时，按 key（这一道题自己的内容）定怎么打乱：老师只改了一道题，
    别的题的顺序、选词框的顺序都不变；同样的内容交回去，出来一模一样。order 是 random.Random 时照它打乱。"""
    if isinstance(order, random.Random):
        return _shuffle(items, order)
    return _shuffle(items, _seeded(key, int(order or 0)))


def _shuffle(items: list, rng: random.Random) -> list:
    """打乱，并且尽量不和原来一样（两项以上时）。"""
    out = list(items)
    for _ in range(12):
        rng.shuffle(out)
        if len(out) < 2 or out != list(items):
            break
    return out


# ── 出题（只出内容，不排版）──────────────────────────────
def build_cloze(text: str, targets: list[str], word_bank: bool, rng) -> dict:
    """每个目标词挖一个空（出现好几次的只挖一次），尽量分到不同的句子里，免得一句话挖得只剩标点。"""
    lines = _lines(text)
    targets = list(dict.fromkeys(targets))
    chosen: dict[int, list[tuple[int, int, str]]] = {i: [] for i in range(len(lines))}
    missing = []
    for target in sorted(targets, key=len, reverse=True):   # 长的先挖：有“多少钱”就不单挖“多少”
        spots = []
        for i, line in enumerate(lines):
            for m in re.finditer(re.escape(target), line):
                if all(m.end() <= a or m.start() >= b for a, b, _t in chosen[i]):
                    spots.append((len(chosen[i]), i, m.start(), m.end()))
        if not spots:
            missing.append(target)
            continue
        _count, i, a, b = min(spots)   # 空最少的那一句里最靠前的那一处
        chosen[i].append((a, b, target))
    if len(missing) == len(targets):
        raise ExerciseError("材料里一个目标词都没找到，挖不了空。看看目标词是不是写错了，或者换一段材料。")
    items, answers = [], []
    for i, line in enumerate(lines):
        parts, pos = [], 0
        for a, b, target in sorted(chosen[i]):
            if a > pos:
                parts.append({"text": line[pos:a]})
            answers.append(target)
            parts.append({"blank": len(answers), "answer": target})
            pos = b
        if pos < len(line):
            parts.append({"text": line[pos:]})
        items.append({"line": line, "parts": parts})
    if len(answers) > MAX_BLANKS:
        raise ExerciseError(f"一共要挖 {len(answers)} 个空，太多了（最多 {MAX_BLANKS} 个）；少选几个目标词，或者分两份练习。")
    bank = _bank([t for t in targets if t in answers], rng) if word_bank else []
    notes = [f"目标词“{t}”在材料里没出现，没挖" for t in targets if t in missing]
    return {"kind": "cloze", "items": items, "answers": answers, "bank": bank, "notes": notes}


def _bank(words: list[str], order) -> list[str]:
    """选词框：按词定顺序（同一组词总是同一个顺序）。"""
    words = list(dict.fromkeys(words))
    return _mix(sorted(words), order, "bank|" + "|".join(sorted(words))) if not isinstance(order, random.Random) else _shuffle(words, order)


def build_order_lines(text: str, rng) -> dict:
    lines = _lines(text)
    if len(lines) < 2:
        raise ExerciseError("对话排序至少要两句话；每句一行贴进来。")
    if len(lines) > 12:
        raise ExerciseError("对话排序最多 12 句，太长了学生排不过来；分成几段出。")
    order = _mix(list(range(len(lines))), rng, "lines|" + "\n".join(lines))
    items = [{"text": lines[i], "answer": i + 1} for i in order]
    return {"kind": "lines", "items": items, "notes": []}


def _chunks(sentence: str, keep: list[str]) -> list[str]:
    """把一句话切成几块给学生排：本课词表里的词整块不拆，数词和量词合成一块（一斤、两块）。句中标点不在里面。"""
    return [p for p in _ordered(sentence, keep) if p not in INNER_PUNCT]


def _ordered(sentence: str, keep: list[str]) -> list[str]:
    """一句话按正确的顺序切好的块，句中标点单独一块（老师改题目时看到的就是这个）。"""
    lexicon = pinyin_std.lexicon()
    keep = sorted(set(k for k in keep if k), key=len, reverse=True)
    out, i = [], 0
    while i < len(sentence):
        hit = next((k for k in keep if sentence.startswith(k, i)), None)
        if hit:
            out.append(hit)
            i += len(hit)
            continue
        for size in range(min(8, len(sentence) - i), 0, -1):
            piece = sentence[i:i + size]
            if size == 1 or piece in lexicon:
                out.append(piece)
                i += size
                break
    number = lambda p: all(c in NUMERALS for c in p)
    amount = lambda p: len(p) >= 2 and p[-1] in MEASURES and number(p[:-1])
    merged = []
    for k, piece in enumerate(out):
        after = out[k + 1] if k + 1 < len(out) else ""
        joinable = merged and merged[-1] not in INNER_PUNCT and piece not in INNER_PUNCT
        if joinable and number(merged[-1]) and (number(piece) or piece in MEASURES):
            merged[-1] += piece   # 十五、一斤、两块
        elif joinable and amount(merged[-1]) and number(piece) and after not in MEASURES:
            merged[-1] += piece   # 四块五、两斤半（后面跟着量词的不算：四块五毛 → 四块、五毛）
        else:
            merged.append(piece)
    return merged


def build_order_words(text: str, keep: list[str], rng) -> dict:
    """一句一题：一行里有几句（“你好！苹果多少钱一斤？”）就分开出，不把两句的块混在一起。"""
    items, notes = [], []
    for line in _lines(text):
        line = re.sub(r"^[A-Za-z甲乙丙丁][:：]\s*", "", line)   # 去掉“A：”这样的说话人
        for sentence in re.findall(r"[^。！？!?]+[。！？!?]*", line):
            sentence = sentence.strip()
            body = sentence.rstrip(END_PUNCT)
            if not body:
                continue
            end = sentence[len(body):]
            ordered = _ordered(body, list(keep) + list(GREETINGS))
            pieces = [p for p in ordered if p not in INNER_PUNCT]
            if len(pieces) < MIN_PIECES:
                notes.append(f"“{sentence}”太短，没出题")
                continue
            if len(pieces) > 10:
                notes.append(f"“{sentence}”太长（{len(pieces)} 块），没出题")
                continue
            items.append({"pieces": _mix(pieces, rng, "words|" + body + end), "ordered": ordered, "end": end, "answer": body + end})
    if not items:
        raise ExerciseError(f"没有能出“连词成句”的句子：每句要能切成 {MIN_PIECES} 到 10 块。")
    return {"kind": "words", "items": items, "notes": notes}


def build_match(pairs: list[tuple[str, str, str]], rng) -> dict:
    """pairs：(汉字, 英文, 拼音)。都有英文就配英文，否则配拼音。"""
    if len(pairs) < 2:
        raise ExerciseError("配对至少要两个词。")
    if len(pairs) > 12:
        raise ExerciseError("配对一次最多 12 个词。")
    use_english = all(english for _h, english, _p in pairs)
    right = [english if use_english else pinyin for _h, english, pinyin in pairs]
    letters = "ABCDEFGHIJKL"
    shuffled = _mix(list(range(len(pairs))), rng, "match|" + "|".join(f"{h}={r}" for (h, _e, _p), r in zip(pairs, right)))
    right_items = [{"letter": letters[k], "text": right[i]} for k, i in enumerate(shuffled)]
    answer_of = {i: letters[k] for k, i in enumerate(shuffled)}
    left_items = [{"text": h, "answer": answer_of[i]} for i, (h, _e, _p) in enumerate(pairs)]
    notes = [] if use_english else ["有的词没有英文，改成汉字配拼音"]
    return {"kind": "match", "left": left_items, "right": right_items, "by": "英文" if use_english else "拼音", "notes": notes}


# ── 老师直接改题目：文字版 ↔ 题目内容 ──────────────────────────
def _in_order(item: dict) -> list[str]:
    """连词成句一题按正确顺序的块（句中标点单独一块）。早先的题没记顺序，就照原句把块一块块对回去。"""
    if item.get("ordered"):
        return list(item["ordered"])
    body = item["answer"][: len(item["answer"]) - len(item["end"])] if item["end"] else item["answer"]
    out: list[str] = []

    def walk(pos: int, left: list[str]) -> bool:
        if pos == len(body):
            return not left
        if body[pos] in INNER_PUNCT:
            out.append(body[pos])
            if walk(pos + 1, left):
                return True
            out.pop()
            return False
        for k, piece in enumerate(left):
            if piece and body.startswith(piece, pos):
                out.append(piece)
                if walk(pos + len(piece), left[:k] + left[k + 1:]):
                    return True
                out.pop()
        return False
    return out if walk(0, list(item["pieces"])) else list(item["pieces"])


def items_text(content: dict) -> str:
    """题目的文字版：网页上“改题目”给老师改的、助理接着改的都是它（写法见本文件开头）。"""
    kind = content["kind"]
    if kind == "cloze":
        return "\n".join("".join(p["text"] if "text" in p else f"【{p['answer']}】" for p in item["parts"])
                         for item in content["items"])
    if kind == "lines":
        return "\n".join(item["text"] for item in sorted(content["items"], key=lambda i: i["answer"]))
    if kind == "words":
        return "\n".join(" / ".join(_in_order(item)) + item["end"] for item in content["items"])
    right = {r["letter"]: r["text"] for r in content["right"]}
    return "\n".join(f"{item['text']} = {right[item['answer']]}" for item in content["left"])


def _edited_lines(text: str) -> list[tuple[int, str]]:
    """改好的题目：一行一题（行号从 1 数，空行不算题、也不占行号以外的位置）。"""
    text = unicodedata.normalize("NFC", str(text or "")).replace("\r\n", "\n").replace("\r", "\n")
    if len(text) > MAX_TEXT:
        raise ExerciseError(f"题目最多 {MAX_TEXT} 个字，长的请分几份练习。")
    return [(n, re.sub(r"[ \t　]+", " ", line).strip()) for n, line in enumerate(text.split("\n"), 1) if line.strip()]


def kind_of(type_label: str, order_mode: str = "") -> str:
    """题型 → 内容的种类：挖空 cloze、对话排序 lines、连词成句 words、配对 match。"""
    return {"挖空": "cloze", "配对": "match"}.get(type_label) or ("words" if order_mode == "连词成句" else "lines")


def from_items_text(kind: str, text: str, word_bank: bool, rng) -> dict:
    """按老师改好的文字版出题（kind：cloze / lines / words / match），出来的和程序出的是同一种内容，照样排版、核对。"""
    lines = _edited_lines(text)
    if not lines:
        raise ExerciseError("题目是空的。")
    if kind == "cloze":
        items, answers = [], []
        for n, line in lines:
            parts, pos = [], 0
            for m in BLANK.finditer(line):
                answer = m.group(1).strip()
                if not answer:
                    raise ExerciseError(f"第 {n} 行有空的【】：括号里写上要挖的词。")
                if m.start() > pos:
                    parts.append({"text": line[pos:m.start()]})
                answers.append(answer)
                parts.append({"blank": len(answers), "answer": answer})
                pos = m.end()
            rest = line[pos:]
            if rest:
                parts.append({"text": rest})
            if re.search(r"[【】\[\]［］]", "".join(p.get("text", "") for p in parts)):
                raise ExerciseError(f"第 {n} 行的【】没配对：要挖的词前后各一个，比如：你好，【苹果】多少钱？")
            items.append({"line": "".join(p.get("text", p.get("answer", "")) for p in parts), "parts": parts})
        if not answers:
            raise ExerciseError("一个空都没有：要挖的词用【】括起来，比如：你好，【苹果】多少钱？")
        if len(answers) > MAX_BLANKS:
            raise ExerciseError(f"一共 {len(answers)} 个空，太多了（最多 {MAX_BLANKS} 个），分两份练习。")
        bank = _bank(answers, rng) if word_bank else []
        return {"kind": "cloze", "items": items, "answers": answers, "bank": bank, "notes": []}
    if kind == "lines":
        return build_order_lines("\n".join(line for _n, line in lines), rng)
    if kind == "words":
        items = []
        for n, line in lines:
            parts = [x.strip() for x in re.split(r"[/／]", line)]
            parts = [x for x in parts if x]
            end = ""
            if parts:
                last = parts[-1].rstrip(END_PUNCT)
                end = parts[-1][len(last):]
                parts[-1] = last.strip()
                parts = [x for x in parts if x]
            pieces = [x for x in parts if not all(c in INNER_PUNCT for c in x)]
            if len(pieces) < 2:
                raise ExerciseError(f"第 {n} 行要用 / 把句子隔成几块，比如：我 / 想 / 买 / 苹果。")
            if len(pieces) > 10:
                raise ExerciseError(f"第 {n} 行切成了 {len(pieces)} 块，太多了（最多 10 块）。")
            answer = "".join(parts) + end
            items.append({"pieces": _mix(pieces, rng, "words|" + answer), "ordered": parts, "end": end, "answer": answer})
        return {"kind": "words", "items": items, "notes": []}
    pairs = []
    for n, line in lines:
        halves = PAIR.split(line)
        if len(halves) != 2 or not halves[0].strip() or not halves[1].strip():
            raise ExerciseError(f"第 {n} 行要写成“汉字 = 英文（或拼音）”，比如：苹果 = apple")
        pairs.append((halves[0].strip(), halves[1].strip(), ""))
    content = build_match(pairs, rng)
    rights = [r for _h, r, _p in pairs]
    by = ("拼音" if any(c in pinyin_std.UNMARK for r in rights for c in r)
          else "英文" if all(r.isascii() for r in rights) else "自己写的")
    content.update(by=by, notes=[])
    return content


def renamed_items(kind: str, text: str, before: dict, after: dict) -> str:
    """老师改过的题目里用了词表里的词，词表后来改了：照着改过来（汉字换成新的；配对右边是原来的英文、拼音的也换）。
    before / after：{词的编号: {"hanzi", "english", "pinyin"}}，after 里没有的是删了的词，题目里照旧。"""
    if kind == "match":
        out = []
        for _n, line in _edited_lines(text):
            left, right = (PAIR.split(line) + [""])[:2]
            for wid, old in before.items():
                new = after.get(wid)
                if new and left.strip() == old.get("hanzi"):
                    left = new["hanzi"]
                    for field in ("english", "pinyin"):
                        if old.get(field) and right.strip() == old[field] and new.get(field):
                            right = new[field]
            out.append(f"{left.strip()} = {right.strip()}")
        return "\n".join(out)
    for wid, old in sorted(before.items(), key=lambda kv: -len(kv[1].get("hanzi", ""))):
        new = after.get(wid)
        if new and old.get("hanzi") and new["hanzi"] != old["hanzi"]:
            text = text.replace(old["hanzi"], new["hanzi"])
    return text


# ── 排版 ─────────────────────────────────────────────
class _Sheet:
    """一张练习纸：从上往下排，排满了换页。"""

    def __init__(self, title: str, teacher: bool):
        from fpdf import FPDF
        kai_path, kai_index = P.font_file("kai")
        sans_path, sans_index = P.font_file("sans")
        self.pdf = FPDF(orientation="P", unit="mm", format="A4")
        self.pdf.set_auto_page_break(False)
        self.pdf.set_margins(0, 0, 0)
        self.pdf.set_title(title)
        self.pdf.set_creator("备课系统 · 配套练习")
        self.pdf.set_lang("zh-CN")
        self.pdf.add_font("kai", "", str(kai_path), collection_font_number=kai_index)
        self.pdf.add_font("sans", "", str(sans_path), collection_font_number=sans_index)
        self.title, self.teacher, self.y = title, teacher, 0.0
        self.new_page()

    def new_page(self) -> None:
        self.pdf.add_page()
        self.y = M

    def need(self, height: float) -> None:
        if self.y + height > A4_H - M - 8:
            self.new_page()

    def text(self, family: str, size: float, color, x: float, baseline: float, value: str) -> float:
        self.pdf.set_font(family, size=size)
        self.pdf.set_text_color(*color)
        self.pdf.text(x, baseline, value)
        return self.pdf.get_string_width(value)

    def width(self, family: str, size: float, value: str) -> float:
        self.pdf.set_font(family, size=size)
        return self.pdf.get_string_width(value)

    def head(self, instruction: tuple[str, str]) -> None:
        self.text("kai", 20, INK, M, self.y + 7, self.title)
        if self.teacher:
            label = "教师版（含答案）"
            self.text("sans", 10, ANSWER, A4_W - M - self.width("sans", 10, label), self.y + 6, label)
        else:
            label = "班级 ________   姓名 ________"
            self.text("sans", 10, SOFT, A4_W - M - self.width("sans", 10, label), self.y + 6, label)
        self.y += 15
        self.text("sans", 12, INK, M, self.y, instruction[0])
        self.text("sans", 9, SOFT, M, self.y + 5, instruction[1])
        self.y += 12

    def underline(self, x: float, baseline: float, width: float) -> None:
        self.pdf.set_draw_color(*LINE)
        self.pdf.set_line_width(0.3)
        self.pdf.line(x, baseline + 1.2, x + width, baseline + 1.2)

    def flow(self, tokens: list, size: float = 15, indent: float = 0.0) -> None:
        """一行行排：tokens 是 ("text", 字) / ("blank", 序号, 答案)；放不下就折行。"""
        line_h = size * PT * 1.9
        left, right = M + indent, A4_W - M
        self.need(line_h)
        x, baseline = left, self.y + size * PT
        for token in tokens:
            if token[0] == "text":
                w = self.width("kai", size, token[1])
                if x + w > right:
                    self.y += line_h
                    self.need(line_h)
                    x, baseline = left, self.y + size * PT
                self.text("kai", size, INK, x, baseline, token[1])
                x += w
            else:
                _kind, number, answer = token
                label = f"({number})"
                blank = max(22.0, self.width("kai", size, answer) + 8)
                w = self.width("sans", 9, label) + 1 + blank
                if x + w > right:
                    self.y += line_h
                    self.need(line_h)
                    x, baseline = left, self.y + size * PT
                x += self.text("sans", 9, SOFT, x, baseline, label) + 1
                self.underline(x, baseline, blank)
                if self.teacher:
                    aw = self.width("kai", size, answer)
                    self.text("kai", size, ANSWER, x + (blank - aw) / 2, baseline, answer)
                x += blank + 1
        self.y += line_h

    def box(self, words: list[str]) -> None:
        """选词框。"""
        text = "　".join(words)
        h = 12
        self.need(h + 4)
        self.pdf.set_draw_color(*LINE)
        self.pdf.set_line_width(0.3)
        self.pdf.set_dash_pattern(dash=1.5, gap=1.5)
        self.pdf.rect(M, self.y, A4_W - 2 * M, h, style="D")
        self.pdf.set_dash_pattern()
        self.text("kai", 15, INK, M + 5, self.y + 8, text)
        self.y += h + 6

    def footer(self) -> None:
        pages = self.pdf.pages_count
        for page in range(1, pages + 1):
            self.pdf.page = page
            self.text("sans", 8, SOFT, M, A4_H - 8, self.title)
            mark = f"第 {page}/{pages} 页"
            self.text("sans", 8, SOFT, A4_W - M - self.width("sans", 8, mark), A4_H - 8, mark)


def render(content: dict, title: str, teacher: bool, target: Path) -> None:
    sheet = _Sheet(title, teacher)
    kind = content["kind"]
    sheet.head(INSTRUCTIONS[kind])
    if kind == "cloze":
        if content["bank"]:
            sheet.box(content["bank"])
        for item in content["items"]:
            tokens = []
            for part in item["parts"]:
                if "blank" in part:
                    tokens.append(("blank", part["blank"], part["answer"]))
                else:
                    tokens.extend(("text", ch) for ch in part["text"])
            sheet.flow(tokens)
    elif kind == "lines":
        for item in content["items"]:
            mark = f"（ {item['answer']} ）" if teacher else "（    ）"
            sheet.need(12)
            x = M + sheet.text("sans", 12, ANSWER if teacher else INK, M, sheet.y + 6, mark) + 2
            sheet.text("kai", 15, INK, x, sheet.y + 6, item["text"])
            sheet.y += 12
    elif kind == "words":
        for n, item in enumerate(content["items"], 1):
            sheet.need(26)
            x = M + sheet.text("sans", 11, SOFT, M, sheet.y + 6, f"{n}.") + 3
            chips = "  /  ".join(item["pieces"]) + (f"  {item['end']}" if item["end"] else "")
            sheet.text("kai", 15, INK, x, sheet.y + 6, chips)
            sheet.y += 10
            sheet.underline(x, sheet.y + 6, A4_W - M - x)
            if teacher:
                sheet.text("kai", 15, ANSWER, x + 2, sheet.y + 6, item["answer"])
            sheet.y += 14
    else:
        left, right = content["left"], content["right"]
        rows = max(len(left), len(right))
        for i in range(rows):
            sheet.need(12)
            if i < len(left):
                item = left[i]
                x = M + sheet.text("sans", 11, SOFT, M, sheet.y + 6, f"{i + 1}.") + 3
                x += sheet.text("kai", 16, INK, x, sheet.y + 6, item["text"]) + 4
                sheet.text("sans", 12, ANSWER if teacher else INK, x, sheet.y + 6,
                           f"（ {item['answer']} ）" if teacher else "（    ）")
            if i < len(right):
                item = right[i]
                sheet.text("sans", 13, INK, A4_W / 2 + 10, sheet.y + 6, f"{item['letter']}.  {item['text']}")
            sheet.y += 13
    sheet.footer()
    sheet.pdf.output(str(target))


def _texts(pdf_path: Path) -> str:
    import pypdfium2 as pdfium
    doc = pdfium.PdfDocument(str(pdf_path))
    try:
        return re.sub(r"\s+", "", unicodedata.normalize("NFC", "".join(doc[i].get_textpage().get_text_range() for i in range(len(doc)))))
    finally:
        doc.close()


def verify(content: dict, student: Path, teacher: Path) -> list[str]:
    """读回两份 PDF：学生版里该挖开的确实挖开了、答案没印；教师版答案都在。"""
    problems = []
    s_text, t_text = _texts(student), _texts(teacher)
    squash = lambda v: re.sub(r"\s+", "", v)
    kind = content["kind"]
    if kind == "cloze":
        for item in content["items"]:
            whole = squash(item["line"])
            shown = [squash(p["text"]) for p in item["parts"] if "text" in p]
            if any("blank" in p for p in item["parts"]) and whole in s_text:
                problems.append(f"学生版里“{item['line']}”没挖开")
            for piece in shown:
                if piece and piece not in s_text:
                    problems.append(f"学生版里少了“{piece}”")
        for answer in content["answers"]:
            if squash(answer) not in t_text:
                problems.append(f"教师版里少了答案“{answer}”")
    elif kind == "lines":
        for item in content["items"]:
            if squash(item["text"]) not in s_text:
                problems.append(f"学生版里少了“{item['text']}”")
    elif kind == "words":
        for item in content["items"]:
            if squash(item["answer"]) in s_text:
                problems.append(f"学生版里直接印出了原句“{item['answer']}”")
            for piece in item["pieces"]:
                if squash(piece) not in s_text:
                    problems.append(f"学生版里少了“{piece}”")
            if squash(item["answer"]) not in t_text:
                problems.append(f"教师版里少了答案“{item['answer']}”")
    else:
        for item in content["left"] + content["right"]:
            if squash(item["text"]) not in s_text:
                problems.append(f"学生版里少了“{item['text']}”")
        for item in content["left"]:
            if f"({item['answer']})" not in t_text.replace("（", "(").replace("）", ")"):
                problems.append(f"教师版里少了“{item['text']}”的答案 {item['answer']}")
    for path in (student, teacher):
        if b"/FontFile" not in path.read_bytes():
            problems.append("字体没装进 PDF（换台电脑打开会走样）")
            break
    return problems


# ── 一次做练习 ─────────────────────────────────────────
def _reserve(folder: Path, name_part: str, type_label: str) -> tuple[Path, Path, int]:
    directory = folder / S.MATERIAL_DIR
    directory.mkdir(parents=True, exist_ok=True)
    stem = "_".join(x for x in dict.fromkeys(("练习", name_part, type_label)) if x)
    versions = [int(m.group(1)) for p in directory.glob(f"{stem}_*版_第*版.pdf")
                if (m := re.search(r"_第(\d+)版\.pdf$", p.name))]
    version = max(versions, default=0) + 1
    while True:
        student = directory / f"{stem}_学生版_第{version}版.pdf"
        teacher = directory / f"{stem}_教师版_第{version}版.pdf"
        try:
            os.close(os.open(student, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
        except FileExistsError:
            version += 1
            continue
        try:
            os.close(os.open(teacher, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            return student, teacher, version
        except FileExistsError:
            student.unlink(missing_ok=True)
            version += 1


def _preview(pdf: Path) -> str:
    import pypdfium2 as pdfium
    from io import BytesIO
    doc = pdfium.PdfDocument(str(pdf))
    try:
        buf = BytesIO()
        doc[0].render(scale=1.0).to_pil().convert("RGB").save(buf, format="JPEG", quality=80)
        return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
    finally:
        doc.close()


def make_exercise(folder: Path | None, args: dict, *, lesson=None) -> dict:
    """做一份练习（学生版＋教师版）。args：text（材料）、type（挖空/排序/配对）、order_mode（对话排序/连词成句）、
    targets（目标词，汉字）或 target_ids（本课词表编号）、word_bank（挖空带不带选词框，默认带）、title、seed（换一种顺序）。"""
    if not folder:
        raise ExerciseError("服务端没有绑定任务文件夹，存不了练习。")
    folder = Path(folder)
    type_label = args.get("type") or "挖空"
    if type_label not in TYPES:
        raise ExerciseError("题型只有“挖空”“排序”“配对”三种。")
    order_mode = args.get("order_mode") or "对话排序"
    if type_label == "排序" and order_mode not in ORDER_MODES:
        raise ExerciseError("排序只有“对话排序”和“连词成句”两种。")
    seed = int(args.get("seed") or 0)
    text = _clean_text(args.get("text"))
    if len(text) > MAX_TEXT:
        raise ExerciseError(f"材料最多 {MAX_TEXT} 个字，长的请分几份练习。")
    target_ids = [str(i) for i in (args.get("target_ids") or [])]
    targets = [re.sub(r"\s+", "", unicodedata.normalize("NFC", str(t))) for t in (args.get("targets") or []) if str(t).strip()]
    words = []
    if target_ids:
        if lesson is None:
            raise ExerciseError("这里没有绑定课包，不能从词表选目标词；把目标词直接写在 targets 里。")
        try:
            words = lesson.pick(target_ids)
        except ValueError as exc:
            raise ExerciseError(str(exc)) from exc
        targets = [w["hanzi"] for w in words] + [t for t in targets if t not in {w["hanzi"] for w in words}]
    elif lesson is not None and targets:
        by_hanzi = {w["hanzi"]: w for w in lesson.words()}
        words = [by_hanzi[t] for t in targets if t in by_hanzi]
    manual = str(args.get("items_text") or "").strip()
    rng = seed   # 每道题按自己的内容和 seed 打乱（_mix）：老师改了一道，别的不跟着变
    kind = kind_of(type_label, order_mode)
    if manual:   # 老师改好的题目：照着出，不再按材料和目标词出
        content = from_items_text(kind, manual, args.get("word_bank", True) is not False, rng)
        label = type_label if type_label != "排序" else order_mode
        if lesson is not None:   # 题目里出现了词表里的词，记下来（词表改了，这一份才知道受影响）
            shown = items_text(content)
            words = [w for w in lesson.words() if w["hanzi"] and w["hanzi"] in shown]
    elif type_label == "挖空":
        if not text:
            raise ExerciseError("先贴一段课文或对话，再挖空。")
        if not targets:
            raise ExerciseError("要选目标词（挖哪几个词）。")
        content = build_cloze(text, targets, args.get("word_bank", True) is not False, rng)
        label = "挖空"
    elif type_label == "排序":
        if not text:
            raise ExerciseError("先贴一段对话或几句话，再排序。")
        keep = targets + ([w["hanzi"] for w in lesson.words()] if lesson is not None else [])   # 本课词表里的词整块不拆
        content = build_order_lines(text, rng) if order_mode == "对话排序" else build_order_words(text, keep, rng)
        label = order_mode
    else:
        if not words and lesson is not None and not targets:
            raise ExerciseError("配对要从本课词表里选词。")
        source = words or [{"hanzi": t, "english": "", "pinyin": pinyin_std.word_reading(t)["pinyin"]} for t in targets]
        content = build_match([(w["hanzi"], w.get("english") or "", w.get("pinyin") or "") for w in source], rng)
        label = "配对"
    given_title = re.sub(r"\s+", " ", unicodedata.normalize("NFC", str(args.get("title") or ""))).strip()[:40]
    title = given_title or f"{label}练习"
    kai_text, sans_text = title, ""
    if content["kind"] == "cloze":
        kai_text += "".join(item["line"] for item in content["items"]) + "".join(content["bank"])
    elif content["kind"] == "lines":
        kai_text += "".join(item["text"] for item in content["items"])
    elif content["kind"] == "words":
        kai_text += "".join(item["answer"] + "".join(item["pieces"]) for item in content["items"])
    else:
        kai_text += "".join(item["text"] for item in content["left"])
        sans_text += "".join(item["text"] for item in content["right"])
    lacking = P.missing_glyphs(kai_text, "kai") + P.missing_glyphs(sans_text, "sans")
    if lacking:
        raise ExerciseError(f"字体里没有这几个字，印出来会是方框，所以没排：{lacking}。换个写法，或者去掉这几个字。")

    name_part = S._name_part(given_title, 24) if given_title else ""
    student, teacher, version = _reserve(folder, name_part, label)
    drafts = [p.with_name(f".{p.stem}.{os.getpid()}.part.pdf") for p in (student, teacher)]
    try:
        render(content, title, False, drafts[0])
        render(content, title, True, drafts[1])
        problems = verify(content, drafts[0], drafts[1])
        if problems:
            raise ExerciseError("练习做出来了，但核对没通过，所以没交：" + "；".join(problems[:5]))
        os.replace(drafts[0], student)
        os.replace(drafts[1], teacher)
    except BaseException:
        for p in drafts + [student, teacher]:
            p.unlink(missing_ok=True)
        raise
    files = [str(student.relative_to(folder)), str(teacher.relative_to(folder))]
    out = {"title": title, "type": type_label, "mode": label, "version": version,
           "student": files[0], "teacher": files[1], "student_abs": str(student), "teacher_abs": str(teacher),
           "content": content, "items_text": items_text(content), "edited": bool(manual), "notes": content.get("notes", []),
           "check": "程序核对通过：" + {
               "cloze": f"学生版里 {len(content.get('answers', []))} 个空都挖开了、答案没印出来，教师版答案都在",
               "lines": "学生版里每句话都在、顺序打乱了，教师版标好了正确顺序",
               "words": "学生版里没有原句、每一块都在，教师版写好了原句",
               "match": "左右两列都在，教师版填好了答案"}[content["kind"]] + "，字体已装进文件。"}
    if lesson is not None:
        material = lesson.record(f"练习:{name_part}:{label}", "练习", f"{title}（{label}）" if given_title else title, files, [w["id"] for w in words if w.get("id")],
                                 {"text": text, "type": type_label, "order_mode": order_mode, "targets": targets,
                                  "target_ids": target_ids, "word_bank": args.get("word_bank", True) is not False,
                                  "title": args.get("title") or "", "seed": seed,
                                  **({"items_text": manual,   # 老师改过的题目；词表后来改了，照着改过来再重排
                                      "word_text": {w["id"]: {k: w.get(k, "") for k in ("hanzi", "english", "pinyin")}
                                                    for w in words if w.get("id")}} if manual else {})},
                                 fields=("hanzi", "english", "pinyin") if content["kind"] == "match" else ("hanzi",))
        out["material"] = {"id": material["id"], "v": material["v"]}
    out["at"] = int(time.time() * 1000)
    return out


def with_previews(out: dict) -> dict:
    """网页上看的：学生版、教师版第一页的小图（从 PDF 画的，所见即所印）。"""
    out = dict(out)
    try:
        out["previews"] = {"student": _preview(Path(out["student_abs"])), "teacher": _preview(Path(out["teacher_abs"]))}
    except Exception:
        out["previews"] = {}
    return out
