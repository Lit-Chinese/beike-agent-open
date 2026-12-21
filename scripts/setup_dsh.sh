#!/bin/sh
# 把本项目用的 DeepSeek Harness（dsh）装到 .local/dsh（不进 git）。版本锁在仓库根目录的 DSH_VERSION。
#
#   sh scripts/setup_dsh.sh                 从 GitHub 拉 DSH_VERSION 那个标签，装依赖、编译（要 Node ≥ 22.19，几分钟）
#   sh scripts/setup_dsh.sh --link 路径      本机已经有编译好的同版本 dsh：只做一个链接，不重新装
#
# 装好以后 scripts/run_beike_web.mjs、tests/ 和 dsh-plugins/*/test 都默认从 .local/dsh 找 dsh；
# 也可以不装在这里，用环境变量 BEIKE_DSH_REPO 指到别处。服务器上的镜像把 dsh 放在 /opt/dsh（见 deploy/m1-web/Dockerfile）。
set -eu
HERE=$(cd "$(dirname "$0")/.." && pwd)
TAG=$(tr -d ' \n' < "$HERE/DSH_VERSION")
TARGET="$HERE/.local/dsh"
mkdir -p "$HERE/.local"

if [ "${1:-}" = "--link" ]; then
  SRC=$(cd "${2:?要给出已有 dsh 的路径}" && pwd)
  [ -f "$SRC/apps/cli/lib/bin.js" ] || { echo "$SRC 里没有编译好的 dsh（缺 apps/cli/lib/bin.js）"; exit 1; }
  rm -f "$TARGET"; ln -s "$SRC" "$TARGET"
  echo "已链接：.local/dsh → $SRC（请确认它是 $TAG）"
  exit 0
fi

if [ -e "$TARGET" ]; then echo ".local/dsh 已经有了；要重装先删掉它。"; exit 1; fi
git clone --depth 1 --branch "$TAG" https://github.com/deepseek-ai/deepseek-harness.git "$TARGET"
cd "$TARGET"
# dsh 锁定的包管理器是 pnpm 11.28.5（package.json 的 packageManager）；没有 corepack 时用 npx 现取
npx --yes pnpm@11.28.5 install --frozen-lockfile
npx --yes pnpm@11.28.5 run build
echo "dsh $TAG 装好了：$TARGET"
