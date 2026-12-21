# 02 MCP 工具

服务端：`scripts/chain_mcp.py`，每个模式一个进程（stdio），`BEIKE_TOOLSET` 选工具组。

## 一、协议

- JSON-RPC 2.0，按行收发，协议版本 `2024-11-05`；`initialize` 返回 `serverInfo {name: "beike-chain", version: "1.0.0"}` 和本工具组的说明（`instructions()`）。
- `tools/list` 返回本工具组可见的工具；`tools/call` 返回 `{content: [{type: "text", text}]}`。
- 出错：`isError: true`，`text` 为：
  - `ChainError`、`ValueError`（各工具模块的错误类都继承它）、`KeyError` → 原文（KeyError 的原文是缺的那个参数名，如 `'hit_id'`）；
  - 其他异常（包括 `KBUnavailable`、`SystemExit`）→ “工具执行失败，请检查任务资料与服务器记录。”
- 未实现的方法：`-32601 未实现：<method>`。
- 工具运行时 `sys.stdout` 换成缓冲区，协议只写真正的标准输出：工具里的 `print` 不会弄坏协议。

## 二、每次调用前的检查（`call_tool`）

按顺序：

1. 设了工具组而工具不在组里 → “这个工具不在当前工作区。”
2. 设了工具组时，`chain_revise` 的 `patch`、`expected_revision` 被丢掉（只在不设工具组时可用）。
3. `BEIKE_OWNER_ID` 不合编号规则 → “服务端尚未绑定教师与任务，请检查启动配置。”
4. 定位这节课（`_which_lesson`）：
   - 设了 `BEIKE_TASKS_DIR`（网页版）：`task_id` 必须合编号规则（否则“task_id 要填这节课的编号（系统提示里写着）。”），且 `<BEIKE_TASKS_DIR>/<教师>/<task_id>` 存在（否则“没有编号是“X”的课。…”）。
   - 没设：`task_id` 必须等于 `BEIKE_TASK_ID`（否则“当前工具只允许读写已绑定的备课任务。”），课的文件夹取 `BEIKE_TASK_DIR`。
5. 运行记录目录 = `<BEIKE_TASK_ROOT，默认 data/chain/_runtime/tasks>/<教师>/<task_id>`，本次调用在这个目录和这节课的上下文里执行。

**所有工具都多一个必填参数 `task_id`（这节课的编号，系统提示里写着）。** 下文不再重复。

另外由程序统一加的参数：
- 记卡片的工具（`chain_note` `chain_wonder` `chain_lookup` `chain_weigh` `chain_settle` `chain_rule_out` `chain_revise` `chain_flag` `kb_search`）：可选 `section`（卡片归到教案哪一栏）；`topic` ≤ 30 字。
- `chain_settle`、`chain_revise`：可选 `by_student: bool`（这一步是学生自己定的，卡片标“你决定：”）。

## 三、工具组

| `BEIKE_TOOLSET` | 模式 | 工具 |
|---|---|---|
| `chain` | 教案 | chain_open、chain_note、chain_wonder、chain_lookup、chain_weigh、chain_settle、chain_rule_out、chain_revise、chain_flag、chain_render、kb_search、kb_get、kb_lesson、kb_level、kb_books、kb_toc、kb_read、lesson_word、lesson_get、lesson_edit（20） |
| `ppt` | PPT | 7 个 kb_*、ppt_catalog、ppt_outline、ppt_page、ppt_export、ppt_status、lesson_get、lesson_edit（14） |
| `simple` | 简单任务 | 7 个 kb_*、media_image、pinyin、print_cards、exercise_make、copybook_make、uno_make、radical_cards_make、game_cards_make、material_refresh、lesson_get、lesson_edit（18；朗读改由朗读插件提供） |
| `game` | 游戏 | 7 个 kb_*、lesson_get、media_image、pinyin、print_cards、exercise_make、copybook_make、uno_make、radical_cards_make、game_cards_make、vr_scene_make、material_refresh（18；没有 media_voice、lesson_edit） |
| `lookup` | （备用，只查书） | 7 个 kb_*、lesson_get（8） |
| `voice` | 朗读插件：四个模式的插件清单里都挂一份（`serverName: beike_voice`，工具全名 `mcp__beike_voice__media_voice`） | media_voice（1） |
| `pdf` | 看 PDF 插件：四个模式都挂一份（`serverName: beike_pdf`，工具全名 `mcp__beike_pdf__pdf_view`）；另外要转交 `BEIKE_DSH_HOME`（= dsh 的 `DSH_HOME`，dsh 不把 `DSH_*` 传给 MCP 子进程） | pdf_view（1） |
| 不设 | （测试用） | 全部 54 个 |

“7 个 kb_*”= kb_search、kb_get、kb_lesson、kb_level、kb_books、kb_toc、kb_read。

> 已知问题：`BEIKE_TOOLSET` 写成不认得的值时也按“不设”处理，会露出全部 54 个工具（`_toolset()` 用 `TOOLSETS.get`）。

## 四、思维链（教案模式）

### 4.1 记一步：chain_note / chain_wonder / chain_lookup / chain_weigh / chain_settle / chain_rule_out / chain_revise / chain_flag

共同规则（`chain_mcp.py` 通用记录分支）：
- 必填字段为空（None、""、[]）→ “缺了 {字段}（{说明}），补上再调。”；`topic` 超过 30 字 → “topic 有 N 字，太长…”。
- `chain_weigh`（只比图上的路时）/ `chain_settle` / `chain_rule_out` 定位地图选项：rule_out 没给 `node` → “请给出节点和问题编号，才能排除图上的选项。”；给了 `node` 没给 `q` → “请给出准确的问题编号，才能定位这个选项。”；给了 `chose` 没给 `node` → “请同时给出节点和问题编号，才能定位这个选项。”；选项在 `data/chain/canonical/nested/<node>.json` 里找不到 → “❌ {node} 的问题 {q} 中找不到选项：{label}”；节点不合 `DC(10|[1-9])|G[1-9]` → “找不到这个备课节点。”
- `cite`（hit_id 列表）里每一条都必须在**本课**真的读过（`trace/reads.jsonl` 有记录且书的版本没变），否则 → “这些证据未在本任务实际读取或已失效：…。请先在本任务重新读取…”。
- 手写的 `sources`（书名、页码、原话）逐条核对原文：对得上标“原话”，只对得上页码或对不上就在返回里加 ⚠ 提醒，不报错。
- 返回纯文本：“已记第 N 个动作：{kind}…继续走，走完调 chain_render。”，后面跟一张卡片 `<beike-card>{json}</beike-card>`（浏览器端 chain-cards 插件解析显示，字段见 06）。
- 副作用：整份轨迹原子写入 `运行记录/trace/trace.json`（加锁 `trace/.trace.lock`）。

| 工具 | 用途 | 参数（除 task_id、section） |
|---|---|---|
| chain_note | 记下事实 | `items: string[]` 必填；`topic`、`leads_to`（接下来要定的问题，必须是问句、以“？”结尾，否则退回“leads_to 写……接下来要定的那个问题（问句……）”；结论要落到 weigh/settle）、`under: bool` |
| chain_wonder | 记下疑问 | `topic` 必填；`finding`、`under` |
| chain_lookup | 记下查书所得 | `topic`、`finding` 必填；`cite: string[]`；`sources: [{book 必填, author, page: int 必填, quote 必填}]`；`under` |
| chain_weigh | 摆路比较（v1.3） | `topic`、`chose`、`because: string[]` 必填；图上的路：`node`、`q`、`compared: string[]`（why/risk/依据从图上取）；图上没有的路：`options: [{label, why, risk}]`（三项都必填，卡片标“自己想的”、不带出处）；合起来至少两条（“比较至少要两条路……”）；`chose` 不在 options 又没给 node → “不是 options 里自己写的路……”；`judged`、`under`。卡片标题“{topic}：选“甲”，不选“乙”(等)”，`options[]` 多 `mine` |
| chain_settle | 直接定下 | `topic`、`finding`、`not_chosen`（没选的那条路，几个字）、`why_not`（为什么不选，一句话）必填（v1.3）；`node`、`q`、`chose`、`under`、`by_student`。卡片标题“我定了{topic}，没选{not_chosen}”，多 `not_chosen`、`why_not` |
| chain_rule_out | 排除一个选项 | `node`、`q`、`chose`、`finding` 必填；`under` |
| chain_revise | 改一个判断 | `topic`、`finding` 必填；`under`、`by_student`（不设工具组时另有 `patch`、`expected_revision`，见第六节） |
| chain_flag | 留一个待定问题 | `topic`、`finding` 必填；`under` |

### 4.2 chain_open：读地图上的一个节点

- 参数：`node` 必填（`DC1`—`DC10`、`G1`—`G9`）；`q`；分页 `page`、`page_size`、`gate_page`、`gate_page_size`、`route_page`、`route_page_size`（默认 2）、`option_page`、`option_page_size`、`evidence_page`、`evidence_page_size`、`forms_page`、`forms_page_size`（页码 ≥ 1，每页 1—10，否则“分页页码应从 1 开始，每页最多 10 条。”）。
- 返回 JSON：`{node, node_name, this_step_decides, gate_index, first_settle[...], question_index[...], decisions[{id, ask, required, options[...], evidence[...], …}], …}`，书库装了时附上相关书页（`可翻的书页`）。
- 结果超过 8000 字 → “这一页内容超过返回上限，请把…每页条数调小。”；`q` 不存在 → “{node} 中找不到问题 {q}。”
- 副作用：`trace/reads.jsonl` 记一行（以后 `cite` 才认得这些 hit_id）。

### 4.3 chain_render：收尾、给老师看

- 参数：`reset: bool`。`reset` 为真：把当前轨迹归档到 `trace/history/trace-<毫秒>-<8位十六进制>.json`、清空，返回“已开始新一轮…”。
- 否则：返回整理好的文字，加上运行记录摘要；过“黑名单”（后台用语不许出现在给老师的话里），没过时**正常返回**“❌ 黑名单没过，不能交给教师…”和命中的词（不是 isError）。
- 副作用：会建 `运行记录/state.sqlite3`。

## 五、书库（各模式都有）

| 工具 | 参数 | 返回 | 出错 |
|---|---|---|---|
| kb_books | `kind`（类别包含这几个字）、`keyword` | 纯文本书架，按类别分组 | 书库没装 → “书库还没装上，暂时只能用 kb_search 查地图引文。”（kb_toc、kb_read 同） |
| kb_toc | `book` 必填、`lesson_no: int`、`depth`（1—3，默认 1，顶层少于 5 条时 2）、`page`（每页 60 条） | 纯文本目录，带生词、注释、模型写的摘要 | 没这本书 → “书库里没找到“X”。用 kb_books…” |
| kb_read | `book` + `page: int`（书上印的页码）+ `pages`（1—3）；或 `hit_id` + `direction: prev/next` | 纯文本 `[hit_id](小标题)出处\n原文`，总长 ≤ 8000 字 | “书库里没有这个 hit_id。”；“给出书上印的页码（page），或者给 hit_id 从那一段翻页。” |
| kb_search | `query` 必填、`k`（1—20，默认 5）、`book`、`source: chain/library/kb` | 纯文本命中列表 `[hit_id] 出处《书》p页 「原话」`，附一张 search 卡片；没查到 → “没查到。这是有效结果…” | `k` 越界 → `k must be between 1 and 20`；`source: kb` 而没配 WeKnora → 通用失败文字 |
| kb_get | `hit_id` 必填 | JSON `{found: false, hit_id}` 或 `{found: true, passage: {hit_id, book, author, page, quote, edition, pdf_page, …}}` | — |
| kb_lesson | `lesson_id` 必填（如 `dc_ec1_l029`）、`page`、`page_size`（≤ 50，默认 30） | JSON `{lesson_id, found, total, page, has_more, book_pages, source, blocks[{hit_id, book_page, kind, heading, text}]}` | 分页越界 → “课次分页从 1 开始，每页最多 50 条。” |
| kb_level | `term` 必填、`category: word/grammar` 必填 | JSON `{matches: [{term, category, level, pdf_page, book_page, source_file, entry}]}`；认“哥哥｜哥”这类写法 | `category` 不对 → `category must be word or grammar` |

- `kb_search` 把三处来源（思维链引文、书库、可选的 WeKnora）按名次融合（`1/(60+名次)`）。
- `kb_search`、`kb_get`、`kb_lesson`、`kb_read`、`chain_open` 都往 `trace/reads.jsonl` 记一行。
- `kb_level` 读 `data/standard/` 里的《等级标准》表（第 06 章）。

## 六、课包（这节课的词表和成品）

| 工具 | 参数 | 返回 |
|---|---|---|
| lesson_get | 无 | `{title, words[{id, hanzi, pinyin, pinyin_source, levels, english, picture, notes}], sources[{id, title, text(≤1500)}], materials[{id, kind, title, version, files, at, params}], affected[{id, kind, title, version, files, words[{id, hanzi, what}]}]}` |
| lesson_edit | `title`；`add: [{hanzi, pinyin, english, picture}]`；`update: [{id 或 hanzi, 要改的字段}]`；`remove: string[]`（编号或汉字） | `{done: [人话], …同 lesson_get}` |

lesson_edit 的错误：什么都没给 → “要说明改什么：title 起名字、add 加词、update 改词、remove 删词。”；改的词不在词表 → “词表里没有“X”，要先加进来。”；加词没有汉字、一条超过 12 字、词表超过 200 个、重复 → 对应说明。改课名同时改侧边栏里那节课的名字（beike-lessons 钩子）。

## 七、打印材料（简单任务、游戏）

共同点：
- 都写在课的文件夹 `素材/` 下，文件名带 `_第N版`，从不覆盖；都登记进课包。
- `word_ids`：从本课词表选词；`base_id`：在已有的那份成品上改（沿用上次参数，只覆盖这次给的；换了选词或文字，两种选法都清掉）。
- 不传 `title` 时用课名。
- 排完自查（字体里有没有这些字、PDF 能不能打开、内容对不对），没过 → “PDF 做出来了，但核对没通过…”；缺字 → “字体里没有这几个字…”。
- 返回里有 `path`（相对课的文件夹）、`name`、`version`、`pages`、`check`、`job_id`、`material {id, v}`。

| 工具 | 参数（默认值） | 文件 |
|---|---|---|
| print_cards 词卡 | `cards: [{hanzi ≤8, pinyin ≤48, english ≤60, picture ≤200}]`（1—60 张）或 `word_ids`；`version: 讲解/认读/回忆`（讲解）；`layout: 一页三张/一页一张`（一页三张）；`style: 卡通/照片/简笔画`（卡通）；`no_pictures`；`title`；`base_id` | `素材/词卡_<课名>_[<版本>_]<版式>_第N版.pdf`；插图 `素材/插图/插图_<字>.jpg` |
| exercise_make 练习 | `text`（≤2000）；`type: 挖空/排序/配对`（挖空）；`order_mode: 对话排序/连词成句`；`target_ids`、`targets`；`word_bank`（true）；`seed`（0）；`items_text`（老师直接改的题）；`title`；`base_id` | `素材/练习_…_学生版_第N版.pdf` 和 `…_教师版_第N版.pdf` |
| copybook_make 字帖 | `word_ids`、`text`、`exclude`；`grid: 米字格/田字格/回宫格/九宫格/空白格`（米字格）；`size: 大/中/小`（中）；`trace` 0—10（3）；`partial` 0—5（2）；`strokes`（true）；`pinyin`（true）；`title`；`base_id` | `素材/字帖_…_<格子>_第N版.pdf` |
| uno_make 中文 UNO | `word_ids` 或 `words`（3—12 个，每个 ≤6 字）；`face: 汉字＋拼音/只有汉字/拼音/英文`；`skip`、`reverse`、`draw2`、`wild`（都 true）；`title`；`base_id` | `素材/中文UNO_<课名>_第N版.pdf` |
| radical_cards_make 部首卡 | `word_ids`、`text`、`exclude`；`per_page: 6/4`（6）；`title`；`base_id` | `素材/部首卡_…_第N版.pdf` |
| game_cards_make 游戏卡片 | `cards: [{heading ≤20, lines: 1—8 行，每行 ≤40}]`（≤40 张）；`kind`（≤8 字，默认“游戏卡片”）；`per_page: 1/2/4/6/8`（4）；`copies` 1—40（总数 ≤400）；`pinyin`（false）；`title`；`base_id` | `素材/<kind>_<课名>_第N版.pdf` |
| material_refresh 按新词表重做 | `id` 必填（成品编号） | 新一版成品；课件 → 改生词页、可能重新导出；教案 → 不替你改，说明要改哪里 |

各工具具体的出错说明见对应模块顶部的错误类（`PrintError`、`ExerciseError`、`CopybookError`、`UnoError`、`RadicalError`、`GameCardError`），每条都是“哪里不对、怎么改”。

> 已知问题：智能体调 `print_cards` 时 `pictures=False` 只是不出预览图，卡片要配图时仍然会生图。

## 七之二、VR 场景课件（游戏模式，v1.1）

`vr_scene_make` → toolbox `vr_scene` → `scripts/vr_scene.py`。

| 参数 | 说明 |
|---|---|
| `scene` | 什么场景、站在哪里看（≤300 字）。第一次做必填；接着改时沿用原来的图可不写 |
| `items` | 要放进场景的东西：`[{hanzi（≤8 字，要有汉字）, english（≤40）, find（画面里它长什么样，≤40，默认同 hanzi）, sentences（点开听的句子，≤4 句，每句 ≤40 字）}]` |
| `word_ids` | 从本课词表选；和 `items` 可以一起给，词表的在前；合起来 3—8 样（重复的只放一个） |
| `style` | 两种模式（v1.4）：二次元（卡通插画，默认）/ 三次元（写实，像真实拍的 360° 照片）。旧值照样认：水彩、卡通、插画、动漫 → 二次元；写实、照片、真实、实景 → 三次元；别的退回“画风只有两种……”。三次元网页里光点少而淡、不飘云 |
| `title` | 默认课名 |
| `positions` | 直接给位置 `[{hanzi, x, y}]`，0—100（x 从左到右、y 从上到下，网页右上角 📍 显示的就是这个数）；不在这次东西里的忽略，回在 `ignored_positions` |
| `regenerate` | 重画一张图（默认沿用课包里记的那张） |
| `activities` | 课件的步骤，1—8 步，按顺序；不写 = 观察 →（有句子就）探索 →（≥3 个圆点就）挑战。每步 `{type, title（≤10 字）, …}`，见下表 |
| `settings` | `{show_pinyin: true, show_english: true, big_text: false, timer: false, guide: true, effects: true}`（guide：镜头自动转到下一个要点的圆点并加箭头；effects：纵深晃动、飘云、光点，系统设了“减少动态效果”时一律关） |

| 积木 `type` | 字段 | 学生看到的 | 校验 |
|---|---|---|---|
| `observe` 观察 | — | 点齐圆点看词卡 | — |
| `explore` 探索 | — | 点挂了句子的圆点，点句子听 | 至少一个圆点挂了句子 |
| `dialogue` 对话 | `at`（点哪个圆点开始）、`lines [{who ≤6, text ≤40}]` 2—12 句、`student`（学生演谁） | 弹窗里一句句播；学生的那句标“你来说”，有听示范、录音、回放 | `at` 要是放了且找到位置的东西；`student` 要是对话里的角色 |
| `quiz` 小测 | `questions [{at?, ask ≤40, options 2—4 个 ≤20, answer, explain ≤60}]` 1—10 题 | 挂在圆点上的点圆点弹题，其余按钮弹；一次答对加 1 星，答错红色抖动并给提示 | 答案要和某个选项一样；选项不重复 |
| `order` 连词成句 | `sentences` 1—6 句（≤30 字，可用“/”自己切） | 弹窗里点打乱的词块排成句子，检查 | 切成 3—10 块（不切时按《等级标准》词表切，标点不算） |
| `fill` 选词填空 | `items [{text（正好一个“（）”或“___”）, answer, choices 2—5}]` 1—8 题 | 弹窗里点词填进空 | 答案不在备选里会自动加进去；备选不重复 |
| `shopping` 购物 | `list [{at, qty 1—9, measure（量词，默认“个”）, price}]` 1—6 项、`unit`（默认“块”）、`budget`、`ask_total`（默认 true） | 右上购物清单；点摊位弹窗选数量放进篮子，篮子自动算钱；结账要买齐，再输入一共多少钱，算对才完成（有 budget 时告诉找多少钱） | 同一样东西不写两次；带的钱要够 |
| `challenge` 挑战 | `count` 1—10（默认 min(5, 圆点数)） | 听读音、看拼音找圆点，圆点名字藏起来 | 至少 3 个圆点 |

每一步做完出“下一步”，全做完弹出完成证书（星星数，开了计时就有用时，能“再来一次”）。活动里的每句中文都由 `pinyin_std` 标拼音，放在网页数据的 `pinyin` 表里；读回核对时逐句查。接着改（`base_id`）沿用原来的活动和设置；去掉了活动挂着的东西会退回（“……不在场景里放的东西里”）。
| `base_id` | 接着改那一份（沿用原来的图、位置、句子，只覆盖这次给的） |

做法：画场景（出错自动再试一次；百炼万相 `VR_SCENE_MODEL`，默认 wan2.7-image，2880×1440，提示词要 360 度全景、左右能接上、不画字；它画的本来就接得上）→ **补成一整圈**（图左右对调，接缝挪到正中间；百炼万相 `VR_MEND_MODEL`（默认 wanx2.1-imageedit）“局部重绘”只重画正中间 256 像素宽的一条（涂白），只把这一条渐变着贴回原图再对调回来；上下各 12% 慢慢化成平均颜色，免得头顶、脚下挤出放射纹；本来就接得上的不送去补；补不上照旧半圈，课件照出）→ **深度图**（`VR_DEPTH_MODEL`，默认 wan2.7-image 改图，近白远黑；和找位置同时跑；彩色的、一片平的、头顶比脚下近的不要；存成 `vr/store/<图>.depth.jpg`，接着改不再做；没做成课件照出、是平的，`note` 说明）→ 视觉模型（`QWEN_VISION_MODEL`，默认 qwen3-vl-plus）找每样东西的中心 → 拼音一律 `pinyin_std` 标 → 套 `scripts/vr_scene_template.html`，把图片、three.js（`third_party/three`）、内容嵌进**一个网页文件** → 读回核对（内容、拼音、位置、句子、图片、three.js 都在）→ 写到 `游戏/VR场景_<标题>_第N版.html`（从不覆盖）→ 登记课包（种类“VR场景”）。

返回：`{path, name, title, version, drew_new_image, image（图的编号）, full_circle（这张图能不能转一整圈：读出图后比左右两边，接得上就是 true）, depth（有没有纵深效果）, note?（这次没补上接缝、没做成深度图的原因，课件照出）, items[{hanzi, pinyin, placed, x, y, sentences, model3d（词卡里有没有能转着看的三维物体）}], unplaced[], activities[步骤名], ignored_positions?, to_check?（多音字）, check, how_to_adjust, material{id, v}}`。

出错：不是 3—8 样；名字没有汉字、太长；一样东西超过 4 句；位置不在 0—100；画风不对；没写场景；场景描述要求画字（“生图模型写不对汉字……”，**一张都不画**）；场景图没画出来；看图找位置没成功；找到的不到 3 样（列出没找到的；说明圆点只放看得见的人、物、动作场面，形容词和单个动词画不出来、放进 sentences 或活动；看得见的没找到可以换 `find`、`regenerate` 或给 `positions`，**不交半成品**）；网页核对没通过。

网页：拖动环顾（接得上的图转一整圈 360°×180°、往近的那边转；接不上的老图 180°×90° 半球，看不到图的边）；转动手感照 Photo Sphere Viewer 的做法（没搬代码）：松手带惯性、缩放平滑（一整圈 40°—105°，默认 90°）、手机双指缩放、开场镜头转一圈（动一下就停，系统设了“减少动态效果”就不转）；圆点呼吸光；纵深：按深度图把球面推近拉远（最近 R/4），镜头随鼠标、转动、慢慢“呼吸”轻晃（有深度时最多 0.15，没有时 0.08），圆点贴在东西上跟着动；空中 160 个光点（露天慢慢往下飘，屋里浮着）；露天（深度图上面三分之一大多是天空）时天上飘一层云（比天空近一点，会被摊位、人挡住）、阳光时明时暗；✨ 一键关；词卡：素材库里有的词（`third_party/models/catalog.json`，只认整词）出一个能拖着转、松手会自己慢慢转的三维物体，老师没写英文就用素材库里的；右下角指南针（扇形是现在看的方向，一个点一样东西，看过的变白，点一下转回正前方）；滚轮缩放、自动环视、复位、拼音/英文/大字开关、朗读和音效开关（朗读用浏览器自带中文语音，音效现场合成）、📍 看位置、全屏；右上角工具竖排。真正的 VR 头显（WebXR）要 https，这一版不做；录音要浏览器给麦克风权限，不给时提示“大声说出来就行”。

## 八、配图、朗读、拼音（简单任务；游戏有配图和拼音）

| 工具 | 参数 | 返回 | 出错 |
|---|---|---|---|
| media_image | `description` 必填（≤300）；`style: 照片/卡通/简笔画`（照片，写错按照片）；`ratio: 16:9/4:3/1:1/3:4/9:16`（16:9） | `{path, name, style, ratio, model}`，文件 `素材/图片_<描述前16字>[_n].<扩展名>` | 没有课的文件夹；描述为空；要求图里写字（生图模型写不对字，拒绝并说明）；生成失败 |
| media_voice | `text`（一整段，程序按句切）或 `sentences`（智能体自己切好的一句一句：字符串或 `{text, pause_ms?}`，pause_ms 0—3000），二选一，合计 ≤600 字，每句要有汉字；`reading_style`（≤200；含“慢、停顿、初级、一句一句、零基础”时没写 pause_ms 的句子后停 0.8 秒） | `{path, name, chars, sentences, model, reading_style?, pause_ms?}`，文件 `素材/朗读_<前12字>[_n].wav`；配音模型不认语速，`reading_style` 照实写做到了什么 | 某一句没有汉字：“第 N 句「…」没有汉字……只改这一句”；配音服务拒读某一句：“第 N 句「…」配音服务读不出来（原因）……别的句子不用改”（每句单独合成，不整段笼统失败）；超长；pause_ms 不是毫秒数。只有标点的句子不读。按句切段时句末的后引号、后括号跟着前一句，只有标点的一段不单独送去读 |
| pinyin | `text` 必填 | `{text, pinyin, polyphones, sources, note}`；读音照《等级标准》词表，一个音节一个空格 | 文字为空 |

### 八之二、看 PDF（看 PDF 插件）

| 工具 | 参数 | 返回 | 出错 |
|---|---|---|---|
| pdf_view | `file` 必填：老师上传的附件写对话里给的完整位置（dsh 的 `attachments/` 下）、课文件夹里的写相对路径，或只写文件名（在课文件夹和上传的附件里找同名的，取最新的）；`pages`：“3”“2-5”“1,3,5”或数组，一次最多 30 页、其中图片最多 10 页（图片够数就停，`more` 说从哪页接着看），不写就从第 1 页起；`as`：自动（默认）/文字/图片 | MCP content 两种块：第一块文字是 JSON `{file, total_pages, pages: [{page, as: 文字/图片, chars, text?}], note, more?}`（文字页的字在 `text`，一页最多 6000 字；`more` 说还有哪几页没看）；之后每个图片页一块 `{type: image, mimeType: image/jpeg}`（长边 1600 像素，dsh 交给模型前再按模型要求缩）。“自动”：这一页抽出的字（去空白）≥40 个给文字，否则给图片；“文字”遇到扫描页照样给图 | 没写 file；不在课文件夹和附件目录里（含指向外面的链接）→“只能看这节课文件夹里的 PDF，或老师在对话里上传的 PDF”；找不到；不是 PDF（开头不是 `%PDF-`）；超过 300 MB；加了密码或坏了；页码看不懂、超出总页数、一次超过 30 页 |

为什么要有：dsh 的 `read` 只读 UTF-8 文本（文件开头有 0 字节就报 `binary file`），dsh 把 PDF 附件交给模型时只给文件名和位置，只有图片会交给模型看；扫描版教材没有文字层，连字都抽不出来。书库里有的教材（如《发展汉语》《新HSK教程1》）智能体会去书库读校对过的原文，不用它。`chain_mcp` 的 `ToolContent` 让这一个工具的结果带图片，其余工具仍只回一段文字。

现用配音模型 `qwen3-tts-flash` 不认朗读要求，`reading_style` 只记下不生效（工具说明里照实写）；换成支持要求的模型时 `VOICE_READS_STYLE` 自动变真。

## 九、课件（PPT 模式）

所有课件工具在 `运行记录/ppt/` 下工作，先套用 `scripts/media_profile.py` 的默认配置（生图、配音模型等）。

| 工具 | 参数 | 返回 / 副作用 |
|---|---|---|
| ppt_catalog | 无 | `{page_types[24: {id, label, slots, image, audio, shows_title}], families, themes[{id, label}], rules[]}` |
| ppt_outline | `title` 必填；`lesson_label`；`theme: 黛山/墨蓝/敦煌`（或 daishan/molan/dunhuang）；`requirement`；`pages` 必填 1—45 页，每页 `page_type`（24 种之一）、`title`、`teaching_purpose`、`content_brief` 必填，`needs_image`、`image_purpose`、`teacher_notes` 可选 | 写 `ppt/outline.json`（状态“待确认”），返回 `{outline_id, sha256, version, status, title, theme, pages[...], note, kept[]}`。**智能体自己不能确认大纲**，只能老师在 PPT 栏点确认（03 的 `/api/beike.ppt-confirm`） |
| ppt_page | `page: int` 必填；`slots`（按页型填内容）；`redo_media`；`image_file`（课的文件夹里的图，或老师在对话里上传的图）；`reading_style` | 写 `ppt/deck.json`，媒体存 `ppt/media/store/`，上传的图拷到 `素材/上传图片_*`；返回 `{page, page_type, title, status: "done", images, audio, warnings, changed?, title_on_page?, progress, remaining}`。拼音、英文释义按课包词表覆盖 |
| ppt_export | 无 | 写 `PPT/课件_<标题>_第N版.pptx`（不覆盖），过交付验收；返回 `{path, name, version, pages, planned, status: complete/partial, warnings}` |
| ppt_status | 无 | `{outline, done, missing_media, carried, remaining, exports, changed_since_export, words_changed[...]}` |

主要出错：还没有大纲 / 大纲还没确认；页码越界；没做过的页没给 `slots`；`slots` 超过 2 万字；改了页面上不显示的字段（“…页面上不显示…这一页没改。”）；这一页没有放图的位置；图不是 png/jpg/webp；一页都没做就导出；导出了但没过验收。

## 十、未接进模式的工具（不设工具组时才有）

早期“任务运行时”（`scripts/task_runtime.py`，状态在 `运行记录/state.sqlite3`，表结构见 06）。每次写入都要带 `expected_revision`，对不上 → “修订冲突：当前版本 X，请求版本 Y”。

| 工具 | 用途 |
|---|---|
| chain_ask | 向老师提 1—3 个问题，相关决定暂停 |
| chain_state | 读运行时快照 |
| chain_profile_update | 改学情（只许 duration_min、level、class_size、target_output、content_focus、facts、not_facts、guards、goals、room） |
| chain_decide / chain_backtrack / chain_propose / chain_confirm_proposal | 定下、回退、提临时做法、确认临时做法 |
| chain_answer / chain_veto | 读可信收件箱（`BEIKE_TEACHER_EVENT_ROOT`）里老师的原话作答、否决 |
| artifact_start / artifact_build / artifact_cancel | 成品任务（教案 docx、游戏 html 等；课件必须走第九节的 PPT 工具） |
| lesson_plan_get / lesson_plan_save | 十五栏教案的读、存 |
| ppt_get / ppt_outline_save / ppt_deck_save | 旧版课件工作台 |

测试：`tests/test_p3.py`、`test_p4.py`、`test_lesson_plan_migration.py`、`test_ppt_workbench.py`。
