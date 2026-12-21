# 我的备课（beike-lessons）

一节课 = 侧边栏里的一个工作区 = 备课目录下的一个文件夹（教案、PPT、游戏、资料）。这个插件负责：“新建一节课”只填课名、找回拿掉的课、改课名；把对话所在那节课的编号写进系统提示（`{{beike_lesson}}`、`{{beike_cwd}}`）；智能体调 beike 工具时核对 `task_id` 是不是这节课（不是就拒绝）。`lib/lessons.js` 是 lessons、toolbox、reader 三个插件共用的课程模块。

接口：`docs/spec/03_网页插件.md` 第一、二节。测试：`node --test test/*.test.mjs`。
