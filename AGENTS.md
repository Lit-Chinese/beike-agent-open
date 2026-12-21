# AGENTS.md

给在本仓库干活的人和编程智能体看的约定。先读 [README.md](README.md)，接口以 [docs/spec/](docs/spec/README.md) 为准。

## 项目是什么

国际中文职前教师用的备课智能体（beike-agent），跑在 DeepSeek Harness（dsh，版本锁在 `DSH_VERSION`）的网页版上。dsh 本身不改：本项目只通过 **配置补丁**（`config/`）、**插件**（`dsh-plugins/`）、**MCP 工具**（`scripts/chain_mcp.py`）和外面一层 **登录门**（`deploy/m1-web/`）来扩展它。研发方是北京语言大学梁宇教授团队；使用者是不懂技术的老师和学生。

## 常用命令

```bash
python3 -m pip install -r requirements-dev.txt
sh scripts/setup_dsh.sh                       # dsh 装到 .local/dsh；已有编译好的同版本用 --link 路径
(cd pptkit/export && npm install --no-audit --no-fund)
node scripts/run_beike_web.mjs --port 3090    # 本机起一份（要 DEEPSEEK_API_KEY）

python3 -m unittest discover -s tests -p 'test_*.py'
python3 -m pytest -q pptkit/tests
node --test tests/*.test.mjs dsh-plugins/*/test/*.test.mjs deploy/m1-web/test/*.test.mjs
```

## 每次开发完都要过的检查

每个需求做完、提交之前，逐条过一遍，并在提交说明里写明结果（改了哪些，或“评估后不用改，因为……”）：

1. **接口文档**：接口有没有变（工具参数、返回字段、错误说明、路由、命令行动作、文件位置、环境变量、配置）？变了 → 改 `docs/spec/02—07` 对应章节；新功能在 `docs/spec/01_功能清单.md` 加编号。
2. **单元测试文档**：在 `docs/spec/09_单元测试计划.md` 给新增或改动的约定加用例编号（场景、期望、优先级），已写好的把状态写成测试名；`08_测试规范.md` 的数量、测试矩阵、未覆盖清单、已知问题跟着改。
3. **单元测试类**：没有现成测试覆盖的，写新测试（用 `tests/helpers.py`、`deploy/m1-web/test/helpers.mjs` 里的夹具和假数据）；新功能至少一个接口层用例，涉及隔离、安全、不覆盖的按 P0 写全。
4. **运行**：三套测试全跑并全过（`tests/` 里的 Python 和 JS、pptkit、插件和登录门）；动了服务器上运行的代码，再在部署同款镜像里跑一遍。
5. 不需要改的，也要说清为什么不需要。

## 必须遵守的

**接口和文档**
- 改了接口（工具参数、返回字段、错误说明、路由、文件位置、环境变量），在同一次提交里改 `docs/spec/` 对应章节并补测试。规范和代码对不上时以代码为准，把规范改对。
- 新功能先在 `docs/spec/01_功能清单.md` 登记编号，再写接口和测试。

**给模型的工具**
- 不给模型写“使用规矩”（什么时候查、先查哪个），交给模型判断；**必须保证的事做进工具结构**（参数校验、核对、拒绝），不要靠提示词叮嘱。
- 错误说明是给智能体看的：中文、说清哪里不对、怎么改（例：“大纲还没确认：…”）。错误类继承 `ValueError`，`chain_mcp` 会原文透出。
- 每个工具都按 `task_id` 只读写这一节课；跨课读写一律拒绝（beike-lessons 钩子 + `_which_lesson` 两道）。
- 拼音一律走 `scripts/pinyin_std.py`（读音照《等级标准》词表，一个音节一个空格：píng guǒ），不让模型自己写拼音。
- 成品带版本号、从不覆盖旧版；都登记进课包，词表改了要能查出哪些成品受影响。
- 智能体不能替老师确认 PPT 大纲（只有 PPT 栏的确认按钮能）。

**给老师看的字**
- 界面、提示、错误说明都用老师听得懂的中文，不出现技术词（后台用语有黑名单，`chain_render` 会挡）。
- 教案 Word：中文标点要落在中文字体上（引号、破折号、连接号也算，Word 里要设 `w:hint`），版式见 `docs/教案Word版式规范_2026-09-30.md`。

**数据**
- 开源版不带书库正文和全量思维链（涉及出版物版权和研究数据）。**不要把出版物原文、原件 PDF、书的校对稿提交进公开仓库**（`.gitignore` 用白名单收 `data/`）。
- 书库只收当前一版；换版本时同时改 `data/kb/library/current.json`（或 `data/kb/current.json`）和 `.gitignore` 里的版本号。
- 密钥只放 `.env`（本机）或服务器上的 `secrets.env`，绝不进仓库、日志、错误说明。注册账号的 dsh 只拿假密钥 `relay`，经登录门的密钥中转出去（`deploy/m1-web/relay.mjs`）。

**测试**
- 测试不用真密钥、不连外网、不碰真实数据（临时目录 + 环境变量），时间用假时钟。规矩见 `docs/spec/08_测试规范.md`。
- 发版前三套测试全过，并在部署同款 Linux 镜像里再跑一遍（Python 3.11、Node 22；程序目录要可写挂载）。

**部署**
- 先在测试副本（`docker-compose.test.yml`）试，验收后再上线。
- 上线前给服务器程序目录打回退标签；镜像旧标签留着可退。
- 不要把 dsh 的登录口令地址（带 `?token=`）发给别人或写进日志。

**dsh**
- 不改 dsh 源码，换版本要先在测试副本试（`DSH_VERSION`、Dockerfile、`docker-compose*.yml` 一起改）。
- dsh 0.2 删了系统提示变量 `{{cwd}}`，人设里用本项目登记的 `{{beike_cwd}}`、`{{beike_lesson}}`（`test_workspace_config` 会查人设只用登记过的变量）。

## 代码风格

- 跟着周围的代码走：注释用中文，写“为什么”，不写显而易见的事。
- Python：标准库优先，`from __future__ import annotations`；工具模块之间用 `sys.path` 插 `scripts/` 互相引用。
- JS：ESM、无构建步骤；插件浏览器端用 dsh 提供的 React，不另装依赖。
- 提交信息：`feat: …`、`fix: …`、`docs: …`、`test: …`，冒号后用中文说清改了什么、给谁用。

## 目录速查

见 README 的“目录”一节；每个功能对应的文件见 `docs/spec/01_功能清单.md`。
