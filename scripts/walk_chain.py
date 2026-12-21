#!/usr/bin/env python3
"""按学情走一遍嵌套 QOC，检验这棵树是不是活的。

用法：
    python3 scripts/walk_chain.py                 # 跑内置三个学情
    python3 scripts/walk_chain.py --case 2        # 只跑第 2 个

设计原则：**不做模糊匹配**。每条适用条件必须由 profile 中的显式事实命中，
命不中就如实报「未命中」，两条以上同时命中就如实报「需教师裁决」。
目的是暴露这棵树在哪儿能自动收敛、在哪儿收敛不了，而不是造出一个总能给答案的假象。
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NESTED = ROOT / "data" / "chain" / "canonical" / "nested"

# 条件 → 判定谓词。key 是结构文件里 when 的原文片段，value 是从 profile 取事实的函数。
# 显式列举，不做词向量匹配——命不中就是命不中。
# 开源版不带思维链的具体内容，这张表留空：所有条件都按“不知道”处理，交给教师判断。
# 放入自己的思维链后，照下面的写法为每条 when 登记一个判定函数：
#   "（when 的原文）": lambda p: p.get("duration_min", 0) >= 45,
#   "（when 的原文）": lambda p: "某个学情事实" in p.get("facts", []),
PREDICATES = {}


def evaluate(cond: str, profile: dict) -> bool | None:
    """True 命中；False 明确不成立；None 无法判定（谓词表里没有）。"""
    fn = PREDICATES.get(cond)
    if fn is None:
        return None
    try:
        return bool(fn(profile))
    except Exception:
        return None


def score(option: dict, profile: dict) -> tuple[list[str], list[str], list[str]]:
    hit, miss, unknown = [], [], []
    for cond in option.get("when", []):
        r = evaluate(cond, profile)
        (hit if r is True else miss if r is False else unknown).append(cond)
    return hit, miss, unknown


def pick(options: list[dict], profile: dict, indent: str) -> dict | None:
    scored = []
    for o in options:
        hit, miss, unk = score(o, profile)
        scored.append((len(hit), o, hit, miss, unk))
    scored.sort(key=lambda x: -x[0])
    top = [s for s in scored if s[0] == scored[0][0] and s[0] > 0]

    if not top:
        print(f"{indent}✗ 无路径的条件被命中 —— 链在此断开，需教师裁决")
        for _, o, _, _, unk in scored[:3]:
            print(f"{indent}   候选「{o['label']}」未判定条件：{'、'.join(unk) or '（全部不成立）'}")
        return None
    if len(top) > 1:
        print(f"{indent}⚠ {len(top)} 条并列命中，需教师裁决：{'、'.join(t[1]['label'] for t in top)}")
        for n, o, hit, _, _ in top:
            print(f"{indent}   「{o['label']}」命中 {n} 条：{'、'.join(hit)}")
        return None

    n, o, hit, miss, unk = top[0]
    print(f"{indent}→ 选「{o['label']}」（命中 {n} 条）")
    for h in hit:
        print(f"{indent}   ✓ {h}")
    print(f"{indent}   因为：{o.get('why', '')}")
    if o.get("risk"):
        print(f"{indent}   风险：{o['risk']}")
    if unk:
        print(f"{indent}   未判定：{'、'.join(unk)}")
    return o


def walk(node: dict, profile: dict) -> None:
    print(f"\n{'═'*74}\n学情：{profile['_name']}")
    print(f"  {profile.get('level')}｜{profile.get('class_size')}人｜{profile.get('duration_min')}分钟"
          f"｜重点：{profile.get('content_focus')}｜目标产出：{profile.get('target_output')}")
    print(f"  现场事实：{'、'.join(profile.get('facts', [])) or '（无）'}")
    print(f"{'─'*74}")

    qs = {q["q_id"]: q for q in node["questions"]}
    subs = {s["q_id"]: s for s in node["sub_questions"]}

    # 1. gate
    gate = node["gates"][0]
    print(f"【判定】{gate['question']}")
    dest = None
    for r in gate["routes"]:
        if evaluate(r["when"], profile) is True:
            print(f"  → {r['when']} ⇒ 转 {r['goto']}（{r['note']}）")
            dest = r["goto"]
            break
    if dest is None:
        print("  ✗ 教学对象无法判定，链在入口就断了")
        return

    # 2. 专项支
    if dest != "G6.Q1":
        q = qs[dest]
        print(f"\n【专项】{q['question']}")
        if q.get("kind") == "sequence":
            for st in q["stages"]:
                print(f"  阶段{st['stage']} 当「{st['when']}」→ {st['do']}")
            print(f"  检测：{q['check']['do']}（{q['check']['caveat']}）")
            print("  ⚠ 此支为阶段推进，需教师先判定学生所处阶段，无法仅凭 profile 自动定位")
        else:
            pick(q["options"], profile, "  ")
        return

    # 3. 主问题 Q1 + 子问题
    q1 = qs["G6.Q1"]
    print(f"\n【Q1】{q1['question']}（{q1['axis']}）")
    chosen = pick(q1["options"], profile, "  ")
    # spawns 早就改成数组了（一条路径可以带出多个子 Q），这里当字典键会直接崩。
    # 而且子 Q 现在不止一层：选中的子 Q 自己还可能再带下一级，一路走到底。
    def walk_subs(spawns, indent="  "):
        for sid in spawns or []:
            sq = subs.get(sid) or qs.get(sid)
            if not sq:
                print(f"{indent}⚠ 子 Q {sid} 不在本节点里，跳过")
                continue
            print(f"\n{indent}【子Q】{sq['question']}")
            if sq.get("note"):
                print(f"{indent}      {sq['note']}")
            sub_chosen = pick(sq.get("options") or [], profile, indent + "  ")
            if sub_chosen:
                walk_subs(sub_chosen.get("spawns"), indent + "  ")

    if chosen:
        walk_subs(chosen.get("spawns"))

    # 4. 正交问题
    for qid in ("G6.Q2a", "G6.Q2b"):
        q = qs[qid]
        print(f"\n【{qid[3:]}】{q['question']}（与 Q1 正交，须另选）")
        pick(q["options"], profile, "  ")

    q3 = qs["G6.Q3"]
    print(f"\n【Q3】{q3['question']}（可选）")
    pick(q3["options"], profile, "  ")


CASES = [
    {
        "_name": "零起点、设备故障、需要保住课堂",
        "level": "零起点", "class_size": 20, "duration_min": 45,
        "content_focus": "语法", "target_output": "真实使用",
        "facts": ["设备故障", "参与度低", "人数少", "重视参与感", "须用目标词", "冷场风险"],
    },
    {
        "_name": "初级中、课文已讲完、要做成段迁移",
        "level": "初级中", "class_size": 16, "duration_min": 45,
        "content_focus": "课文", "target_output": "成段",
        "facts": ["课文已理解", "可成段需线索", "话题贴近学生", "小组报告", "同伴包办风险", "语言点难"],
    },
    {
        "_name": "汉字课、课时只有 30 分钟",
        "level": "初级下", "class_size": 12, "duration_min": 30,
        "content_focus": "汉字", "target_output": "成段",
        "facts": ["不要求手写", "形近字易混"],
    },
]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--case", type=int, help="只跑第 N 个学情（1 起）")
    args = ap.parse_args()
    node = json.loads((NESTED / "G6.json").read_text(encoding="utf-8"))
    cases = [CASES[args.case - 1]] if args.case else CASES
    for c in cases:
        walk(node, c)
    print(f"\n{'═'*74}")


if __name__ == "__main__":
    main()
