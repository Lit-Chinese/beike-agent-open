"""网页“小工具”背后的程序（首页一块小工具区域，点进去就能做那些预设的活动）。

用法：python3 toolbox_cli.py <动作>，参数是标准输入里的一段 JSON，结果是一段 JSON（{"ok": true, ...} 或 {"ok": false, "error": ...}）。
网页插件 beike-toolbox 的 /api/beike.toolbox 调它；助理（chain_mcp.py）调的是同一个 run()——一套工具、两个入口。
哪一节课由服务端定（BEIKE_TASK_ROOT/BEIKE_OWNER_ID/BEIKE_TASK_ID、BEIKE_TASK_DIR）：网页那头是服务端按“这个对话在哪节课里”
给的环境变量，助理那头是 chain_mcp 核对过的那节课（folder_scope）。不接受网页传来的路径。
BEIKE_LESSON_TITLE 是这节课在“我的备课”里的名字（侧边栏改名以它为准），课包里的名字跟着它。

动作：
  lesson        这节课的全貌：名字、词表、原材料、成品、受影响的成品
  title         给这节课起名字 {title}
  candidates    贴一段课文或对话，按《等级标准》词表切出词来 {text}
  words_add     加进词表 {items:[{hanzi, pinyin?, english?, picture?}]}
  word_update   改词表里的一项 {id, fields:{pinyin|english|picture|hanzi}}
  word_remove   删掉一项 {id}
  level         查等级 {text}（空格、顿号分开的几个词或语法点）
  pinyin        加拼音 {text}
  cards         做词卡 {word_ids, version, layout, style, no_pictures, title}
  exercise      做练习 {text, type, order_mode, target_ids, targets, word_bank, title, seed, items_text}
                （items_text：老师改好的题目，一行一题，写法见 exercises.py 开头；带 base_id 就是改那一份）
  copybook      做字帖 {word_ids, text, exclude, grid, size, trace, partial, strokes, pinyin, title}
  uno           做中文 UNO {word_ids, words, face, skip, reverse, draw2, wild, title}
  radical       做部首卡 {word_ids, text, exclude, per_page, title}
  copybook_chars 字帖要写哪些字、怎么读、《等级标准》要求几级会写 {word_ids, text, exclude}（不出 PDF，网页选字时看）
                （做词卡、做练习、做字帖带上 base_id = 某份成品的编号：从它最新一版的做法出发，写了的项盖上去——“接着改”）
  refresh       受影响的成品按现在的词表重做一版 {id}
"""
from __future__ import annotations

import base64
import contextlib
import contextvars
import json
import os
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import lesson_store  # noqa: E402
import pinyin_std  # noqa: E402

ERRORS = (ValueError,)   # 各工具自己的错误都是 ValueError 的子类：说清楚哪里不对、怎么改
_FOLDER: contextvars.ContextVar[Path | None] = contextvars.ContextVar("beike_task_folder", default=None)


@contextlib.contextmanager
def folder_scope(folder):
    """助理那头（chain_mcp）一次调用里用哪节课的任务文件夹：它核对过 task_id 再定，不读启动时的环境变量。"""
    token = _FOLDER.set(Path(folder) if folder else None)
    try:
        yield
    finally:
        _FOLDER.reset(token)


def _folder() -> Path:
    folder = _FOLDER.get() or os.environ.get("BEIKE_TASK_DIR", "")
    if not folder:
        raise lesson_store.LessonError("服务端没有绑定任务文件夹。")
    return Path(folder)


def sync_title(lesson) -> None:
    """课包里的名字跟着“我的备课”里的名字（服务端给的 BEIKE_LESSON_TITLE）；没给就不动。"""
    want = lesson_store._clean(os.environ.get("BEIKE_LESSON_TITLE", ""), 30)
    if want and want != lesson.title():
        lesson.set_title(want)


def _runtime(lesson) -> Path:
    return lesson.dir.parent   # 这个任务的运行目录：lesson/、print/ 都在下面


def _abs(rel: str) -> str:
    return str(_folder() / rel)


def _image(path: Path) -> str:
    return "data:image/jpeg;base64," + base64.b64encode(path.read_bytes()).decode("ascii") if path.is_file() else ""


def lesson_view(lesson) -> dict:
    out = lesson.summary()
    for item in out["materials"] + out["affected"]:
        item["files_abs"] = [_abs(rel) for rel in item["files"]]
    return out


def do_level(text: str, lesson) -> dict:
    """查等级：词按《等级标准》词表（一个词分在几个等级的都列出来），查不到再按语法点名称查。"""
    import kb_exact
    terms = [t for t in re.split(r"[\s,，、;；/]+", str(text or "").strip()) if t][:40]
    if not terms:
        raise lesson_store.LessonError("输入要查的词或语法点，几个之间用空格分开。")
    in_list = {w["hanzi"] for w in lesson.words()}
    level_names = dict(zip("1234567", pinyin_std.LEVELS))
    rows = []
    for term in dict.fromkeys(terms):
        reading = pinyin_std.word_reading(term) if pinyin_std.HANZI.search(term) else {"pinyin": "", "levels": [], "notes": []}
        row = {"term": term, "pinyin": reading["pinyin"], "levels": reading["levels"], "kind": "词", "in_list": term in in_list}
        if not row["levels"]:
            grammar = kb_exact.level(term, "grammar")
            if grammar:
                row.update(kind="语法点", levels=list(dict.fromkeys(level_names.get(str(g["level"]), str(g["level"])) for g in grammar)))
            elif pinyin_std.HANZI.search(term):
                parts = [p for kind, p in pinyin_std.segment(term) if kind in ("word", "char")]
                found = [f"{p}（{'、'.join(pinyin_std.levels_of(p)) or '表外'}）" for p in parts]
                row["note"] = "等级表里没有这个整词" + (f"，拆开是：{' + '.join(found)}" if len(parts) > 1 else "")
            else:
                row["note"] = "等级表里没有"
        rows.append(row)
    return {"rows": rows, "source": "《国际中文教育中文水平等级标准》词汇表、语法点表"}


def do_cards(lesson, args: dict, pictures: bool = True) -> dict:
    import print_cards
    out = print_cards.make_cards(_folder(), _runtime(lesson) / "print", args, lesson=lesson)
    out["pdf_abs"] = _abs(out["path"])
    if pictures:
        out["preview"] = _image(_runtime(lesson) / "print" / "previews" / out["job_id"] / "1.jpg")
    return out


def do_exercise(lesson, args: dict, pictures: bool = True) -> dict:
    import exercises
    out = exercises.make_exercise(_folder(), args, lesson=lesson)
    return exercises.with_previews(out) if pictures else out


def do_copybook(lesson, args: dict, pictures: bool = True) -> dict:
    import copybook
    out = copybook.make_copybook(_folder(), _runtime(lesson) / "print", args, lesson=lesson)
    out["pdf_abs"] = _abs(out["path"])
    if pictures:
        out["preview"] = _image(_runtime(lesson) / "print" / "previews" / out["job_id"] / "1.jpg")
    return out


def do_uno(lesson, args: dict, pictures: bool = True) -> dict:
    import uno_cards
    out = uno_cards.make_uno(_folder(), _runtime(lesson) / "print", args, lesson=lesson)
    out["pdf_abs"] = _abs(out["path"])
    if pictures:
        out["preview"] = _image(_runtime(lesson) / "print" / "previews" / out["job_id"] / "1.jpg")
    return out


def do_radical(lesson, args: dict, pictures: bool = True) -> dict:
    import radical_cards
    out = radical_cards.make_radical_cards(_folder(), _runtime(lesson) / "print", args, lesson=lesson)
    out["pdf_abs"] = _abs(out["path"])
    if pictures:
        out["preview"] = _image(_runtime(lesson) / "print" / "previews" / out["job_id"] / "1.jpg")
    return out


def do_game_cards(lesson, args: dict, pictures: bool = True) -> dict:
    import game_cards
    out = game_cards.make_game_cards(_folder(), _runtime(lesson) / "print", args, lesson=lesson)
    out["pdf_abs"] = _abs(out["path"])
    if pictures:
        out["preview"] = _image(_runtime(lesson) / "print" / "previews" / out["job_id"] / "1.jpg")
    return out


def do_vr_scene(lesson, args: dict, pictures: bool = True) -> dict:
    import vr_scene
    out = vr_scene.make_vr_scene(_folder(), _runtime(lesson) / "vr", args, lesson=lesson)
    out["html_abs"] = _abs(out["path"])
    return out


# 每种成品“用哪些词”的两种写法：从词表选（编号）、直接写（游戏卡片没有选词，卡上的字整份写）
PICKS = {"词卡": ("word_ids", "cards"), "练习": ("target_ids", "targets"), "字帖": ("word_ids", "text"),
         "UNO": ("word_ids", "words"), "部首卡": ("word_ids", "text"), "游戏卡片": ("word_ids", "cards"),
         "VR场景": ("word_ids", "items")}
MAKERS = {"词卡": do_cards, "练习": do_exercise, "字帖": do_copybook, "UNO": do_uno, "部首卡": do_radical,
          "游戏卡片": do_game_cards, "VR场景": do_vr_scene}
ACTION_KINDS = {"cards": "词卡", "exercise": "练习", "copybook": "字帖", "uno": "UNO", "radical": "部首卡",
                "game_cards": "游戏卡片", "vr_scene": "VR场景"}


def based_on(lesson, material_id: str, overlay: dict | None = None) -> tuple[str, dict]:
    """某份成品最新一版是怎么做的（params），换成现在的词表（删掉的词跳过）；overlay 里写了的项盖上去。
    “重做一版”“接着改”都从这里出发，同样的标题和版本出来就是这一份的新一版。返回 (种类, 参数)。"""
    item = lesson.materials().get(str(material_id or ""))
    if not item:
        raise lesson_store.LessonError(f"课包里没有“{material_id}”这份成品，先看看这节课的成品编号。")
    kind = item["kind"]
    params = {k: v for k, v in item["versions"][-1]["params"].items() if v is not None}
    overlay = {k: v for k, v in (overlay or {}).items() if v not in (None, "", []) and k != "base_id"}
    pick, free = PICKS[kind]
    if kind == "练习" and "items_text" not in overlay and any(k in overlay for k in ("text", pick, free, "type", "order_mode")):
        params.pop("items_text", None)   # 换了材料、目标词或题型：老师改过的题目不再照着用，按新的重新出题
    params.pop("word_text", None)
    if pick in overlay or free in overlay:   # 换了用哪些词：原来的两种写法都不要了
        params.pop(pick, None)
        params.pop(free, None)
    elif params.get(pick):   # 还用原来那些词：词表里删掉的跳过，练习的目标词按词表里现在的写法取
        current = {w["id"] for w in lesson.words()}
        params[pick] = [i for i in params[pick] if i in current]
        if kind != "练习" and not params[pick] and not params.get(free):
            raise lesson_store.LessonError(f"这份{kind}用到的词都从词表里删掉了，没法照着做。")
        if kind == "练习" and params[pick]:
            params[free] = []
    params.update(overlay)
    return kind, params


def do_refresh(lesson, material_id: str, pictures: bool = True) -> dict:
    """受影响的成品：照它最新一版的做法、用现在的词表重做一版（旧版留着）。
    课件按新词表换上拼音、英文再导出一版；教案里的字程序不替老师改。"""
    item = lesson.materials().get(str(material_id or ""))
    if item and item["kind"] == "课件":
        return refresh_deck(lesson)
    if item and item["kind"] == "教案":
        raise lesson_store.LessonError("教案里的字程序不替你改：到教案对话里跟助理说“词表改了，按现在的词表改教案”。")
    kind, params = based_on(lesson, material_id)
    if kind == "练习" and params.get("items_text"):   # 老师改过的题目：用到的词改了，照着改过来再重排
        import exercises
        before = (lesson.materials()[material_id]["versions"][-1]["params"].get("word_text") or {})
        current = {w["id"]: w for w in lesson.words()}
        after = {wid: {k: current[wid].get(k, "") for k in ("hanzi", "english", "pinyin")} for wid in before if wid in current}
        params["items_text"] = exercises.renamed_items(exercises.kind_of(params.get("type", ""), params.get("order_mode", "")),
                                                       params["items_text"], before, after)
    return {"kind": kind, **MAKERS[kind](lesson, params, pictures)}


def refresh_deck(lesson) -> dict:
    """课件用了旧词：只改了拼音、英文的页按新词表换上
    （图和朗读不动），再导出一版；汉字改了、词删了的页程序换不了，要到 PPT 对话里让助理重写。"""
    import ppt_tools   # 用到时才加载 pptkit
    ppt_tools.apply_media_profile()
    runtime = _runtime(lesson)
    ws = ppt_tools.Workspace(runtime / "ppt", _folder(), runtime.name)
    out = ppt_tools.refresh_words(ws)
    if not out["export"] and not out["rewrite"]:   # 页已经是新的，导出的文件还是旧的：再导出一版
        out["export"] = ppt_tools.export_deck(ws)
    pages = lambda items: "、".join(str(x["page"]) for x in items)
    parts = []
    if out["updated"]:
        parts.append(f"第 {pages(out['updated'])} 页换上了新的拼音、英文")
    if out["export"]:
        parts.append(f"导出了第 {out['export']['version']} 版（旧版留着）")
        out["export"]["abs_path"] = _abs(out["export"]["path"])
    if out["rewrite"]:
        parts.append(f"第 {pages(out['rewrite'])} 页的汉字改了或词删了，要到 PPT 对话里让助理重写")
    return {"kind": "课件", "message": "；".join(parts) or "课件用的都是现在的词表。",
            "name": (out["export"] or {}).get("name", ""), **out}


def _continue(lesson, args: dict, kind: str) -> dict:
    """带了 base_id：接着改那一份。"""
    found, params = based_on(lesson, args["base_id"], args)
    if found != kind:
        raise lesson_store.LessonError(f"“{args['base_id']}”是一份{found}，不是{kind}。")
    return params


def run(action: str, args: dict, lesson=None, *, pictures: bool = True) -> dict:
    """lesson 不给就用服务端绑定的这节课；pictures=False 不附网页用的小图（助理用不着）。"""
    lesson = lesson or lesson_store.lesson_from_env()
    if action == "lesson":
        return lesson_view(lesson)
    if action == "title":
        lesson.set_title(args.get("title", ""))
        return lesson_view(lesson)
    if action == "candidates":
        out = lesson.candidates(args.get("text", ""))
        lesson.add_source(out["text"])
        return out
    if action == "words_add":
        out = lesson.add(args.get("items") or [])
        return {"added": [w["id"] for w in out["added"]], "existed": out["existed"], **lesson_view(lesson)}
    if action == "word_update":
        out = lesson.update(str(args.get("id", "")), args.get("fields") or {})
        return {"changed": out["changed"], "confirmed": out["confirmed"], **lesson_view(lesson)}
    if action == "word_remove":
        lesson.remove(str(args.get("id", "")))
        return lesson_view(lesson)
    if action == "level":
        return do_level(args.get("text", ""), lesson)
    if action == "pinyin":
        import simple_tools
        return simple_tools.to_pinyin(args.get("text", ""))
    if action in ACTION_KINDS:
        kind = ACTION_KINDS[action]
        if args.get("base_id"):   # 接着改：标题跟着那一份走，出来是它的新一版
            args = _continue(lesson, args, kind)
        elif not args.get("title") and lesson.title():
            args = {**args, "title": lesson.title()}
        return MAKERS[kind](lesson, args, pictures)
    if action == "copybook_chars":
        import copybook
        items, notes = copybook.plan_chars(lesson, args.get("word_ids"), args.get("text") or "", args.get("exclude") or "")
        import radical_cards
        drawable = [i for i in items if copybook.strokes_of(i["char"]) is not None]
        kinds = {i["char"]: radical_cards.kind(i["char"]) for i in drawable}
        return {"chars": [{**{k: i[k] for k in ("char", "pinyin", "hand", "level")}, "single": kinds.get(i["char"]) == "single",
                           "unmarked": kinds.get(i["char"]) == "unmarked"} for i in items],
                "notes": notes, "no_strokes": [i["char"] for i in items if copybook.strokes_of(i["char"]) is None]}
    if action == "refresh":
        return do_refresh(lesson, args.get("id", ""), pictures)
    raise lesson_store.LessonError(f"不认得的动作：{action}")


def main(argv: list[str]) -> int:
    action = argv[1] if len(argv) > 1 else ""
    try:
        raw = sys.stdin.read()
        args = json.loads(raw) if raw.strip() else {}
        if not isinstance(args, dict):
            raise lesson_store.LessonError("参数要是一段 JSON 对象。")
        lesson = lesson_store.lesson_from_env()
        sync_title(lesson)
        # 助理那头（chain_mcp 另起进程来做成品）不要网页用的小图
        out = {"ok": True, **run(action, args, lesson, pictures=os.environ.get("BEIKE_TOOLBOX_NO_PICTURES") != "1")}
    except ERRORS as exc:
        out = {"ok": False, "error": str(exc)}
    sys.stdout.write(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
