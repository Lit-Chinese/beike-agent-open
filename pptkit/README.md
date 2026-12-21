# pptkit：课件零件包

做课件用的零件：

- 页型模板；
- 主题；
- 版式检查；
- 导出和验收；
- 配图和配音。

这里只有零件，没有对话调度：谁来拟大纲、什么时候确认、先做哪一页，由 `scripts/ppt_tools.py` 管。

## 版式核心

| 文件 | 做什么 |
|---|---|
| `ppt_template_engine.py` | 24 种页型 + 兜底版式（dynamic）的模板；三套主题（黛山、墨蓝、敦煌）；`build_slide`、`build_deck`、`select_theme` |
| `ppt_outline_contract.py` | 大纲合同：冻结、校验、SHA-256 |
| `ppt_theme_policy.py` | 老师点的主题是哪套 |
| `ppt_template_quality.py` | 静态质检（字数超框等） |
| `ppt_blueprint_agent.py` | 各页型的槽位说明（`TEMPLATE_SLOT_SPECS`）、单页校验；“另调模型填内容”也在这里（可选） |
| `ppt_delivery_projection.py` | 局部修改只交付改过的页时的元数据 |
| `llm.py` | 模型调用（只给可选的“另调模型填内容”用） |
| `acceptance.py` | 最低交付验收：真文件、能打开、能读回、可编辑、页数对 |
| `deck_export.py` | 场景 JSON → PPTX；带媒体导不出来就去掉媒体再导 |
| `export/export-teacher-deck.mjs` | Node 导出器（pptxgenjs） |
| `sample_jintianjihao.py` | 样张《今天几号》30 页，给测试用 |

## 配图配音

| 文件 | 做什么 |
|---|---|
| `ppt_media_filler.py` | 配图框换成真图、朗读位放小喇叭；缺了只提醒、照样交付 |
| `image_library.py`、`openmoji.py`、`arasaac.py`、`pexels.py`、`pixabay.py`、`wikimedia_commons.py` | 先查图库（顺序 OpenMoji → ARASAAC → Pixabay → Pexels → Wikimedia；Pexels、Pixabay 要密钥） |
| `image_agent.py` | 图库查不到就用百炼 qwen-image 生成（`QWEN_IMAGE_MODEL`，默认 `qwen-image-2.0`） |
| `audio_agent.py`、`wav_integrity.py`、`audio_lifecycle.py`、`audio_requirements.py` | 百炼 qwen3-tts 朗读（`QWEN_TTS_MODEL`，默认 `qwen3-tts-flash`，音色 Cherry） |
| `media_common.py`、`model_gateway.py` | 网络请求、密钥读取、文本清洗 |
| `ppt_template_pipeline.py` | 逐页流水线（填内容 → 套模板 → 配图朗读 → 存断点；续做、兜底版式） |
| `assets/openmoji/openmoji-17.0.0.json` | OpenMoji 图标索引（1.7 MB，免得每次联网下） |

密钥：`DASHSCOPE_API_KEY`（生图、朗读），可选 `PEXELS_API_KEY`、`PIXABAY_API_KEY`。服务器外网慢时，建议 `WIKIMEDIA_ENABLED=false`、`ARASAAC_RESOLUTION=500`。

几处约定：

- 不探测 OpenMAIC，直接调百炼。
- 不用 macOS `say` 本机语音降级。服务器上没有这个命令；在 Mac 上测试时它会把云端失败掩盖掉，所以云端失败就如实报失败。
- 图标缓存放在可写的临时目录，因为容器里的代码目录是只读的；可以用 `BEIKE_MEDIA_CACHE` 改位置。
- 搜图、生图的描述不带“图片占位”四个字；配上图后撤掉“建议比例……”那行规格说明，辅助图降级后也撤。

参考速度：百炼生图一张约 8—9 秒（1664×928 的 PNG，约 1.7 MB），朗读一段约 2 秒；导出后图片和 WAV 都在 PPTX 里。图库不一定搜得中：OpenMoji 只认一本小词典里的英文词，Pexels、Pixabay 要密钥。多半靠生成。

## 接进 PPT 工作区

工具在 `scripts/ppt_tools.py`，由 `scripts/chain_mcp.py` 登记为“ppt”分组。`config/dsh-beike-workspaces.patch.yml` 里 PPT 工作区用这个分组，工具超时放宽到 5 分钟。百炼、图库的密钥要在配置里点名转交：dsh 会删掉像密钥的环境变量名。

| 工具 | 做什么 |
|---|---|
| `ppt_catalog` | 24 种页型各放什么内容（写给填内容模型看的说明原文）、能不能配图和朗读、三套主题 |
| `ppt_outline` | 存大纲草稿：每页选页型，写标题、教学目的、内容提要、要不要配图。用大纲合同校验并冻结 |
| `ppt_page` | 按确认过的大纲做一页：智能体按页型填内容，这里校验、排版、配图配音，做完一页存一页。做过的页再做一次就是改这一页 |
| `ppt_export` | 把做好的页导出成 PPTX，放在任务文件夹 `PPT/课件_<课题>_第N版.pptx`，旧版留着。没做完的页如实标成未完成稿；导出后过交付验收 |
| `ppt_status` | 大纲状态、已做和剩下的页、导出过的版本 |

**确认大纲只能由学生点。** 智能体没有确认的工具。对话里的大纲卡片由网页插件 `dsh-plugins/beike-reader` 画，上面有“确认大纲并开始做”按钮：

1. 按钮调 `/api/beike.ppt-confirm`，服务端再调 `scripts/ppt_tools.py confirm`，只认启动时绑定的任务；
2. 然后替学生在对话里发一句“大纲确认了，开始逐页做吧。”。

大纲改过要重新确认。

**每页内容由 PPT 工作区的智能体自己写。** 它读过教案，这里只按页型校验（`_validate_page_candidate`）：

- 内容提要里用引号写的原话必须出现；
- 要能排进模板；
- 不能超框。

另调一个模型来填内容、再过一道语义审查的零件（`ppt_blueprint_agent.fill_page_slots`）留着没接，需要时可以换上。

状态放在任务运行目录的 `ppt/` 下：`outline.json`、`deck.json`、`media/`。

部署后在容器里跑冒烟检查 `scripts/ppt_smoke.py`：它像 dsh 那样起工具，用临时任务把样张 30 页从大纲走到导出。没放百炼密钥时，配图、朗读只提醒。

## 模型和朗读

- **模型**：配音 `qwen3-tts-flash`（带朗读指令的 `qwen3-tts-instruct-flash` 百炼已下线；这个不认朗读要求，见 `scripts/media_profile.py`）。生图 `qwen-image-2.0`，出 1024 宽的图，生图前不用 DeepSeek 整理提示词（`PPT_IMAGE_PLANNER=off`），一张约 3.5 秒；`qwen-image-2.0-pro` 要 60—75 秒。z-image-turbo、wan2.6-t2i 约 5.5 秒，爱把字画进图里；wan2.2-t2i-flash 约 7 秒。配图描述里不带《课名》，带的话，关掉改写时模型会把课名画成大字。这些在 `scripts/media_profile.py` 里定，pptkit 代码里的默认是 `qwen-image-2.0`、`qwen3-tts-flash`。要换，在启动环境里设 `QWEN_IMAGE_MODEL`、`QWEN_TTS_MODEL`。
- **课堂朗读指令**：`ppt_media_filler.READING_INSTRUCTIONS` 按模板登记的读法给默认指令。例如生词放慢、声调读足，例句和课文稍慢、句间停顿。`ppt_page` 可带 `reading_style`（这一页另外怎么读），加在默认指令后面。指令只发给 Instruct 系列模型（`audio_agent.supports_instructions`），其他模型照原样读。
- **生图前整理提示词**（可选）：用 `deepseek-v4-flash` 把配图描述整理成专业提示词。配置里转交 `DEEPSEEK_API_KEY`，没有就按原描述出图。
- **模型对照** `scripts/ppt_media_ab.py`：同一句提示词、同一尺寸出图，同一段课文配音，并用语音识别写出实际读了什么。对照的结论：
  - 出图：Pro 画面里的汉字、数字清楚得多，`qwen-image-2.0` 常画出乱码数字；但 Pro 一张约 60–75 秒，后者约 6 秒。
  - 配音：两者读汉字内容一致；带指令的读得更慢、停顿更明显。
  - **Instruct 配音拿到纯拼音会乱编一大段内容**；`qwen3-tts-flash` 把 jiǎng/jiàng 都读成“讲”。所以辨音对比页读提示里的汉字，只有拼音的朗读不配音，只提醒。

## 有回归测试的几处

- **图库图片要导得出来**：图片署名的语义角色 `citation.image` 在导出器的白名单里。
- **图标不被拉伸**：导出器认 `fit: contain`。
- **“去掉媒体再导”**：语义地图同步清理。
- **不用 sharp**：喇叭图标是现成的图，省掉一个要下载原生程序的依赖。
- **例句朗读不多一个句号**：问句后面不拼出“你叫什么名字？。”。
- **辨音对比读汉字**：见上一节。

测试在 `pptkit/tests/test_deck_export.py`、`pptkit/tests/test_migration_media.py`。

## 装导出器

导出器依赖 `pptxgenjs@4.0.1`。它是纯 JavaScript，不用编译，和操作系统无关：

```sh
cd pptkit/export && npm install --no-audit --no-fund
```

`node_modules/` 不进 git。服务器外网慢时，可以在本机装好后打包传上去，见 `deploy/m1-web/README.md`。

## 测试

pptkit 的测试用 pytest 写：

```sh
python3 -m pytest pptkit/tests -q
```

`tests/test_pptkit.py` 会在 unittest 全套里顺带跑它。
