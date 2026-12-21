# 功能与接口规范（v1.0.0 LTS）

本目录是备课智能体（beike-agent）**以当前代码为准**的功能与接口规范，用来写单元测试、改代码前对齐边界。每条接口都写清：输入、输出、出错时的返回、副作用（写了哪些文件）、读哪些环境变量、现有测试在哪。

- 适用版本：仓库 `VERSION` = 1.0.0，dsh 版本见 `DSH_VERSION`（dsh-v0.2.1-rc.4）。
- 代码改了接口，就在同一次提交里改这里；对不上时以代码为准，并把这里改对。
- 行号（`文件:行`）是写这份文档时的位置，代码挪动后会偏，按函数名找。

| 章 | 内容 |
|---|---|
| [01 功能清单](01_功能清单.md) | 老师能用的每个功能 → 对应的接口 → 对应的测试 |
| [02 MCP 工具](02_MCP工具.md) | 智能体能调的 54 个工具：五个工具组、每个工具的参数、返回、错误、副作用 |
| [03 网页插件](03_网页插件.md) | 六个 dsh 插件：HTTP 路由、浏览器端插槽和事件、钩子 |
| [04 命令行](04_命令行.md) | `toolbox_cli.py` 的动作、`ppt_tools.py` / `print_cards.py` / `kb_preview.py` 的命令行、启动器 `run_beike_web.mjs` |
| [05 登录门与部署](05_登录门与部署.md) | 登录、注册、每人一份 dsh、密钥中转、账号文件、容器 |
| [06 数据格式](06_数据格式.md) | 课包、课件、打印、思维链运行记录、书库、等级标准表 |
| [07 配置与环境变量](07_配置与环境变量.md) | 四个模式（预设）、补丁文件、所有环境变量 |
| [08 测试规范](08_测试规范.md) | 怎么跑、怎么写、测试矩阵、还没覆盖的地方、已知问题 |
| [09 单元测试计划](09_单元测试计划.md) | 按 02—07 逐条列出的 207 个用例（已有 / 要补、优先级）、公共夹具、实施顺序、完成标准 |

## 系统怎么拼起来的

```
浏览器 ──► 登录门 gate.mjs（登录/注册、按账号转发、密钥中转 relay.mjs）
              │
              ├─► 负责人那一份 dsh（root）
              └─► 每个注册账号一份 dsh（backends.mjs 按需启动，独立系统身份）
                     │  启动器 scripts/run_beike_web.mjs：生成配置、挂 6 个插件、4 个模式
                     │
                     ├─ dsh 插件（dsh-plugins/*）：我的备课、小工具、书页预览/下载/PPT 栏/打印栏、模式切换、思维链卡片、生图把关
                     │      └─ 子进程：scripts/toolbox_cli.py、ppt_tools.py、print_cards.py、kb_preview.py
                     └─ MCP 服务 scripts/chain_mcp.py（每个模式一份，BEIKE_TOOLSET 选工具组）
                            ├─ 思维链：chain_step.py（地图 data/chain/canonical/nested）
                            ├─ 书库：kb_library_store.py、kb_retriever.py、kb_exact.py（data/kb、data/standard）
                            ├─ 课包：lesson_store.py（每节课的词表、成品登记）
                            ├─ 课件：ppt_tools.py → pptkit/（版式、配图、配音、导出 PPTX）
                            └─ 打印：print_cards / exercises / copybook / uno_cards / radical_cards / game_cards
```

## 通用约定

**编号**
- 教师编号、课的编号：`^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$`（`VALID_ID`，chain_mcp.py、lessons.js、run_beike_web.mjs 三处一致）。
- 新建的课：`lesson-YYYYMMDD-<6 位十六进制>`。
- 注册账号名：`^[a-z][a-z0-9_]{2,19}$`；管理员建的账号名：`^[A-Za-z0-9][A-Za-z0-9_.-]{0,31}$`。

**两个目录**（每节课都有，别搞混）
- **课的文件夹**（folder）：`<BEIKE_TASKS_DIR>/<教师>/<课>/`，老师在侧边栏看得见、下载得到的成品放这里：`教案/`、`PPT/`、`游戏/`、`资料/`、`素材/`。
- **运行记录**（runtime）：`<BEIKE_TASK_ROOT>/<教师>/<课>/`，程序自己的状态：课包 `lesson/`、课件 `ppt/`、打印 `print/`、思维链 `trace/`、`state.sqlite3`。

**出错怎么返回**
- MCP 工具：`{"isError": true, "content": [{"type": "text", "text": 说明}]}`。说明是给智能体看的中文，写清哪里不对、怎么改。各工具模块的错误类都继承 `ValueError`，原文透出；其他异常一律变成“工具执行失败，请检查任务资料与服务器记录。”。
- 插件 HTTP 路由：`{"ok": false, "error": 说明}`，状态码见各路由（400 参数不对、409 这个对话不在任何一节课里、413 内容太长、500 运行失败）。
- 命令行（toolbox_cli）：退出码 0，标准输出 `{"ok": false, "error": 说明}`。

**成品文件**
- 带版本号的成品（`…_第N版.pdf`、`课件_…_第N版.pptx`）N 在这节课里连续递增，用独占创建占号，**从不覆盖**旧版；先写 `.<名>.<pid>.part` 再改名。
- 每份成品登记进课包 `materials.json`（类别、版本、文件、用到的词和词的修订号、生成参数），词表改了能查出哪些成品要更新、能“按新词表重做一版”。

**课包核对**：beike 开头的工具调用前，插件 beike-lessons 核对 `task_id` 是不是这个对话所在的那节课；不是就拒绝（“（课包核对）……”）。智能体不能跨课读写。
