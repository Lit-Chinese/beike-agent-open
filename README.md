# 靓中文 · 备课智能体（beike-agent）

给国际中文职前教师用的备课智能体：**把专家的备课思路，摆在你眼前**。基于 [DeepSeek Harness（dsh）](https://github.com/deepseek-ai/deepseek-harness) 的网页版，加上本项目自己的插件、工具和数据。

当前版本 **v1.8.0**，dsh 版本锁在 `DSH_VERSION`（dsh-v0.2.1-rc.4）。不用安装、点开就能看的演示版：<https://lit-chinese.github.io/beike-agent-demo/>。

> **开源版说明**：这里公开的是全部程序代码，欢迎自由使用。有两部分数据没有随开源版发布：一是书库（124 本教材、教参、专著的逐页正文），因为涉及出版物版权，我们无权转发；二是思维链地图的具体内容（专家的做法、适用条件、理由和书中出处），因为相关研究尚在进行、成果还未发表。书库留空（怎样放入自己的书见 `data/kb/README.md`）；思维链保留 19 个节点的骨架（要定的问题都在，内容处是占位字，格式见 `data/chain/canonical/nested/SPEC.md`）。所以下载后能运行，写教案的流程也能走通，但效果与线上系统不同。相关技术问题可以咨询 <luxiaoyanlucia@163.com>。

## 能做什么

| 模式 | 做什么 |
|---|---|
| 简单任务 | 查书、查《等级标准》等级、标拼音、配图、朗读；做词卡、练习、字帖、中文 UNO、部首卡、游戏卡片（PDF，排完自查）；管本课词表 |
| 教案 | 照专家备课思路（思维链地图，19 个决策节点）一步步定，每步一张卡片、原话可点开看书页，最后出固定版式的 Word |
| PPT | 先出大纲（24 种页型、三套主题），老师确认后逐页做、配图配朗读，导出 PPTX（第 N 版，不覆盖） |
| 游戏 | 设计课堂游戏，材料出成核对过的 PDF；一句话做 **VR 场景课件**（AI 画的场景可拖动环顾，点圆点学词；老师要什么互动就搭什么：对话演练、弹窗小测、连词成句、填空、购物算钱、听音找物，加星和完成证书；一个网页文件双击就能打开） |

另外：每个账号只看得见自己的课（一节课一个文件夹）；小工具面板不经智能体直接做打印材料；完整书库 124 本（开源版不含）。完整清单见 [docs/spec/01_功能清单.md](docs/spec/01_功能清单.md)。

## 快速开始（本机）

要求：Python ≥ 3.11、Node ≥ 22.19、git。

```bash
git clone https://github.com/Lit-Chinese/beike-agent-open.git && cd beike-agent-open
python3 -m pip install -r requirements-dev.txt            # Python 依赖（含测试）
sh scripts/setup_dsh.sh                                   # 拉取并编译锁定版本的 dsh 到 .local/dsh（几分钟）
(cd pptkit/export && npm install --no-audit --no-fund)    # 课件导出器 pptxgenjs
cp .env.example .env                                      # 填百炼密钥（生图、朗读）；DeepSeek 密钥也可以写这里
DEEPSEEK_API_KEY=… node scripts/run_beike_web.mjs --port 3090 --open-browser
```

本机的会话、课都放在 `.local/`（不进 git）。各项位置都能用环境变量改，见 [docs/spec/07_配置与环境变量.md](docs/spec/07_配置与环境变量.md)。

## 测试

```bash
python3 -m unittest discover -s tests -p 'test_*.py'                                       # 268 项
python3 -m pytest -q pptkit/tests                                                          # 232 项
node --test tests/*.test.mjs dsh-plugins/*/test/*.test.mjs deploy/m1-web/test/*.test.mjs  # 107 项
```

不用真密钥、不连外网。没装 dsh、没放书库时，依赖它们的用例会自动跳过。写法和测试矩阵见 [docs/spec/08_测试规范.md](docs/spec/08_测试规范.md)。

## 目录

```
scripts/        MCP 服务 chain_mcp.py（智能体的全部工具）、各工具模块、小工具命令行、启动器 run_beike_web.mjs
dsh-plugins/    6 个 dsh 插件：我的备课、小工具、书页/下载/PPT 栏/打印栏、模式选择、思维链卡片、生图把关
pptkit/         课件零件：24 种页型模板、主题、配图配音、导出 PPTX（export/ 是 Node 导出器）
config/         dsh 配置补丁：4 个模式、收紧配置
deploy/m1-web/  服务器部署：登录门（登录、注册、每人一份 dsh、密钥中转）、Docker、运维脚本
data/standard/  《国际中文教育中文水平等级标准》31 张表
data/kb/        书库（开源版留空，见里面的说明）
data/chain/     思维链地图（开源版只带骨架）
third_party/    笔顺数据、字体（各带许可说明）
tests/          Python 测试；pptkit/tests、dsh-plugins/*/test、deploy/m1-web/test 各有一套
docs/           规范和设计文档（见下）
```

## 文档

| 文档 | 内容 |
|---|---|
| [docs/spec/](docs/spec/README.md) | **功能与接口规范**（以代码为准，写测试按它） |
| [AGENTS.md](AGENTS.md) | 给开发者和编程智能体的工作约定 |
| [CHANGELOG.md](CHANGELOG.md) | 版本记录、LTS 约定 |
| [deploy/m1-web/README.md](deploy/m1-web/README.md) | 服务器部署、运维 |
| [docs/教案Word版式规范_2026-09-30.md](docs/教案Word版式规范_2026-09-30.md) | 教案 Word 版式 |
| [data/kb/README.md](data/kb/README.md)、[data/chain/README.md](data/chain/README.md) | 书库、思维链地图的格式和放法 |
| [pptkit/README.md](pptkit/README.md) | 课件零件 |

## 团队与维护

- 研发：北京语言大学 梁宇教授团队。
- 维护者：卢晓妍（北京语言大学）。

## 如何引用

> 梁宇, 卢晓妍, 等. 靓中文·备课智能体[CP/OL]. 北京: 北京语言大学, 2026[2026-12-19]. https://github.com/Lit-Chinese/beike-agent-open.

## 资助与著作权

- 北京语言大学研究生创新基金（中央高校基本科研业务费专项资金）项目成果（26YCX045）：“基于教学思维链的国际中文教师实训智能体构建与应用研究”，项目负责人：卢晓妍。
- 本系统核心技术“备课链”已登记计算机软件著作权（软著登字第 18322637 号），著作权人：北京语言大学。

## 基于的开源项目

- **DeepSeek Harness（dsh）**：本系统运行在 dsh 的网页版上，版本锁定为 **dsh-v0.2.1-rc.4**（提交 504a01a，2026-10-26），MIT 许可，版权归 DeepSeek，源码见 <https://github.com/deepseek-ai/deepseek-harness>。本仓库**不包含也不修改 dsh 的源码**：`scripts/setup_dsh.sh` 按 `DSH_VERSION` 从官方仓库拉取，本项目只通过配置补丁（`config/`）、插件（`dsh-plugins/`）、MCP 工具（`scripts/chain_mcp.py`）和外层登录门（`deploy/m1-web/`）来扩展它。
- 字体、汉字笔顺数据、三维模型、three.js 等随仓库带的第三方内容，来源和许可见 `third_party/*/NOTICE.md`。

## 许可与数据

- 本项目代码以 **MIT 许可证**开源（见 [LICENSE](LICENSE)）：可以自由使用、修改和分发，保留版权声明即可。
- 书库正文和思维链地图的具体内容不在开源范围内，原因见本页开头的“开源版说明”。
- 第三方数据和字体的许可见 `third_party/*/NOTICE.md`。
- 《国际中文教育中文水平等级标准》（GF 0025—2021）为国家语委发布的语言文字规范，`data/standard/` 是按其附表整理的数据。
- 技术问题联系：<luxiaoyanlucia@163.com>
