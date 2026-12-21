#!/usr/bin/env python3
"""校验 19 份嵌套图纸：覆盖、指向、词表、结构。只读，不改文件。"""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

NODE_ORDER = (
    "DC1", "DC2", "DC3", "DC4", "DC5", "DC6",
    "G1", "G2", "G3", "G4", "G5", "G6", "G7", "G8", "G9",
    "DC7", "DC8", "DC9", "DC10",
)

ROOT = Path(__file__).resolve().parents[1]
NESTED = ROOT / "data" / "chain" / "canonical" / "nested"
CANON = ROOT / "data" / "chain" / "canonical"

GUARD_KINDS = {
    "level_boundary", "scope_load", "safety", "learner_wellbeing",
    "data_use", "fairness", "input_integrity", "goal_alignment", "teacher_authority",
}
GATE_KINDS = {"exclusive_route", "parallel_route", "precondition_judgement", "judgement"}


def walk(obj, key):
    """递归取出所有同名字段。"""
    if isinstance(obj, dict):
        if key in obj:
            yield obj[key]
        for v in obj.values():
            yield from walk(v, key)
    elif isinstance(obj, list):
        for v in obj:
            yield from walk(v, key)


def main() -> list[str]:
    canon_by_node: dict[str, set[str]] = {}
    for line in (CANON / "canonical_branches.jsonl").read_text(encoding="utf-8").splitlines():
        d = json.loads(line)
        canon_by_node.setdefault(d["node_id"], set()).add(d["canonical_id"])

    total_q = total_sub = total_opt = total_guard = 0
    guard_kinds = Counter()
    gate_kinds = Counter()
    problems: list[str] = []
    missing = []

    print(f"{'节点':<6}{'Q':>3}{'子Q':>4}{'选项':>5}{'护栏':>5}{'gate':>5}  canonical  校验")
    print("-" * 74)

    for node in NODE_ORDER:
        path = NESTED / f"{node}.json"
        if not path.exists():
            missing.append(node)
            continue
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            problems.append(f"{node}: JSON 解析失败 {exc}")
            continue

        questions = doc.get("questions", []) + doc.get("sub_questions", [])
        main_ids = {q.get("q_id") for q in doc.get("questions", [])}
        ids = [q.get("q_id") for q in questions]
        repeated_ids = [qid for qid, count in Counter(ids).items() if count > 1]
        if repeated_ids:
            problems.append(f"{node}: 问题编号重复 {repeated_ids}")
        qmap = {q.get("q_id"): q for q in questions}
        for q in questions:
            qid, level, parent = q.get("q_id"), q.get("level"), q.get("parent_q")
            if level not in (2, 3, 4, 5):
                problems.append(f"{node}: {qid} 层级应为 2—5，实际为 {level}")
            if qid in main_ids and level != 2:
                problems.append(f"{node}: 主问题 {qid} 必须位于第 2 级")
            if qid not in main_ids and level == 2 and not (
                q.get("triggered_by") or q.get("gated_by") or q.get("orthogonal_to")
            ):
                problems.append(f"{node}: 独立的第 2 级子问题 {qid} 缺少触发或平行关系")
            if parent:
                if parent == qid:
                    problems.append(f"{node}: {qid} 的父问题指向自己")
                elif parent not in qmap:
                    problems.append(f"{node}: {qid} 的父问题 {parent} 不存在")
                elif isinstance(level, int) and isinstance(qmap[parent].get("level"), int) and level != qmap[parent]["level"] + 1:
                    problems.append(f"{node}: {qid} 层级 {level} 与父问题 {parent} 的层级不相邻")
            seen_parents = {qid}
            cursor = parent
            while cursor in qmap and cursor not in seen_parents:
                seen_parents.add(cursor)
                cursor = qmap[cursor].get("parent_q")
            if cursor in seen_parents and cursor is not None:
                problems.append(f"{node}: {qid} 的父链存在自环")
            for option in q.get("options", []):
                for target in option.get("spawns") or []:
                    if qid == target:
                        problems.append(f"{node}: {qid} 的选项指回本问题")
                    elif target in qmap and isinstance(level, int) and isinstance(qmap[target].get("level"), int):
                        if qmap[target]["level"] != level + 1:
                            problems.append(f"{node}: {qid} 指向的子问题 {target} 层级不相邻")

        # canonical 覆盖：canonical_id 是"占用"，evidence_ref 是"背书"（一条 canonical
        # 拆成两个正交 Q 时，选项不带 canonical_id 而用 evidence_ref 挂回）
        used = [c for c in walk(doc, "canonical_id") if isinstance(c, str)]
        endorsed = {c for c in walk(doc, "evidence_ref") if isinstance(c, str)}
        expect = canon_by_node.get(node, set())
        dup = [k for k, v in Counter(used).items() if v > 1]
        miss = sorted(expect - set(used) - endorsed)
        extra = sorted((set(used) | endorsed) - expect)

        # spawns 指向：gate 可以链到另一个 gate
        qids = {q["q_id"] for q in questions}
        qids |= {g["gate_id"] for g in doc.get("gates", []) if g.get("gate_id")}
        gate_targets = [r.get("goto") for g in doc.get("gates", []) for r in g.get("routes", [])]
        spawn_targets: list[str] = []
        for s in walk(doc, "spawns"):
            if isinstance(s, str):
                spawn_targets.append(s)
            elif isinstance(s, list):
                spawn_targets += [x for x in s if isinstance(x, str)]
        for t in walk(doc, "followed_by"):
            if isinstance(t, str):
                spawn_targets.append(t)
        dangling = sorted({t for t in spawn_targets + gate_targets if t and t not in qids})

        # 词表
        for g in walk(doc, "guard"):
            if isinstance(g, dict) and g.get("kind"):
                guard_kinds[g["kind"]] += 1
                total_guard += 1
                if g["kind"] not in GUARD_KINDS:
                    problems.append(f"{node}: 未知 guard kind「{g['kind']}」")
        for g in doc.get("gates", []):
            k = g.get("kind", "(未标)")
            gate_kinds[k] += 1
            if k not in GATE_KINDS:
                problems.append(f"{node}: 未知 gate kind「{k}」")

        nq = len(doc.get("questions", []))
        nsub = len(doc.get("sub_questions", []))
        nopt = sum(1 for _ in walk(doc, "label"))
        total_q += nq
        total_sub += nsub
        total_opt += nopt

        flags = []
        if dup:
            flags.append(f"重复{len(dup)}")
        if miss:
            flags.append(f"漏{len(miss)}")
        if extra:
            flags.append(f"越界{len(extra)}")
        if dangling:
            flags.append(f"悬空指向{len(dangling)}")
        ok = "✅" if not flags else "❌ " + "、".join(flags)
        print(f"{node:<6}{nq:>3}{nsub:>4}{nopt:>5}{len(list(walk(doc,'guard'))):>5}"
              f"{len(doc.get('gates',[])):>5}  {len(used):>3}/{len(expect):<3}    {ok}")
        if miss:
            problems.append(f"{node}: 未用到 {miss}")
        if extra:
            problems.append(f"{node}: 引用了本节点外的 {extra}")
        if dangling:
            problems.append(f"{node}: 指向不存在的 Q {dangling}")

        # 每个子 Q 都要说得出自己的上一级是谁——退路规则（READING_GUIDE §五之二）
        # 靠这个才算得出「退到上一级」退到哪。挂载脚本漏写父指向时，
        # 结构上看不出毛病，但那条机制就断了。
        spawned = {s for q in doc.get("questions", []) + doc.get("sub_questions", [])
                   for o in q.get("options", []) for s in o.get("spawns", [])}
        orphan = [q["q_id"] for q in doc.get("sub_questions", [])
                  if q["q_id"] not in spawned
                  and not (q.get("triggered_by") or q.get("gated_by")
                           or q.get("orthogonal_to") or q.get("parent_q"))]
        if orphan:
            problems.append(f"{node}: {len(orphan)} 个子 Q 没有父指向（退路规则会断）{orphan[:4]}")

    print("-" * 74)
    print(f"合计   {total_q:>3}{total_sub:>4}{total_opt:>5}{total_guard:>5}")
    if missing:
        print(f"\n缺文件：{missing}")
        problems.append(f"缺少节点文件：{missing}")
    print(f"\nguard 分布（{total_guard} 处）：")
    for k, v in guard_kinds.most_common():
        print(f"   {k:<20}{v:>3}")
    print(f"\ngate kind 分布：{dict(gate_kinds)}")
    print(f"\n{'✅ 全部通过' if not problems else '❌ 问题 %d 处：' % len(problems)}")
    for p in problems:
        print("   -", p)
    return problems




def validate_constraints() -> list[str]:
    """校验跨节点约束表：引用的节点、canonical、定位串必须在图纸里真实存在。"""
    path = NESTED / "cross_node_constraints.jsonl"
    if not path.exists():
        print("\n（未建跨节点约束表）")
        return []
    canon_all = {json.loads(l)["canonical_id"]
                 for l in (CANON / "canonical_branches.jsonl").read_text(encoding="utf-8").splitlines()}
    docs, blobs = {}, {}
    for node in NODE_ORDER:
        p = NESTED / f"{node}.json"
        if p.exists():
            txt = p.read_text(encoding="utf-8")
            docs[node] = json.loads(txt)
            blobs[node] = txt

    rows = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines()]
    kinds = Counter(r["kind"] for r in rows)
    bad: list[str] = []
    refs = 0

    def check(ref: dict, cid: str) -> None:
        nonlocal refs
        refs += 1
        node = ref.get("node")
        if node not in docs:
            bad.append(f"{cid}: 节点 {node} 不存在")
            return
        if ref.get("canonical_id"):
            if ref["canonical_id"] not in canon_all:
                bad.append(f"{cid}: canonical {ref['canonical_id']} 不存在")
            elif ref["canonical_id"] not in blobs[node]:
                bad.append(f"{cid}: {node} 图纸里找不到 {ref['canonical_id']}")
        if ref.get("locator") and ref["locator"] not in blobs[node]:
            bad.append(f"{cid}: {node} 图纸里找不到定位串「{ref['locator'][:24]}」")

    for r in rows:
        cid = r["constraint_id"]
        for pos in r.get("positions", []):
            for pr in pos.get("projections", []):
                check(pr, cid)
        for key in ("upstream", "downstream"):
            if r.get(key):
                check(r[key], cid)
        for m in r.get("members", []) + r.get("chain", []):
            check(m, cid)

    print(f"\n跨节点约束 {len(rows)} 条，引用 {refs} 处")
    print(f"   类型分布：{dict(kinds)}")
    print("   " + ("✅ 引用全部可解析" if not bad else f"❌ {len(bad)} 处失效："))
    for b in bad:
        print("     -", b)
    return bad


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--nested-dir":
        NESTED = Path(sys.argv[2])
    elif len(sys.argv) != 1:
        print("用法：python3 scripts/validate_nested.py [--nested-dir 目录]", file=sys.stderr)
        sys.exit(2)
    problems = main()
    if not problems:
        problems.extend(validate_constraints())
    if problems:
        sys.exit(1)
