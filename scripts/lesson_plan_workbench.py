"""Task-bound, append-only editing of the fifteen-section lesson draft."""
from __future__ import annotations

import json
import re

from output_service import OutputService
from task_runtime import TaskRuntime


# Keep the original section keys and headings so a later structured migration can
# read these drafts without guessing which field a teacher edited.
SECTION_SPECS = (
    ("basic_info", "一 教学基本信息"),
    ("learner_analysis", "二 教学对象与学情分析"),
    ("material_analysis", "三 教材与教学内容分析"),
    ("teaching_content", "四 教学内容"),
    ("objectives", "五 教学目标"),
    ("key_difficult_points", "六 教学重点和难点"),
    ("methods_strategies", "七 教学方法与总体策略"),
    ("time_allocation", "八 教学时间与课时分配"),
    ("resources", "九 教学资源与教具"),
    ("teaching_steps", "十 教学步骤"),
    ("assessment", "十一 教学评价"),
    ("homework", "十二 作业与课后任务"),
    ("board_ppt_design", "十三 板书与 PPT 结构设计"),
    ("design_rationale", "十四 教学设计思路与依据"),
    ("reflection", "十五 课后反思"),
)
SECTION_KEYS = frozenset(key for key, _ in SECTION_SPECS)
REFLECTION_PLACEHOLDER = "（本栏由教师课后填写）"


def _legacy_sections(payload: dict) -> dict[str, str]:
    sections = {key: "" for key, _ in SECTION_SPECS}
    sections["basic_info"] = str(payload.get("title") or "")
    sections["objectives"] = "\n".join(str(item) for item in payload.get("goals") or [])
    sections["teaching_steps"] = "\n".join(
        f"{item.get('phase') or '教学活动'}（{item.get('minutes', 0)} 分钟）\n"
        f"教师：{item.get('teacher') or '待补'}\n学生：{item.get('learners') or '待补'}"
        for item in payload.get("steps") or [] if isinstance(item, dict)
    )
    sections["reflection"] = REFLECTION_PLACEHOLDER
    return sections


def _payload_for(state: dict, artifact: dict) -> dict | None:
    for job in state["jobs"]:
        if job["kind"] != "lesson_plan" or job["status"] != "completed":
            continue
        try:
            result = json.loads(job["result"] or "{}")
        except (TypeError, ValueError):
            continue
        if result.get("artifact_id") == artifact["id"]:
            return job["payload"]
    return None


def lesson_versions(runtime: TaskRuntime, artifact_id: str | None = None) -> dict:
    state = runtime.snapshot()
    artifacts = [row for row in state["artifacts"] if row["kind"] == "lesson_plan"]
    if artifact_id and not any(row["id"] == artifact_id for row in artifacts):
        raise ValueError("教案版本不属于当前任务")
    selected = next((row for row in artifacts if row["id"] == artifact_id), None) if artifact_id else (
        max(artifacts, key=lambda row: row["version"]) if artifacts else None)
    payload = _payload_for(state, selected) if selected else None
    if selected and payload is None:
        raise ValueError("教案版本缺少可读正文，不能编辑或恢复")
    sections = (payload.get("sections") if payload else None) or (_legacy_sections(payload) if payload else None)
    if sections is not None and (not isinstance(sections, dict) or set(sections) != SECTION_KEYS):
        raise ValueError("教案栏目结构不完整，不能编辑或恢复")
    return {
        "revision": state["revision"],
        "section_specs": [{"key": key, "title": title} for key, title in SECTION_SPECS],
        "versions": [{"id": row["id"], "version": row["version"], "status": row["status"]}
                     for row in artifacts],
        "selected": {"id": selected["id"], "version": selected["version"],
                     "status": selected["status"], "title": payload.get("title"),
                     "sections": sections, "decision_ids": payload.get("decision_ids") or []}
                    if selected else None,
    }


def save_lesson(runtime: TaskRuntime, body: dict, expected_revision: int) -> dict:
    """Apply only named sections, then publish a new DOCX version."""
    if not isinstance(body, dict):
        raise ValueError("教案请求无效")
    base_id = body.get("base_artifact_id")
    if base_id is not None and not isinstance(base_id, str):
        raise ValueError("教案基准版本无效")
    mode = body.get("mode", "edit")
    if mode not in {"edit", "restore"}:
        raise ValueError("教案操作无效")
    state = runtime.snapshot()
    existing = [row for row in state["artifacts"] if row["kind"] == "lesson_plan"]
    current = max(existing, key=lambda row: row["version"]) if existing else None
    if current and not base_id:
        raise ValueError("编辑教案须指定当前版本")
    if not current and base_id:
        raise ValueError("当前任务没有可编辑的教案")
    if mode == "edit" and current and base_id != current["id"]:
        raise ValueError("教案基准已变化，请刷新后再编辑")
    if mode == "restore" and (not current or not base_id):
        raise ValueError("请选择要恢复的历史版本")
    selected = lesson_versions(runtime, base_id)["selected"] if base_id else None
    if mode == "restore" and selected["id"] == current["id"]:
        raise ValueError("该版本已经是当前教案")
    patch = body.get("sections", {})
    if mode == "restore" and patch:
        raise ValueError("恢复版本不能同时修改栏目")
    if not isinstance(patch, dict) or set(patch) - SECTION_KEYS:
        raise ValueError("教案栏目编号无效")
    if any(not isinstance(value, str) or len(value) > 20000 for value in patch.values()):
        raise ValueError("教案栏目内容无效或过长")
    sections = dict(selected["sections"]) if selected else {key: "" for key, _ in SECTION_SPECS}
    sections.update({key: value.strip() for key, value in patch.items()})
    if not sections["reflection"]:
        sections["reflection"] = REFLECTION_PLACEHOLDER
    if sum(len(value) for value in sections.values()) > 120000:
        raise ValueError("教案全文过长")
    title = selected["title"] if mode == "restore" else body.get("title", selected["title"] if selected else None)
    if not isinstance(title, str) or not 1 <= len(title.strip()) <= 200:
        raise ValueError("教案标题无效")
    raw_ids = selected["decision_ids"] if mode == "restore" else body.get(
        "decision_ids", selected["decision_ids"] if selected else [])
    if not isinstance(raw_ids, list) or len(raw_ids) > 200 or any(
            not isinstance(ident, str) or not re.fullmatch(r"[0-9a-f]{32}", ident)
            for ident in raw_ids):
        raise ValueError("成果关联决定编号无效")
    if mode == "edit" and selected and sections == selected["sections"] and (
            title.strip() == selected["title"] and raw_ids == selected["decision_ids"]):
        raise ValueError("教案内容没有变化")
    payload = {"title": title.strip(), "sections": sections,
               "decision_ids": list(dict.fromkeys(raw_ids)),
               "base_artifact_id": base_id, "edit_mode": mode,
               "lesson_format": "v8_fifteen_text_draft"}
    started = runtime.start_job("lesson_plan", payload, expected_revision)
    return OutputService(runtime).build(started["job_id"], started["revision"])
