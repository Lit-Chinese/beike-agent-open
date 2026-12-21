"""思维链里看得见择优：每一步怎么选、为什么那么选都要摆出来。

如果比较只认图上的路，“45 分钟装哪几块”这类取舍图上没有，就只好“直接定”，
或者在事实卡的“所以”里一句话带过。所以：比较可以摆自己想的路（标“自己想的”、不带出处）；直接定要写没选的那条；
“所以”只写接下来要定的问题。用例编号见 docs/spec/09_单元测试计划.md UT-CH-30—34。
"""
from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import chain_mcp as mcp  # noqa: E402
import chain_step as chain  # noqa: E402

CARD = re.compile(r"<beike-card>(.*?)</beike-card>", re.S)


class ChoiceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def call(self, name, **arguments):
        with patch.dict(os.environ, {"BEIKE_OWNER_ID": "teacher_a", "BEIKE_TASK_ID": "one", "BEIKE_TASK_ROOT": str(self.root)}):
            return mcp.call_tool(name, {"task_id": "one", **arguments})

    def card(self, text):
        return json.loads(CARD.search(text).group(1))

    def trace(self):
        return json.loads((self.root / "teacher_a" / "one" / "trace" / "trace.json").read_text())

    def test_ut_ch_30_weigh_own_roads(self):
        out = self.call("chain_weigh", topic="45分钟装哪几块", chose="只做课文一",
                        options=[{"label": "只做课文一", "why": "生词、语法、问答都能练到", "risk": "课文二三要往后排"},
                                 {"label": "课文一二一起赶", "why": "进度跟上编者", "risk": "12个生词都讲不细，语法只能念规则"},
                                 {"label": "只讲情态补语", "why": "语法讲透", "risk": "课文和生词没着落，下节课接不上"}],
                        because=["45分钟只有编者第一次课的一半", "编者第一次课也只做课文一"])
        card = self.card(out)
        self.assertTrue(card["title"].startswith("45分钟装哪几块：选“只做课文一”，不选“课文一二一起赶”等"), card["title"])
        self.assertEqual([o["label"] for o in card["options"]], ["只做课文一", "课文一二一起赶", "只讲情态补语"])
        self.assertEqual([o["chosen"] for o in card["options"]], [True, False, False])
        self.assertTrue(all(o["mine"] for o in card["options"]), "自己想的路都标出来")
        self.assertEqual(card["options"][1]["risk"], "12个生词都讲不细，语法只能念规则", "没选的那条：代价就是不选它的原因")
        self.assertEqual(card["sources"], [], "自己想的路不带出处")
        self.assertIn("我自己想的，书里没有", chain.render_step(self.trace()[-1])[1])

    def test_ut_ch_31_weigh_needs_real_comparison(self):
        own = [{"label": "甲", "why": "快", "risk": "粗"}, {"label": "乙", "why": "细", "risk": "慢"}]
        cases = [
            (dict(chose="甲", options=own[:1], because=["时间紧"]), "至少要两条路"),
            (dict(chose="甲", options=[own[0] | {"risk": ""}, own[1]], because=["时间紧"]), "risk"),
            (dict(chose="丙", options=own, because=["时间紧"]), "不是 options 里"),
            (dict(chose="甲", options=own), "because"),
        ]
        for args, why in cases:
            with self.subTest(why=why), self.assertRaisesRegex(chain.ChainError, why):
                self.call("chain_weigh", topic="怎么讲", **args)

    def test_ut_ch_32_weigh_mixes_map_and_own(self):
        found = None   # 地图上随便一个写了好处的选项
        for path in sorted(chain.NESTED.glob("*.json")):
            node = json.loads(path.read_text(encoding="utf-8"))
            for q in node.get("questions", []) + node.get("sub_questions", []):
                opt = next((o for o in q.get("options", []) if o.get("why")), None)
                if opt and re.fullmatch(r"(?:DC(?:10|[1-9])|G[1-9])", path.stem):
                    found = (path.stem, q["q_id"], opt["label"])
                    break
            if found:
                break
        node_id, qid, mapped = found
        out = self.call("chain_weigh", topic="取证", node=node_id, q=qid, chose=mapped,
                        options=[{"label": "课后发微信问", "why": "不占课堂时间", "risk": "回的人少"}], because=["人少"])
        card = self.card(out)
        by = {o["label"]: o for o in card["options"]}
        self.assertFalse(by[mapped]["mine"], "图上的路照旧从图上取")
        self.assertTrue(by["课后发微信问"]["mine"])
        self.assertTrue(by[mapped]["why"], "图上的好处从图上带出")

    def test_ut_ch_33_settle_names_the_road_not_taken(self):
        with self.assertRaisesRegex(chain.ChainError, "not_chosen"):
            self.call("chain_settle", topic="12个生词分两档", finding="时间只够精讲一半")
        out = self.call("chain_settle", topic="12个生词分两档", finding="时间只够精讲一半",
                        not_chosen="12个全精讲", why_not="8分钟讲不细，反而哪个都没练熟")
        card = self.card(out)
        self.assertEqual(card["title"], "我定了12个生词分两档，没选12个全精讲", "主层一行就看得见没选什么")
        self.assertEqual((card["not_chosen"], card["why_not"]), ("12个全精讲", "8分钟讲不细，反而哪个都没练熟"))
        self.assertNotIn("没选", card["body"], "卡片正文不重复“没选”，那一行单独显示")
        self.assertIn("没选“12个全精讲”", chain.render_step(self.trace()[-1])[1], "教师面板文字里有")

    def test_ut_ch_34_leads_to_is_the_next_question(self):
        with self.assertRaisesRegex(chain.ChainError, "问句"):
            self.call("chain_note", topic="课文一的分量", items=["12个生词"], leads_to="决定这45分钟只做课文一")
        out = self.call("chain_note", topic="课文一的分量", items=["12个生词"], leads_to="这45分钟装哪几块？")
        self.assertEqual(self.card(out)["leads_to"], "这45分钟装哪几块？")
        self.assertIn("接下来要定：这45分钟装哪几块？", chain.render_step(self.trace()[-1])[1])
        old = {"kind": "note", "topic": "旧的", "items": ["a"], "leads_to": "决定只做课文一"}   # 以前记的轨迹照样能显示
        self.assertIn("直接决定了我的判断：决定只做课文一", chain.render_step(old)[1])


if __name__ == "__main__":
    unittest.main()
