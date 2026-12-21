# 小工具（beike-toolbox）

输入框旁的“小工具”：不经智能体直接管本课词表、查等级、加拼音、做练习、词卡、字帖、中文 UNO、部首卡。浏览器端调 `POST /api/beike.toolbox`，服务端带这节课的环境跑 `scripts/toolbox_cli.py`。“让助理继续改”把一句话交给简单任务模式。

接口：`docs/spec/03_网页插件.md` 第三节、`docs/spec/04_命令行.md` 第一节。测试：`node --test test/*.test.mjs`（teacher-flow 会真跑 toolbox_cli，需要字体和 dsh 里的 jsdom）。
