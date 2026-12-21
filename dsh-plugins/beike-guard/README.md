# 生图把关（beike-guard）

一轮里生图超过 6 张（`BEIKE_IMAGE_LIMIT`）先问老师，之后每 6 张问一次；老师拒绝过或连续两次失败就停。钩在 dsh 的 `tools/pre-execute`，只管 `mcp__beike_lookup__media_image`。只有服务端。

接口：`docs/spec/03_网页插件.md` 第七节。测试：`node --test test/*.test.mjs`。
