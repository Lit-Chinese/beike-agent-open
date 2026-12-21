#!/bin/bash
# 在一台网络好的机器上（比如 Mac），用 x86_64 Linux 容器按 pnpm-lock 装好 dsh 依赖，打成包给服务器用。
# 服务器公网下载慢的时候，1.8G 的依赖没法在服务器上直接装。
#
#   sh deploy/m1-web/prepare-node-modules.sh <dsh 源码目录> <输出目录>
#
# 输出 <输出目录>/dsh-node_modules-linux-x64.tgz。传到服务器 /srv/beike-dsh-m1/build/，
# 在 build/dsh 里解开，再 docker build（见 README）。
# 本机设了 HTTPS_PROXY 时会让容器也走这个代理（127.0.0.1 换成 host.docker.internal）。
set -euo pipefail
SRC=$(cd "$1" && pwd)
OUT=$(mkdir -p "$2" && cd "$2" && pwd)
WORK=$(mktemp -d)
STORE="${PNPM_STORE:-$HOME/.cache/beike-pnpm-store-linux-x64}"
mkdir -p "$STORE"
rsync -a --exclude=node_modules "$SRC/" "$WORK/src/"

cat > "$WORK/install.sh" <<'INNER'
set -euo pipefail
export CI=true COREPACK_ENABLE_DOWNLOAD_PROMPT=0 COREPACK_NPM_REGISTRY=https://registry.npmmirror.com
corepack enable
mkdir -p /work && cp -a /src /work/dsh && cd /work/dsh
# pnpm 11 的超时等设置只认 pnpm-workspace.yaml（这里改的是副本）；默认 60 秒，大包下不完
printf "\nfetchTimeout: 1800000\nfetchRetries: 8\nnetworkConcurrency: 4\n" >> pnpm-workspace.yaml
printf "registry=https://registry.npmmirror.com/\n" > .npmrc
for attempt in 1 2 3; do
  pnpm install --frozen-lockfile --store-dir /store --registry=https://registry.npmmirror.com/ && break
  [ "$attempt" = 3 ] && exit 1; sleep 10
done
node apps/cli/lib/bin.js --version
find . -name node_modules -type d -prune > /tmp/nm.list
tar -czf /out/dsh-node_modules-linux-x64.tgz -T /tmp/nm.list
INNER

PROXY=$(python3 -c "
import os, urllib.parse as u
v = os.environ.get('HTTPS_PROXY') or os.environ.get('https_proxy') or ''
p = u.urlsplit(v)
if (p.hostname or '') in ('127.0.0.1', 'localhost'):
    auth = p.netloc.rsplit('@', 1)[0] + '@' if '@' in p.netloc else ''
    print(u.urlunsplit((p.scheme, auth + 'host.docker.internal' + (':' + str(p.port) if p.port else ''), p.path, '', '')))
else:
    print(v)
")
docker run --rm --platform linux/amd64 -e HTTPS_PROXY="$PROXY" -e HTTP_PROXY="$PROXY" -e NO_PROXY=localhost,127.0.0.1 \
  -v "$WORK/src:/src:ro" -v "$OUT:/out" -v "$STORE:/store" -v "$WORK/install.sh:/install.sh:ro" \
  node:22-bookworm-slim bash /install.sh
rm -rf "$WORK"
ls -la "$OUT/dsh-node_modules-linux-x64.tgz"
