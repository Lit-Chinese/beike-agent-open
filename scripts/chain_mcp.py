#!/usr/bin/env python3
"""备课思维链 MCP 服务器 —— 把「走图」变成模型真实调用的工具。

这一层解决的问题：往提示词里塞一段「地图长这样」，模型只会写一篇关于地图的
读后感——思维链是**写出来的**，不是**想出来的**。把九个动作注册成工具之后，
模型每走一步都是一次真实调用，思考区里出现的就是走图本身。

DSH 侧接线（`@deepseek-ai/dsh-mcp-client` 已在 profile 里）：
    命令       python3 <本文件绝对路径>
    传输       stdio
挂上之后，未注册自定义视图的工具名会用**通用卡片**渲染——这已经足够让思维链
出现在思考区。要做成专门的思维链卡片，再在 client 侧注册：
    ctx.slots.register({ name: 'tool.call.toolview', key: 'chain_weigh' }, ChainRow)

协议：MCP over stdio，JSON-RPC 2.0。零依赖，不装 SDK 也能跑。
"""
from __future__ import annotations

import contextvars
import json
import os
import re
import sys
import traceback
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import chain_step as C
import kb_retriever as KB
import kb_exact as EXACT
from task_runtime import TaskRuntime
from output_service import OutputService
from lesson_plan_workbench import SECTION_KEYS, lesson_versions, save_lesson
from ppt_workbench import PAGE_TYPES, THEMES, ppt_versions, save_deck, save_outline

PROTOCOL = "2024-11-05"

# 这段是模型挂上工具后看到的总纲——编排规矩写在这里，不写死在流程里
INSTRUCTIONS = """备课时必须走这套工具，不要凭印象写决策过程。

顺序、次数、嵌套完全自由，**不许有固定骨架**。
「先锁事实→再查依据→再比较→最后复核」是流水线不是思考：真人想到一半发现缺个数
就回头查，查到一条就把刚才的判断推翻。

知识库随用随查：kb_search 翻书、chain_lookup 记账，两者永远由 chain_wonder 触发，
可以出现在任何位置，绝不集中成一个「查依据环节」。查不到也要记。
引用一律用 kb_search 返回的 hit_id，原话由系统按 id 取——你自己重打会漂，
而规矩是原话不许改写、页码必须真。

这条轨迹要给新手教师看，起示范作用：
· 触发要说出来——「哪里该停下来想」比结论更值钱
· 判据写成能带走的形式，别绑死在这一课
· 不许演完美：改判和留口子恰恰是最该示范的
· 但拿不准 ≠ 踢回给教师，先给判断再说不确定在哪

后台词一个字都不许出现在参数里（节点代号、字段名、护栏类别名、「落点」「路由」
这类行话）。说规则的内容，不说规则的类别名。chain_render 会强制自查。
"""
ASK_RUNTIME = """需要教师补事实时先 chain_ask 建立挂起问题，再用宿主 ask_user_question 把原问题展示给教师；
收到回答后调 chain_answer，按新修订复核决定。不要自己代替教师作答。"""
ASK_DIRECT = """需要学生补学情时，用 ask_user_question 直接问学生，只问会改变判断的，一次最多 3 条；
拿到回答后用 chain_note 记成事实。学生拍板的事照办，在 chain_settle 或 chain_revise 里设 by_student。"""
LOOKUP_INSTRUCTIONS = """查书工具（kb_ 开头）只用来查书和查等级标准。查不到就如实说没查到，不要编出处。
这节课的课包（名字、词表、做好的词卡练习课件）用 lesson_get 看。"""
PPT_INSTRUCTIONS = """课件工具（ppt_ 开头）用固定的页型模板、三套主题做课件，配图、朗读用百炼生成；大纲要学生确认后才能逐页做。
这节课的课包（名字、词表、做好的成品）用 lesson_get 看，lesson_edit 改；网页“小工具”和简单任务做的也在里面。
页上出现词表里的词，拼音、英文释义由程序按词表换上。词表改过以后哪几页用的是旧词，ppt_status 的 words_changed 里列着。"""
LESSON_PACK = """这节课的课包（名字、词表、做好的词卡练习课件）用 lesson_get 看，lesson_edit 改词表；网页“小工具”做的也在里面。
教案做成 Word 时，用到了词表里的哪些词会记进课包，词表后来改了会列在 affected 里。"""
SIMPLE_INSTRUCTIONS = """查书工具（kb_ 开头）只用来查书和查等级标准，查不到就如实说没查到，不要编出处。
media_image、print_cards、exercise_make、copybook_make、uno_make、radical_cards_make、game_cards_make 做好的图片、词卡、练习、字帖、UNO 牌、部首卡和游戏卡片 PDF 存在任务文件夹的“素材”目录里，返回文件路径，再用 present 交给学生。
这节课的课包（名字、词表、做好的成品和每份是怎么做的）用 lesson_get 看；网页上“小工具”做的东西也在里面。"""

GAME_INSTRUCTIONS = """查书工具（kb_ 开头）只用来查书和查等级标准，查不到就如实说没查到，不要编出处。
media_image、print_cards、exercise_make、copybook_make、uno_make、radical_cards_make、game_cards_make 做好的图片和 PDF（词卡、练习、字帖、UNO 牌、部首卡、游戏卡片）存在任务文件夹的“素材”目录里，排完程序读回核对过；返回文件路径，再用 present 交给学生。
vr_scene_make 做的 VR 场景课件是一个网页，放在任务文件夹的“游戏”目录里，同样用 present 交给学生（在电脑浏览器里打开，也能在右侧预览里玩）。
这节课的课包（名字、词表、做好的成品和每份是怎么做的）用 lesson_get 看；网页上“小工具”做的东西也在里面。"""

VOICE_INSTRUCTIONS = """media_voice 把中文读出来，音频存在任务文件夹的“素材”目录里，返回文件路径，再用 present 交给学生。"""

PDF_INSTRUCTIONS = """pdf_view 按页看 PDF（老师上传的、或这节课文件夹里的）：抽得出字的页给文字，扫描页给图片。"""

# 三个工作区共用这个服务，按 BEIKE_TOOLSET 只露出本工作区用得上的工具：
#   chain   教案工作区：走图、查书
#   game    游戏工作区：查书、查等级＋打印材料
#   lookup  只查书和等级标准
#   ppt     PPT 工作区：查书＋课件工具（大纲、逐页做、导出）
#   simple  简单任务：查书、查等级＋生成图片、标拼音、打印词卡（简单 vs 复杂由学生自己选）
#   voice   朗读插件：只有朗读，四个模式都挂
#   不设    全部工具（本地教师工作台沿用）
# 教案、PPT、游戏也读这节课的课包（字词卡片、练习和课件都从这节课的词表里取词）
TOOLSETS = {
    "chain": {"chain_open", "chain_note", "chain_wonder", "kb_search", "chain_lookup",
              "chain_weigh", "chain_settle", "chain_rule_out", "chain_revise", "chain_flag",
              "chain_render", "kb_get", "kb_lesson", "kb_level", "kb_books", "kb_toc", "kb_read",
              "lesson_word", "lesson_get", "lesson_edit"},
    "lookup": {"kb_search", "kb_get", "kb_lesson", "kb_level", "kb_books", "kb_toc", "kb_read", "lesson_get"},
    # PPT 工作区：查书＋课件工具（scripts/ppt_tools.py，零件在 pptkit）
    "ppt": {"kb_search", "kb_get", "kb_lesson", "kb_level", "kb_books", "kb_toc", "kb_read",
            "ppt_catalog", "ppt_outline", "ppt_page", "ppt_export", "ppt_status", "lesson_get", "lesson_edit"},
    # 简单任务：一句话能办的事（scripts/simple_tools.py）
    "simple": {"kb_search", "kb_get", "kb_lesson", "kb_level", "kb_books", "kb_toc", "kb_read",
               "media_image", "pinyin", "print_cards",
               "lesson_get", "lesson_edit", "exercise_make", "material_refresh", "copybook_make", "uno_make", "radical_cards_make",
               "game_cards_make"},
    # 游戏：查书＋和小工具同一套打印程序＋游戏卡片，材料都出核对过的 PDF
    "game": {"kb_search", "kb_get", "kb_lesson", "kb_level", "kb_books", "kb_toc", "kb_read", "lesson_get",
             "media_image", "pinyin", "print_cards", "exercise_make", "copybook_make", "uno_make", "radical_cards_make",
             "game_cards_make", "vr_scene_make", "material_refresh"},
    # 朗读插件：四个模式的插件清单里都挂一份，
    # 只露出朗读这一个工具；老师在教案、PPT、游戏的对话里说“读一下这句话”也能读
    "voice": {"media_voice"},
    # 看 PDF 插件：四个模式都挂，只有这一个工具
    "pdf": {"pdf_view"},
}

# 读教材：一页默认 30 段；每段只回这几项，其余每段都一样的信息提到外面说一次
LESSON_PAGE, LESSON_PAGE_MAX = 30, 50
LESSON_SHARED = ("book", "edition", "author", "source_verification")
LESSON_BLOCK = ("hit_id", "book_page", "kind", "text", "asset")

# 走图每一步的 topic 是学生默认看到的那一行，要一眼读完；细节写进 finding，点开才看
TOPIC_MAX = 30


def _voice_reads_style() -> bool:
    """配音模型认不认朗读要求（稍慢、句间停顿、每个词读两遍……）。百炼已下线认指令的 qwen3-tts-instruct-flash，
    现在用的 qwen3-tts-flash 不认；工具说明照实写，不许模型以为“按要求读了”。"""
    from media_profile import MEDIA_PROFILE
    return "instruct" in (os.environ.get("QWEN_TTS_MODEL") or MEDIA_PROFILE["QWEN_TTS_MODEL"]).casefold()


VOICE_READS_STYLE = _voice_reads_style()


def _s(desc: str, **extra):
    return {"type": "string", "description": desc, **extra}


def _arr(desc: str):
    return {"type": "array", "items": {"type": "string"}, "description": desc}


UNDER = {"type": "boolean", "description": "嵌在上一个动作里（比较到一半去翻书就设 true）"}

TOOLS = [
    {
        "name": "chain_open",
        "description": "读地图：这一步要定什么、摆哪几条路、每条路的适用条件在当前学情下"
                       "是已满足／已不满足／还不知道。**只摆不选**——选哪条由你判断，"
                       "图上没有分数也没有排名。",
        "inputSchema": {"type": "object", "properties": {
            "node": _s("节点编号，如 G6、DC1"),
            "q": _s("只看某一个问题（可选）"),
            "gate_page": {"type": "integer", "description": "gate 页码"},
            "gate_page_size": {"type": "integer", "description": "每页 gate 数，默认 1"},
            "route_page": {"type": "integer", "description": "gate 路由页码"},
            "route_page_size": {"type": "integer", "description": "每页路由数，默认 2"},
            "page": {"type": "integer", "description": "问题页码，从 1 开始"},
            "page_size": {"type": "integer", "description": "每页问题数，默认 1，最多 10"},
            "option_page": {"type": "integer", "description": "选项页码"},
            "option_page_size": {"type": "integer", "description": "每页选项数，默认 1，最多 10"},
            "evidence_page": {"type": "integer", "description": "引文页码"},
            "evidence_page_size": {"type": "integer", "description": "每页引文数，默认 1，最多 10"},
            "forms_page": {"type": "integer", "description": "实际课堂做法页码"},
            "forms_page_size": {"type": "integer", "description": "每页做法数，默认 1，最多 10"},
        }, "required": ["node"]},
    },
    {
        "name": "chain_note",
        "description": "认定事实：从材料里抓出几条能直接用于判断的事实。",
        "inputSchema": {"type": "object", "properties": {
            "topic": _s("这一批事实是关于什么的"),
            "items": _arr("一条一条的事实，要具体到数字"),
            "leads_to": _s("这些事实带出的、接下来要定的那个问题，写成问句，如“这 45 分钟装哪几块？”。"
                           "定下来的结论不写这里，用 chain_weigh 或 chain_settle 记"),
            "under": UNDER,
        }, "required": ["items"]},
    },
    {
        "name": "chain_wonder",
        "description": "生疑：记下一个你必须先弄清的事。每次你停下来想「等一下，这里……」"
                       "就调它。查证和比较都由它触发。**这一步对新手最有示范价值**"
                       "——他缺的正是「哪里该停下来想」。",
        "inputSchema": {"type": "object", "properties": {
            "topic": _s("那个疑问本身，写成问句"),
            "finding": _s("为什么这时候想到这件事"),
            "under": UNDER,
        }, "required": ["topic"]},
    },
    {
        "name": "kb_search",
        "description": "按关键词翻书：在书库（A、B 两库 133 份）和地图引文里找原文，每条带书名、印刷页、"
                       "所在章节和身份标签。**这一步不记进轨迹**，只是翻。翻完拿 hit_id 去调 "
                       "chain_lookup 才算记下来。查不到就返回空——空是有效结果，"
                       "如实告诉教师没查到即可，不要编。",
        "inputSchema": {"type": "object", "properties": {
            "query": _s("查什么，用自然语言或关键词，越具体越准"),
            "k": {"type": "integer", "description": "要几条，默认 5"},
            "book": _s("只在某本书里找（可选，书名的一部分即可）"),
            "source": {"type": "string", "enum": ["chain", "library", "kb"],
                       "description": "只查地图引文（chain）或书库（library）；不指定则都查"},
        }, "required": ["query"]},
    },
    {
        "name": "chain_lookup",
        "description": "把一次翻书记进轨迹。**必须先有 chain_wonder。**"
                       "引用一律用 kb_search 给的 hit_id——原话由系统按 id 取，"
                       "**你不要自己重打**，重打就会漂。查不到也要调这个工具，"
                       "如实说没查到、你按什么判的：那一步同样有示范价值。",
        "inputSchema": {"type": "object", "properties": {
            "topic": _s("你查的是什么"),
            "finding": _s("查到什么；没查到就直说没查到、你按什么判"),
            "cite": _arr("kb_search 给的 hit_id，原话由系统按 id 取"),
            "sources": {"type": "array",
                        "description": "手工出处。只在 kb_search 查不到、但你手上确有"
                                       "书页时用；原话必须逐字。",
                        "items": {"type": "object", "properties": {
                            "book": _s("书名，不带书名号"),
                            "author": _s("作者，没有就省略"),
                            "page": {"type": "integer", "description": "书页码"},
                            "quote": _s("原话，逐字，不许改写"),
                        }, "required": ["book", "page", "quote"]}},
            "under": UNDER,
        }, "required": ["topic", "finding"]},
    },
    {
        "name": "chain_weigh",
        "description": "摆路比较：把这一步能走的几条路、各自的好处和代价摆出来，说为什么选这条、不选那几条。"
                       "图上有的路写名字（node、q，名字逐字一致），why／risk／依据从图上现取，你不用也不许编；"
                       "图上没有的路（如“45 分钟装哪几块”这类取舍）写进 options，自己写好处和代价，"
                       "卡片上标“自己想的”、不带出处。至少两条路。",
        "inputSchema": {"type": "object", "properties": {
            "topic": _s("在比较什么，如「引出学生表现的路径」"),
            "node": _s("节点编号（比较图上的路时填）"),
            "q": _s("问题编号（给了 node 就要填）"),
            "chose": _s("你选哪条：图上的写图上的名字（逐字一致），自己想的写 options 里的 label"),
            "compared": _arr("一起比较的图上的其他几条，名字逐字一致"),
            "options": {"type": "array",
                        "description": "图上没有、你自己想到的路。每条写清好处和代价——没选的那几条，代价就是不选它的理由",
                        "items": {"type": "object", "properties": {
                            "label": _s("这条路叫什么，几个字"),
                            "why": _s("好处：它能解决什么"),
                            "risk": _s("代价：它的问题在哪（没选的就是不选它的原因）"),
                        }, "required": ["label", "why", "risk"]}},
            "because": _arr("凭哪几条事实选了这条，写成换一课还能用的形式"),
            "judged": {"type": "array",
                       "description": "（可选）各条做法的适用条件在本班成不成立，凭哪条学情事实。"
                                      "给学生看“本班情况”用；拿不准就写 unknown。",
                       "items": {"type": "object", "properties": {
                           "option": _s("做法名，与图上逐字一致"),
                           "condition": _s("条件原文，可只写开头几个字"),
                           "state": {"type": "string", "enum": ["met", "unmet", "unknown"]},
                           "fact": _s("凭本班哪条事实，如“老师不会泰语”"),
                       }, "required": ["option", "condition", "state"]}},
            "under": UNDER,
        }, "required": ["topic", "chose", "because"]},
    },
    {
        "name": "chain_settle",
        "description": "直接定：这一步一句话就定了，不用把几条路摆开比。但要写出最像样的那条没选的路、为什么不选——"
                       "学生要看见的正是“本来也可以那样，为什么没那样”。",
        "inputSchema": {"type": "object", "properties": {
            "topic": _s("你定了什么"),
            "finding": _s("为什么这一步不需要摆开比较"),
            "not_chosen": _s("没选的那条路，几个字，如“课文一二一起赶”；学生拍板的，写学生没要的那条"),
            "why_not": _s("为什么不选它，一句话"),
            "node": _s("节点编号（如果这条路在图上，可选）"),
            "q": _s("问题编号；选择图上选项时必填"),
            "chose": _s("图上的名字（可选，给了就自动带出依据）"),
            "under": UNDER,
        }, "required": ["topic", "finding", "not_chosen", "why_not"]},
    },
    {
        "name": "chain_rule_out",
        "description": "排除：有条线不能越。**用人话说那条线是什么**，不要说类别名。",
        "inputSchema": {"type": "object", "properties": {
            "node": _s("节点编号"),
            "q": _s("问题编号；给了节点时必填"),
            "chose": _s("被排除的那条路，名字逐字一致"),
            "finding": _s("那条线用人话怎么说，如「场地安全和许可这两项没确认，不能用」"),
            "under": UNDER,
        }, "required": ["node", "q", "chose", "finding"]},
    },
    {
        "name": "chain_revise",
        "description": "改判：新信息推翻了你刚才的判断。**不许把轨迹修成一路顺风**"
                       "——改判恰恰是最该示范给新手看的。要说清什么推翻了它。",
        "inputSchema": {"type": "object", "properties": {
            "topic": _s("你把什么改了"),
            "finding": _s("刚才为什么那么判，什么推翻了它"),
            "under": UNDER,
        }, "required": ["topic", "finding"]},
    },
    {
        "name": "chain_flag",
        "description": "留口子：这条路有代价，或者你拿不准。**拿不准 ≠ 踢回给教师**"
                       "——先给判断，再说清代价在哪、你打算怎么补。",
        "inputSchema": {"type": "object", "properties": {
            "topic": _s("要说清楚的是哪一处"),
            "finding": _s("代价是什么，你打算怎么补"),
            "under": UNDER,
        }, "required": ["topic", "finding"]},
    },
    {
        "name": "chain_ask",
        "description": "问教师：只问**会改变判断**的信息，最多 3 条。不是把决定推给教师。",
        "inputSchema": {"type": "object", "properties": {
            "items": _arr("要确认的问题，最多 3 条"),
        }, "required": ["items"]},
    },
    {
        "name": "chain_render",
        "description": "出教师面板，并强制过一遍黑名单——后台词漏一个都不放行。"
                       "交付前必须调一次。",
        "inputSchema": {"type": "object", "properties": {
            "reset": {"type": "boolean", "description": "设 true 则清空轨迹，开始新一轮"},
        }},
    },
]

TOOLS.extend([
    {"name": "kb_get", "description": "按 hit_id 读取发布件里的原文，不重新搜索。",
     "inputSchema": {"type": "object", "properties": {"hit_id": _s("证据编号")},
                     "required": ["hit_id"]}},
    {"name": "kb_lesson", "description": "按教材课次精确读取全课，分页保留原序；空页不补造内容。"
                                         "《发展汉语（第二版）初级综合》I 册 30 课、II 册 25 课都在；"
                                         "同时列出这一课的配套教案（编者的安排，带身份标签）。",
     "inputSchema": {"type": "object", "properties": {
         "lesson_id": _s("课次编号：dc_ec1_l029 是初级综合 I 第 29 课，dc_ec2_l005 是 II 册第 5 课"),
         "page": {"type": "integer", "description": "页码，从 1 开始"},
         "page_size": {"type": "integer", "description": "每页段数，默认 30，最多 50"}},
         "required": ["lesson_id"]}},
    {"name": "kb_books",
     "description": "看书架：书库里有哪些书（教材、配套教案、教学法、案例、手册、标准，共 133 份），"
                    "每本的身份标签和页数。",
     "inputSchema": {"type": "object", "properties": {
         "kind": _s("只看某一类（可选）：标准、教材、手册、实践、专著；不填看全部"),
         "keyword": _s("书名里含的字（可选）")}}},
    {"name": "kb_toc",
     "description": "看一本书的目录：章节或课次，带印刷页范围；教材按课列出，附这一课的生词和语法点。",
     "inputSchema": {"type": "object", "properties": {
         "book": _s("书名（一部分即可）"),
         "lesson_no": {"type": "integer", "description": "只看教材某一课下面的板块（可选）"},
         "depth": {"type": "integer", "description": "看到第几级标题，默认 1，最多 3"},
         "page": {"type": "integer", "description": "目录很长时翻第几页，从 1 开始"}},
         "required": ["book"]}},
    {"name": "kb_read",
     "description": "按印刷页读原文：一次读 1 到 3 页，按书上的顺序给出每段原话、hit_id 和身份标签。"
                    "也可以给 hit_id 读它前后一页（direction 填 prev 或 next）。",
     "inputSchema": {"type": "object", "properties": {
         "book": _s("书名（一部分即可）"),
         "page": {"type": "integer", "description": "书上印的页码"},
         "pages": {"type": "integer", "description": "连读几页，默认 1，最多 3"},
         "hit_id": _s("从这一段出发翻页（可选）"),
         "direction": {"type": "string", "enum": ["prev", "next"], "description": "往前还是往后翻一页"}}}},
    {"name": "kb_level", "description": "等级标准结构化表精确查词或语法点；无结果返回空。",
     "inputSchema": {"type": "object", "properties": {
         "term": _s("要核对的词或语法点全称"),
         "category": {"type": "string", "enum": ["word", "grammar"]}},
         "required": ["term", "category"]}},
    {"name": "lesson_word",
     "description": "把本任务文件夹里的教案（教案/教案.md）排成 Word，版式是固定的："
                    "黑体、宋体、楷体和 Times New Roman，标题分层，页眉水印，页码。"
                    "文件放在教案文件夹里，文件名带课题。教案改过以后再调一次就是新的 Word。"
                    "返回文件路径，再用 present 交给学生。",
     "inputSchema": {"type": "object", "properties": {}}},
])

# ── PPT 工作区的课件工具（scripts/ppt_tools.py）────────────────────
TOOLS.extend([
    {"name": "ppt_catalog",
     "description": "列出课件能用的 24 种页型（每种页型放哪些内容、能不能配图和朗读）和三套主题（黛山、墨蓝、敦煌）。"
                    "页型和版式来自固定的模板：坐标、字号、颜色由模板定，只填内容。",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "ppt_outline",
     "description": "存一份课件大纲：每页选页型，写标题、教学目的、内容提要、要不要配图。存下的是草稿，"
                    "学生在大纲卡片上点“确认大纲”以后才能逐页做；再存一次就换成新草稿，要重新确认。"
                    "确认后，内容没变的页（页型、标题、目的、提要、配图要求都一样）沿用已经做好的，只做改动的页。"
                    "content_brief 里用引号写的原话，做这一页时必须原样出现在屏幕上。",
     "inputSchema": {"type": "object", "properties": {
         "title": _s("课件标题（课题，如“晚会开得非常成功”）"),
         "lesson_label": _s("课次标签，如“第29课 · 晚会开得非常成功”"),
         "theme": _s("主题，三选一；不填按任务自动定一套", enum=["黛山", "墨蓝", "敦煌", "daishan", "molan", "dunhuang"]),
         "requirement": _s("学生对这份课件的要求（照原话概括）"),
         "pages": {"type": "array", "description": "逐页大纲，1—45 页", "items": {"type": "object", "properties": {
             "page_type": _s("页型", enum=["cover", "objectives", "warmup", "section", "vocab_overview", "vocab_word", "vocab_example", "vocab_review", "grammar_point", "grammar_example", "grammar_check", "phonetics_focus", "phonetics_contrast", "text_reading", "text_dialogue", "text_comprehension", "drill", "semi_open_practice", "assessment", "activity", "visual_prompt", "role_play", "culture_compare", "summary"]),
             "title": _s("页面标题"),
             "teaching_purpose": _s("这一页的教学目的"),
             "content_brief": _s("内容提要：这页放什么；必须出现在屏幕上的原话用引号写出"),
             "needs_image": {"type": "boolean", "description": "要不要配图（只有情境导入、生词精讲、视觉任务能配图）"},
             "image_purpose": _s("配图用途（needs_image 时写）"),
             "teacher_notes": _s("给老师的操作提示（进讲者备注）")},
             "required": ["page_type", "title", "teaching_purpose", "content_brief"]}}},
         "required": ["title", "pages"]}},
    {"name": "ppt_page",
     "description": "按学生确认过的大纲做一页：slots 按这一页的页型填屏幕上的内容（各页型要填什么见 ppt_catalog）。"
                    "这里检查内容、按模板排版、配图配朗读，做完就存下；不合格会说哪里不对。"
                    "做过的页再做一次就是改这一页：配图描述和朗读内容没变，就沿用原来的图和音频。"
                    "做过的页不给 slots，就是按原来的内容重做：补上缺的配图和朗读，拼音、英文按这节课的词表换上（别的文字和已有的图都不动）。"
                    "页上出现这节课词表里的词，拼音、英文释义由程序按词表换上。"
                    "配图、朗读没成功只提醒，页面照样保留。",
     "inputSchema": {"type": "object", "properties": {
         "page": {"type": "integer", "description": "页码，从 1 开始（和大纲顺序一致）"},
         "slots": {"type": "object", "description": "这一页屏幕上的内容，字段按页型；做过的页不给就是只补配图和朗读"},
         "redo_media": {"type": "boolean", "description": "要换这一页的配图、重新配朗读时填 true；不填时，描述没变就沿用原来的"},
         "image_file": _s("用现成的图做这一页的配图：任务文件夹里的图写相对路径（如“素材/图片_苹果.png”），"
                          "老师在对话里上传的图照原样写它的附件路径（会拷进“素材”再用）；"
                          "只有大纲里要配图的页能放"),
         "reading_style": _s("这一页的朗读怎么读（可不填），如“再慢一点，每个词读两遍”。"
                             "不填按页型的课堂读法：生词放慢、声调读足，例句和课文稍慢、句间停顿"
                             if VOICE_READS_STYLE else
                             "现在的配音模型不认朗读要求，按默认读法读；填了也不会照着读")},
         "required": ["page"]}},
    {"name": "ppt_export",
     "description": "把做好的页导出成可编辑 PPTX，放在任务文件夹的 PPT 目录里；每导一次是新的一版（整个任务连续编号），旧版留着。"
                    "没做完的页会如实标成未完成稿，已做好的页照常交付；导出后过交付验收。"
                    "返回文件路径，再用 present 交给学生。",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "ppt_status",
     "description": "看课件做到哪了：大纲是草稿还是已确认、做好了哪几页、还剩哪几页、导出过哪几版；"
                    "词表改过以后哪几页用的还是旧词（words_changed：只改了拼音、英文的，不给 slots 重做这一页就换上新的；"
                    "redo 为 true 的是汉字改了或词删了，要重写这一页）。",
     "inputSchema": {"type": "object", "properties": {}}},
])

# ── 简单任务的小工具（scripts/simple_tools.py）────────────────────
TOOLS.extend([
    {"name": "media_image",
     "description": "生成一张课堂用的图（百炼生图，几秒一张），存进任务文件夹的“素材”目录，文件名带画的内容、不覆盖旧的。"
                    "返回文件路径，再用 present 交给学生。",
     "inputSchema": {"type": "object", "properties": {
         "description": _s("画什么：主体、动作、场景写具体（如“两个学生在教室门口互相问好”）"),
         "style": _s("画风", enum=["照片", "卡通", "简笔画"]),
         "ratio": _s("画幅比例", enum=["16:9", "4:3", "1:1", "3:4", "9:16"])},
         "required": ["description"]}},
    {"name": "media_voice",
     "description": ("把中文读出来（百炼配音，按课堂示范的读法：稍慢、吐字清楚、句间停顿），存进“素材”目录。"
                     if VOICE_READS_STYLE else
                     "把中文读出来（百炼配音，标准语速的默认读法；现在的配音模型不认语速和朗读要求，"
                     "只有“慢一点、停顿、给初级学生听”能做到：每句之间停 0.8 秒），存进“素材”目录。")
                    + "给一整段（text）程序按句切；也可以自己切好一句一句给（sentences），每句可带读完后停多久。"
                    + "每句都要有汉字：数字、符号、英文、拼音配音读不准，要写成中文说法。"
                    + "哪一句读不出来会点名是哪一句，只改那一句再读。一次最多 600 字。返回文件路径，再用 present 交给学生。",
     "inputSchema": {"type": "object", "properties": {
         "text": _s("要读的一整段中文，原样照读（和 sentences 二选一）"),
         "sentences": {"type": "array", "description": "自己切好的一句一句（和 text 二选一），按顺序读",
                       "items": {"type": "object", "properties": {
                           "text": _s("这一句，要有汉字"),
                           "pause_ms": {"type": "integer", "minimum": 0, "maximum": 3000, "description": "这一句读完停多少毫秒（可不填）"}},
                           "required": ["text"]}},
         "reading_style": _s("另外怎么读（可不填），如“再慢一点，每个词读两遍”" if VOICE_READS_STYLE
                             else "语速本身改不了；写了“慢一点、停顿、给初级学生”会在每句之间停 0.8 秒，别的读法要求不认")},
         "required": []}},
    {"name": "pdf_view",
     "description": "看 PDF：老师在对话里上传的 PDF，或这节课文件夹里的 PDF，按页交给你看——这一页抽得出字就给文字，"
                    "抽不出来（扫描的书页）就给这一页的图片，看图读内容。一次最多 30 页、其中图片最多 10 页（图片够数就停）；"
                    "不写 pages 就从第 1 页起看；返回一共几页、这次每页给的是文字还是图片，还有没看的页会说从哪页接着看。",
     "inputSchema": {"type": "object", "properties": {
         "file": _s("哪个 PDF：老师上传的写对话里给的完整位置（attachments 那一串），课文件夹里的写相对路径，也可以只写文件名"),
         "pages": _s("看哪几页，如“3”“2-5”“1,3,5”（一次最多 30 页，其中图片最多 10 页）"),
         "as": _s("怎么给", enum=["自动", "文字", "图片"])},
         "required": ["file"]}},
    {"name": "pinyin",
     "description": "给一段中文标拼音（带声调）：词的读音按《等级标准》词汇表（读音、轻声照表，一个音节一个空格），表里没有的字程序逐字注。"
                    "一个词有几种读音的会单独列出来，要按意思核对。",
     "inputSchema": {"type": "object", "properties": {"text": _s("要标拼音的中文")}, "required": ["text"]}},
    {"name": "print_cards",
     "description": "做可打印的词卡 PDF（A4 竖版，一页三张或一页一张）：插图用生图，只画图、不画字；汉字、拼音、英文由程序按字体排上去，"
                    "排完从 PDF 里逐字读回核对。三种版本：讲解（全显示）、认读（藏拼音）、回忆（藏汉字）。"
                    "词可以从本课词表里选（word_ids，读音用词表里老师确认过的），也可以直接写在 cards 里，二选一；拼音不填就按《等级标准》词表注。"
                    "PDF 存进“素材”目录，同样的标题和版本再做一次是这一份的新一版、不覆盖；插图按“画什么”记住，只改版式或文字不会重画。"
                    "和网页“小工具”里的“做词卡”是同一个程序，做好的记进这节课的课包。返回文件路径和核对单，再用 present 交给学生。",
     "inputSchema": {"type": "object", "properties": {
         "cards": {"type": "array", "minItems": 1, "maxItems": 60, "description": "每张卡一项",
                   "items": {"type": "object", "properties": {
                       "hanzi": _s("汉字（最多 8 个字）"),
                       "pinyin": _s("拼音（可不填：不填按《等级标准》词表注；填了和词表不一样会标出来请老师核对）"),
                       "english": _s("英文释义（可不填）"),
                       "picture": _s("插图画什么（可不填，不填就不配图）：只写画面，如“两个学生在校门口挥手问好”")},
                       "required": ["hanzi"]}},
         "word_ids": _arr("从本课词表选词：写词表里的编号（如 w1、w3），按写的顺序出卡；和 cards 二选一"),
         "version": _s("版本：讲解（全显示）、认读（藏拼音）、回忆（藏汉字）", enum=["讲解", "认读", "回忆"]),
         "layout": _s("版式", enum=["一页三张", "一页一张"]),
         "style": _s("插图画风", enum=["卡通", "照片", "简笔画"]),
         "no_pictures": {"type": "boolean", "description": "不配图（词表里写了画什么也不画）"},
         "title": _s("标题（可不填，默认用这节课的名字）：用在文件名和页脚"),
         "base_id": _s("接着改课包里的哪一份词卡（lesson_get 里成品的 id）：从它最新一版的做法出发，这里写了的项盖上去，"
                       "没写的照原来的；出来是这一份的新一版")}}},
])

# ── 这节课的课包（scripts/lesson_store.py）：网页“小工具”和助理共用（一份内容、两个入口、一套工具）──
_WORD = {"type": "object", "properties": {
    "id": _s("词表里的编号（改、删时用，如 w3）"), "hanzi": _s("汉字"),
    "pinyin": _s("拼音（改读音时写；写了就算老师确认过的读音）"), "english": _s("英文释义"),
    "picture": _s("插图画什么（只写画面）")}}
TOOLS.extend([
    {"name": "lesson_get",
     "description": "看这节课的课包：名字、词表（每个词的编号、拼音和出处、等级、英文、插图画什么、要核对的地方）、"
                    "贴过的原材料、做好的成品（最新一版的文件、用了哪些词、当初怎么做的 params）、"
                    "词表改过以后用的还是旧词的成品（affected）。网页上“小工具”做的东西也在里面。",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "lesson_edit",
     "description": "改这节课的课包：title 起名字；add 加词（拼音不写就按《等级标准》词表注）；"
                    "update 改某个词的拼音、英文、插图、汉字（按编号，只写要改的项）；remove 删词。"
                    "返回改后的课包，affected 里是因此用了旧词的成品。",
     "inputSchema": {"type": "object", "properties": {
         "title": _s("这节课的名字"),
         "add": {"type": "array", "items": _WORD, "description": "要加的词"},
         "update": {"type": "array", "items": _WORD, "description": "要改的词：带 id，只写要改的项"},
         "remove": _arr("要删的词的编号")}}},
    {"name": "exercise_make",
     "description": "做一份配套练习，学生版和教师版两个 PDF（和网页“小工具”里的“做练习”是同一个程序）：挖空（选词填空，可带选词框）、"
                    "排序（对话排序、连词成句）、配对（汉字配英文，没有英文配拼音）。出题按规则、不调用 AI；排完读回核对。"
                    "同样的标题和题型再做一次是这一份的新一版，不覆盖旧版；做好的记进这节课的课包。返回两个文件路径，再用 present 交给学生。",
     "inputSchema": {"type": "object", "properties": {
         "text": _s("材料：课文或对话，一句一行（配对可以不给）"),
         "type": _s("题型", enum=["挖空", "排序", "配对"]),
         "order_mode": _s("排序的做法", enum=["对话排序", "连词成句"]),
         "target_ids": _arr("目标词：本课词表里的编号（挖空挖哪几个、配对用哪几个）"),
         "targets": _arr("目标词：直接写汉字（不在词表里的词用这个）"),
         "word_bank": {"type": "boolean", "description": "挖空时题目上面给不给选词框，默认给"},
         "title": _s("标题（可不填，默认用这节课的名字）"),
         "seed": {"type": "integer", "description": "换一种出题顺序时换个数（默认 0）"},
         "items_text": _s("直接写好的题目（改某一道题时用），一行一题，照着出、不再按材料和目标词出："
                          "挖空一句一行、要挖的词用【】括起来（你好，【苹果】多少钱？）；对话排序按正确顺序一句一行；"
                          "连词成句一题一行、按正确顺序用 / 隔开（我 / 想 / 买 / 苹果。）；配对一对一行（苹果 = apple）。"
                          "接着改某一份时，先看它的 items_text（lesson_get 里成品的 params，或上次做练习返回的 items_text），改了再交回"),
         "base_id": _s("接着改课包里的哪一份练习（lesson_get 里成品的 id）：从它最新一版的做法出发，这里写了的项盖上去，"
                       "没写的照原来的；出来是这一份的新一版")}}},
    {"name": "copybook_make",
     "description": "做一份字帖 PDF（和网页小工具里的“做字帖”是同一个程序）：一个字一行——第一格黑字示范、几格浅灰描红、"
                    "几格“写到一半”（按笔顺只给前几笔，学生接着写完）、剩下的空格自己写；每个字上面一排笔顺小格，一笔一笔加上去。"
                    "字从本课词表选（word_ids，拆成单字，同一个字只写一次）或者直接写（text），也可以两样都给。"
                    "字是按笔顺数据画的；拼音按《等级标准》词表、从哪个词来就用那个词里的读音。"
                    "返回里列出每个字的等级和《等级标准》手写汉字表的要求（只给老师看，字帖上不印）。"
                    "排完读回核对。同样的标题再做一次是这一份的新一版，不覆盖旧版。返回文件路径，再用 present 交给学生。",
     "inputSchema": {"type": "object", "properties": {
         "word_ids": _arr("从本课词表选词：写编号，会拆成单字"),
         "text": _s("直接写要练的字（不在词表里的也行）"),
         "exclude": _s("不写的字：从词里拆出来、这次不练的字（比如香蕉只练“香”就写“蕉”），别的字照样用词里的读音"),
         "grid": _s("格子", enum=["米字格", "田字格", "回宫格", "九宫格", "空白格"]),
         "size": _s("格子大小：大 20 毫米、中 15 毫米、小 12 毫米（默认中）", enum=["大", "中", "小"]),
         "trace": {"type": "integer", "description": "示范格后面描红几格（默认 3）"},
         "partial": {"type": "integer", "description": "“写到一半”几格（默认 2）"},
         "strokes": {"type": "boolean", "description": "每个字上面画笔顺（默认画）"},
         "pinyin": {"type": "boolean", "description": "加拼音（默认加）"},
         "title": _s("标题（可不填，默认用这节课的名字）"),
         "base_id": _s("接着改课包里的哪一份字帖（lesson_get 里成品的 id）：从它最新一版的做法出发，这里写了的项盖上去，"
                       "没写的照原来的；出来是这一份的新一版")}}},
    {"name": "uno_make",
     "description": "做一副中文 UNO 牌（可打印的 PDF，和网页小工具里的“中文 UNO”是同一个程序）：每个词红黄绿蓝四种颜色各一张，"
                    "同色或同一个词都能出，出牌要把词读出来；每种颜色还有跳过、反转、+2，另有万能 4 张（都能去掉）。"
                    "6 个词正好 40 张；附规则卡和牌背。词从本课词表选（word_ids，3–12 个），拼音按《等级标准》词表、英文用词表里写的。"
                    "排完读回核对。同样的标题再做一次是这一副的新一版。返回文件路径，再用 present 交给学生。",
     "inputSchema": {"type": "object", "properties": {
         "word_ids": _arr("从本课词表选词：写编号（3–12 个）"),
         "words": _arr("不在词表里的词直接写汉字（和 word_ids 二选一）"),
         "face": _s("牌面", enum=["汉字＋拼音", "只有汉字", "拼音", "英文"]),
         "skip": {"type": "boolean", "description": "要不要“跳过”牌（默认要）"},
         "reverse": {"type": "boolean", "description": "要不要“反转”牌（默认要）"},
         "draw2": {"type": "boolean", "description": "要不要“+2”牌（默认要）"},
         "wild": {"type": "boolean", "description": "要不要“万能”牌（默认要）"},
         "title": _s("标题（可不填，默认用这节课的名字）"),
         "base_id": _s("接着改课包里的哪一副 UNO（lesson_get 里成品的 id）：从它最新一版的做法出发，这里写了的项盖上去，"
                       "没写的照原来的；出来是这一副的新一版")}}},
    {"name": "game_cards_make",
     "description": "做一份游戏卡片 PDF：采访卡、任务卡、角色卡、记分板、规则卡这类“一张卡上写几行字”的课堂游戏材料"
                    "（词卡、练习、UNO、字帖、部首卡有各自的工具）。每张卡可写一个小标题和 1—8 行字，要学生填的地方直接写“（　）”或“____”；"
                    "一页 1、2、4、6、8 张，A4 沿虚线剪开；copies 是每张印几份。要拼音就在有汉字的行上面注（按《等级标准》词表，"
                    "这节课词表里确认过的读音优先）。字体里没有的符号（如 ☐）会退回，□ ☆ 可以用。排完读回核对。"
                    "同样的标题和种类再做一次是新的一版。返回文件路径，再用 present 交给学生。",
     "inputSchema": {"type": "object", "properties": {
         "cards": {"type": "array", "description": "一张张卡：[{heading（小标题，可不写）, lines：[第一行, 第二行……]}]，一行最多 40 个字",
                   "items": {"type": "object", "properties": {"heading": {"type": "string"},
                                                              "lines": {"type": "array", "items": {"type": "string"}}}}},
         "kind": _s("什么卡，如“采访卡”“任务卡”“记分板”（印在页脚、文件名里）"),
         "per_page": {"type": "integer", "description": "一页几张：1、2、4、6、8（默认 4）"},
         "copies": {"type": "integer", "description": "每张印几份（默认 1，全班 20 人就写 20）"},
         "pinyin": {"type": "boolean", "description": "要不要在汉字上面注拼音（默认不要）"},
         "title": _s("标题（默认用第一张卡的小标题）"),
         "base_id": _s("接着改课包里的哪一份（lesson_get 里成品的 id）：这里写了的项盖上去，没写的照原来的；出来是这一份的新一版")},
         "required": []}},
    {"name": "vr_scene_make",
     "description": "做一份 VR 场景课件（网页）：按 scene 画一张课堂场景图，铺成可以按住拖动转一整圈的全景（接缝程序自动补），在场景里找到每样东西放一个可点的圆点，"
                    "点开是汉字、拼音、英文和朗读。要放 3—8 样看得见的东西（人、物、动作场面）：从本课词表选（word_ids），或直接写（items）。"
                    "课件按 activities 一步步往下走，每步是一块写好的互动（弹窗、加星、音效、做完出完成证书）：observe 点齐圆点看词卡；"
                    "explore 听圆点挂的句子；dialogue 点某个圆点弹出对话，一句句播，student 指定的角色由学生自己说，可以录音回放；"
                    "quiz 选择题，可挂在圆点上（点它弹题）或按顺序弹；order 连词成句（词块打乱后按顺序点回去，可以用“/”自己切词）；"
                    "fill 选词填空（句子里一个“（）”）；shopping 按清单去对应的摊位买东西、放进购物篮、篮子自动算钱、结账时说出一共多少钱；"
                    "challenge 听读音找东西。不写 activities 就是：观察 →（有句子就）探索 → 挑战。settings 管显不显示拼音、英文，投影大字，"
                    "计时，镜头要不要自动转到下一个要点的圆点。所有中文由程序按《等级标准》标拼音，场景图里不画字。"
                    "圆点位置由程序看图找；找不到的列在 unplaced 里，可以用 find 换个说法写它的样子、regenerate 重画，或用 positions 直接给位置"
                    "（老师在网页右上角点 📍 能看到鼠标处的 x, y，0—100）。用 base_id 接着改时沿用原来那张图，不重画。"
                    "同样的标题再做一次是新的一版。返回网页路径，再用 present 交给学生。",
     "inputSchema": {"type": "object", "properties": {
         "scene": _s("什么场景、站在哪里看，如“热闹的露天水果市场，站在摊位中间，四周是水果摊”（第一次做必填，最多 300 字）"),
         "items": {"type": "array", "description": "要放进场景的东西（和 word_ids 二选一或一起用）：[{hanzi, english, find（画面里它长什么样，如“一筐红苹果”）, sentences（点开时听的句子，最多 4 句）}]。"
                                                     "圆点只能放看得见的：人、物、一个动作场面；形容词、单个动词画不出来，放进 sentences 或活动里",
                   "items": {"type": "object", "properties": {"hanzi": {"type": "string"}, "english": {"type": "string"}, "find": {"type": "string"},
                                                              "sentences": {"type": "array", "items": {"type": "string"}}}}},
         "word_ids": {"type": "array", "items": {"type": "string"}, "description": "从本课词表里选的词的编号"},
         "style": {"type": "string", "enum": ["二次元", "三次元"],
                   "description": "画风两种模式：二次元（卡通插画，默认）；三次元（写实，像真实拍的 360 度照片）"},
         "title": _s("标题（默认用课名）"),
         "positions": {"type": "array", "description": "直接给位置：[{hanzi, x, y}]，x 从左到右、y 从上到下，0—100",
                       "items": {"type": "object", "properties": {"hanzi": {"type": "string"}, "x": {"type": "number"}, "y": {"type": "number"}}}},
         "regenerate": {"type": "boolean", "description": "接着改时重画一张场景图（默认沿用原来的图）"},
         "activities": {"type": "array", "description": "课件的步骤（1—8 步，按顺序）。每步 {type, title（≤10 字，可不写）, …}："
                        "observe｜explore（不用别的）；dialogue {at: 点哪个圆点开始, lines: [{who, text}]（2—12 句）, student: 学生演谁}；"
                        "quiz {questions: [{at（可不写）, ask, options（2—4 个）, answer（和某个选项一样）, explain}]（1—10 题）}；"
                        "order {sentences: [句子]（1—6 句，每句切成 3—10 块）}；fill {items: [{text: 带一个“（）”的句子, answer, choices（2—5 个）}]}；"
                        "shopping {list: [{at: 圆点, qty, measure: 量词, price: 每个量词多少钱}]（1—6 项）, unit（默认“块”）, budget, ask_total（默认 true）}；"
                        "challenge {count（1—10）}",
                        "items": {"type": "object"}},
         "settings": {"type": "object", "description": "{show_pinyin（默认 true）, show_english（true）, big_text（投影大字，false）, timer（计时，false）, guide（镜头自动转到要点的圆点，true）, effects（纵深晃动、飘云、光点，true；老电脑卡就关）}"},
         "base_id": _s("接着改课包里的哪一份（lesson_get 里成品的 id）：这里写了的项盖上去，没写的照原来的；出来是这一份的新一版")},
         "required": []}},
    {"name": "radical_cards_make",
     "description": "做一份部首卡 PDF（和网页小工具里的“部首卡”是同一个程序）：每个字一张，大字上的部首一个颜色、其余黑色，"
                    "旁边拆开画（你 = 亻 + 尔，都画在字里原来的位置），留一条横线写部首名称，下面写拼音和出自哪个词。"
                    "独体字（人、口、山……）标“独体字”，不拆；笔顺数据里没标部首、又不是确认过的独体字的（哥、就……）只画大字、"
                    "不拆、不写“独体字”。哪几笔是部首按笔顺数据，部首的名字数据里没有。"
                    "字从本课词表选（word_ids，拆成单字）或者直接写（text），exclude 写这次不做的字。排完读回核对。"
                    "同样的标题再做一次是这一份的新一版。返回文件路径，再用 present 交给学生。",
     "inputSchema": {"type": "object", "properties": {
         "word_ids": _arr("从本课词表选词：写编号，会拆成单字"),
         "text": _s("直接写要做卡的字"),
         "exclude": _s("这次不做的字"),
         "per_page": {"type": "integer", "enum": [6, 4], "description": "一页几张（6 或 4，默认 6）"},
         "title": _s("标题（可不填，默认用这节课的名字）"),
         "base_id": _s("接着改课包里的哪一份部首卡（lesson_get 里成品的 id）：从它最新一版的做法出发，这里写了的项盖上去，"
                       "没写的照原来的；出来是这一份的新一版")}}},
    {"name": "material_refresh",
     "description": "某份成品用的还是改之前的词（lesson_get 的 affected 里列着）：照它最新一版当初的做法、用现在的词表重做一版，旧版留着。",
     "inputSchema": {"type": "object", "properties": {"id": _s("成品的 id（lesson_get 里看）")}, "required": ["id"]}},
])

REV = {"type": "integer", "description": "从 chain_state 取得的当前修订号"}
TOOLS.extend([
    {"name": "artifact_start", "description": "按当前有效决定提交教案、游戏、图片或音频成果任务；PPT 必须走大纲审阅工具，返回 job_id。",
     "inputSchema": {"type": "object", "properties": {
         "kind": {"type": "string", "enum": ["lesson_plan", "game", "image", "audio"]},
         "payload": {"type": "object", "description": "标题、目标、内容和 decision_ids"},
         "expected_revision": REV},
         "required": ["kind", "payload", "expected_revision"]}},
    {"name": "artifact_build", "description": "完成本地可编辑教案或游戏；PPT 必须走大纲审阅工具，旧输入结果会自动废弃。",
     "inputSchema": {"type": "object", "properties": {
         "job_id": _s("后台成果任务编号"), "expected_revision": REV},
         "required": ["job_id", "expected_revision"]}},
    {"name": "artifact_cancel", "description": "取消还未完成的后台成果任务。",
     "inputSchema": {"type": "object", "properties": {
         "job_id": _s("后台成果任务编号"), "expected_revision": REV},
         "required": ["job_id", "expected_revision"]}},
    {"name": "lesson_plan_get", "description": "读取本任务十五栏目教案的版本目录；指定最多三个 section_keys 才读取对应栏目正文，不改变作品。",
     "inputSchema": {"type": "object", "properties": {
         "artifact_id": _s("要读的历史教案成果编号；省略则读最新版"),
         "section_keys": _arr("要读的栏目键，一次最多三个；省略则只返回目录")}}},
    {"name": "lesson_plan_save", "description": "按栏目局部修改十五栏目教案，生成新版本 Word；未点名栏目保持原文。恢复历史版本时 mode=restore，不能同时改栏目。",
     "inputSchema": {"type": "object", "properties": {
         "base_artifact_id": _s("本轮编辑的当前教案编号；首次新建可省略"),
         "mode": {"type": "string", "enum": ["edit", "restore"]},
         "title": _s("教案标题；恢复历史版时省略"),
         "sections": {"type": "object", "description": "只填写要修改的栏目键和完整新正文"},
         "decision_ids": _arr("关联的当前有效决定编号；省略则沿用上一版"),
         "expected_revision": REV}, "required": ["expected_revision"]}},
    {"name": "ppt_get", "description": "读取本任务 PPT 大纲状态和版本目录；可指定最多三个页码读取已保存课件正文。",
     "inputSchema": {"type": "object", "properties": {
         "artifact_id": _s("要读的历史课件编号；省略则读最新版"),
         "page_numbers": {"type": "array", "items": {"type": "integer"}, "description": "要读的课件页码，最多三个；省略只返回目录"},
         "outline_page_numbers": {"type": "array", "items": {"type": "integer"}, "description": "要读的当前大纲页码，最多三个；省略只返回目录"}}}},
    {"name": "ppt_outline_save", "description": "保存待教师审阅的课件大纲；必须给每页页型、标题、目标、要点和教师备注。只保存草稿，不代表教师确认。",
     "inputSchema": {"type": "object", "properties": {
         "base_outline_id": _s("当前大纲编号；首次新建可省略"),
         "base_artifact_id": _s("当前课件成果编号；已有课件时必须填写以防覆盖"),
         "title": _s("课件标题"),
         "theme_id": {"type": "string", "enum": list(THEMES)},
         "slides": {"type": "array", "items": {"type": "object", "properties": {
             "page_type": {"type": "string", "enum": list(PAGE_TYPES)},
             "title": _s("本页标题"), "objective": _s("本页目标"),
             "bullets": _arr("本页文字要点"), "teacher_note": _s("给教师的操作备注")},
             "required": ["page_type", "title"]}},
         "expected_revision": REV}, "required": ["title", "slides", "expected_revision"]}},
    {"name": "ppt_deck_save", "description": "仅在教师已于页面确认大纲后生成可编辑 PPTX；或精确修改当前版本的指定页，旧版保留。不能代教师确认大纲。",
     "inputSchema": {"type": "object", "properties": {
         "mode": {"type": "string", "enum": ["generate", "edit", "restore"]},
         "outline_id": _s("生成时使用的已确认大纲编号"),
         "sha256": _s("大纲哈希"),
         "base_artifact_id": _s("编辑当前版或恢复历史版时的成果编号"),
         "slides": {"type": "object", "description": "仅修改时给出页码到该页字段的补丁"},
         "decision_ids": _arr("关联的当前有效决定编号"),
         "expected_revision": REV}, "required": ["mode", "expected_revision"]}},
])

TOOLS.extend([
    {"name": "chain_state", "description": "读取本任务当前有效决定、待答问题和成果状态。",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "chain_profile_update", "description": "修改学情或目标并标记受影响决定和成果。",
     "inputSchema": {"type": "object", "properties": {
         "patch": {"type": "object"}, "expected_revision": REV},
         "required": ["patch", "expected_revision"]}},
    {"name": "chain_decide", "description": "在准确节点和问题下保存当前地图选项决定。",
     "inputSchema": {"type": "object", "properties": {
         "node": _s("节点编号"), "q": _s("问题编号"), "label": _s("地图选项原名"),
         "reason": _s("结合当前情境的理由"), "depends": _arr("依赖哪些学情字段"),
         "cite": _arr("本任务已读取的证据 hit_id"), "expected_revision": REV},
         "required": ["node", "q", "label", "reason", "depends", "expected_revision"]}},
    {"name": "chain_backtrack", "description": "把有效决定按原有台阶退到最近上层，保留已知限制。",
     "inputSchema": {"type": "object", "properties": {
         "decision_id": _s("要回退的决定编号"), "reason": _s("不适合的具体原因"),
         "expected_revision": REV},
         "required": ["decision_id", "reason", "expected_revision"]}},
    {"name": "chain_propose", "description": "记录地图以外的临时替代，标为待复核，不写回地图。",
     "inputSchema": {"type": "object", "properties": {
         "node": _s("节点编号"), "q": _s("问题编号"), "label": _s("临时做法名称"),
         "reason": _s("为什么在这一层提出替代"), "cite": _arr("已读取的证据 hit_id"),
         "expected_revision": REV},
         "required": ["node", "q", "label", "reason", "expected_revision"]}},
    {"name": "chain_confirm_proposal", "description": "复核临时做法仍满足已知硬约束后将其纳入有效方案。",
     "inputSchema": {"type": "object", "properties": {
         "decision_id": _s("临时决定编号"), "reason": _s("适用边界和理由"),
         "expected_revision": REV},
         "required": ["decision_id", "reason", "expected_revision"]}},
    {"name": "chain_answer", "description": "把教师的真实回答回灌到已挂起问题，相关决定进入复核。",
     "inputSchema": {"type": "object", "properties": {
         "question_id": _s("挂起问题编号；原话由可信宿主收件箱读取"),
         "expected_revision": REV},
         "required": ["question_id", "expected_revision"]}},
    {"name": "chain_veto", "description": "教师否决一个决定，后续不得再选同一问题下的同名方案。",
     "inputSchema": {"type": "object", "properties": {
         "decision_id": _s("被否决的决定编号；原话由可信宿主收件箱读取"),
         "expected_revision": REV},
         "required": ["decision_id", "expected_revision"]}},
])

for tool in TOOLS:
    if tool["name"] == "chain_ask":
        tool["inputSchema"]["properties"].update({
            "affects": _arr("挂起的有效决定编号"), "expected_revision": REV})
        tool["inputSchema"]["required"].append("expected_revision")
    if tool["name"] == "chain_revise":
        tool["inputSchema"]["properties"].update({
            "patch": {"type": "object", "description": "实际变动的学情字段"},
            "expected_revision": REV})

# 这几步会在返回末尾附一段卡片数据，给网页上的思维链卡片插件画卡片用
# （beike-dsh/dsh-plugins/chain-cards）。模型也看得到，但不需要理会。
CARD_TOOLS = {"chain_note", "chain_wonder", "chain_lookup", "chain_weigh", "chain_settle",
              "chain_rule_out", "chain_revise", "chain_flag", "kb_search"}
for tool in TOOLS:
    if tool["name"] in CARD_TOOLS:
        tool["inputSchema"]["properties"]["section"] = _s(
            "这一步关于教案哪一节（可选，如“五、教学目标”）")
        topic = tool["inputSchema"]["properties"].get("topic")
        if topic:
            topic["description"] += f"。一句话，{TOPIC_MAX} 字以内：学生默认只看到这一句，细节写进 finding"
    if tool["name"] in ("chain_settle", "chain_revise"):
        tool["inputSchema"]["properties"]["by_student"] = {
            "type": "boolean",
            "description": "（可选）这一步是学生拍板的就设 true，卡片上会标成“你决定”"}

for tool in TOOLS:
    tool["inputSchema"]["properties"]["task_id"] = _s("这节课的编号（系统提示里写着）")
    tool["inputSchema"].setdefault("required", []).append("task_id")


def _toolset() -> set[str] | None:
    return TOOLSETS.get(os.environ.get("BEIKE_TOOLSET", ""))


def visible_tools() -> list[dict]:
    allowed = _toolset()
    if allowed is None:
        return TOOLS
    shown = []
    for tool in TOOLS:
        if tool["name"] not in allowed:
            continue
        tool = json.loads(json.dumps(tool))
        if tool["name"] == "chain_revise":
            # 学情改动走任务运行时，只在本地教师工作台里用
            for key in ("patch", "expected_revision"):
                tool["inputSchema"]["properties"].pop(key, None)
        shown.append(tool)
    return shown


def instructions() -> str:
    toolset = os.environ.get("BEIKE_TOOLSET", "")
    if toolset == "lookup":
        return LOOKUP_INSTRUCTIONS
    if toolset == "ppt":
        return "查书工具（kb_ 开头）只用来查书和查等级标准，查不到就如实说没查到，不要编出处。\n" + PPT_INSTRUCTIONS
    if toolset == "simple":
        return SIMPLE_INSTRUCTIONS
    if toolset == "game":
        return GAME_INSTRUCTIONS
    if toolset == "voice":
        return VOICE_INSTRUCTIONS
    if toolset == "pdf":
        return PDF_INSTRUCTIONS
    return INSTRUCTIONS + (ASK_DIRECT + "\n" + LESSON_PACK if toolset == "chain" else ASK_RUNTIME)


VALID_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
# 这一次调用是哪一节课：(编号, 任务文件夹)。call_tool 核对过 task_id 再设，工具里一律从这里取，不读启动时的环境变量
_LESSON: contextvars.ContextVar[tuple[str, Path | None]] = contextvars.ContextVar("beike_lesson", default=("", None))


def _task_id() -> str:
    return _LESSON.get()[0]


def _task_folder() -> Path | None:
    return _LESSON.get()[1]


def _which_lesson(owner: str, asked) -> tuple[str, Path | None]:
    """task_id 指的是哪一节课。
    每课一个课包（设了 BEIKE_TASKS_DIR，网页版）：这位老师建过的哪一节都认——网页服务端在工具执行前
    （dsh-plugins/beike-lessons）已经核对过它就是这个对话所在的那节课，这里再核对一遍它确实是这位老师的课。
    没设时（本地教师工作台、老配置）只认启动时绑定的那一个任务。"""
    tasks = os.environ.get("BEIKE_TASKS_DIR", "")
    if tasks:
        if not isinstance(asked, str) or not VALID_ID.fullmatch(asked):
            raise C.ChainError("task_id 要填这节课的编号（系统提示里写着）。")
        folder = (Path(tasks) / owner / asked).resolve()
        if not folder.is_dir():
            raise C.ChainError(f"没有编号是“{asked}”的课。task_id 要填系统提示里写的这节课的编号。")
        return asked, folder
    bound = os.environ.get("BEIKE_TASK_ID", "")
    if not VALID_ID.fullmatch(bound):
        raise C.ChainError("服务端尚未绑定教师与任务，请检查启动配置。")
    if asked != bound:
        raise C.ChainError("当前工具只允许读写已绑定的备课任务。")
    folder = os.environ.get("BEIKE_TASK_DIR", "")
    return bound, Path(folder) if folder else None


def call_tool(name: str, a: dict) -> str:
    allowed = _toolset()
    if allowed is not None and name not in allowed:
        raise C.ChainError("这个工具不在当前工作区。")
    if allowed is not None and name == "chain_revise":
        a = {k: v for k, v in a.items() if k not in ("patch", "expected_revision")}
    owner = os.environ.get("BEIKE_OWNER_ID", "")
    if not VALID_ID.fullmatch(owner):
        raise C.ChainError("服务端尚未绑定教师与任务，请检查启动配置。")
    task, folder = _which_lesson(owner, a.get("task_id"))
    root = Path(os.environ.get("BEIKE_TASK_ROOT", str(C.RUNTIME / "tasks"))).resolve()
    token = _LESSON.set((task, folder))
    try:
        with C.task_scope(root / owner / task):
            return _call_tool(name, a)
    finally:
        _LESSON.reset(token)


def _lesson_word() -> str:
    """教案 → Word。只认这节课的任务文件夹，不接受模型给的路径。"""
    folder = _task_folder()
    if not folder:
        raise C.ChainError("服务端没有绑定任务文件夹，请检查启动配置。")
    source = Path(folder) / "教案" / "教案.md"
    if not source.is_file():
        raise C.ChainError("还没有教案：任务文件夹里没有 教案/教案.md，先把教案写好再做 Word。")
    import lesson_docx   # 用到时才加载 python-docx
    target = lesson_docx.convert(source)
    rel = str(target.relative_to(folder))
    _record_plan(source.read_text(encoding="utf-8"), rel)
    return json.dumps({"path": rel, "name": target.name}, ensure_ascii=False)


def _record_plan(text: str, rel_path: str) -> None:
    """教案做成了 Word：用到了词表里哪些词记进课包。词表后来改了这些词，课包的 affected 里列出教案。"""
    import lesson_store
    lesson = lesson_store.Lesson(C.current_task_dir() / "lesson")
    used = [w["id"] for w in lesson.words() if w["hanzi"] and w["hanzi"] in text]
    lesson.record("教案:教案", "教案", "教案", [rel_path], used, {"source": "教案/教案.md"})


def _ppt_tool(name: str, a: dict) -> str:
    """课件工具：状态在这节课运行目录的 ppt/ 下，成品放这节课任务文件夹的 PPT/ 里（不接受模型给的路径）。"""
    import ppt_tools   # 用到时才加载 pptkit（版式、配图配音、导出）
    ppt_tools.apply_media_profile()   # 配图、朗读的设置和网页按钮共用一处
    ws = ppt_tools.Workspace(C.current_task_dir() / "ppt", _task_folder(), _task_id())
    if name == "ppt_catalog":
        out = ppt_tools.catalog()
    elif name == "ppt_outline":
        out = ppt_tools.save_outline(ws, a)
    elif name == "ppt_page":
        out = ppt_tools.make_page(ws, a)
    elif name == "ppt_export":
        out = ppt_tools.export_deck(ws)
    else:
        out = ppt_tools.status(ws)
    return json.dumps(out, ensure_ascii=False)


def _simple_tool(name: str, a: dict) -> str:
    """简单任务的小工具：素材放进这节课的任务文件夹（不接受模型给的路径）。"""
    import simple_tools   # 用到时才加载（生图、配音、拼音）
    folder = _task_folder()
    try:
        if name == "media_image":
            out = simple_tools.make_image(folder, a.get("description", ""),
                                          a.get("style") or "照片", a.get("ratio") or "16:9")
        elif name == "media_voice":
            out = simple_tools.make_voice(folder, a.get("text", ""), a.get("reading_style") or "", sentences=a.get("sentences"))
        else:   # 注拼音另起进程（程序注音一加载就是 47 MB，见 _toolbox_in_child）
            import lesson_store
            out = _toolbox_in_child("pinyin", {"text": a.get("text", "")}, lesson_store.Lesson(C.current_task_dir() / "lesson"), folder)
    except ValueError as exc:   # SimpleToolError、另起进程退回的说明都是 ValueError
        raise C.ChainError(str(exc)) from exc
    return json.dumps(out, ensure_ascii=False)


LESSON_TOOLS = ("lesson_get", "lesson_edit", "print_cards", "exercise_make", "copybook_make", "uno_make", "radical_cards_make",
                "game_cards_make", "vr_scene_make", "material_refresh")


def _lesson_for_model(lesson) -> dict:
    """课包给模型看的样子：词表只留用得着的项，成品附上当初怎么做的（接着改、重做都照它）。"""
    keep = ("id", "hanzi", "pinyin", "pinyin_source", "levels", "english", "picture", "notes")
    made = {k: {p: v for p, v in m["versions"][-1]["params"].items() if p != "word_text"} for k, m in lesson.materials().items()}
    view = lesson.summary()
    return {
        "title": view["title"],
        "words": [{k: w.get(k) for k in keep} for w in view["words"]],
        "sources": [{"id": x["id"], "title": x["title"], "text": x["text"][:1500]} for x in view["sources"]],
        "materials": [{**m, "params": made.get(m["id"], {})} for m in view["materials"]],
        "affected": view["affected"],
    }


# 做成品（排 PDF、画 VR、按新词表重做）另起一个进程跑完就退。常驻的一份 chain_mcp
# 做一次词卡 PDF 就从 30 MB 涨到 260 MB（字体、PDF 读回核对），字帖、VR 再各涨六七十 MB，Python 不还给系统，
# 一直占到这个人闲置被停——同时在用的人数就是被它卡住的。网页“小工具”本来就是这样一次一个进程（beike-toolbox）。
# 改词表、注拼音也一样：程序注音（pypinyin）一加载就是 47 MB、《等级标准》词表 19 MB，所以课包的改动都另起进程，
# 常驻的这一份只读课包（lesson_get）


def _toolbox_in_child(action: str, args: dict, lesson, folder: Path | None) -> dict:
    """这节课（课包、任务文件夹）原样交给 toolbox_cli.py 的命令行，结果读回来；出错照原话退回。"""
    import subprocess
    import lesson_store
    runtime = lesson.dir.parent            # <运行目录>/<老师>/<课>/lesson 的上一层
    env = {k: v for k, v in os.environ.items() if k != "BEIKE_LESSON_TITLE"}   # 启动时那节课的名字不该改到这节课上
    env |= {"BEIKE_TASK_ROOT": str(runtime.parent.parent), "BEIKE_OWNER_ID": runtime.parent.name,
            "BEIKE_TASK_ID": runtime.name, "BEIKE_TASK_DIR": str(folder or ""), "BEIKE_TOOLBOX_NO_PICTURES": "1"}
    script = Path(__file__).resolve().parent / "toolbox_cli.py"
    try:
        done = subprocess.run([sys.executable, str(script), action], input=json.dumps(args, ensure_ascii=False),
                              capture_output=True, text=True, env=env, timeout=900)
    except subprocess.TimeoutExpired:
        raise lesson_store.LessonError("做了 15 分钟还没做完，先停了；换少一点的内容再试。") from None
    try:
        out = json.loads(done.stdout)
    except ValueError:
        raise RuntimeError(f"toolbox_cli {action} 没有正常结束：{done.stderr[-400:]}") from None
    if not out.pop("ok", False):
        raise lesson_store.LessonError(out.get("error") or "没做成。")
    return out


def _lesson_tool(name: str, a: dict) -> str:
    """这节课的课包和成品（词卡、练习）：背后就是网页“小工具”用的同一个程序（toolbox_cli.run）。
    课包在这节课运行目录的 lesson/ 下，PDF 放进这节课任务文件夹的“素材”里（不接受模型给的路径）。"""
    import lesson_store
    lesson = lesson_store.Lesson(C.current_task_dir() / "lesson")
    a = {k: v for k, v in a.items() if k != "task_id"}

    def run(action: str, args: dict) -> dict:
        return _toolbox_in_child(action, args, lesson, _task_folder())

    try:
        if name == "lesson_get":
            out = _lesson_for_model(lesson)
        elif name == "lesson_edit":
            if not any(a.get(k) for k in ("title", "add", "update", "remove")):
                raise lesson_store.LessonError("要说明改什么：title 起名字、add 加词、update 改词、remove 删词。")
            done = []
            if a.get("title"):
                run("title", {"title": a["title"]})
                done.append(f"这节课叫“{lesson.title()}”")
            if a.get("add"):
                added = run("words_add", {"items": a["add"]})
                done.append(f"加了 {len(added['added'])} 个词" + (f"（{len(added['existed'])} 个本来就在）" if added["existed"] else ""))
            hanzi_of = lambda wid: next((w["hanzi"] for w in lesson.words() if w["id"] == wid), "")
            names = {"hanzi": "汉字", "pinyin": "拼音", "english": "英文", "picture": "插图"}
            for item in a.get("update") or []:
                hanzi = str(item.get("hanzi") or "")
                wid = item.get("id") or lesson.ids_for([hanzi]).get(hanzi, "")   # 只写了汉字也认
                if not wid:
                    raise lesson_store.LessonError(f"词表里没有“{hanzi}”，要先加进来。" if hanzi else "要写明改哪个词（编号或汉字）。")
                before = hanzi_of(wid)
                fields = {k: v for k, v in item.items() if k in ("hanzi", "pinyin", "english", "picture") and v not in (None, "")}
                changed = run("word_update", {"id": wid, "fields": fields})
                after = hanzi_of(wid)
                done.append(f"“{before if before == after else before + ' → ' + after}”："
                            + ("、".join(names[c] for c in changed["changed"]) + "改了" if changed["changed"]
                               else "读音确认了" if changed["confirmed"] else "没变"))
            for wid in a.get("remove") or []:
                wid = str(wid)
                if wid not in {w["id"] for w in lesson.words()}:   # 写的是汉字也认
                    wid = lesson.ids_for([wid]).get(wid, wid)
                gone = hanzi_of(wid)
                run("word_remove", {"id": wid})
                done.append(f"删了“{gone}”")
            out = {"done": done, **_lesson_for_model(lesson)}
        elif name == "print_cards":
            out = run("cards", a)
        elif name == "exercise_make":
            out = run("exercise", a)
        elif name == "copybook_make":
            out = run("copybook", a)
        elif name == "uno_make":
            out = run("uno", a)
        elif name == "radical_cards_make":
            out = run("radical", a)
        elif name == "game_cards_make":
            out = run("game_cards", a)
        elif name == "vr_scene_make":
            out = run("vr_scene", a)
        else:
            out = run("refresh", {"id": a.get("id", "")})
    except ValueError as exc:
        raise C.ChainError(str(exc)) from exc
    for key in ("pdf_abs", "html_abs", "student_abs", "teacher_abs", "preview", "previews"):
        out.pop(key, None)
    return json.dumps(out, ensure_ascii=False)


READ_BUDGET = 8000   # 按页读一次最多给这么多字，免得被 dsh 截掉中间
_DECISION_PAGES = None


def _attach_book_pages(parsed: dict, node: str, q: str | None, limit: int = 8000) -> None:
    """地图挂书页（《知识库建设方案》第十七节）：打开某个问题时附上它的原话出自哪些书页，
    只打开节点时附上这一节点最常翻的书。这里只指路（书、页、段编号），原话要用 kb_read 读了才算读过。
    返回总长有上限，放不下时少列几处，一处也放不下就不附。"""
    global _DECISION_PAGES
    if KB.library() is None:
        return
    if _DECISION_PAGES is None:
        from kb_decision_pages import load
        root = Path(os.environ.get("BEIKE_KB_ROOT") or Path(__file__).resolve().parents[1] / "data/kb")
        _DECISION_PAGES = load(root / "derived" / "decision_pages.jsonl")
    if q:
        rows = _DECISION_PAGES.get(q, [])
        for count in range(min(len(rows), 6), 0, -1):
            parsed["可翻的书页"] = [{"书": r["book"], "标签": r["label"], "页": r["printed_pages"] or "整份",
                                  "段": r["hit_ids"][:2]} for r in rows[:count]]
            if len(rows) > count:
                parsed["可翻的书页还有"] = len(rows) - count
            if len(json.dumps(parsed, ensure_ascii=False, separators=(",", ":"))) <= limit:
                return
            parsed.pop("可翻的书页还有", None)
        parsed.pop("可翻的书页", None)
        return
    books = Counter()
    for rows in _DECISION_PAGES.values():
        for r in rows:
            if r["node"] == node:
                books[r["book_id"]] += 1
    if books:   # 按书计数，标签用整本书的（案例书各板块标签不同，挂页行上的是那一段的）
        lib = KB.library().library
        shelf = {b["book_id"]: b for b in lib.books()}
        parsed["常翻的书"] = [{"书": shelf[b]["title"], "标签": shelf[b]["label"], "挂在几处": n}
                           for b, n in books.most_common(5) if b in shelf]


def _library_tool(name: str, a: dict) -> str:
    """书架、目录、按页读。原话一律从书库取，读到的段登记进读取记录，引用时才能回指。"""
    store = KB.library()
    if store is None:
        raise C.ChainError("书库还没装上，暂时只能用 kb_search 查地图引文。")
    lib = store.library

    def find(ref: str) -> dict:
        book = lib.book(ref or "")
        if not book:
            raise C.ChainError(f"书库里没找到“{ref}”。用 kb_books 看看书架上的书名。")
        return book

    if name == "kb_books":
        kind, keyword = a.get("kind") or "", a.get("keyword") or ""
        books = [b for b in lib.books() if kind in (b["class_label"] or "")
                 and (not keyword or keyword in b["title"] or keyword in (b["series"] or ""))]
        if not books:
            return "书架上没有符合条件的书。不填 kind 和 keyword 可以看全部。"
        lines, lessons = [f"书架上有 {len(books)} 份（身份标签说明这本书是什么性质）："], {}
        for klass in dict.fromkeys(b["class_label"] for b in books):
            lines.append(f"\n{klass}")
            for b in (x for x in books if x["class_label"] == klass):
                if b["lesson_book"]:   # 分课的配套教案合成一行
                    lessons.setdefault((klass, b["lesson_book"], b["label"]), []).append(b["lesson_no"])
                    continue
                lines.append(f"  《{b['title']}》{b['label'] or ''} " + (b.get("excerpt") or f"{b['pages']} 页"))
            for (k, series, label), nos in lessons.items():
                if k == klass:
                    parent = lib.book(series)
                    lines.append(f"  《{parent['title'] if parent else series}》配套教案：第 {min(nos)}—{max(nos)} 课，"
                                 f"每课一份，共 {len(nos)} 份 {label or ''}（kb_lesson 读某课时会一并列出）")
        return "\n".join(lines)

    if name == "kb_toc":
        book = find(a.get("book"))
        nodes = lib.toc(book["book_id"], depth=9, lesson_no=a.get("lesson_no"))
        if nodes and a.get("lesson_no") is None:
            # 从这本书最上面一级看起（有的书没有一级标题）；那一级不到 5 条就多看一级，和目录摘要同一个规则
            top = min(n["level"] for n in nodes)
            depth = a.get("depth") or (1 if sum(n["level"] == top for n in nodes) >= 5 else 2)
            nodes = [n for n in nodes if n["level"] < top + min(max(depth, 1), 3)]
        if not nodes:
            return f"《{book['title']}》没有整理出目录。可以直接用 kb_read 按页读，或用 kb_search 在这本书里搜。"
        page, size = max(a.get("page") or 1, 1), 60
        shown = nodes[(page - 1) * size:page * size]
        base = min(n["level"] for n in nodes)   # 缩进从这本书最上面一级算起
        lines = [f"《{book['title']}》{book['label'] or ''} 目录（共 {len(nodes)} 条，第 {page} 页）："]
        if book.get("excerpt"):
            lines.append(f"（{book['excerpt']}）")
        for n in shown:
            span = (f"书 {n['printed_start']}—{n['printed_end']} 页" if n["printed_start"] and n["printed_end"]
                    and n["printed_end"] != n["printed_start"] else
                    f"书 {n['printed_start']} 页" if n["printed_start"] else f"PDF 第 {n['pdf_start']} 页")
            lines.append(f"{'  ' * (n['level'] - base)}{n['title']}（{span}）")
            extra = n["extra"]
            if extra.get("vocabulary"):
                lines.append(f"{'  ' * (n['level'] - base + 1)}生词：{'、'.join(extra['vocabulary'][:20])}"
                             + ("……" if len(extra["vocabulary"]) > 20 else ""))
            if extra.get("grammar"):
                lines.append(f"{'  ' * (n['level'] - base + 1)}注释：{'；'.join(g[:24] for g in extra['grammar'][:6])}")
            if n.get("summary"):
                lines.append(f"{'  ' * (n['level'] - base + 1)}摘要（模型所写）：{n['summary']}")
        if page * size < len(nodes):
            lines.append(f"……还有，page 填 {page + 1} 看下一页。")
        return "\n".join(lines)

    # kb_read
    if a.get("hit_id"):
        row = lib.get(a["hit_id"])
        if not row:
            raise C.ChainError("书库里没有这个 hit_id。")
        step = {"next": 1, "prev": -1}.get(a.get("direction"), 0)
        book = next(b for b in lib.books() if b["book_id"] == row["book_id"])
        rows = lib.page(row["book_id"], pdf_page=row["pdf_page"] + step)
    else:
        book = find(a.get("book"))
        if not a.get("page"):
            raise C.ChainError("给出书上印的页码（page），或者给 hit_id 从那一段翻页。")
        rows = lib.page(book["book_id"], printed_page=a["page"], span=a.get("pages") or 1)
    if not rows:
        return "这一页没有正文（可能是图、空白页，或书上这页没印页码）。换一页，或先用 kb_toc 看目录。"
    lines = [f"《{book['title']}》{book['label'] or ''}（{book.get('verification') or '原件页图未逐页核验'}）"]
    used, shown, current = 0, [], None
    for r in rows:
        if used > READ_BUDGET:
            lines.append("……这几页还有后续，少读几页或翻到下一页再读。")
            break
        if r["pdf_page"] != current:
            current = r["pdf_page"]
            lines.append(f"\n—— 书 {r['printed_page']} 页 ——" if r["printed_page"] else f"\n—— PDF 第 {current} 页 ——")
        head = f"（{r['heading']}）" if r["heading"] else ""
        own = r["label"] if r["label"] and r["label"] != book["label"] else ""   # 这一段所在板块的身份标签
        lines.append(f"[{r['hit_id']}]{head}{own}\n{r['quote']}")
        used += len(r["quote"])
        shown.append(r)
    C.record_read("kb_read", [r["hit_id"] for r in shown], {r["hit_id"]: r["source_revision"] for r in shown})
    return "\n".join(lines)


class ToolContent(list):
    """工具结果不止一段文字（看 PDF 要带图片）：直接是 MCP 的 content 列表，main 原样回给 dsh。"""


def _pdf_view(a: dict) -> ToolContent:
    """看 PDF：一段 JSON（几页、每页给文字还是图片、文字页的字）＋图片页的图。界面卡片只读文字那段。"""
    import base64
    import pdf_view
    folder = _task_folder()
    places = pdf_view.roots(folder, os.environ.get("BEIKE_DSH_HOME", ""))
    path = pdf_view.find_pdf(a.get("file"), places, folder)
    summary, images = pdf_view.look(path, a.get("pages"), a.get("as") or "自动")
    content = [{"type": "text", "text": json.dumps(summary, ensure_ascii=False)}]
    content += [{"type": "image", "data": base64.b64encode(jpeg).decode("ascii"), "mimeType": "image/jpeg"} for _, jpeg in images]
    return ToolContent(content)


def _call_tool(name: str, a: dict) -> str:
    if name == "lesson_word":
        return _lesson_word()
    if name == "pdf_view":
        return _pdf_view(a)
    if name.startswith("ppt_") and name in TOOLSETS["ppt"]:
        return _ppt_tool(name, a)
    if name in ("media_image", "media_voice", "pinyin"):
        return _simple_tool(name, a)
    if name in LESSON_TOOLS:
        return _lesson_tool(name, a)
    if name in {"chain_state", "chain_profile_update", "chain_decide",
                "chain_backtrack", "chain_propose", "chain_confirm_proposal",
                "chain_answer", "chain_veto",
                "chain_ask", "artifact_start", "artifact_build", "artifact_cancel",
                "lesson_plan_get", "lesson_plan_save", "ppt_get", "ppt_outline_save", "ppt_deck_save"} \
            or (name == "chain_revise" and a.get("patch")):
        runtime = TaskRuntime(C.current_task_dir())
        if name == "chain_state":
            return json.dumps(runtime.snapshot(), ensure_ascii=False)
        if name == "lesson_plan_get":
            result = lesson_versions(runtime, a.get("artifact_id"))
            keys = a.get("section_keys")
            if keys is not None:
                if not isinstance(keys, list) or not keys or len(keys) > 3 or any(key not in SECTION_KEYS for key in keys):
                    raise C.ChainError("请求的教案栏目键无效")
            if result["selected"]:
                result["selected"]["sections"] = {key: result["selected"]["sections"][key] for key in keys or []}
            return json.dumps(result, ensure_ascii=False)
        if name == "ppt_get":
            result = ppt_versions(runtime, a.get("artifact_id"))
            numbers = a.get("page_numbers")
            if numbers is not None and (not isinstance(numbers, list) or len(numbers) > 3 or
                                        any(type(number) is not int or number < 1 for number in numbers)):
                raise C.ChainError("一次最多读取三个有效页码")
            outline_numbers = a.get("outline_page_numbers")
            if outline_numbers is not None and (not isinstance(outline_numbers, list) or len(outline_numbers) > 3 or
                                                any(type(number) is not int or number < 1 for number in outline_numbers)):
                raise C.ChainError("一次最多读取三个有效大纲页码")
            if result["selected"] and result["selected"]["payload"]:
                pages = result["selected"]["payload"]["slides"]
                if numbers and any(number > len(pages) for number in numbers):
                    raise C.ChainError("课件页码超出当前版本")
                result["selected"]["payload"]["slides"] = [pages[number - 1] for number in numbers or []]
            if result["current_outline"]:
                outline_pages = result["current_outline"]["contract"]["slides"]
                if outline_numbers and any(number > len(outline_pages) for number in outline_numbers):
                    raise C.ChainError("大纲页码超出当前版本")
            for outline in result["outlines"]:
                outline["contract"]["slides"] = ([outline["contract"]["slides"][number - 1]
                    for number in outline_numbers] if outline_numbers and outline is result["current_outline"] else [])
            return json.dumps(result, ensure_ascii=False)
        rev = a["expected_revision"]
        if name == "lesson_plan_save":
            result = save_lesson(runtime, a, rev)
        elif name == "ppt_outline_save":
            result = save_outline(runtime, a, rev)
        elif name == "ppt_deck_save":
            result = save_deck(runtime, a, rev)
        elif name in {"chain_profile_update", "chain_revise"}:
            result = runtime.update_profile(a["patch"], rev)
        elif name == "chain_decide":
            evidence = _read_evidence(a.get("cite") or [])
            result = runtime.decide(a["node"], a["q"], a["label"], a["reason"],
                                    a.get("depends") or [], evidence, rev)
        elif name == "chain_backtrack":
            result = runtime.backtrack(a["decision_id"], a["reason"], rev)
        elif name == "chain_propose":
            evidence = _read_evidence(a.get("cite") or [])
            result = runtime.propose(a["node"], a["q"], a["label"],
                                     a["reason"], evidence, rev)
        elif name == "chain_confirm_proposal":
            result = runtime.confirm_proposal(a["decision_id"], a["reason"], rev)
        elif name == "chain_ask":
            items = a.get("items") or []
            if not 1 <= len(items) <= 3:
                raise C.ChainError("一次只能向教师提出 1 到 3 个具体问题")
            result = runtime.ask("；".join(items), a.get("affects") or [], rev)
        elif name in {"chain_answer", "chain_veto"}:
            key = a["question_id"] if name == "chain_answer" else a["decision_id"]
            event = _trusted_teacher_event(name, key)
            result = (runtime.answer(key, event["answer"], rev) if name == "chain_answer"
                      else runtime.veto(key, event["said"], rev))
        elif name == "artifact_start":
            if a["kind"] == "ppt":
                raise C.ChainError("课件须先经教师确认大纲，请使用 PPT 专用工具")
            result = runtime.start_job(a["kind"], a["payload"], rev)
        elif name == "artifact_build":
            job = next((row for row in runtime.snapshot()["jobs"] if row["id"] == a["job_id"]), None)
            if job and job["kind"] == "ppt":
                raise C.ChainError("课件须先经教师确认大纲，请使用 PPT 专用工具")
            result = OutputService(runtime).build(a["job_id"], rev)
        elif name == "artifact_cancel":
            result = runtime.cancel_job(a["job_id"], rev)
        return json.dumps(result, ensure_ascii=False)

    if name == "kb_get":
        passage = KB.get(a["hit_id"])
        if passage is None:
            return json.dumps({"found": False, "hit_id": a["hit_id"]}, ensure_ascii=False)
        C.record_read("kb_get", [passage.hit_id], {passage.hit_id: passage.source_revision})
        return json.dumps({"found": True, "passage": passage.cite()}, ensure_ascii=False)

    if name in ("kb_books", "kb_toc", "kb_read"):
        return _library_tool(name, a)

    if name == "kb_lesson":
        page, size = a.get("page") or 1, a.get("page_size") or LESSON_PAGE
        if page < 1 or size < 1 or size > LESSON_PAGE_MAX:
            raise C.ChainError(f"课次分页从 1 开始，每页最多 {LESSON_PAGE_MAX} 条。")
        store = KB.library()
        lesson_ref = re.fullmatch(r"(dc_ec[12])_l0*(\d+)", a["lesson_id"])
        if store and lesson_ref:  # 书库里两册 55 课都在；原来的第 1 课发布件只作旧引用的回查
            lib, book_id, no = store.library, lesson_ref.group(1), int(lesson_ref.group(2))
            rows = lib.lesson(book_id, no)
            result = {"lesson_id": a["lesson_id"], "found": bool(rows), "total": len(rows), "page": page,
                      "has_more": page * size < len(rows)}
            if rows:
                book = lib.book(book_id)
                result["book_pages"] = [min(r["printed_page"] for r in rows if r["printed_page"]),
                                        max(r["printed_page"] for r in rows if r["printed_page"])]
                result["source"] = {"book": book["title"], "author": book["author"], "label": book["label"],
                                    "source_verification": store.verification}
                result["companions"] = [{"book": c["title"], "label": c["label"], "pages": c["pages"]}
                                        for c in lib.companions(book_id, no)]
            shown = rows[(page - 1) * size:page * size]
            C.record_read("kb_lesson", [r["hit_id"] for r in shown],
                          {r["hit_id"]: r["source_revision"] for r in shown})
            result["blocks"] = [{"hit_id": r["hit_id"], "book_page": r["printed_page"], "kind": r["kind"],
                                 "heading": r["heading"], "text": r["quote"]} for r in shown]
            return json.dumps(result, ensure_ascii=False)
        root = Path(os.environ.get("BEIKE_KB_ROOT", str(KB.NESTED.parents[2] / "kb")))
        result = EXACT.lesson(root, a["lesson_id"])
        rows = result.pop("blocks")
        result["total"] = len(rows)
        result["page"] = page
        result["has_more"] = page * size < len(rows)
        shown = rows[(page - 1) * size:page * size]
        C.record_read("kb_lesson", [row["hit_id"] for row in shown],
                      {row["hit_id"]: row["source_revision"] for row in shown})
        # 书名、版次、核验说明每段都一样，提到外面说一次；每段只留引用编号、书页、类型和原文。
        # 不这样做，一页 30 段有一万多字，会被 dsh 截掉中间。
        if shown:
            result["source"] = {key: shown[0].get(key) for key in LESSON_SHARED}
        result["blocks"] = [{key: row[key] for key in LESSON_BLOCK if row.get(key) is not None}
                            for row in shown]
        return json.dumps(result, ensure_ascii=False)

    if name == "kb_level":
        return json.dumps({"matches": EXACT.level(a["term"], a["category"])},
                          ensure_ascii=False)

    if name == "chain_open":
        import io
        import contextlib
        if not re.fullmatch(r"(?:DC(?:10|[1-9])|G[1-9])", a["node"]):
            raise C.ChainError("找不到这个备课节点。")
        ns = type("N", (), {"node": a["node"], "profile": None,
                            "q": a.get("q"), "page": a.get("page") or 1,
                            "page_size": a.get("page_size") or 1,
                            "gate_page": a.get("gate_page") or 1,
                            "gate_page_size": a.get("gate_page_size") or 1,
                            "route_page": a.get("route_page") or 1,
                            "route_page_size": a.get("route_page_size") or 2,
                            "option_page": a.get("option_page") or 1,
                            "option_page_size": a.get("option_page_size") or 1,
                            "evidence_page": a.get("evidence_page") or 1,
                            "evidence_page_size": a.get("evidence_page_size") or 1,
                            "forms_page": a.get("forms_page") or 1,
                            "forms_page_size": a.get("forms_page_size") or 1})()
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            C.cmd_open(ns)
        output = buf.getvalue()
        ids = []
        def collect(obj):
            if isinstance(obj, dict):
                if obj.get("hit_id"):
                    ids.append(obj["hit_id"])
                for value in obj.values():
                    collect(value)
            elif isinstance(obj, list):
                for value in obj:
                    collect(value)
        parsed = json.loads(output)
        collect(parsed)
        _attach_book_pages(parsed, a["node"], a.get("q"))
        compact = json.dumps(parsed, ensure_ascii=False, separators=(",", ":"))
        if len(compact) > 8000:
            raise C.ChainError("这一页内容超过返回上限，请把问题、选项、引文或做法的每页条数调小。")
        visible_ids = list(dict.fromkeys(ids))
        C.record_read("chain_open", visible_ids,
                      {hid: p.source_revision for hid in visible_ids
                       if (p := KB.get(hid)) is not None})
        return compact

    if name == "chain_render":
        if a.get("reset"):
            C.archive_trace()
            C.save_trace([])
            return "已开始新一轮；上一轮轨迹已归档，可在任务记录中恢复。"
        import io
        import contextlib
        buf, err = io.StringIO(), io.StringIO()
        try:
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(err):
                C.cmd_render(type("N", (), {"check": False})())
        except C.ChainError as exc:
            if "轨迹是空的" not in str(exc):
                raise
        except SystemExit:
            return ("❌ 黑名单没过，不能交给教师。改掉下面这些词再调一次：\n"
                    + err.getvalue())
        summary = _render_runtime(TaskRuntime(C.current_task_dir()).snapshot())
        if C.leak_check(summary):
            raise C.ChainError("当前有效方案含后台词，请修改展示用语")
        return buf.getvalue() + "\n" + summary + "\n" + err.getvalue()

    if name == "kb_search":
        hits = KB.search(a["query"], k=a.get("k") or 5, book=a.get("book"),
                         source=a.get("source"))
        kb_store = KB.REGISTRY.get("kb")
        store = KB.library()
        notice = ("注意：正式资料发布件存在，但 WeKnora 未配置，本次仅查到图内引文。\n"
                  if store is None and not a.get("source") and isinstance(kb_store, KB.KnowledgeBaseStore)
                  and kb_store.publication.releases() and kb_store.remote is None else "")
        C.record_read("kb_search", [p.hit_id for p in hits],
                      {p.hit_id: p.source_revision for p in hits})
        card = _card_text({"kind": "search", "title": f"翻书：{a['query']}",
                           "section": a.get("section"), "count": len(hits),
                           "hits": [_source_view(p.cite() | {"did": p.did, "status": p.status})
                                    for p in hits[:5]]})
        if not hits:
            return notice + ("没查到。这是有效结果——调 chain_lookup 如实记下没查到、"
                    "你按什么判的，不要编出处。") + card
        out = [f"查到 {len(hits)} 条（原件页图未逐页核验）。要引用哪条，把它的 hit_id 传给 chain_lookup："]
        for p in hits:
            label = p.label or (store.library.label_for(p.book) if store else None) or ""
            pg = f"书 {p.page} 页" if p.page is not None else "（未记页码）"
            where = f" · {p.heading}" if p.heading else ""
            out.append(f"\n[{p.hit_id}] {label}《{p.book}》{pg}{where}\n    「{p.quote}」")
            if p.did:
                out.append(f"    教师做法：{p.did}"
                           + (f"（{p.status}）" if p.status else ""))
            if p.outcome:
                out.append(f"    结果：{p.outcome}")
        return notice + "\n".join(out) + card

    kind = name.removeprefix("chain_")
    # 必填项漏了，卡片上就会出现“我查了None”这种话；退回去让模型补上
    schema = next(t["inputSchema"] for t in TOOLS if t["name"] == name)
    for field in schema.get("required", []):
        if field != "task_id" and a.get(field) in (None, "", []):
            raise C.ChainError(f"缺了 {field}（{schema['properties'][field]['description']}），补上再调。")
    if isinstance(a.get("topic"), str) and len(a["topic"]) > TOPIC_MAX:
        raise C.ChainError(f"topic 有 {len(a['topic'])} 字，太长。它是学生默认看到的那一行，"
                           f"压到 {TOPIC_MAX} 字以内，细节写进 finding。")
    kw = {k: v for k, v in a.items() if k not in ("sources", "cite", "task_id")}
    if name in ("chain_weigh", "chain_settle", "chain_rule_out"):
        if name == "chain_rule_out" and not a.get("node"):
            raise C.ChainError("请给出节点和问题编号，才能排除图上的选项。")
        if a.get("node") and not a.get("q"):
            raise C.ChainError("请给出准确的问题编号，才能定位这个选项。")
        if a.get("chose") and not a.get("node") and name != "chain_weigh":   # 比较可以比自己想的路，不一定在图上
            raise C.ChainError("请同时给出节点和问题编号，才能定位这个选项。")

    srcs = []
    missing = []
    for hid in a.get("cite") or []:
        p = KB.get(hid)
        read_id = C.find_read(hid, p.source_revision) if p else None
        (srcs.append(p.cite() | {"read_id": read_id})
         if p and read_id else missing.append(hid))
    if missing:
        raise C.ChainError(
            f"这些证据未在本任务实际读取或已失效：{'、'.join(missing)}。"
            "请先在本任务重新读取，再引用返回的编号。")
    # 手工填的出处必须过机器核对——按 id 引的原话是系统取的，不会漂；
    # 手工填的是模型自己打的字，这里是唯一的幻觉入口。
    warn = []
    for s in a.get("sources") or []:
        v = KB.verify(s)
        srcs.append(s | {"verified": v,
                         "source_verification": "已找到引文；原件未核验"
                         if v == "verbatim" else "待查；原件未核验"})
        if v != "verbatim":
            warn.append(f"《{s.get('book')}》{s.get('page')} 页那条：{v}")
    if srcs:
        kw["source"] = [json.dumps(s, ensure_ascii=False) for s in srcs]

    n = C.record_action(kind, **kw)
    tail = f"（{len(srcs)} 条出处）" if srcs else ""
    msg = f"已记第 {n} 个动作：{kind}{tail}。"
    if warn:
        msg += ("\n⚠ 这些手工出处没能逐字核对上，已标记待查：" + "；".join(warn) +
                "\n  page_only = 书页对得上但原话找不到；unknown = 书页都对不上。"
                "\n  拿不准就撤掉这条出处，如实说没查到——编一条出处比没有出处糟得多。")
    trace = C.load_trace()
    return (msg + "本轮未做原件页图核验。继续走，走完调 chain_render。"
            + _card_text(_step_card(trace[-1], a.get("section"), trace[-2] if len(trace) > 1 else None)))


# ─────────────────────────────────────────────────────────────
# 卡片数据：给网页上的思维链卡片插件用。标题、正文沿用 render_step，
# 与教师面板同一套说法；“做法选择”另带每条做法的条件在本班的三态。
# ─────────────────────────────────────────────────────────────
CARD_OPEN, CARD_CLOSE = "<beike-card>", "</beike-card>"
_SECTION_MAP: dict | None = None


def _section_label(q: str | None) -> str | None:
    global _SECTION_MAP
    if not q:
        return None
    if _SECTION_MAP is None:
        path = Path(__file__).resolve().parent.parent / "config" / "lesson_section_map.json"
        try:
            _SECTION_MAP = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            _SECTION_MAP = {"labels": {}, "by_question": {}}
    key = _SECTION_MAP["by_question"].get(q)
    return _SECTION_MAP["labels"].get(key) if key else None


def _plain_condition(text: str) -> str:
    """去掉条件里给整理者看的括注（原文条件、判据、教案编号），只留条件本身。"""
    text = re.sub(r"（[^（）]*(?:原文条件|判据|教案\s*L\d+|L\d{2})[^（）]*）", "", str(text))
    return text.strip(" ；;，,")


def _plain_text(text: str | None) -> str | None:
    """理由、风险、红线里夹着整理者的教案编号和“判据”字样，换成老师读得懂的说法。"""
    if not text:
        return text
    text = _plain_condition(text)
    text = re.sub(r"(?:教案\s*)?L\d{2}(?:\s*那条)?\s*", "有一份教案", text)
    return text.replace("原文判据", "原文").replace("判据原话", "原话").replace("判据", "原文")


def _source_view(s: dict) -> dict:
    view = {"book": s.get("book"), "author": s.get("author"),
            "page": s.get("page") if s.get("page") is not None else s.get("book_page"),
            "quote": s.get("quote"),
            "state": s.get("source_verification") or "原件未核验"}
    if s.get("did"):
        view["did"] = s["did"]
    for key in ("hit_id", "label", "source_name"):   # 网页上点原话出处预览书页时用
        if s.get(key):
            view[key] = s[key]
    return view


def _tidy(text: str) -> str:
    """模型写的每条事实常自带句号，拼起来会出现“。；”“。。”。"""
    return re.sub(r"[。；;]+(?=[；。])", "", str(text or ""))


def _step_section(rec: dict | None) -> str | None:
    if not rec:
        return None
    return rec.get("section") or _section_label(rec.get("q"))


def _step_card(rec: dict, section: str | None, previous: dict | None = None) -> dict:
    title, body, srcs = C.render_step(rec)
    title, body = _tidy(title), _tidy(body)
    here = section or _step_section(rec)
    card = {"kind": rec["kind"], "title": title, "body": body,
            "depth": rec.get("depth", 0),
            "section": here,
            # 和上一步同一节就不再标，免得每行都挂着“→ 某节”
            "new_section": bool(here) and here != _step_section(previous),
            "sources": [_source_view(s) for s in srcs[:5]]}
    if rec["kind"] in ("note", "ask"):
        card["items"] = [_tidy(item).rstrip("。；;") for item in rec.get("items") or []]
    if rec["kind"] == "note" and rec.get("leads_to"):
        card["leads_to"] = _tidy(rec["leads_to"]).rstrip("。")
    if rec["kind"] == "weigh":
        profile = C.current_profile()
        judged = rec.get("judged") or []

        def state_of(label: str, cond: str) -> dict:
            # 判定表算得出的用判定表；算不出的用模型写明依据的判断；都没有就是不知道
            ruled = C.tri_state(cond, profile)
            if ruled != "unknown":
                return {"state": ruled, "by": "rule"}
            plain = _plain_condition(cond)
            for j in judged:
                said = str(j.get("condition") or "").strip()
                if j.get("option") == label and said and (said in cond or plain.startswith(said)
                                                          or said.startswith(plain[:8])):
                    if j.get("state") in ("met", "unmet", "unknown"):
                        return {"state": j["state"], "by": "model", "fact": j.get("fact")}
            return {"state": "unknown", "by": "none"}

        options = []
        for o in rec.get("compared", []):
            full = C.lookup_option(rec["node"], rec["q"], o["label"]) or {} if rec.get("node") and not o.get("mine") else {}
            options.append({
                "label": o["label"], "chosen": o["label"] == rec.get("chose"), "mine": bool(o.get("mine")),
                "why": _plain_text(o.get("why")), "risk": _plain_text(o.get("risk")),
                "redline": _plain_text((full.get("guard") or {}).get("rule")),
                "conditions": [{"text": _plain_condition(c)} | state_of(o["label"], c)
                               for c in full.get("when", [])[:6] if _plain_condition(c)],
            })
        card |= {"body": _plain_text(body), "options": options, "chose": rec.get("chose"),
                 "because": rec.get("because") or []}
    if rec["kind"] == "settle" and rec.get("chose"):
        card["chose"] = rec["chose"]
    if rec["kind"] == "settle" and rec.get("not_chosen"):
        # 卡片上“没选”单独一行，正文只留为什么不用摆开比（面板文字 render_step 里两句都有）
        card |= {"not_chosen": rec["not_chosen"], "why_not": rec.get("why_not") or "", "body": _tidy(rec.get("finding") or "")}
    if rec.get("by") == "student":
        card["by"] = "student"
        if rec["kind"] in ("settle", "revise"):
            card["title"] = ("你决定：" if rec["kind"] == "settle" else "你决定改：") + str(rec.get("topic"))
    return card


def _card_text(card: dict) -> str:
    return "\n" + CARD_OPEN + json.dumps({"v": 1} | card, ensure_ascii=False) + CARD_CLOSE


def _read_evidence(hit_ids: list[str]) -> list[dict]:
    snapshots = []
    for hit_id in hit_ids:
        passage = KB.get(hit_id)
        read_id = C.find_read(hit_id, passage.source_revision) if passage else None
        if not passage or not read_id:
            raise C.ChainError(f"证据 {hit_id} 未在本任务实际读取，不能用于决定")
        snapshots.append(passage.cite() | {"read_id": read_id})
    return snapshots


def _trusted_teacher_event(kind: str, key: str) -> dict:
    root = os.environ.get("BEIKE_TEACHER_EVENT_ROOT")
    if not root or not re.fullmatch(r"[0-9a-f]{32}", key):
        raise C.ChainError("可信教师收件箱未配置或事件编号无效")
    path = Path(root).resolve() / os.environ["BEIKE_OWNER_ID"] / _task_id() / f"{kind}-{key}.json"
    if not path.is_file():
        raise C.ChainError("尚未收到可信宿主转交的教师原话")
    return json.loads(path.read_text(encoding="utf-8"))


def _render_runtime(state: dict) -> str:
    lines = ["当前有效方案与待确认事项："]
    for row in state["decisions"]:
        if row["status"] == "current":
            lines.append(f"· 已采用：{row['label']}")
        elif row["status"] in {"provisional", "needs_review", "paused"}:
            lines.append(f"· 待复核：{row['label']}")
    for row in state["questions"]:
        if row["status"] == "pending":
            lines.append(f"· 等待教师回答：{row['question']}")
    if len(lines) == 1:
        lines.append("· 暂无已定方案")
    return "\n".join(lines)


def respond(rid, result=None, error=None):
    m = {"jsonrpc": "2.0", "id": rid}
    m["error" if error else "result"] = error or result
    WIRE.write(json.dumps(m, ensure_ascii=False) + "\n")
    WIRE.flush()


# 协议流独占真 stdout。chain_step 里的 print 一旦漏进去就会把 JSON-RPC 冲坏，
# 所以整个进程的 sys.stdout 改指一个废纸篓，需要抓输出的地方各自 redirect。
WIRE = sys.stdout


def main() -> None:
    import io
    sys.stdout = io.StringIO()
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        method, rid, params = msg.get("method"), msg.get("id"), msg.get("params") or {}

        if method == "initialize":
            respond(rid, {"protocolVersion": PROTOCOL,
                          "capabilities": {"tools": {}},
                          "serverInfo": {"name": "beike-chain", "version": "1.0.0"},
                          "instructions": instructions()})
        elif method == "tools/list":
            respond(rid, {"tools": visible_tools()})
        elif method == "tools/call":
            try:
                out = call_tool(params["name"], params.get("arguments") or {})
                respond(rid, {"content": out if isinstance(out, ToolContent) else [{"type": "text", "text": out}]})
            except (Exception, SystemExit) as exc:   # SystemExit 不是 Exception
                message = str(exc) if isinstance(exc, (C.ChainError, ValueError, KeyError)) else "工具执行失败，请检查任务资料与服务器记录。"
                print(traceback.format_exc(), file=sys.stderr)
                respond(rid, {"content": [{"type": "text", "text": message}],
                              "isError": True})
        elif rid is not None:          # notifications（如 initialized）不回
            respond(rid, error={"code": -32601, "message": f"未实现：{method}"})


if __name__ == "__main__":
    main()
