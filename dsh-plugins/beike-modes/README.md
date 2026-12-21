# 模式选择（beike-modes）

替换 dsh 自带的预设选择框：一级“简单任务 / 复杂任务”，复杂任务下二级“教案 / PPT / 游戏”。对话开始前才能换；新开对话默认用上次的模式。只有浏览器端。

接口：`docs/spec/03_网页插件.md` 第五节。测试：`node --test test/*.test.mjs`（需要 dsh 里的 jsdom、React）。
