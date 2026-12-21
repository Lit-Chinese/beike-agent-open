"""拼音按规范注：词的读音先查《国际中文教育中文水平等级标准》词汇表，表里没有的字才用程序逐字注。

拼音要规范，不能靠智能体自己看、自己说“核对过”。程序注音（pypinyin）会把
对不起注成 duì bù qǐ、朋友注成 péng yǒu（轻声全丢），也不提醒；等级标准词汇表（一级到七—九级，
11092 个词）写的是 duìbuqǐ、péngyou——读音、轻声、儿化都照表。

音节之间要有间隔——一个音节一个空格：duì bu qǐ、péng you、
píng guǒ、yī diǎnr（读音仍照表，只是不按《汉语拼音正词法》连写）。词表里的拼音是连写的，按《等级标准》
音节表切成音节：a、o、e 开头的音节前面一定有隔音符号（xīnán 只能是 xī nán），儿化的 r 贴在前一个音节上。
词表 11092 个词都切得开、没有两种切法（tests/test_pinyin_std.py 逐个查）。

- 分词：按词表从左往右取最长的词（正向最大匹配），读音照表；词表外的字逐字用程序注，并注明“程序注音”。
- 表里一个词有几种读音的（好 hǎo/hào、了 le/liǎo、地方 dìfang/dìfāng……），按上下文先挑一个，
  另外列进 polyphones 让人核对；程序注的多音字也列进去。
- 整句（带句号、问号、叹号）的，句首字母大写；单个词、短语全小写（跟词表一致）。
"""
from __future__ import annotations

import json
import re
import unicodedata
from functools import lru_cache
from pathlib import Path

DATA = Path(__file__).resolve().parents[1] / "data" / "standard"   # 《等级标准》音节、汉字、词汇表；跟 kb_exact.level 读同一份
LEVELS = ["一级", "二级", "三级", "四级", "五级", "六级", "七—九级"]
WORD_FILES = [f"6.{i + 1}{name}词汇表.json" for i, name in enumerate(LEVELS)]
SYLLABLE_FILES = [f"4.{i + 1}{name}音节表.json" for i, name in enumerate(LEVELS)]
HANZI = re.compile(r"[㐀-鿿]")
ALL_HANZI = re.compile(r"[㐀-鿿]+")
PUNCT = {"，": ",", "。": ".", "？": "?", "！": "!", "、": ",", "；": ";", "：": ":",
         "（": "(", "）": ")", "《": "«", "》": "»", "【": "[", "】": "]"}
OPENERS = {"“", "‘", "(", "«", "["}   # 这些贴着后一个词；别的标点贴着前一个词
SENTENCE_END = re.compile(r"[。！？!?]")
TONE_MARKS = {"a": "āáǎà", "e": "ēéěè", "i": "īíǐì", "o": "ōóǒò", "u": "ūúǔù", "ü": "ǖǘǚǜ"}
UNMARK = {m: base for base, marks in TONE_MARKS.items() for m in marks}


def _clean_py(py: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", py or "")).strip()


def _forms(word: str, py: str):
    """词表里的一条 → 若干 (词, 拼音)。词表有几种特殊写法：
    爸爸|爸 → 两个词；第（第二）→ 字和例词；有（一）些 → 有些、有一些；茅台（酒）→ 茅台、茅台酒；
    称1、面2 → 同形词编号去掉；…极了 → 极了。"""
    word = re.sub(r"[0-9¹²³⁴]+$", "", (word or "").strip()).replace("…", "")
    py = _clean_py(py).replace("…", "").strip()
    if "|" in word:
        words, pys = word.split("|"), py.split("|")
        if len(words) == len(pys):
            for w, p in zip(words, pys):
                yield from _forms(w, p)
        return
    optional = re.fullmatch(r"(.+?)（(.+?)）(.+)", word)
    if optional:                                     # 有（一）些 yǒu(yī)xiē
        head, mid, tail = optional.groups()
        pm = re.fullmatch(r"(.+?)\s*\((.+?)\)\s*(.+)", py)
        if pm:
            yield head + tail, pm.group(1) + pm.group(3)
            yield head + mid + tail, pm.group(1) + pm.group(2) + pm.group(3)
        return
    trailing = re.fullmatch(r"(.+?)（(.+?)）", word)
    if trailing:
        head, extra = trailing.groups()
        pm = re.fullmatch(r"(.+?)\s*\((.+?)\)", py)
        if pm:
            yield head, pm.group(1).strip()
            if head in extra:                         # 第（第二）：括号里是例词
                yield extra, pm.group(2).strip()
            else:                                     # 茅台（酒）：括号里是可带可不带的部分
                yield head + extra, pm.group(1).strip() + pm.group(2).strip()
        return
    yield word, py


@lru_cache(maxsize=1)
def lexicon() -> dict[str, list[tuple[str, str]]]:
    """词 → [(拼音, 等级)]，一个词在表里有几种读音就有几项，按等级先后。"""
    table: dict[str, list[tuple[str, str]]] = {}
    for level, name in zip(LEVELS, WORD_FILES):
        path = DATA / name
        if not path.exists():
            continue
        for entry in json.loads(path.read_text(encoding="utf-8")).get("entries", []):
            raw_word = entry.get("normalized_word") or entry.get("word") or ""
            raw_py = entry.get("normalized_pinyin") or entry.get("pinyin") or ""
            for word, py in _forms(raw_word, raw_py):
                if not word or not ALL_HANZI.fullmatch(word) or not py:
                    continue
                options = table.setdefault(word, [])
                if all(_key(p) != _key(py) for p, _ in options):
                    options.append((py, level))
    return table


@lru_cache(maxsize=1)
def _syllables() -> frozenset[str]:
    """《等级标准》音节表里的音节（不带调），切连写的拼音用。"""
    found = set()
    for name in SYLLABLE_FILES:
        path = DATA / name
        if path.exists():
            for entry in json.loads(path.read_text(encoding="utf-8")).get("entries", []):
                found.add(unmarked(entry.get("syllable") or ""))
    return frozenset(found)


def _cut(run: str) -> list[tuple[str, ...]]:
    """一段连写的拼音（中间没有空格、隔音符号）→ 所有切法。a、o、e 开头的音节前面要有隔音符号，
    所以不会出现在一段的中间；儿化的 r 只贴在一段最后那个音节上。"""
    low, known = unmarked(run), _syllables()
    ways: dict[int, list[tuple[str, ...]]] = {len(low): [()]}
    for i in range(len(low) - 1, -1, -1):
        found = []
        for j in range(min(len(low), i + 7), i, -1):
            piece = low[i:j]
            if i > 0 and piece[0] in "aoe":
                continue
            rhotic = j == len(low) and piece.endswith("r") and piece != "er" and piece[:-1] in known
            if piece in known or rhotic:
                found += [(run[i:j],) + rest for rest in ways.get(j, [])]
        ways[i] = found[:16]
    return ways[0]


def split_syllables(py: str, hanzi: str) -> list[str] | None:
    """一个词的拼音按音节切开（音节数要对得上汉字数，儿化的“儿”不单算）。切不开或有两种切法就返回 None。"""
    py = unicodedata.normalize("NFC", py or "").strip()
    if not py or "/" in py:
        return None
    options: list[tuple[str, ...]] = [()]
    for run in re.split(r"[\s'’\-]+", py):
        if run:
            options = [o + c for o in options for c in _cut(run)][:64]
    want = {len(hanzi) - k for k in range(hanzi.count("儿") + 1)}
    good = list(dict.fromkeys(o for o in options if len(o) in want))
    return list(good[0]) if len(good) == 1 else None


def spaced(py: str, hanzi: str) -> str:
    """一个音节一个空格；切不开的原样不动。"""
    parts = split_syllables(py, hanzi)
    return " ".join(parts) if parts else re.sub(r"\s+", " ", (py or "").strip())


def _key(py: str) -> str:
    """比较两个拼音是不是同一个读法：不管大小写、空格、连字符、隔音符号。"""
    return re.sub(r"[\s\-'’·]", "", unicodedata.normalize("NFC", py or "").lower())


def unmarked(py: str) -> str:
    return "".join(UNMARK.get(ch, ch) for ch in unicodedata.normalize("NFC", py or "").lower())


def marks_from_numbers(text: str) -> str:
    """ni3 hao3 → nǐ hǎo；lv4 / lu:4 → lǜ；5 和 0 是轻声。本来就带调号的原样不动。"""
    def one(match: re.Match) -> str:
        syllable, tone = match.group(1).replace("u:", "ü").replace("v", "ü"), int(match.group(2))
        if tone in (0, 5):
            return syllable
        lower = syllable.lower()
        if "a" in lower:
            at = lower.index("a")
        elif "e" in lower:
            at = lower.index("e")
        elif "ou" in lower:
            at = lower.index("o")
        else:
            at = max(lower.rfind(v) for v in "iouü")
        base = lower[at]
        mark = TONE_MARKS[base][tone - 1]
        if syllable[at].isupper():
            mark = mark.upper()
        return syllable[:at] + mark + syllable[at + 1:]
    return re.sub(r"([A-Za-züÜ:v]+?)([0-5])(?![0-9])", one, unicodedata.normalize("NFC", text or ""))


def _program_readings(text: str) -> tuple[list[str], list[list[str]]]:
    """程序（pypinyin）按上下文注的音，和每个字所有可能的读音。"""
    from pypinyin import Style, pinyin
    chosen = pinyin(text, style=Style.TONE, heteronym=False, errors=lambda s: list(s))
    options = pinyin(text, style=Style.TONE, heteronym=True, errors=lambda s: list(s))
    return [c[0] for c in chosen], [list(dict.fromkeys(o)) for o in options]


def segment(text: str) -> list[tuple[str, str]]:
    """按词表正向最大匹配切词：('word', 词) / ('char', 表外的字) / ('latin', 字母数字) / ('other', 标点)。
    空白只起分隔作用，不单独出来。"""
    table = lexicon()
    longest = min(max((len(w) for w in table), default=1), 8)
    out, i = [], 0
    while i < len(text):
        if text[i].isspace():
            i += 1
            continue
        if not HANZI.match(text[i]):
            run = re.match(r"[A-Za-z0-9À-ɏ]+", text[i:])
            if run:
                out.append(("latin", run.group(0)))
                i += len(run.group(0))
            else:
                out.append(("other", text[i]))
                i += 1
            continue
        for size in range(min(longest, len(text) - i), 0, -1):
            piece = text[i:i + size]
            if piece in table and ALL_HANZI.fullmatch(piece):
                out.append(("word", piece))
                i += size
                break
        else:
            out.append(("char", text[i]))
            i += 1
    return out


def _pieces(text: str) -> list[tuple[str, str, int, int]]:
    """切好的词带上在原文里的位置：(种类, 词, 起, 止)。"""
    out, pos = [], 0
    for kind, piece in segment(text):
        start = text.index(piece, pos)
        pos = start + len(piece)
        out.append((kind, piece, start, pos))
    return out


def _override_runs(text: str, pieces: list, overrides: dict) -> dict[int, tuple[int, str]]:
    """这节课词表里的词在这段话里占哪几段：和切词的边界对得上才算（对不上的照《等级标准》注），长的先认。
    返回 {第一段的序号: (最后一段的序号, 词)}。"""
    keys = sorted({k for k in overrides if ALL_HANZI.fullmatch(k or "")}, key=len, reverse=True)
    if not keys:
        return {}
    ends = {p[3]: n for n, p in enumerate(pieces)}
    runs, n = {}, 0
    while n < len(pieces):
        kind, _piece, start, _end = pieces[n]
        hit = None
        if kind in ("word", "char"):
            for key in keys:
                last = ends.get(start + len(key))
                if (last is not None and text.startswith(key, start)
                        and all(pieces[x][0] in ("word", "char") for x in range(n, last + 1))):
                    hit = (last, key)
                    break
        if hit:
            runs[n] = hit
            n = hit[0] + 1
        else:
            n += 1
    return runs


def standard_pinyin(text: str, overrides: dict[str, str] | None = None) -> dict:
    """给一段中文注规范的拼音。返回 pinyin（整行）、words（每个词的读音和出处）、polyphones（要核对的）。
    overrides 是这节课词表里的词和它的拼音（老师确认过的读音优先）：
    这段话里出现了这些词，就用词表里的读音。"""
    text = unicodedata.normalize("NFC", str(text or "").strip())
    if not text:
        return {"text": "", "pinyin": "", "words": [], "polyphones": []}
    chosen, options = _program_readings(text)   # 跟 text 一个字对一项
    if len(chosen) != len(text):
        raise ValueError("程序注音和原文对不上位置")
    words, polyphones, tokens = [], [], []
    pieces = _pieces(text)
    runs = _override_runs(text, pieces, overrides or {})
    n = 0
    while n < len(pieces):
        kind, piece, start, pos = pieces[n]
        n += 1
        if (n - 1) in runs:
            last, word = runs[n - 1]
            reading = spaced(marks_from_numbers(_clean_py(overrides[word])), word)
            words.append({"text": word, "pinyin": reading, "source": "这节课的词表", "others": []})
            tokens.append(("word", reading))
            n = last + 1
            continue
        if kind == "other":
            tokens.append(("punct", PUNCT.get(piece, piece)))
            continue
        if kind == "latin":
            tokens.append(("word", piece))
            continue
        if kind == "word":
            readings = lexicon()[piece]
            context = "".join(chosen[start:pos])
            pick = next((r for r in readings if _key(r[0]) == _key(context)), readings[0])
            source = f"《等级标准》{pick[1]}词表"
            others = [spaced(r[0], piece) for r in readings if r is not pick]
        else:
            pick = (chosen[start], "")
            source = "程序注音（词表里没有这个字）"
            others = [o for o in options[start] if o != chosen[start]]
        reading = spaced(pick[0], piece)
        if others:
            polyphones.append(f"{piece}：注了 {reading}（还可读 {'、'.join(others)}）")
        words.append({"text": piece, "pinyin": reading, "source": source, "others": others})
        tokens.append(("word", reading))
    line = ""
    for i, (kind, value) in enumerate(tokens):
        glued = kind == "punct" and value not in OPENERS
        after_opener = i > 0 and tokens[i - 1][0] == "punct" and tokens[i - 1][1] in OPENERS
        line += value if (not line or glued or after_opener) else " " + value
    if SENTENCE_END.search(text):
        line = re.sub(r"(^|[.?!]\s+)([a-zāáǎàēéěèīíǐìōóǒòūúǔùǖǘǚǜü])",
                      lambda m: m.group(1) + m.group(2).upper(), line)
    return {"text": text, "pinyin": line, "words": words, "polyphones": list(dict.fromkeys(polyphones))}


def same_reading(a: str, b: str) -> bool:
    return _key(a) == _key(b)


def word_reading(hanzi: str, given: str = "") -> dict:
    """一个词（词卡、词表上的一项）的拼音从哪来：给了就按给的（和词表不一样的标出来），
    没给按《等级标准》词表，表里没有才程序注。返回 pinyin、source（出处）、notes（要老师核对的）、levels（等级）。"""
    std = standard_pinyin(hanzi)
    words = std["words"]
    exact = len(words) == 1 and words[0]["source"].startswith("《等级标准》")
    notes = list(std["polyphones"])
    given = spaced(marks_from_numbers(given or ""), hanzi) if given else ""   # 老师连着写也按音节分开
    if given:
        pinyin = given
        if same_reading(given, std["pinyin"]):
            source = words[0]["source"] if exact else "指定的拼音"
        else:
            source = "指定的拼音"
            ref = f"《等级标准》词表（{std['pinyin']}）" if exact else f"程序注音（{std['pinyin']}）"
            notes.insert(0, f"指定的拼音 {given} 和{ref}不一样，按指定的排了，请核对")
    else:
        pinyin = std["pinyin"]
        if exact:
            source = words[0]["source"]
        elif words and all(w["source"].startswith("《等级标准》") for w in words):
            source = "按《等级标准》词表逐词拼的"
            notes.append("词表里没有这个整词，是一个词一个词按词表注的，请核对")
        else:
            source = "程序注音"
            notes.append("词表里没有，是程序注的音，请核对")
    return {"pinyin": pinyin, "source": source, "notes": notes, "levels": levels_of(hanzi)}


def levels_of(word: str) -> list[str]:
    """这个词在《等级标准》词表里是几级（一个词有几种读音、分在不同等级的，都列出来，低的在前）。"""
    found = [level for _py, level in lexicon().get(word, [])]
    return sorted(dict.fromkeys(found), key=LEVELS.index)
