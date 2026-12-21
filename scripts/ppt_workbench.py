"""Teacher-confirmed PPT outline and task-bound, append-only slide revisions.

Page types and theme names mirror the pptkit templates. This local renderer has editable text
slots; media and the 24 distinct layout templates are not imported here.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import uuid
from contextlib import closing

from output_service import OutputService
from task_runtime import TaskRuntime


PAGE_TYPES = {
    "cover": "封面", "objectives": "教学目标", "warmup": "情境导入",
    "section": "章节过渡", "vocab_overview": "生词总览", "vocab_word": "生词精讲",
    "vocab_example": "生词例句", "vocab_review": "生词复习", "grammar_point": "语法结构",
    "grammar_example": "语法例句", "grammar_check": "正误辨析", "phonetics_focus": "语音要点",
    "phonetics_contrast": "辨音操练", "text_reading": "课文呈现", "text_dialogue": "课文对话",
    "text_comprehension": "课文理解", "drill": "课堂操练", "semi_open_practice": "半开放操练",
    "assessment": "课堂检测", "activity": "交际活动", "visual_prompt": "视觉任务",
    "role_play": "角色扮演", "culture_compare": "文化比较", "summary": "总结与退出卡",
}
THEMES = {"daishan": "黛山 · 水墨远黛", "molan": "墨蓝 · 沉稳雅正", "dunhuang": "敦煌 · 暖沙石彩"}
PAGE_FIELDS = {"page_type", "title", "objective", "bullets", "teacher_note"}


def _hash(value: dict) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(raw).hexdigest()


def _text(value, label: str, limit: int = 2000) -> str:
    if not isinstance(value, str) or len(value) > limit:
        raise ValueError(f"{label}无效或过长")
    return value.strip()


def _slides(value) -> list[dict]:
    if not isinstance(value, list) or not 1 <= len(value) <= 45:
        raise ValueError("PPT 大纲须有 1—45 页")
    slides = []
    for index, row in enumerate(value, 1):
        if not isinstance(row, dict) or set(row) - PAGE_FIELDS:
            raise ValueError(f"第 {index} 页字段无效")
        page_type = row.get("page_type")
        if page_type not in PAGE_TYPES:
            raise ValueError(f"第 {index} 页页型不在页型目录中")
        bullets = row.get("bullets", [])
        if not isinstance(bullets, list) or len(bullets) > 8:
            raise ValueError(f"第 {index} 页要点过多")
        bullets = [_text(item, "页面要点", 160) for item in bullets]
        title = _text(row.get("title"), "页面标题", 90)
        if not title:
            raise ValueError(f"第 {index} 页标题不能为空")
        slides.append({"page_type": page_type, "title": title,
                       "objective": _text(row.get("objective", ""), "页面目的", 300),
                       "bullets": bullets,
                       "teacher_note": _text(row.get("teacher_note", ""), "教师备注", 2000)})
    return slides


def _contract(body: dict) -> dict:
    if not isinstance(body, dict):
        raise ValueError("PPT 大纲无效")
    title = _text(body.get("title"), "课件标题", 200)
    theme_id = body.get("theme_id", "daishan")
    if not title or theme_id not in THEMES:
        raise ValueError("课件标题或主题无效")
    return {"title": title, "theme_id": theme_id, "slides": _slides(body.get("slides"))}


def _outline_rows(runtime: TaskRuntime) -> list[dict]:
    with closing(sqlite3.connect(runtime.path)) as db:
        rows = db.execute("SELECT id,version,status,contract,sha256,created_revision "
                          "FROM ppt_outlines ORDER BY version").fetchall()
    return [{"id": row[0], "version": row[1], "status": row[2],
             "contract": json.loads(row[3]), "sha256": row[4],
             "created_revision": row[5]} for row in rows]


def _artifact_payload(state: dict, artifact_id: str) -> dict | None:
    for job in state["jobs"]:
        if job["kind"] != "ppt" or job["status"] != "completed":
            continue
        try:
            result = json.loads(job["result"] or "{}")
        except (TypeError, ValueError):
            continue
        if result.get("artifact_id") == artifact_id:
            return job["payload"]
    return None


def ppt_versions(runtime: TaskRuntime, artifact_id: str | None = None) -> dict:
    state = runtime.snapshot()
    outlines = _outline_rows(runtime)
    artifacts = [a for a in state["artifacts"] if a["kind"] == "ppt"]
    if artifact_id and not any(a["id"] == artifact_id for a in artifacts):
        raise ValueError("课件版本不属于当前任务")
    selected = next((a for a in artifacts if a["id"] == artifact_id), None) if artifact_id else (artifacts[-1] if artifacts else None)
    payload = _artifact_payload(state, selected["id"]) if selected else None
    return {"revision": state["revision"], "page_types": PAGE_TYPES, "themes": THEMES,
            "outlines": outlines, "current_outline": outlines[-1] if outlines else None,
            "versions": [{"id": a["id"], "version": a["version"], "status": a["status"],
                          "editable": bool(_artifact_payload(state, a["id"]) and
                                           _artifact_payload(state, a["id"]).get("ppt_workbench"))}
                         for a in artifacts],
            "selected": {"id": selected["id"], "version": selected["version"],
                         "status": selected["status"], "payload": payload if payload and payload.get("ppt_workbench") else None}
                        if selected else None}


def save_outline(runtime: TaskRuntime, body: dict, expected_revision: int) -> dict:
    contract = _contract(body)
    baseline = body.get("base_outline_id")
    rows = _outline_rows(runtime)
    state = runtime.snapshot()
    artifacts = [a for a in state["artifacts"] if a["kind"] == "ppt"]
    if artifacts and body.get("base_artifact_id") != artifacts[-1]["id"]:
        raise ValueError("当前课件版本已变化，请刷新后重新拟定大纲")
    if rows and baseline != rows[-1]["id"]:
        raise ValueError("PPT 大纲基准已变化，请刷新后再编辑")
    if not rows and baseline:
        raise ValueError("当前任务没有大纲基准")
    if rows and contract == rows[-1]["contract"]:
        raise ValueError("PPT 大纲内容没有变化")
    outline_id, digest = uuid.uuid4().hex, _hash(contract)
    with runtime.transaction(expected_revision) as (db, revision):
        db.execute("UPDATE ppt_outlines SET status='superseded' WHERE status='awaiting_confirmation'")
        version = (db.execute("SELECT MAX(version) FROM ppt_outlines").fetchone()[0] or 0) + 1
        db.execute("INSERT INTO ppt_outlines VALUES(?,?,?,?,?,?)",
                   (outline_id, version, "awaiting_confirmation",
                    json.dumps(contract, ensure_ascii=False), digest, revision))
        runtime._event(db, revision, "ppt_outline_save", {"outline_id": outline_id, "sha256": digest})
    return {"revision": revision, "outline_id": outline_id, "version": version,
            "status": "awaiting_confirmation", "sha256": digest}


def confirm_outline(runtime: TaskRuntime, body: dict, expected_revision: int) -> dict:
    outline_id, digest = body.get("outline_id"), body.get("sha256")
    with runtime.transaction(expected_revision) as (db, revision):
        row = db.execute("SELECT id,status,sha256,contract FROM ppt_outlines ORDER BY version DESC LIMIT 1").fetchone()
        if not row or row[0] != outline_id or row[1] != "awaiting_confirmation" or row[2] != digest:
            raise ValueError("待审大纲已变化，请重新查看后确认")
        if _hash(json.loads(row[3])) != row[2]:
            raise ValueError("大纲内容校验失败，不能生成课件")
        db.execute("UPDATE ppt_outlines SET status='confirmed' WHERE id=?", (outline_id,))
        runtime._event(db, revision, "ppt_outline_confirm", {"outline_id": outline_id, "sha256": digest})
    return {"revision": revision, "outline_id": outline_id, "status": "confirmed"}


def save_deck(runtime: TaskRuntime, body: dict, expected_revision: int) -> dict:
    mode = body.get("mode", "generate")
    if mode not in {"generate", "edit", "restore"}:
        raise ValueError("课件操作无效")
    state = runtime.snapshot()
    artifacts = [a for a in state["artifacts"] if a["kind"] == "ppt"]
    latest = artifacts[-1] if artifacts else None
    base_id = body.get("base_artifact_id")
    if mode == "generate":
        rows = _outline_rows(runtime)
        outline = rows[-1] if rows else None
        if not outline or outline["status"] != "confirmed" or outline["id"] != body.get("outline_id") or outline["sha256"] != body.get("sha256"):
            raise ValueError("须先确认当前大纲，才能生成课件")
        if latest and body.get("base_artifact_id") != latest["id"]:
            raise ValueError("当前课件版本已变化，请刷新后再生成")
        if latest and (current_payload := _artifact_payload(state, latest["id"])) and current_payload.get("outline_id") == outline["id"]:
            raise ValueError("这份大纲已生成课件；请逐页修改或重拟大纲")
        contract = outline["contract"]
        payload = {**contract, "ppt_workbench": 1, "outline_id": outline["id"],
                   "outline_sha256": outline["sha256"], "decision_ids": body.get("decision_ids", [])}
    else:
        if not latest or not base_id:
            raise ValueError("请选择当前课件或要恢复的旧版")
        selected = next((a for a in artifacts if a["id"] == base_id), None)
        if not selected:
            raise ValueError("课件版本不属于当前任务")
        if mode == "edit" and base_id != latest["id"]:
            raise ValueError("只能编辑当前课件；历史版请使用恢复")
        if mode == "restore" and base_id == latest["id"]:
            raise ValueError("该版本已经是当前课件")
        source = _artifact_payload(state, base_id)
        if not source or not source.get("ppt_workbench"):
            raise ValueError("旧简易课件没有逐页数据，请先新建大纲")
        payload = json.loads(json.dumps(source, ensure_ascii=False))
        payload["base_artifact_id"] = base_id
        if mode == "edit":
            patch = body.get("slides")
            if not isinstance(patch, dict) or not patch:
                raise ValueError("请指定要修改的页码")
            for raw_index, fields in patch.items():
                if not isinstance(raw_index, str) or not re.fullmatch(r"[1-9][0-9]*", raw_index):
                    raise ValueError("课件页码无效")
                index = int(raw_index) - 1
                if index >= len(payload["slides"]) or not isinstance(fields, dict) or not fields or set(fields) - PAGE_FIELDS:
                    raise ValueError("指定页面或字段无效")
                payload["slides"][index] = {**payload["slides"][index], **fields}
            payload["slides"] = _slides(payload["slides"])
            if payload["slides"] == source["slides"]:
                raise ValueError("课件页面没有变化")
        elif body.get("slides"):
            raise ValueError("恢复旧版不能同时修改页面")
    ids = payload.get("decision_ids") or []
    if not isinstance(ids, list) or len(ids) > 200 or any(not isinstance(x, str) or not re.fullmatch(r"[0-9a-f]{32}", x) for x in ids):
        raise ValueError("成果关联决定编号无效")
    payload["decision_ids"] = list(dict.fromkeys(ids))
    payload["edit_mode"] = mode
    started = runtime.start_job("ppt", payload, expected_revision)
    return OutputService(runtime).build(started["job_id"], started["revision"])
