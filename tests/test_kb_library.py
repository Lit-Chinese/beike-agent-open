"""书库（A、B 两库 133 份）：入库规则、只读查询、查书工具和引用链。

入库规则的测试不依赖真书库；查询和工具的测试要先跑过 scripts/kb_library.py，没建好时跳过。
"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import chain_mcp
import chain_step as chain
import kb_library as K
import kb_retriever as KB
from kb_library_store import Library, query_tokens

LIB = Library()


class BuildRulesTest(unittest.TestCase):
    def test_page_map_ignores_lesson_badges_and_does_not_guess(self):
        # 教材页边的课号角标（29）也被认成页码块，按前后连贯挑出真正的印刷页
        cands = [[], [], [315], [316, 29], [317], [318, 29], [319], [], [321, 29], [322]]
        printed, source = K.fit_page_map(cands)
        self.assertEqual(printed, [None, None, 315, 316, 317, 318, 319, 320, 321, 322])
        self.assertEqual(source[7], "前后推定")
        # 前后都没有页码的页不猜
        printed, _ = K.fit_page_map([[], [], [], [5], [], [], []])
        self.assertEqual(printed, [None] * 7)

    def test_textbook_lesson_table_wins(self):
        printed, source = K.fit_page_map([[1], [2], [3]], known={2: 100})
        self.assertEqual((printed[1], source[1]), (100, "教材课次表"))

    def test_table_becomes_markdown(self):
        md = K.table_markdown('<table><tr><th colspan="2">生词</th></tr><tr><td>结束</td><td>jiéshù</td></tr></table>')
        self.assertEqual(md.splitlines(), ["| 生词 |  |", "| --- | --- |", "| 结束 | jiéshù |"])

    def test_long_paragraph_splits_at_sentence_ends(self):
        parts = K.split_long("这是一句话。" * 200)
        self.assertGreater(len(parts), 1)
        self.assertTrue(all(p.endswith("。") and len(p) <= 606 for p in parts))

    def test_query_and_index_cut_the_same_way(self):
        self.assertEqual(K.bigrams("情态补语 de"), "情态 态补 补语 de")
        self.assertEqual(query_tokens("情态补语 de"), ["情态", "态补", "补语", "de"])

    def test_series_titles_drop_editor_brackets_only(self):
        self.assertEqual(K.nice_title("对外汉语教学设计导论（崔永华）", "崔永华 编著"), "对外汉语教学设计导论")
        self.assertEqual(K.nice_title("综合课教学方法与技巧（迟兰英等）", "迟兰英 总主编；姜丽萍"), "综合课教学方法与技巧")
        self.assertEqual(K.nice_title("国际汉语教学案例与分析（修订版）", "朱勇 主编"), "国际汉语教学案例与分析（修订版）")

    def test_given_pages_and_section_labels(self):
        """补录的书：印刷页逐页给定（扫描跳页也不推）；标题带板块标签，后面的段都用它；块按给定顺序，不按 Markdown 重排。"""
        def page(no, blocks):
            return {"_ordered": True, "_printed": {"page": no, "how": "页码（逐页核对）"},
                    "prunedResult": {"parsing_res_list": blocks}, "markdown": {"text": ""}}
        head = lambda text, lab: {"block_label": "doc_title", "block_content": "# " + text, "section_label": lab}
        text = lambda t: {"block_label": "text", "block_content": t}
        pages = [page(24, [head("参考案例1", "【甲老师这么做过】"), text("甲" * 610), text("目标句：护照。"),
                           text("乙" * 610), text("目标句：护照。")]),
                 page(57, [head("参考案例3", "【乙自陈理由】"), text("丙" * 120)])]
        meta = {"book_id": "bkx", "epistemic": "做过", "label": "【案例：老师做过＋专家点评】"}
        entry, passages, _ = K.build_book(pages, meta, None)
        self.assertEqual([p["printed_page"] for p in passages], [24, 24, 57])
        self.assertEqual([p["label"] for p in passages], ["【甲老师这么做过】", "【甲老师这么做过】", "【乙自陈理由】"])
        second = passages[1]["quote"]
        self.assertTrue(passages[0]["quote"].startswith("甲") and second.index("乙") < second.rindex("目标句"))
        self.assertIsNone(passages[1]["continues_to"])   # 书 24 页和 57 页中间缺页，不算续接
        self.assertEqual(entry["page_map"]["source"], {"页码（逐页核对）": 2})

    def test_case_book_labels_are_filled_honestly(self):
        self.assertEqual(K.resolve_label("【教材原文】", "教材内容", "发展汉语", None), "【教材原文】")
        self.assertEqual(K.resolve_label("同上", "争鸣（做过+主张）", "国际汉语教学案例与分析", None),
                         "【案例：老师做过＋编者分析】")
        self.assertEqual(K.resolve_label("【某某主张】", "争鸣（跨文化）", "跨文化交际案例与分析", None),
                         "【案例：老师做过＋编者分析】")
        self.assertEqual(K.resolve_label(None, "主张", "教学设计导论", "崔永华 编著"), "【崔永华主张】")


@unittest.skipUnless(LIB.available, "书库还没建：先跑 scripts/kb_library.py")
class LibraryTest(unittest.TestCase):
    def test_all_books_are_in_with_labels(self):
        """A、B 两库 133 个文件全进；分拆成几个文件的书（语法教学手册初等上下册、词汇教学手册）合成一本；
        另有仓库里补录的 1 本（《国际汉语课堂教学参考案例·初级综合课》扫描节选）。"""
        books = LIB.books()
        catalog = json.loads((ROOT / "data/kb/catalog/kb_catalog.json").read_text(encoding="utf-8"))["books"]
        shelved = [b for b in catalog if b["library"] in ("A", "B")]
        self.assertEqual(sum(len(b["files"].get("parts") or [b["files"]]) for b in shelved), 133)
        self.assertEqual([b["title"] for b in catalog if b["library"] == "补录"], ["国际汉语课堂教学参考案例·初级综合课"])
        self.assertEqual(len(books), 124)
        self.assertTrue(all(b["label"] for b in books))
        merged = LIB.book("国际汉语教师语法教学手册·初等上册")
        self.assertEqual(len(next(b for b in catalog if b["book_id"] == merged["book_id"])["files"]["parts"]), 3)

    def test_map_book_names_get_the_right_label(self):
        """地图里的书名写法和书库不一样，也要对到同一本书；配套教案按册和课对，I 册不会标成 II 册编者。"""
        self.assertEqual(LIB.label_for("发展汉语·初级综合Ⅰ 第26课 教案"), "【编者荣继华这么安排】")
        self.assertEqual(LIB.label_for("发展汉语·初级综合Ⅱ 第1课 教案"), "【编者徐桂梅这么安排】")
        self.assertEqual(LIB.label_for("国际汉语教学·综合课教学方法与技巧"), "【姜丽萍等主张】")
        self.assertEqual(LIB.label_for("国际汉语教学 词汇教学方法与技巧"), "【苏英霞主张】")
        self.assertEqual(LIB.label_for("国际汉语课堂教学参考案例·初级综合课"), "【案例：老师做过＋专家点评】")
        self.assertIsNone(LIB.label_for("追求理解的教学设计"))   # 书库里没有的不乱标

    def test_search_returns_labelled_passages_with_pages(self):
        hits = LIB.search("情态补语", k=5)
        self.assertTrue(hits)
        for _, row in hits:
            self.assertTrue(row["label"].startswith("【"))
            self.assertTrue(row["book"])

    def test_textbook_lesson_and_its_lesson_plan(self):
        self.assertEqual(LIB.book("发展汉语初级综合 I")["book_id"], "dc_ec1")   # 不会撞上分课教案
        rows = LIB.lesson("dc_ec1", 29)
        pages = {r["printed_page"] for r in rows}
        self.assertTrue(pages and min(pages) >= 315 and max(pages) <= 325)
        companions = LIB.companions("dc_ec1", 29)
        self.assertEqual([c["label"] for c in companions], ["【编者荣继华这么安排】"])

    def test_read_by_printed_page(self):
        rows = LIB.page("dc_ec1", printed_page=318)
        self.assertTrue(rows)
        self.assertTrue(all(r["printed_page"] == 318 for r in rows))


@unittest.skipUnless(LIB.available, "书库还没建：先跑 scripts/kb_library.py")
class LibraryToolsTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def call(self, name, **a):
        with patch.dict(os.environ, {"BEIKE_TOOLSET": "chain", "BEIKE_OWNER_ID": "teacher_a",
                                      "BEIKE_TASK_ID": "one", "BEIKE_TASK_ROOT": str(self.root)}):
            return chain_mcp.call_tool(name, {"task_id": "one", **a})

    def reads(self):
        path = self.root / "teacher_a" / "one" / "trace" / "reads.jsonl"
        return [json.loads(line) for line in path.read_text().splitlines()]

    def test_tools_are_visible_in_both_workspaces(self):
        for toolset in ("chain", "lookup"):
            with patch.dict(os.environ, {"BEIKE_TOOLSET": toolset}):
                names = {t["name"] for t in chain_mcp.visible_tools()}
            self.assertTrue({"kb_books", "kb_toc", "kb_read"} <= names, toolset)

    def test_bookshelf_toc_and_lesson(self):
        shelf = self.call("kb_books")
        self.assertIn("《发展汉语初级综合 I》【教材原文】", shelf)
        self.assertIn("配套教案：第 1—30 课", shelf)
        toc = self.call("kb_toc", book="发展汉语初级综合 I", lesson_no=29)
        self.assertIn("第29课 晚会开得非常成功（书 315—325 页）", toc)
        lesson = json.loads(self.call("kb_lesson", lesson_id="dc_ec1_l029"))
        self.assertEqual(lesson["companions"][0]["label"], "【编者荣继华这么安排】")
        self.assertEqual(lesson["source"]["label"], "【教材原文】")

    def test_what_was_read_can_be_cited(self):
        text = self.call("kb_read", book="发展汉语初级综合 I", page=318)
        self.assertIn("书 318 页", text)
        hit_id = self.reads()[-1]["hit_ids"][0]
        self.call("chain_lookup", topic="依据", finding="教材第 318 页的注释", cite=[hit_id])
        trace = json.loads((self.root / "teacher_a" / "one" / "trace" / "trace.json").read_text())
        source = trace[-1]["sources"][0]
        self.assertEqual(source["hit_id"], hit_id)
        self.assertEqual(source["label"], "【教材原文】")
        self.assertEqual(source["page"], 318)

    def test_unread_passage_cannot_be_cited(self):
        _, row = LIB.search("情态补语", k=1)[0]
        with self.assertRaisesRegex(chain.ChainError, "未在本任务实际读取"):
            self.call("chain_lookup", topic="依据", finding="没读就引", cite=[row["hit_id"]])

    @unittest.skipUnless((ROOT / "data/kb/derived/toc_summaries.jsonl").exists(), "目录摘要还没生成")
    def test_toc_summaries_are_marked_as_model_written(self):
        """目录摘要只描述这一节讲什么，显示时标“模型所写”（读书卡不做，只要摘要）。"""
        toc = self.call("kb_toc", book="对外汉语教学设计导论")
        self.assertIn("摘要（模型所写）：", toc)
        self.assertFalse(any(b.get("card") for b in LIB.books()))   # 读书卡不做

    def test_chain_open_points_to_book_pages(self):
        """地图挂书页：打开问题附“可翻的书页”，打开节点附“常翻的书”；只指路，不算读过，也不超返回上限。"""
        question = self.call("chain_open", node="G4", q="G4.Q.vocab")
        self.assertLessEqual(len(question), 8000)
        pages = json.loads(question)["可翻的书页"]
        self.assertTrue(pages and all(p["标签"].startswith("【") for p in pages))
        node = json.loads(self.call("chain_open", node="G4"))
        self.assertTrue(node["常翻的书"])
        pointed = pages[0]["段"][0]
        with self.assertRaisesRegex(chain.ChainError, "未在本任务实际读取"):
            self.call("chain_lookup", topic="依据", finding="只看了指路", cite=[pointed])

    def test_search_shows_labels_and_no_weknora_notice(self):
        text = self.call("kb_search", query="情态补语 偏误", k=3).split("<beike-card>")[0]
        self.assertNotIn("WeKnora 未配置", text)
        self.assertIn("【编者荣继华这么安排】", text)


REF_CASES = "国际汉语课堂教学参考案例·初级综合课"


@unittest.skipUnless(LIB.available and LIB.book(REF_CASES), "书库里还没有补录的参考案例")
class SupplementedBookTest(unittest.TestCase):
    """仓库补录的《参考案例·初级综合课》扫描节选：页码照书、板块各有身份标签、地图原话全部对到段。"""

    def setUp(self):
        self.book = LIB.book(REF_CASES)

    def call(self, name, **a):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        with patch.dict(os.environ, {"BEIKE_TOOLSET": "chain", "BEIKE_OWNER_ID": "teacher_a",
                                      "BEIKE_TASK_ID": "one", "BEIKE_TASK_ROOT": temp.name}):
            return chain_mcp.call_tool(name, {"task_id": "one", **a})

    def test_only_scanned_pages_are_there(self):
        book_id = self.book["book_id"]
        self.assertTrue(LIB.page(book_id, printed_page=20) and LIB.page(book_id, printed_page=109))
        self.assertEqual(LIB.page(book_id, printed_page=40), [])   # 书 25—56 页不在手，不编
        self.assertIn("书 25—56 页不在手", self.book["excerpt"])

    def test_each_part_keeps_its_own_label(self):
        """老师讲自己为什么这么上、老师的教案、专家点评，标签各不相同，不用一个标签盖全书。"""
        label = lambda page: {r["label"] for r in LIB.page(self.book["book_id"], printed_page=page)}
        self.assertEqual(label(21), {"【教材原文】"})
        self.assertEqual(label(22), {"【沈红丹自陈理由】"})
        self.assertEqual(label(62), {"【于淼老师这么做过】"})
        self.assertEqual(label(75), {"【崔永华等主张】"})
        self.assertEqual(label(106), {"【刘长征等主张】"})

    def test_every_map_quote_finds_its_passage(self):
        """地图里引这本书的 155 条原话（已对原图核过），每条都在书库对应页找得到段。"""
        from kb_decision_pages import NESTED, locate, walk
        quotes = []
        for f in sorted(NESTED.glob("*.json")):
            data = json.loads(f.read_text(encoding="utf-8"))
            quotes += walk(data, data.get("node_id", f.stem))
        ours = [q for q in quotes if q["book"] == REF_CASES]
        self.assertEqual(len(ours), 155)
        missing = [(q["printed_page"], q["quote"][:12]) for q in ours
                   if not locate(LIB, self.book, q["printed_page"], q["quote"])]
        self.assertEqual(missing, [])

    def test_node_lists_the_book_once_with_its_own_label(self):
        """打开节点时“常翻的书”按书计数：板块标签不同也不把一本书拆成几行，标签用整本书的。"""
        books = json.loads(self.call("chain_open", node="DC6"))["常翻的书"]
        ours = [b for b in books if b["书"] == REF_CASES]
        self.assertEqual(len(ours), 1)
        self.assertEqual(ours[0]["标签"], "【案例：老师做过＋专家点评】")

    def test_reading_says_how_the_text_was_made(self):
        text = self.call("kb_read", book=REF_CASES, page=106)
        self.assertIn("模型对照页图逐页校对", text.splitlines()[0])
        self.assertIn("书 106 页", text)
        toc = self.call("kb_toc", book=REF_CASES)
        self.assertIn("书 25—56 页不在手", toc)
        self.assertIn("教学环节点评", toc)


if __name__ == "__main__":
    unittest.main()
