#!/usr/bin/env python3
"""走图执行层：把「模型背诵地图」换成「模型真走地图」。

三件事，缺一不可：

  open    读地图 —— 这一步要定什么、摆哪几条路、每条的条件在当前学情下是
          「已满足／已不满足／还不知道」。**只摆不选，不打分不排序。**
  record  记一个动作 —— 九种动作（note/wonder/lookup/weigh/settle/rule_out/
          revise/flag/ask），**顺序、次数、嵌套完全自由，不许有固定骨架**。
  render  出面板 —— 轨迹 → 教师看到的决策轨迹，并强制过一遍黑名单。

轨迹为什么不能有固定骨架（DISPLAY_CONTRACT §一）：
「先锁事实→再查依据→再比较→最后复核」是流水线不是思考。真人想到一半发现
缺个数就回头查，查到一条就把刚才的判断推翻。知识库是随用随查的——lookup 由
wonder 触发，可以出现在任何位置，绝不集中成一个「查依据环节」。

为什么要有这一层：往提示词里塞一段「地图长这样」，模型只会写出一篇
关于地图的读后感。走图必须是真实发生的动作，思维链才等于那串动作本身。

约束（来自 READING_GUIDE §八）：
  · 不打分、不排名 —— open 按地图原序返回，没有 score 字段
  · guard 不满足就排除，不是扣分
  · 选哪条由模型定，本脚本不代劳

用法：
  python3 scripts/chain_step.py open G6 --profile data/chain/_runtime/profile.json
  python3 scripts/chain_step.py record note   --items "…" "…" --leads-to "…"
  python3 scripts/chain_step.py record wonder --topic "只有 4 个人，怎么保证人人开口？"
  python3 scripts/chain_step.py record lookup --under --topic "…" --finding "…" \
        --source '{"book":"…","page":100,"quote":"…"}'
  python3 scripts/chain_step.py record weigh  --topic "引出学生表现的路径" --node G6 \
        --q G6.Q1 --chose "受控操练" --compared "个人化自由表达" --because "…"
  python3 scripts/chain_step.py record revise --topic "…" --finding "…"
  python3 scripts/chain_step.py render
  python3 scripts/chain_step.py render --check      # 只做黑名单自查
"""
from __future__ import annotations

import argparse
import contextlib
import contextvars
import fcntl
import hashlib
import json
import os
import sqlite3
import re
import shutil
import sys
import tempfile
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NESTED = ROOT / "data" / "chain" / "canonical" / "nested"
RUNTIME = ROOT / "data" / "chain" / "_runtime"
TRACE = RUNTIME / "trace.json"
_TASK_DIR: contextvars.ContextVar[Path | None] = contextvars.ContextVar("task_dir", default=None)


@contextlib.contextmanager
def task_scope(task_dir: Path):
    """由服务端绑定任务目录；模型传入的路径不能进入这里。"""
    token = _TASK_DIR.set(task_dir)
    try:
        yield
    finally:
        _TASK_DIR.reset(token)


def trace_path() -> Path:
    task_dir = _TASK_DIR.get()
    return task_dir / "trace" / "trace.json" if task_dir else TRACE


def current_task_dir() -> Path:
    task_dir = _TASK_DIR.get()
    if task_dir is None:
        raise ChainError("未绑定任务")
    return task_dir


def profile_path() -> Path:
    task_dir = _TASK_DIR.get()
    return task_dir / "profile.json" if task_dir else RUNTIME / "profile.json"


def current_profile() -> dict:
    task_dir = _TASK_DIR.get()
    state_file = task_dir / "state.sqlite3" if task_dir else None
    if state_file and state_file.exists():
        with contextlib.closing(sqlite3.connect(state_file)) as db:
            row = db.execute("SELECT profile FROM meta WHERE id=1").fetchone()
        if row:
            return json.loads(row[0])
    path = profile_path()
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def record_read(method: str, hit_ids: list[str],
                revisions: dict[str, str] | None = None) -> str:
    """记录本任务实际拿到的证据标识，引用时必须能回指这条读取。"""
    task_dir = _TASK_DIR.get()
    if task_dir is None:
        raise ChainError("未绑定任务，不能记录资料读取。")
    path = task_dir / "trace" / "reads.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    rid = uuid.uuid4().hex
    row = {"read_id": rid, "method": method, "hit_ids": hit_ids,
           "source_revisions": revisions or {},
           "read_at": time.time()}
    with path.open("a", encoding="utf-8") as file:
        fcntl.flock(file, fcntl.LOCK_EX)
        file.write(json.dumps(row, ensure_ascii=False) + "\n")
        file.flush()
        os.fsync(file.fileno())
        fcntl.flock(file, fcntl.LOCK_UN)
    return rid


def find_read(hit_id: str, source_revision: str) -> str | None:
    task_dir = _TASK_DIR.get()
    path = task_dir / "trace" / "reads.jsonl" if task_dir else None
    if path is None or not path.exists():
        return None
    for line in reversed(path.read_text(encoding="utf-8").splitlines()):
        row = json.loads(line)
        if (hit_id in row.get("hit_ids", [])
                and row.get("source_revisions", {}).get(hit_id) == source_revision):
            return row["read_id"]
    return None

sys.path.insert(0, str(Path(__file__).resolve().parent))
from walk_chain import PREDICATES  # 只借条件判定表，不借它的 pick()——那个会打分


# ─────────────────────────────────────────────────────────────
# 黑名单：DISPLAY_CONTRACT.md §三。命中即拒绝交付。
# ─────────────────────────────────────────────────────────────
# 分两档，因为「原话不许改写」和「黑名单零命中」在引文上会打架：
# 课文里出现「看地图」、原书里出现「分支」都是正常的，不能因此拒绝交付。
#
# HARD：代号、字段名、护栏类别名。中文书里**不可能**逐字出现，任何位置命中都是漏。
BLACKLIST_HARD = [
    (r"\bDC(10|[1-9])\b", "节点代号"),
    (r"\bG[1-9]\b", "节点代号"),
    (r"\bXN\.", "跨节点约束代号"),
    (r"\bF1[3-6]\b", "批次号"),
    (r"\.Q\d|\bQ\d[a-z]?\b", "问题代号"),
    (r"\bgate\b|\bcanonical\b", "内部结构名"),
    (r"\bwhen\b|\bwhy\b|\brisk\b|\bguard\b|\baxis\b|\bspawns\b", "字段名"),
    (r"\bprecondition\b|\bforms_observed\b|\bcontributed_by\b", "字段名"),
    (r"\bmust_agree\b|\borthogonal_to\b|\breturns_to\b|\bknown_gaps\b", "字段名"),
    (r"decision_without_criteria|\bdwc\b", "字段名"),
    (r"level_boundary|scope_load|learner_wellbeing|input_integrity", "护栏类别名"),
    (r"goal_alignment|teacher_authority|\bdata_use\b", "护栏类别名"),
]
# SOFT：普通中文词，只在**你自己写的话**里算漏；引文里出现是人家书上的词，放行。
BLACKLIST_SOFT = [
    (r"护栏|落点|路由|走图|图纸|择优|溯源", "行话"),
    (r"地图(?!册)", "行话"),
    (r"(?<!主)分支|(?<!关)节点", "行话"),
    (r"命中(?!率)", "行话"),
    (r"(?<![一二三四五六七八九十百])轴(?!心|承)", "行话"),
]
BLACKLIST = BLACKLIST_HARD + BLACKLIST_SOFT      # 对外仍是一张表

class ChainError(Exception):
    """图上/轨迹的数据错误。**必须是 Exception 而不是 SystemExit**——
    MCP 服务器按 Exception 兜底，SystemExit 会穿透过去把整个 stdio 进程打死，
    模型走到一半会丢掉全部工具。"""


CN = "零一二三四五六七八九十"


def cn(n: int) -> str:
    if n == 2:
        return "两"          # 「两种路径」，不是「二种」
    return CN[n] if 0 <= n <= 10 else str(n)


def leak_check(text: str) -> list[tuple[str, str, str]]:
    """返回 [(命中的词, 类别, 所在行)]。空列表 = 可以交付。

    引文行（render 里用「」整行包起来的那些）只查 HARD 档——
    原话是人家书上的字，不许改写，也就不能因为里面有「地图」这种普通词就退回。
    """
    hits = []
    for line in text.splitlines():
        s = line.strip()
        is_quote = s.startswith("「") and s.endswith("」")
        for pat, kind in (BLACKLIST_HARD if is_quote else BLACKLIST):
            for m in re.finditer(pat, line):
                hits.append((m.group(0), kind, s[:70]))
    return hits


# ─────────────────────────────────────────────────────────────
# open：读地图，摆路，报条件三态。不选。
# ─────────────────────────────────────────────────────────────
def tri_state(cond: str, profile: dict) -> str:
    fn = PREDICATES.get(cond)
    if fn is None:
        return "unknown"
    try:
        constants = set(fn.__code__.co_consts)
        for field in ("duration_min", "target_output", "content_focus", "level"):
            if field in constants and profile.get(field) is None:
                return "unknown"
        if "facts" in constants:
            tags = [value for value in constants if isinstance(value, str)
                    and value not in {"facts", "duration_min", "target_output", "content_focus", "level"}
                    and value not in {"零起点", "初级下", "成段", "迁移", "真实使用"}]
            # 没写进画像的事实不等于已证伪。只有明确写在 not_facts 里才判不满足。
            if tags and not any(tag in profile.get("facts", []) for tag in tags):
                if all(tag in profile.get("not_facts", []) for tag in tags):
                    return "unmet"
                return "unknown"
        return "met" if fn(profile) else "unmet"
    except Exception:
        return "unknown"


def sources_of(option: dict) -> list[dict]:
    """把 contributed_by 收成可显示的依据条目，按书页去重。"""
    seen, out = set(), []
    for c in option.get("contributed_by", []):
        if not c.get("quote"):
            continue
        key = (c.get("book"), c.get("book_page"), c["quote"][:24])
        if key in seen:
            continue
        seen.add(key)
        out.append({
            # 与 kb_retriever 同一套 id，这样 open 摆出来的出处可以直接拿去 cite
            "hit_id": hashlib.sha1(
                f"{c.get('book')}|{c.get('book_page')}|{c['quote']}".encode()
            ).hexdigest()[:10],
            "author": c.get("author"),
            "book": c.get("book"),
            "page": c.get("book_page"),
            "quote": c["quote"],
            "did": c.get("did"),
            "status": c.get("status"),
        })
    return out


def _slice(items: list, page: int, size: int) -> tuple[list, dict]:
    if page < 1 or size < 1 or size > 10:
        raise ChainError("分页页码应从 1 开始，每页最多 10 条。")
    start = (page - 1) * size
    return items[start:start + size], {"total": len(items), "page": page,
                                       "has_more": start + size < len(items),
                                       "next_page": page + 1 if start + size < len(items) else None}


def _evidence(record: dict) -> dict:
    result = dict(record)
    if record.get("quote"):
        result["hit_id"] = hashlib.sha1(
            f"{record.get('book')}|{record.get('book_page')}|{record['quote']}".encode()
        ).hexdigest()[:10]
    result["source_verification"] = "已找到引文；原件未核验"
    return result


def view_option(o: dict, profile: dict, evidence_page: int = 1,
                evidence_page_size: int = 1, forms_page: int = 1,
                forms_page_size: int = 1) -> dict:
    states = {c: tri_state(c, profile) for c in o.get("when", [])}
    v = {key: value for key, value in o.items()
         if key not in ("contributed_by", "forms_observed")}
    v["conditions"] = {
            "met": [c for c, s in states.items() if s == "met"],
            "unmet": [c for c, s in states.items() if s == "unmet"],
            "unknown": [c for c, s in states.items() if s == "unknown"],
    }
    records, v["evidence_pagination"] = _slice(o.get("contributed_by", []),
                                                 evidence_page, evidence_page_size)
    v["evidence"] = [_evidence(record) for record in records]
    forms, v["forms_pagination"] = _slice(o.get("forms_observed", []),
                                           forms_page, forms_page_size)
    v["forms_observed"] = forms
    if o.get("guard"):
        g = o["guard"]
        declared = profile.get("guards", {})
        v["hard_rule"] = {
            "rule": g["rule"],
            # 三态：已知不满足=不得选；已知满足=正常；未知=先问清楚
            "state": declared.get(g["kind"], "unknown")
            if declared.get(g["kind"]) in ("met", "unmet") else "unknown",
        }
    if o.get("spawns"):
        v["then_also_decide"] = o["spawns"]
    return v


def fallback_ladder(qid: str, qmap: dict, node: dict) -> dict:
    """把退路规则算成一份可执行的台阶表（READING_GUIDE §五之二）。

    图纸最深到五级，叫模型自己顺着 `parent_q` / `spawns` / `triggered_by`
    爬回去算「上一级是谁」，爬错一层就会多放开一层自由度——
    §五之二 第 2 条明说「退一级只放开一级」。所以这里直接算好给它。

    台阶顺序：本 Q 的 axis → 逐级父 Q 的 axis → 送它进来的 gate 条件
    → 节点 fixed_question。`multi_axis` 的 Q 不给轴，按 §五之二 的 ⚠ 直接退到节点。
    """
    # 父指向：显式 parent_q 优先，其次由谁 spawns 它，再次 triggered_by
    up: dict[str, str] = {}
    for q in node["questions"] + node.get("sub_questions", []):
        for o in q.get("options", []):
            for s in o.get("spawns") or []:
                up.setdefault(s, q["q_id"])
    for q in node["questions"] + node.get("sub_questions", []):
        if q.get("parent_q"):
            up[q["q_id"]] = q["parent_q"]

    ladder, seen, direct_to_node = [], {qid}, False
    cur = qmap.get(qid)
    while cur:
        if cur.get("multi_axis"):
            direct_to_node = True
            ladder = [{"level": node["node_id"], "axis": node["fixed_question"],
                       "_note": "这个问题的选项不在同一条轴上，直接回到节点目的。"}]
            break
        if cur.get("axis"):
            ladder.append({"level": cur["q_id"], "axis": cur["axis"]})
        nxt = up.get(cur["q_id"])
        if not nxt or nxt in seen:
            break
        seen.add(nxt)
        cur = qmap.get(nxt)

    # 一道 gate 的多条路由是**互为替代**，不是层层递进。
    # DC8.gate.taught 有 3 条路由都指向 DC8.Q1，逐条追加会把一级台阶摊成三级，
    # 模型就会以为能连退三次——违反 §五之二「退一级只放开一级」。
    if not direct_to_node:
        for g in node.get("gates") or []:
            hits = [r["when"] for r in g.get("routes") or [] if r.get("goto") in seen]
            if hits:
                ladder.append({"level": f"{g['gate_id']} 的路由条件",
                               "axis": hits[0] if len(hits) == 1 else None,
                               **({} if len(hits) == 1 else {"alternatives": hits})})
        ladder.append({"level": node["node_id"], "axis": node["fixed_question"]})
    return {
        "_rule": "摆出来的路一条都不合适时，不是不许走——退到下面最近的一级，"
                 "只在那一级的主旨范围内自己想一条，并对教师说明退到了哪一级。"
                 "红线不随退级放宽。",
        "ladder": ladder,
    }


def cmd_open(args) -> None:
    node = json.loads((NESTED / f"{args.node}.json").read_text(encoding="utf-8"))
    if args.profile:
        path = Path(args.profile)
        profile = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    else:
        profile = current_profile()

    out = {
        "node": node["node_id"],
        "node_name": node["node_name"],
        "this_step_decides": node["fixed_question"],
        "_note": "选项按地图原序给出。没有分数、没有排名——选哪条由你判断。",
    }

    # 全部 gate，不是只有第一道：DC6 有两道（先判尺度「这一课／这门课」，
    # 再判内容），只读 gates[0] 会静默丢掉第二道路由判定。
    # 另有 6 个节点是 0 道 gate（DC9 DC10 G1 G2 G7 G9），空列表即可。
    gates, out["gate_pagination"] = _slice(
        node.get("gates") or [], getattr(args, "gate_page", 1),
        getattr(args, "gate_page_size", 1))
    out["gate_index"] = [g["gate_id"] for g in node.get("gates") or []]
    out["first_settle"] = []
    for gate in gates:
        routes, route_pagination = _slice(
            gate["routes"], getattr(args, "route_page", 1),
            getattr(args, "route_page_size", 2))
        out["first_settle"].append({
            "gate_id": gate["gate_id"], "question": gate["question"],
            "kind": gate.get("kind"), "route_pagination": route_pagination,
            "routes": [{"if": route["when"], "goto": route["goto"],
                        "note": route.get("note"),
                        "state": tri_state(route["when"], profile)}
                       for route in routes]})

    all_questions = node["questions"] + node.get("sub_questions", [])
    qmap = {q["q_id"]: q for q in all_questions}
    if args.q and args.q not in qmap:
        raise ChainError(f"{args.node} 中找不到问题 {args.q}。")
    page, size = getattr(args, "page", 1), getattr(args, "page_size", 1)
    wanted, out["question_pagination"] = _slice(
        [args.q] if args.q else [q["q_id"] for q in all_questions], page, size)
    out["question_index"] = [{"q_id": q["q_id"], "level": q.get("level"),
                               "parent_q": q.get("parent_q")}
                              for q in all_questions]
    out["decisions"] = []
    for qid in wanted:
        q = qmap.get(qid)
        d = {key: value for key, value in q.items()
             if key not in ("options", "contributed_by")}
        d["id"] = qid
        d["ask"] = q["question"]
        d["required"] = q.get("required", True)
        d["options_spread_along"] = q.get("axis")
        d["if_none_fit"] = fallback_ladder(qid, qmap, node)
        q_evidence, d["evidence_pagination"] = _slice(
            q.get("contributed_by", []), getattr(args, "evidence_page", 1),
            getattr(args, "evidence_page_size", 1))
        d["evidence"] = [_evidence(record) for record in q_evidence]
        if q.get("kind") == "sequence":
            d["_note"] = "阶段推进，不是择优——先判定学生在哪个阶段。"
        else:
            options, d["option_pagination"] = _slice(
                q.get("options", []), getattr(args, "option_page", 1),
                getattr(args, "option_page_size", 1))
            d["options"] = [view_option(o, profile,
                                         getattr(args, "evidence_page", 1),
                                         getattr(args, "evidence_page_size", 1),
                                         getattr(args, "forms_page", 1),
                                         getattr(args, "forms_page_size", 1)) for o in options]
        out["decisions"].append(d)

    if node.get("known_gaps"):
        out["gaps_to_declare"] = node["known_gaps"]

    print(json.dumps(out, ensure_ascii=False, indent=2))


# ─────────────────────────────────────────────────────────────
# record：把模型的判断记进轨迹
# ─────────────────────────────────────────────────────────────
def load_trace() -> list[dict]:
    path = trace_path()
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else []


def save_trace(t: list[dict]) -> None:
    path = trace_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent,
                                     prefix=".trace-", delete=False) as file:
        json.dump(t, file, ensure_ascii=False, indent=2)
        file.flush()
        os.fsync(file.fileno())
        temporary = Path(file.name)
    os.replace(temporary, path)


def archive_trace() -> Path | None:
    path = trace_path()
    if not path.exists():
        return None
    archive = path.parent / "history" / f"trace-{int(time.time() * 1000)}-{uuid.uuid4().hex[:8]}.json"
    archive.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(path, archive)
    return archive


def lookup_option(node_id: str, qid: str, label: str) -> dict | None:
    if not re.fullmatch(r"(?:DC(?:10|[1-9])|G[1-9])", node_id or ""):
        raise ChainError("找不到这个备课节点。")
    node = json.loads((NESTED / f"{node_id}.json").read_text(encoding="utf-8"))
    for q in node["questions"] + node.get("sub_questions", []):
        if q["q_id"] == qid:
            for o in q.get("options", []):
                if o["label"] == label:
                    return o
    return None


def record_action(what: str, **kw) -> int:
    """程序化入口（给 MCP / DSH 插件用）。返回这是第几个动作。"""
    ns = argparse.Namespace(what=what, under=False, items=None, leads_to=None,
                            topic=None, finding=None, source=None, node=None,
                            q=None, chose=None, compared=None, because=None,
                            excluded=None, options=None, not_chosen=None, why_not=None)
    for k, v in kw.items():
        setattr(ns, k, v)
    path = trace_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with (path.parent / ".trace.lock").open("a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        cmd_record(ns)
        fcntl.flock(lock, fcntl.LOCK_UN)
    return len(load_trace())


def cmd_record(args) -> None:
    """记一个动作。九种动作，顺序和次数完全自由——不许有固定骨架。"""
    t = load_trace()
    if args.what == "reset":
        save_trace([])
        print("轨迹已清空")
        return

    rec: dict = {"kind": args.what}
    if args.under:
        rec["depth"] = 1          # 嵌在上一个动作里（如比较到一半去翻书）

    if args.what == "note":
        # 每一步都要看得见择优、为什么那么选：“所以”那行只说接下来要定什么（问句），
        # 定下来的结论要落到 weigh / settle 上，看得见没选的路；不许在事实卡里一句话把决定带过去
        if args.leads_to and not re.search(r"[？?]\s*$", str(args.leads_to)):
            raise ChainError("leads_to 写这些事实带出的、接下来要定的那个问题（问句，以“？”结尾）；"
                             "定下来的结论用 chain_weigh（摆几条路比）或 chain_settle（写清没选的那条）记。")
        rec |= {"topic": args.topic, "items": args.items or [], "leads_to": args.leads_to}
    elif args.what == "wonder":
        rec |= {"topic": args.topic, "finding": args.finding}
    elif args.what == "lookup":
        rec |= {"topic": args.topic, "finding": args.finding,
                "sources": [json.loads(s) for s in (args.source or [])]}
    elif args.what == "weigh":
        # 图上的路：从地图现取 why/risk/依据——不许模型自己编，也省得转述走样。
        # 图上没有的路（取舍不在图上也要看得见择优）：模型自己写好处和代价，标 mine、不带出处
        own = {}
        for o in args.options or []:
            label = str((o or {}).get("label") or "").strip()
            if not label or not str(o.get("why") or "").strip() or not str(o.get("risk") or "").strip():
                raise ChainError("options 里每条路都要写 label、why（好处）、risk（代价）。")
            own[label] = {"label": label, "why": o["why"], "risk": o["risk"], "sources": [], "mine": True}
        opts = []
        for lb in dict.fromkeys([args.chose] + (args.compared or []) + list(own)):
            if lb in own:
                opts.append(own[lb])
                continue
            if not args.node:
                raise ChainError(f"❌ “{lb}”不是 options 里自己写的路；图上的路要给 node 和 q。")
            o = lookup_option(args.node, args.q, lb)
            if o is None:
                raise ChainError(f"❌ {args.node} 的问题 {args.q} 中找不到选项：{lb}"
                                 "（图上没有的路写进 options，自己写好处和代价）")
            opts.append({"label": lb, "why": o.get("why"), "risk": o.get("risk"),
                         "sources": sources_of(o)})
        if len(opts) < 2:
            raise ChainError("比较至少要两条路。真的只有一条，就用 chain_settle，写清没选的那条为什么不选。")
        if not args.because:
            raise ChainError("because 要写：凭哪几条事实选了这条。")
        rec |= {"topic": args.topic, "node": args.node, "q": args.q, "chose": args.chose,
                "compared": opts, "because": args.because or [],
                "excluded": [json.loads(e) for e in (args.excluded or [])]}
        # 模型对各条件在本班成不成立的判断（可选），留在轨迹里备核，也给卡片显示“本班情况”
        if getattr(args, "judged", None):
            rec["judged"] = args.judged
    elif args.what == "settle":
        rec |= {"topic": args.topic, "finding": args.finding}
        if args.not_chosen:   # 没选的那条路（看得见“本来也可以那样，为什么没那样”）
            rec |= {"not_chosen": args.not_chosen, "why_not": args.why_not or ""}
        if args.node and args.chose:
            o = lookup_option(args.node, args.q, args.chose)
            if o is None:
                raise ChainError(f"❌ {args.node} 的问题 {args.q} 中找不到选项：{args.chose}")
            rec |= {"node": args.node, "q": args.q, "chose": args.chose, "sources": sources_of(o)}
    elif args.what == "rule_out":
        o = lookup_option(args.node, args.q, args.chose) if args.node else None
        if args.node and o is None:
            raise ChainError(f"❌ {args.node} 的问题 {args.q} 中找不到选项：{args.chose}")
        if not args.finding:
            raise ChainError("❌ rule_out 必须给 --finding：那条线用人话怎么说")
        # 原始规则留在轨迹里备核；对教师只显示 --finding 那句人话
        rec |= {"node": args.node, "q": args.q, "label": args.chose, "plain": args.finding,
                "_rule_verbatim": (o.get("guard") or {}).get("rule") if o else None}
    elif args.what in ("revise", "flag"):
        rec |= {"topic": args.topic, "finding": args.finding}
    elif args.what == "ask":
        rec |= {"items": args.items or []}
    else:
        raise ChainError(f"未知动作 {args.what}")
    if getattr(args, "by_student", False):
        rec["by"] = "student"          # 学生拍板的一步，卡片上标“你决定”
    if getattr(args, "section", None):
        rec["section"] = args.section  # 这一步关于教案哪一节；卡片据此只在换节时标一次

    t.append(rec)
    save_trace(t)
    print(f"已记第 {len(t)} 个动作：{args.what}")


# ─────────────────────────────────────────────────────────────
# render：轨迹 → 教师面板（DISPLAY_CONTRACT §一、§二）
# ─────────────────────────────────────────────────────────────
def render_step(r: dict) -> tuple[str, str, list[dict]]:
    k = r["kind"]
    if k == "note":
        body = "我先确认了本课的核心事实：" + "；".join(r["items"]) + "。"
        if r.get("leads_to"):
            asks = re.search(r"[？?]\s*$", r["leads_to"])   # 新的是问句（接下来要定什么）；以前的是结论
            body += ("接下来要定：" + r["leads_to"]) if asks else ("这些条件直接决定了我的判断：" + r["leads_to"] + "。")
        return (f"我先读本课材料：{r.get('topic') or '锁定本课的真实条件'}", body, [])
    if k == "wonder":
        # 疑问句本身就是标题——新手最该看见的是「专家在哪里停下来想」
        return (r["topic"], r.get("finding") or "", [])
    if k == "lookup":
        srcs = r.get("sources") or []
        books = "、".join(dict.fromkeys(f"《{s['book']}》" for s in srcs))
        if any(not s.get("read_id") for s in srcs):
            body = f"我记录了待核的出处{books}，{r['finding']}。"
            title = f"我记录了关于{r['topic']}的待核线索"
        else:
            body = (f"我查到{books}，{r['finding']}。" if books
                    else f"{r['finding']}。")
            title = f"我查了{r['topic']}"
        return (title, body, srcs)
    if k == "settle":
        if r.get("not_chosen"):
            body = (r.get("finding") or "").rstrip("。") + f"。没选“{r['not_chosen']}”：{r.get('why_not') or ''}"
            return (f"我定了{r['topic']}，没选{r['not_chosen']}", body.strip("。") + "。", r.get("sources") or [])
        return (f"我直接定了{r['topic']}", r.get("finding") or "", r.get("sources") or [])
    if k == "rule_out":
        return (f"“{r['label']}”我排除了", r["plain"] + "。", [])
    if k == "revise":
        return (f"我改了刚才的判断：{r['topic']}", r.get("finding") or "", [])
    if k == "flag":
        return (f"有一处我要先说清楚：{r['topic']}", r.get("finding") or "", [])
    if k == "weigh":
        opts, chose = r["compared"], r["chose"]
        others = [o["label"] for o in opts if o["label"] != chose]
        # 标题就是择优本身：选哪条、不选哪条（学生默认只看这一行）
        title = (f"{r['topic']}：选“{chose}”，不选“{others[0]}”" + ("等" if len(others) > 1 else "")) if others \
            else f"我在比较{cn(len(opts))}种{r['topic']}，倾向{chose}"
        parts = ["我本轮实际比较的是" + "、".join(f"“{o['label']}”" for o in opts) + "。"]
        for o in opts:
            s = f"“{o['label']}”" + ("（我自己想的，书里没有）" if o.get("mine") else "") + f"{o['why']}"
            if o.get("risk"):
                s += f"，但{o['risk']}"
            parts.append(s + "；")
        body = "".join(parts).rstrip("；") + "。"
        for e in r.get("excluded", []):
            body += f"“{e['label']}”我没有采用——{e['plain']}。"
        if r.get("because"):
            body += "考虑到" + "、".join(r["because"]) + f"，我倾向“{chose}”。"
        src = next(o["sources"] for o in opts if o["label"] == chose)
        return (title, body, src)
    if k == "ask":
        items = "".join(f"{i}. {x}　" for i, x in enumerate(r["items"], 1))
        return ("还需要你确认，我才能把后面几步定死",
                "这几件事会直接改变我的判断：" + items.strip(), [])
    raise ChainError(f"渲染不了的动作：{k}")


# 「?」标出专家停下来想的地方——认知学徒里这恰恰是最该被看见的
MARK = {"wonder": "?", "ask": "?"}


def cmd_render(args) -> None:
    t = load_trace()
    if not t:
        raise ChainError("轨迹是空的——先 record 几步。")

    lines = ["备课决策轨迹（可核对）　·　事实、依据、取舍与检查", "─" * 66, ""]
    for r in t:
        title, body, srcs = render_step(r)
        pad = "    " * r.get("depth", 0)      # 嵌套动作缩进，如比较到一半去翻书
        lines.append(f"{pad}{MARK.get(r['kind'], '✓')}  {title}")
        for seg in re.findall(r".{1,58}", body):
            lines.append(f"{pad}   {seg}")
        if srcs:
            lines.append(f"{pad}   　{len(srcs)} 条来源记录")
            for s in srcs:
                who = f"{s['author']}" if s.get("author") else ""
                page = f"书 {s['page']} 页" if s.get("page") is not None else "未记书页"
                state = s.get("source_verification", "已找到引文；原件未核验")
                lines.append(f"{pad}     · {who}《{s['book']}》{page}（{state}）")
                # 原话本身常带中文引号，外层改用「」，避免串引号
                lines.append(f"{pad}       「{s['quote']}」")
        lines.append("")
    text = "\n".join(lines)

    hits = leak_check(text)
    if not args.check:
        print(text)
    if hits:
        print(f"\n❌ 黑名单命中 {len(hits)} 处——不许这样交给教师：", file=sys.stderr)
        for w, kind, line in hits[:20]:
            print(f"   「{w}」（{kind}）  …{line}…", file=sys.stderr)
        sys.exit(1)
    print("✅ 黑名单自查通过：没有后台词漏出去。", file=sys.stderr)


def main() -> None:
    ap = argparse.ArgumentParser(description="走图执行层")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("open", help="读地图：这一步摆哪几条路")
    p.add_argument("node")
    p.add_argument("--profile")
    p.add_argument("--q", help="只看某一个问题")
    p.set_defaults(fn=cmd_open)

    p = sub.add_parser("record", help="记一个动作（九种，顺序自由）")
    p.add_argument("what", choices=["note", "wonder", "lookup", "weigh", "settle",
                                    "rule_out", "revise", "flag", "ask", "reset"])
    p.add_argument("--under", action="store_true", help="嵌在上一个动作里（缩进显示）")
    p.add_argument("--items", nargs="*")
    p.add_argument("--leads-to")
    p.add_argument("--topic")
    p.add_argument("--finding")
    p.add_argument("--source", nargs="*", help="JSON：{book,author,page,quote}")
    p.add_argument("--node")
    p.add_argument("--q")
    p.add_argument("--chose")
    p.add_argument("--compared", nargs="*")
    p.add_argument("--because", nargs="*")
    p.add_argument("--excluded", nargs="*", help="JSON：{label,plain}")
    p.set_defaults(fn=cmd_record)

    p = sub.add_parser("render", help="出教师面板 + 黑名单自查")
    p.add_argument("--check", action="store_true", help="只查不打印")
    p.set_defaults(fn=cmd_render)

    args = ap.parse_args()
    try:
        args.fn(args)
    except ChainError as e:
        print(e, file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
