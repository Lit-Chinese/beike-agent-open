# 思维链卡片插件（chain-cards）

dsh 网页端插件。把教案智能体走图的每一步画成一行：时间、标签、这一步想了什么、对应教案哪一节；点开看做法对照和原话出处。不改 dsh 源码。

## 数据从哪来

教案工作区挂着备课工具 `scripts/chain_mcp.py`（环境变量 `BEIKE_TOOLSET=chain`）。每记一步（chain_note、chain_wonder、chain_weigh……），工具在返回文字末尾附一段：

```text
<beike-card>{"v": 1, "kind": "weigh", "title": "…", "section": "十、生词讲练", "options": [...], ...}</beike-card>
```

插件从工具结果里找这一段来画。字段由 `chain_mcp.py` 的 `_step_card()` 生成：

- `title`、`body`：沿用 `chain_step.render_step()` 的说法。
- `section`：模型传了就用；没传就按 `config/lesson_section_map.json`，由地图题号查出教案小节。
- `options[].conditions[].state`：先用判定表算；算不出，用模型在 `judged` 里写的判断和依据；两者都没有就是“不知道”。

dsh 的 MCP 桥只把工具返回的文字交给网页，`structuredContent` 到不了网页，所以卡片数据放在文字里。模型也看得到这段数据，不用理会。

## 三层显示（只在教案模式）

- **主层**：思维链每步一行，另有智能体说给学生的话、提问卡、交付的文件。事实、查资料字色淡一档。
- **次层**：点开一行，看理由、事实清单、做法对照和原话。
- **技术层**：对话里不显示，“轨迹”页里都有。包括思考草稿、翻书、读教材、查等级、读写文件、运行命令、联网搜索。

技术层靠 `client.js` 里的样式表隐藏。插件往会话头的 `conversation.session.header.actions` 插槽放一个看不见的 `data-bkc-mode` 记号，样式只作用于带 `beike-lesson` 记号的会话，所以 PPT、游戏模式照 dsh 原样显示。每步那一行要短，这由 `chain_mcp.py` 保证：topic 超过 30 字就退回。

## 样式

- 以“思路线”为主：左边一根线，每步一个圆点，颜色代表标签。
- 文字用打字效果。刚想出来的一步才打字；翻历史、刷新页面时整句直接显示，判断依据是结果出来不到 4 秒。
- 模型在想或正在做技术动作时，最新一行显示“正在想”。
- 插件还往 `sidebar.brand.mark`、`sidebar.brand.name`、`conversation.hero.brand.mark` 三个插槽里放了“靓中文 · 备课智能体”的名字和标志。

## 画成什么样

| 工具 | 标签 | 显示 |
|---|---|---|
| chain_note | 事实 | 一行，点开看全文 |
| chain_wonder、chain_flag | 停下来检查 | 同上 |
| chain_lookup | 查资料 | 点开看原话和页码 |
| chain_weigh、chain_settle、chain_rule_out | 做法选择 | 标题就是择优：weigh“{要定的事}：选甲，不选乙”，settle“我定了…，没选…”。weigh 点开：几条路（图上的带条件在本班 ✓ ✗ ?；自己想的标“自己想的”）、每条的好处、没选的写“不选：…”、选择、风险、红线、依据；settle 点开有“没选”一行 |
| chain_note 的 leads_to | — | 问句显示“接下来要定”，以前的陈述句照旧显示“所以” |
| chain_revise | 改判 | 一行 |
| 带 `by_student` 的 settle、revise | 你决定 | 一行 |
| kb_search、kb_get、kb_lesson、kb_level、chain_open 等 | 不带标签 | 一行小字，如“翻书：…… · 找到 3 条”“查等级标准：苹果 · 三级”。教案模式里归技术层不显示；PPT、游戏模式的查书工具叫 `mcp__beike_lookup__*`，照常显示 |

不露英文工具名。样式只用 dsh 的主题变量（`--dsw-alias-*`），深色模式跟着 dsh 走。

## 怎么装

`config/dsh-beike-workspaces.patch.yml` 里有一行：

```yaml
- id: beike-chain-cards
  name: /绝对路径/beike-dsh/dsh-plugins/chain-cards/lib/index.js
```

dsh 从这个路径往上找到 `package.json`，读 `dsh.client`，把 `lib/client.js` 送进浏览器。`lib/client.js` 是手写的浏览器模块，不用打包。它在 `tool.call.toolview` 插槽上，按工具名 `mcp__beike_chain__<工具名>` 逐个登记卡片。

## 改了以后

- 改 `lib/client.js`：刷新网页即可；不行就重启 `scripts/run_beike_web.mjs`。
- 改卡片数据（`chain_mcp.py`）：新建会话才生效，因为每个会话各起一个备课工具进程。

接口规范：`docs/spec/03_网页插件.md` 第六节。这个插件还没有测试（见 `docs/spec/08_测试规范.md` 第五节）。
