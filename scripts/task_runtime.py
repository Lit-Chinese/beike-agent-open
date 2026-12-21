"""Transactional task decisions, teacher questions, revisions and artifact links."""
from __future__ import annotations

import json
import hashlib
import os
import sqlite3
import uuid
from contextlib import closing, contextmanager
from pathlib import Path

from chain_step import ChainError, NESTED, fallback_ladder, lookup_option, tri_state


class RevisionConflict(ChainError):
    pass


def _json(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


class TaskRuntime:
    def __init__(self, task_dir: Path):
        self.path = task_dir / "state.sqlite3"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        existing_profile = task_dir / "profile.json"
        initial_profile = (json.loads(existing_profile.read_text(encoding="utf-8"))
                           if existing_profile.exists() else {})
        h = hashlib.sha256()
        for source in sorted(NESTED.glob("*.json")):
            h.update(source.name.encode())
            h.update(hashlib.sha256(source.read_bytes()).digest())
        self.map_version = h.hexdigest()[:16]
        with closing(sqlite3.connect(self.path)) as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS meta (id INTEGER PRIMARY KEY CHECK(id=1),
                    revision INTEGER NOT NULL, profile TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS decisions (id TEXT PRIMARY KEY, node TEXT NOT NULL,
                    q TEXT NOT NULL, label TEXT NOT NULL, origin TEXT NOT NULL,
                    status TEXT NOT NULL, reason TEXT NOT NULL, depends TEXT NOT NULL, evidence TEXT NOT NULL,
                    input_revision INTEGER NOT NULL, created_revision INTEGER NOT NULL,
                    superseded_by TEXT);
                CREATE TABLE IF NOT EXISTS questions (id TEXT PRIMARY KEY,
                    question TEXT NOT NULL, affects TEXT NOT NULL, status TEXT NOT NULL,
                    answer TEXT, created_revision INTEGER NOT NULL,
                    answered_revision INTEGER);
                CREATE TABLE IF NOT EXISTS artifacts (id TEXT PRIMARY KEY, kind TEXT NOT NULL,
                    version INTEGER NOT NULL, path TEXT NOT NULL, sha256 TEXT NOT NULL,
                    status TEXT NOT NULL, depends TEXT NOT NULL,
                    input_revision INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, kind TEXT NOT NULL,
                    status TEXT NOT NULL, input_revision INTEGER NOT NULL,
                    payload TEXT NOT NULL, result TEXT);
                CREATE TABLE IF NOT EXISTS ppt_outlines (id TEXT PRIMARY KEY,
                    version INTEGER NOT NULL, status TEXT NOT NULL,
                    contract TEXT NOT NULL, sha256 TEXT NOT NULL,
                    created_revision INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS events (seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    revision INTEGER NOT NULL, action TEXT NOT NULL, payload TEXT NOT NULL);
            """)
            db.execute("INSERT OR IGNORE INTO meta VALUES(1,0,?)", (_json(initial_profile),))
            db.commit()

    @contextmanager
    def transaction(self, expected_revision: int):
        with closing(sqlite3.connect(self.path, timeout=10)) as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            revision = db.execute("SELECT revision FROM meta WHERE id=1").fetchone()[0]
            if revision != expected_revision:
                db.rollback()
                raise RevisionConflict(f"修订冲突：当前版本 {revision}，请求版本 {expected_revision}")
            try:
                yield db, revision + 1
                db.execute("UPDATE meta SET revision=? WHERE id=1", (revision + 1,))
                db.commit()
            except Exception:
                db.rollback()
                raise

    def snapshot(self) -> dict:
        with closing(sqlite3.connect(self.path)) as db:
            db.row_factory = sqlite3.Row
            rev, profile = db.execute("SELECT revision,profile FROM meta").fetchone()
            decisions = [dict(row) for row in db.execute("SELECT * FROM decisions ORDER BY created_revision,id")]
            questions = [dict(row) for row in db.execute("SELECT * FROM questions ORDER BY created_revision,id")]
            artifacts = [dict(row) for row in db.execute("SELECT * FROM artifacts ORDER BY kind,version")]
            jobs = [dict(row) for row in db.execute("SELECT * FROM jobs ORDER BY rowid")]
        for row in decisions:
            row["depends"] = json.loads(row["depends"])
            row["evidence"] = json.loads(row["evidence"])
        for row in questions:
            row["affects"] = json.loads(row["affects"])
        for row in artifacts:
            row["depends"] = json.loads(row["depends"])
        for row in jobs:
            row["payload"] = json.loads(row["payload"])
        return {"revision": rev, "profile": json.loads(profile),
                "decisions": decisions, "questions": questions,
                "artifacts": artifacts, "jobs": jobs}

    def _event(self, db, revision: int, action: str, payload: dict):
        payload = {"task_id": self.path.parent.name,
                   "run_id": os.environ.get("BEIKE_RUN_ID"),
                   "actor": "teacher" if action in {"answer", "veto"} else "agent",
                   "input_revision": revision - 1,
                   "map_version": self.map_version, **payload}
        db.execute("INSERT INTO events(revision,action,payload) VALUES(?,?,?)",
                   (revision, action, _json(payload)))

    @staticmethod
    def _invalidate_artifacts(db, decision_ids: list[str]):
        for row in db.execute("SELECT id,depends FROM artifacts WHERE status='current'"):
            if set(json.loads(row[1])) & set(decision_ids):
                db.execute("UPDATE artifacts SET status='stale' WHERE id=?", (row[0],))

    def update_profile(self, patch: dict, expected_revision: int) -> dict:
        if not patch or any(key not in {"duration_min", "level", "class_size", "target_output",
                                         "content_focus", "facts", "not_facts", "guards",
                                         "goals", "room"} for key in patch):
            raise ChainError("学情修改字段无效或为空")
        with self.transaction(expected_revision) as (db, rev):
            old = json.loads(db.execute("SELECT profile FROM meta").fetchone()[0])
            changed = [key for key, value in patch.items() if old.get(key) != value]
            updated = old | patch
            db.execute("UPDATE meta SET profile=?", (_json(updated),))
            affected = []
            for row in db.execute("SELECT id,depends FROM decisions WHERE status='current'"):
                if not json.loads(row[1]) or set(json.loads(row[1])) & set(changed):
                    affected.append(row[0])
                    db.execute("UPDATE decisions SET status='needs_review' WHERE id=?", (row[0],))
            self._invalidate_artifacts(db, affected)
            self._event(db, rev, "profile_update", {"changed": changed, "affected": affected})
        return {"revision": rev, "changed": changed, "affected": affected}

    def decide(self, node: str, q: str, label: str, reason: str,
               depends: list[str], evidence: list[dict], expected_revision: int,
               origin: str = "map") -> dict:
        if not reason:
            raise ChainError("决定必须说明依据")
        with self.transaction(expected_revision) as (db, rev):
            profile = json.loads(db.execute("SELECT profile FROM meta").fetchone()[0])
            if any(v.get("node") == node and v.get("q") == q and v.get("label") == label
                   for v in profile.get("vetoed", [])):
                raise ChainError("教师已否决这个选项")
            if origin == "map":
                option = lookup_option(node, q, label)
                if option is None:
                    raise ChainError("地图中找不到精确选项")
                unmet = [rule for rule in option.get("when", [])
                         if tri_state(rule, profile) == "unmet"]
                guard = option.get("guard") or {}
                if profile.get("guards", {}).get(guard.get("kind")) == "unmet":
                    unmet.append(guard.get("rule", "硬约束不满足"))
                if unmet:
                    raise ChainError("当前条件不允许这个选项：" + "；".join(unmet))
            else:
                if origin != "proposal":
                    raise ChainError("无效决定来源")
                self._question(node, q)
            previous = [row[0] for row in db.execute(
                "SELECT id FROM decisions WHERE node=? AND q=? AND status IN ('current','needs_review','paused')",
                (node, q))]
            ident = uuid.uuid4().hex
            for old_id in previous:
                db.execute("UPDATE decisions SET status='superseded',superseded_by=? WHERE id=?",
                           (ident, old_id))
            self._invalidate_artifacts(db, previous)
            db.execute("INSERT INTO decisions VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                       (ident, node, q, label, origin, "current" if origin == "map" else "provisional",
                        reason, _json(depends), _json(evidence), expected_revision, rev, None))
            self._event(db, rev, "decide", {"id": ident, "node": node, "q": q,
                                             "label": label, "origin": origin,
                                             "reason": reason, "replaces": previous})
        return {"revision": rev, "decision_id": ident, "replaces": previous,
                "status": "current" if origin == "map" else "provisional"}

    @staticmethod
    def _question(node: str, q: str) -> dict:
        path = NESTED / f"{node}.json"
        if not path.exists():
            raise ChainError("找不到备课节点")
        data = json.loads(path.read_text(encoding="utf-8"))
        match = next((x for x in data["questions"] + data.get("sub_questions", [])
                      if x["q_id"] == q), None)
        if match is None:
            raise ChainError("找不到问题")
        return data

    def backtrack(self, decision_id: str, reason: str, expected_revision: int) -> dict:
        with self.transaction(expected_revision) as (db, rev):
            row = db.execute("SELECT node,q,status FROM decisions WHERE id=?", (decision_id,)).fetchone()
            if not row or row[2] not in {"current", "provisional", "needs_review"}:
                raise ChainError("没有可回退的有效决定")
            node = self._question(row[0], row[1])
            qmap = {x["q_id"]: x for x in node["questions"] + node.get("sub_questions", [])}
            ladder = fallback_ladder(row[1], qmap, node)["ladder"]
            target = ladder[1] if len(ladder) > 1 else ladder[0]
            profile = json.loads(db.execute("SELECT profile FROM meta").fetchone()[0])
            db.execute("UPDATE decisions SET status='backtracked' WHERE id=?", (decision_id,))
            self._invalidate_artifacts(db, [decision_id])
            payload = {"node": row[0], "from": row[1], "to": target, "decision_id": decision_id,
                       "reason": reason, "retained_facts": profile,
                       "ladder": ladder}
            self._event(db, rev, "backtrack", payload)
        return {"revision": rev, **payload}

    def propose(self, node: str, q: str, label: str, reason: str,
                evidence: list[dict], expected_revision: int) -> dict:
        self._question(node, q)
        if lookup_option(node, q, label) is not None:
            raise ChainError("地图已有同名选项；请用地图选项精确定位")
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute("SELECT payload FROM events WHERE action='backtrack' ORDER BY seq DESC LIMIT 1").fetchone()
        prior = json.loads(row[0]) if row else {}
        if prior.get("node") != node or prior.get("to", {}).get("level") not in {node, q}:
            raise ChainError("临时做法须先沿原有台阶回到对应上层目的")
        return self.decide(node, q, label, reason, [], evidence,
                           expected_revision, origin="proposal")

    def confirm_proposal(self, decision_id: str, reason: str,
                         expected_revision: int) -> dict:
        if not reason:
            raise ChainError("临时做法须说明适用边界")
        with self.transaction(expected_revision) as (db, rev):
            row = db.execute("SELECT status,origin FROM decisions WHERE id=?",
                             (decision_id,)).fetchone()
            if not row or tuple(row) != ("provisional", "proposal"):
                raise ChainError("找不到待复核的临时做法")
            profile = json.loads(db.execute("SELECT profile FROM meta").fetchone()[0])
            if "unmet" in profile.get("guards", {}).values():
                raise ChainError("仍有明确不满足的硬约束，不能确认临时做法")
            db.execute("UPDATE decisions SET status='current',reason=? WHERE id=?",
                       (reason, decision_id))
            self._event(db, rev, "proposal_confirm", {"decision_id": decision_id,
                                                        "reason": reason})
        return {"revision": rev, "decision_id": decision_id, "status": "current"}

    def ask(self, question: str, affects: list[str], expected_revision: int) -> dict:
        if not question or len(affects) > 20:
            raise ChainError("教师问题无效")
        with self.transaction(expected_revision) as (db, rev):
            for ident in affects:
                row = db.execute("SELECT status FROM decisions WHERE id=?", (ident,)).fetchone()
                if not row or row[0] != "current":
                    raise ChainError("问题关联了非有效决定")
            qid = uuid.uuid4().hex
            db.execute("INSERT INTO questions VALUES(?,?,?,?,?,?,?)",
                       (qid, question, _json(affects), "pending", None, rev, None))
            for ident in affects:
                db.execute("UPDATE decisions SET status='paused' WHERE id=?", (ident,))
            self._invalidate_artifacts(db, affects)
            self._event(db, rev, "ask", {"question_id": qid, "affects": affects})
        return {"revision": rev, "question_id": qid, "status": "pending",
                "question": question}

    def answer(self, question_id: str, answer: str, expected_revision: int) -> dict:
        if not answer.strip():
            raise ChainError("回答不能为空")
        with self.transaction(expected_revision) as (db, rev):
            row = db.execute("SELECT status,affects FROM questions WHERE id=?", (question_id,)).fetchone()
            if not row or row[0] != "pending":
                raise ChainError("问题不存在或已经回答")
            affected = json.loads(row[1])
            db.execute("UPDATE questions SET status='answered',answer=?,answered_revision=? WHERE id=?",
                       (answer, rev, question_id))
            for ident in affected:
                db.execute("UPDATE decisions SET status='needs_review' WHERE id=? AND status='paused'",
                           (ident,))
            self._invalidate_artifacts(db, affected)
            self._event(db, rev, "answer", {"question_id": question_id,
                                             "answer": answer, "affected": affected})
        return {"revision": rev, "affected": affected, "status": "needs_review"}

    def veto(self, decision_id: str, said: str, expected_revision: int) -> dict:
        with self.transaction(expected_revision) as (db, rev):
            row = db.execute("SELECT node,q,label,status FROM decisions WHERE id=?", (decision_id,)).fetchone()
            if not row or row[3] not in {"current", "provisional", "needs_review"}:
                raise ChainError("找不到可否决的决定")
            profile = json.loads(db.execute("SELECT profile FROM meta").fetchone()[0])
            profile.setdefault("vetoed", []).append({"node": row[0], "q": row[1],
                                                      "label": row[2], "said": said})
            db.execute("UPDATE meta SET profile=?", (_json(profile),))
            db.execute("UPDATE decisions SET status='vetoed' WHERE id=?", (decision_id,))
            self._invalidate_artifacts(db, [decision_id])
            self._event(db, rev, "veto", {"decision_id": decision_id, "said": said})
        return {"revision": rev, "decision_id": decision_id, "status": "vetoed"}

    def start_job(self, kind: str, payload: dict, expected_revision: int) -> dict:
        if kind not in {"lesson_plan", "ppt", "game", "image", "audio"}:
            raise ChainError("成果类型无效")
        depends = payload.get("decision_ids") or []
        with self.transaction(expected_revision) as (db, rev):
            for ident in depends:
                row = db.execute("SELECT status FROM decisions WHERE id=?", (ident,)).fetchone()
                if not row or row[0] != "current":
                    raise ChainError("成果依赖了非当前有效决定")
            job_id = uuid.uuid4().hex
            db.execute("INSERT INTO jobs VALUES(?,?,?,?,?,NULL)",
                       (job_id, kind, "pending", expected_revision, _json(payload)))
            self._event(db, rev, "job_start", {"job_id": job_id, "kind": kind,
                                                "depends": depends})
        return {"revision": rev, "job_id": job_id, "status": "pending"}

    def cancel_job(self, job_id: str, expected_revision: int) -> dict:
        with self.transaction(expected_revision) as (db, rev):
            row = db.execute("SELECT status FROM jobs WHERE id=?", (job_id,)).fetchone()
            if not row or row[0] != "pending":
                raise ChainError("没有可取消的后台任务")
            db.execute("UPDATE jobs SET status='cancelled' WHERE id=?", (job_id,))
            self._event(db, rev, "job_cancel", {"job_id": job_id})
        return {"revision": rev, "status": "cancelled"}

    def complete_job(self, job_id: str, prepared: Path, extension: str,
                     expected_revision: int) -> dict:
        """Accept only a result for the latest plan and latest submission of its kind."""
        if extension not in {"docx", "pptx", "html", "png", "jpg", "mp3", "wav"}:
            raise ChainError("不支持的成果格式")
        with self.transaction(expected_revision) as (db, rev):
            row = db.execute("SELECT rowid,kind,status,input_revision,payload FROM jobs WHERE id=?",
                             (job_id,)).fetchone()
            if not row or row[2] != "pending":
                raise ChainError("后台任务已结束或不存在")
            newer_plan = db.execute("SELECT MAX(revision) FROM events WHERE action IN "
                "('decide','profile_update','backtrack','ask','answer','veto')").fetchone()[0] or 0
            newer_job = db.execute("SELECT 1 FROM jobs WHERE kind=? AND rowid>? AND status!='cancelled'",
                                   (row[1], row[0])).fetchone()
            depends = json.loads(row[4]).get("decision_ids") or []
            stale_dep = any((status := db.execute(
                "SELECT status FROM decisions WHERE id=?", (ident,)).fetchone()) is None
                or status[0] != "current" for ident in depends)
            if newer_plan > row[3] or newer_job or stale_dep:
                db.execute("UPDATE jobs SET status='discarded',result=? WHERE id=?",
                           (_json({"reason": "输入或后续提交已改变"}), job_id))
                self._event(db, rev, "job_discard", {"job_id": job_id})
                return {"revision": rev, "status": "discarded"}
            version = (db.execute("SELECT MAX(version) FROM artifacts WHERE kind=?",
                                  (row[1],)).fetchone()[0] or 0) + 1
            destination = self.path.parent / "outputs" / row[1] / f"v{version}.{extension}"
            destination.parent.mkdir(parents=True, exist_ok=True)
            content_hash = hashlib.sha256(prepared.read_bytes()).hexdigest()
            os.replace(prepared, destination)
            db.execute("UPDATE artifacts SET status='superseded' WHERE kind=? AND status='current'",
                       (row[1],))
            artifact_id = uuid.uuid4().hex
            db.execute("INSERT INTO artifacts VALUES(?,?,?,?,?,?,?,?)",
                       (artifact_id, row[1], version, str(destination), content_hash,
                        "current", _json(depends), row[3]))
            db.execute("UPDATE jobs SET status='completed',result=? WHERE id=?",
                       (_json({"artifact_id": artifact_id}), job_id))
            self._event(db, rev, "job_complete", {"job_id": job_id,
                                                    "artifact_id": artifact_id,
                                                    "sha256": content_hash})
        return {"revision": rev, "status": "completed", "artifact_id": artifact_id,
                "path": str(destination), "version": version, "sha256": content_hash}
