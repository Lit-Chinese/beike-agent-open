"""每节课的课包：原材料、词表、成品（一份课的内容、两个入口、一套工具）。

设计思路：底层保留原文、词表、拼音、图片和教师确认过的修改，再把它们做成
词卡、练习或课件。按钮操作和助理对话共用这些内容与制作工具……老师修正一个词或读音后，系统提示哪些材料受影响，
由老师选择更新；已确认的材料和旧版本保留。

- 存在本任务的运行目录 lesson/ 下（和 ppt/、print/ 并列），学生的任务文件夹里只放做出来的成品文件：
  words.json（词表）、sources.json（贴进来的课文、对话）、materials.json（成品：每一版用了哪些词的哪一版）。
- 词表的每个词：汉字、拼音、拼音从哪来、等级、英文、插图画什么、要核对的地方、改过几次（rev）。
  拼音默认按《等级标准》词表注（pinyin_std.word_reading），老师改过就标“已确认”，以后不再自动改。
- 成品每出一版，记下用到的词、用到了这个词的哪几样（汉字、拼音、英文、插图），和当时各自改到第几次。
  后来改的正好是它用到的那几样（或者词删了），这一版才算“受影响”——只改英文不会让挖空练习受影响。
  列出来让老师选更新哪几样；更新是按原来的做法重出一版，旧版留着。
- 快捷工具（网页上的按钮）和助理（对话里的工具）读写的都是这同一份课包。两边可能同时写，所以读改写都加文件锁。
"""
from __future__ import annotations

import fcntl
import json
import os
import re
import time
import unicodedata
from contextlib import contextmanager
from pathlib import Path

import pinyin_std

FIELDS = ("hanzi", "pinyin", "english", "picture")
FIELD_NAMES = {"hanzi": "汉字", "pinyin": "拼音", "english": "英文", "picture": "插图"}
# 贴课文找生词时不列的：纯语法小词（几乎不会单独做成词卡）
PARTICLES = set("的了吗呢吧啊呀哦嗯着过得地")
MAX_WORDS = 200
MAX_TEXT = 5000


class LessonError(ValueError):
    """给老师、给智能体看的：说清楚哪里不对、怎么改。"""


def now_ms() -> int:
    return int(time.time() * 1000)


def _clean(value, limit: int) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", str(value or ""))).strip()[:limit]


class Lesson:
    """一节课的课包。work 是这节课的运行目录下的 lesson/。"""

    def __init__(self, work: Path):
        self.dir = Path(work)

    # ── 读写 ──────────────────────────────────────────
    def _path(self, name: str) -> Path:
        return self.dir / name

    def _read(self, name: str, default):
        try:
            return json.loads(self._path(name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return default

    def _write(self, name: str, data) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self._path(f".{name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, self._path(name))

    @contextmanager
    def locked(self):
        """读改写之间不让别人插进来（网页按钮和助理可能同时动词表）。"""
        self.dir.mkdir(parents=True, exist_ok=True)
        with open(self._path(".lock"), "w") as fh:
            fcntl.flock(fh, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(fh, fcntl.LOCK_UN)

    # ── 这节课叫什么 ──────────────────────────────────────
    def title(self) -> str:
        return self._read("meta.json", {}).get("title", "")

    def set_title(self, title: str) -> str:
        title = _clean(title, 30)
        with self.locked():
            meta = self._read("meta.json", {})
            meta["title"] = title
            self._write("meta.json", meta)
        return title

    # ── 词表 ──────────────────────────────────────────
    def _book(self) -> dict:
        return self._read("words.json", {"seq": 0, "words": []})

    def words(self) -> list[dict]:
        return self._book()["words"]

    def word(self, word_id: str) -> dict:
        for w in self.words():
            if w["id"] == word_id:
                return w
        raise LessonError(f"词表里没有 {word_id} 这一项（可能已经删了）。")

    def _new_word(self, seq: int, hanzi: str, pinyin: str = "", english: str = "", picture: str = "") -> dict:
        reading = pinyin_std.word_reading(hanzi, pinyin)
        return {"id": f"w{seq}", "hanzi": hanzi, "pinyin": reading["pinyin"], "pinyin_source": reading["source"],
                "pinyin_confirmed": bool(pinyin), "levels": reading["levels"], "notes": reading["notes"],
                "english": english, "picture": picture, "rev": 1, "revs": {f: 1 for f in FIELDS},
                "updated_at": now_ms()}

    def add(self, items: list) -> dict:
        """往词表里加词：每项至少有汉字，可带拼音、英文、插图画什么。已经在词表里的同一个词不重复加。"""
        if not isinstance(items, list) or not items:
            raise LessonError("要给出加进词表的词。")
        added, existed = [], []
        with self.locked():
            book = self._book()
            have = {w["hanzi"]: w for w in book["words"]}
            for item in items:
                item = item if isinstance(item, dict) else {"hanzi": item}
                hanzi = re.sub(r"\s+", "", _clean(item.get("hanzi"), 40))
                if not pinyin_std.HANZI.search(hanzi):
                    raise LessonError(f"“{hanzi or '（空）'}”里没有汉字。")
                if len(hanzi) > 12:
                    raise LessonError(f"“{hanzi}”太长了，词表里一项最多 12 个字。")
                if hanzi in have:
                    existed.append(have[hanzi]["id"])
                    continue
                if len(book["words"]) >= MAX_WORDS:
                    raise LessonError(f"一节课的词表最多 {MAX_WORDS} 个词。")
                book["seq"] += 1
                word = self._new_word(book["seq"], hanzi, _clean(item.get("pinyin"), 48),
                                      _clean(item.get("english"), 60), _clean(item.get("picture"), 200))
                book["words"].append(word)
                have[hanzi] = word
                added.append(word)
            self._write("words.json", book)
        self._log({"kind": "add", "words": [w["id"] for w in added]})
        return {"added": added, "existed": existed, "words": self.words()}

    def update(self, word_id: str, fields: dict) -> dict:
        """改词表里的一项（老师纠正读音、补英文、改插图描述……）。改了就算新的一版（rev+1），
        返回改后的这一项和受它影响的成品。"""
        if not isinstance(fields, dict) or not fields:
            raise LessonError("要说明改哪一处。")
        with self.locked():
            book = self._book()
            word = next((w for w in book["words"] if w["id"] == word_id), None)
            if word is None:
                raise LessonError(f"词表里没有 {word_id} 这一项（可能已经删了）。")
            changed = []
            if "hanzi" in fields:
                hanzi = re.sub(r"\s+", "", _clean(fields["hanzi"], 40))
                if not pinyin_std.HANZI.search(hanzi):
                    raise LessonError("汉字不能是空的。")
                if hanzi != word["hanzi"]:
                    if any(w["hanzi"] == hanzi and w["id"] != word_id for w in book["words"]):
                        raise LessonError(f"词表里已经有“{hanzi}”了。")
                    fresh = self._new_word(0, hanzi, _clean(fields.get("pinyin"), 48))
                    word.update({k: fresh[k] for k in ("hanzi", "pinyin", "pinyin_source", "pinyin_confirmed", "levels", "notes")})
                    changed.append("hanzi")
            confirmed_only = False
            if "pinyin" in fields and "hanzi" not in changed:
                given = _clean(fields["pinyin"], 48)
                if given:   # 老师给的读音：改了算新一版；没改只是点了确认，标“已确认”，不算改动
                    reading = pinyin_std.word_reading(word["hanzi"], given)
                    if not pinyin_std.same_reading(reading["pinyin"], word["pinyin"]):   # 只是空格不一样不算改了读音
                        changed.append("pinyin")
                    elif not word["pinyin_confirmed"]:
                        confirmed_only = True
                    word.update(pinyin=reading["pinyin"], pinyin_source="老师确认过的", pinyin_confirmed=True, notes=[])
                else:   # 清空 = 不要老师的读音了，回到按词表注
                    reading = pinyin_std.word_reading(word["hanzi"])
                    if not pinyin_std.same_reading(reading["pinyin"], word["pinyin"]):
                        changed.append("pinyin")
                    word.update(pinyin=reading["pinyin"], pinyin_source=reading["source"], pinyin_confirmed=False,
                                notes=reading["notes"])
            for key, limit in (("english", 60), ("picture", 200)):
                if key in fields and _clean(fields[key], limit) != word[key]:
                    word[key] = _clean(fields[key], limit)
                    changed.append(key)
            if changed:
                word["rev"] += 1
                revs = word.setdefault("revs", {f: word["rev"] - 1 for f in FIELDS})
                for field in set(changed) | ({"pinyin"} if "hanzi" in changed else set()):
                    revs[field] = revs.get(field, 1) + 1
            if changed or confirmed_only:
                word["updated_at"] = now_ms()
                self._write("words.json", book)
        if changed or confirmed_only:
            self._log({"kind": "update", "word": word_id, "fields": changed or ["confirm"]})
        return {"word": word, "changed": changed, "confirmed": confirmed_only, "affected": self.affected([word_id])}

    def remove(self, word_id: str) -> dict:
        with self.locked():
            book = self._book()
            kept = [w for w in book["words"] if w["id"] != word_id]
            if len(kept) == len(book["words"]):
                raise LessonError(f"词表里没有 {word_id} 这一项。")
            book["words"] = kept
            self._write("words.json", book)
        self._log({"kind": "remove", "word": word_id})
        return {"removed": word_id, "affected": self.affected([word_id])}

    def pick(self, word_ids: list) -> list[dict]:
        """按给的顺序取出词表里的这几项。"""
        if not isinstance(word_ids, list) or not word_ids:
            raise LessonError("要从词表里选至少一个词。")
        by_id = {w["id"]: w for w in self.words()}
        missing = [i for i in word_ids if i not in by_id]
        if missing:
            raise LessonError(f"词表里没有 {'、'.join(map(str, missing))}（可能已经删了），重新选一下。")
        return [by_id[i] for i in word_ids]

    def ids_for(self, hanzi_list: list[str]) -> dict:
        """汉字 → 词表里的编号（不在词表里的不给）。"""
        by_hanzi = {w["hanzi"]: w["id"] for w in self.words()}
        return {h: by_hanzi[h] for h in hanzi_list if h in by_hanzi}

    # ── 贴课文找生词 ───────────────────────────────────
    def candidates(self, text: str) -> dict:
        """从一段课文、对话里按《等级标准》词表切出词来，标上等级和拼音，供老师挑进词表。"""
        text = unicodedata.normalize("NFC", str(text or "")).strip()
        if not text:
            raise LessonError("先贴一段课文或对话。")
        if len(text) > MAX_TEXT:
            raise LessonError(f"一次最多 {MAX_TEXT} 个字，长的请分几段。")
        have = {w["hanzi"] for w in self.words()}
        seen, out = set(), []
        for kind, piece in pinyin_std.segment(text):
            if kind not in ("word", "char") or piece in seen or piece in PARTICLES:
                continue
            seen.add(piece)
            reading = pinyin_std.word_reading(piece)
            out.append({"hanzi": piece, "pinyin": reading["pinyin"], "levels": reading["levels"],
                        "in_list": piece in have, "notes": reading["notes"]})
        return {"text": text, "candidates": out}

    def add_source(self, text: str, title: str = "") -> dict:
        text = unicodedata.normalize("NFC", str(text or "")).strip()
        if not text:
            raise LessonError("原材料不能是空的。")
        with self.locked():
            sources = self._read("sources.json", [])
            for s in sources:
                if s["text"] == text:
                    return s
            item = {"id": f"s{len(sources) + 1}", "title": _clean(title, 40) or text.splitlines()[0][:16],
                    "text": text[:MAX_TEXT], "at": now_ms()}
            sources.append(item)
            self._write("sources.json", sources)
        return item

    def sources(self) -> list[dict]:
        return self._read("sources.json", [])

    # ── 成品 ──────────────────────────────────────────
    def materials(self) -> dict:
        return self._read("materials.json", {})

    def record(self, key: str, kind: str, title: str, files: list[str], word_ids: list[str], params: dict,
               fields: tuple | dict = FIELDS) -> dict:
        """成品出了一版：记下文件、用到的词和这个词的哪几样（fields）各改到第几次、怎么做的（params，“更新”时照着重做）。
        fields 可以按词分开给（{词的编号: (汉字, 拼音…)}）：课件上有的词只出现了汉字，它的英文改了不算受影响。"""
        with self.locked():
            data = self.materials()
            current = {w["id"]: w for w in self.words()}
            item = data.setdefault(key, {"id": key, "kind": kind, "title": title, "versions": []})
            item["title"] = title
            used = {i: {f: _revs(current[i]).get(f, 1) for f in (fields.get(i, FIELDS) if isinstance(fields, dict) else fields)}
                    for i in word_ids if i in current}
            version = {"v": len(item["versions"]) + 1, "files": files, "words": used, "params": params, "at": now_ms()}
            item["versions"].append(version)
            self._write("materials.json", data)
        return {"id": key, "kind": kind, "title": title, **version}

    def affected(self, word_ids: list[str] | None = None) -> list[dict]:
        """哪些成品的最新一版用的是旧词（后来改了、删了）。word_ids 给了就只看这几个词。"""
        current = {w["id"]: w for w in self.words()}
        out = []
        for item in self.materials().values():
            latest = item["versions"][-1]
            stale = []
            for wid, used in latest["words"].items():
                if word_ids is not None and wid not in word_ids:
                    continue
                word = current.get(wid)
                if word is None:
                    stale.append({"id": wid, "what": "删了"})
                    continue
                if isinstance(used, int):   # 早先只记了总次数
                    moved = ["汉字"] if word["rev"] != used else []
                else:
                    moved = [FIELD_NAMES[f] for f, rev in used.items() if _revs(word).get(f, 1) != rev]
                if moved:
                    stale.append({"id": wid, "hanzi": word["hanzi"], "what": "、".join(moved) + "改了"})
            if stale:
                out.append({"id": item["id"], "kind": item["kind"], "title": item["title"], "version": latest["v"],
                            "files": latest["files"], "words": stale})
        return out

    def summary(self) -> dict:
        """网页“本课词表”和助理看的全貌：词表、原材料、成品（最新一版）、受影响的成品。
        stamp 是读的时刻（微秒）：网页同时存几处时，回复可能先后颠倒，只认更新的那份。"""
        stamp = time.time_ns() // 1000
        materials = [{"id": m["id"], "kind": m["kind"], "title": m["title"], "version": m["versions"][-1]["v"],
                      "files": m["versions"][-1]["files"], "at": m["versions"][-1]["at"]}
                     for m in self.materials().values()]
        materials.sort(key=lambda m: m["at"], reverse=True)
        return {"title": self.title(), "words": self.words(), "sources": self.sources(), "materials": materials,
                "affected": self.affected(), "stamp": stamp}

    def _log(self, entry: dict) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        with self._path("history.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"at": now_ms(), **entry}, ensure_ascii=False) + "\n")


def lesson_from_env() -> Lesson:
    """服务端给的这节课（BEIKE_TASK_ROOT/教师/课的编号/lesson）：网页那头是服务端按“这个对话在哪节课里”给的环境变量，
    不接受网页或模型传来的路径。"""
    owner, task = os.environ.get("BEIKE_OWNER_ID", ""), os.environ.get("BEIKE_TASK_ID", "")
    valid = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
    if not valid.fullmatch(owner) or not valid.fullmatch(task):
        raise LessonError("服务端没有绑定教师和任务。")
    return Lesson(Path(os.environ.get("BEIKE_TASK_ROOT", "")).resolve() / owner / task / "lesson")


def _revs(word: dict) -> dict:
    """一个词的汉字、拼音、英文、插图各改到第几次（早先的词表没有分开记，就都按总次数算）。"""
    return word.get("revs") or {f: word.get("rev", 1) for f in FIELDS}
