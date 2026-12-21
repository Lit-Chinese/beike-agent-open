# 备课系统网页版（M1）运行镜像
#
#   dsh（版本见仓库根目录 DSH_VERSION）+ Linux x86_64 的依赖
#   + 备课工具要的 Python 包（和仓库根目录 requirements.txt、requirements-dev.txt 对应）
#   + 中文字体（思源黑体、思源宋体；打印词卡的楷体：文鼎 PL 中楷、霞鹜文楷，都是开源、能装进 PDF 的）
#
# 构建上下文是服务器上的 /srv/beike-dsh-m1/build，其中 dsh/ 是 dsh 源码（含 lib/ 构建产物），
# 已经解开了 dsh-node_modules-linux-x64.tgz。依赖包不在服务器上下载（服务器公网下载慢时
# 装不动），而是在别处的 x86_64 Linux 容器里按 pnpm-lock 装好（node-pty 在那边编译），
# 打包传上来。系统包和 Python 包默认走阿里云内网镜像（在阿里云的机器上构建时用）。
#
# 备课系统自己的代码不进镜像，运行时从 /srv/beike-dsh-m1/app 只读挂进来，改完重启容器即生效。
#
#   docker build -t beike-dsh-m1:<dsh 提交号前 7 位> -f /srv/beike-dsh-m1/app/beike-dsh/deploy/m1-web/Dockerfile /srv/beike-dsh-m1/build
#
# 不在阿里云上构建时，把两个镜像参数换成公网地址：
#   --build-arg DEBIAN_MIRROR=mirrors.aliyun.com --build-arg PIP_INDEX=https://mirrors.aliyun.com/pypi/simple/
FROM node:22-bookworm-slim

ARG DEBIAN_MIRROR=mirrors.cloud.aliyuncs.com
ARG PIP_INDEX=http://mirrors.cloud.aliyuncs.com/pypi/simple/

# ps 给启动器判断旧进程用；中文字体给 Word、PDF 预览用；两种楷体给打印词卡（scripts/print_cards.py）用
RUN sed -i "s|deb.debian.org|${DEBIAN_MIRROR}|g" /etc/apt/sources.list.d/debian.sources \
 && apt-get update \
 && apt-get install -y --no-install-recommends python3 python3-pip git ca-certificates procps fonts-noto-cjk \
      fonts-arphic-ukai fonts-lxgw-wenkai \
 && rm -rf /var/lib/apt/lists/*

RUN pip3 install --break-system-packages --no-cache-dir -i ${PIP_INDEX} \
      --trusted-host "$(echo ${PIP_INDEX} | sed -E 's|^[a-z]+://([^/]+).*|\1|')" \
      python-docx python-pptx pypinyin pytest fpdf2==2.8.8 pypdfium2==5.13.0

COPY dsh/ /opt/dsh/

# dsh 自带的系统原生件只有 C 源码，要按平台编译（照 dsh 官方的 Linux 做法：装 musl-tools，跑它的 build 脚本）：
#   会话文件锁 system.node —— 缺了每轮对话都报 “Cannot find module …/linux-x64/bin/glibc/system.node”；
#   命令沙箱启动器 landlock-run —— 缺了“工作区内修改”模式下的命令跑不了。
# 编完卸掉编译器，镜像里只留编出来的文件。
RUN apt-get update \
 && apt-get install -y --no-install-recommends gcc libc6-dev musl-tools \
 && cd /opt/dsh/native/system \
 && /opt/dsh/node_modules/.bin/tsx scripts/build.ts \
 && node scripts/verify-launcher-binary.mjs packages/linux-x64 \
 && rm -rf .release \
 && apt-get purge -y --auto-remove gcc libc6-dev musl-tools \
 && rm -rf /var/lib/apt/lists/*

ENV BEIKE_DSH_REPO=/opt/dsh \
    DSH_TELEMETRY_MODE=DISABLED
WORKDIR /srv/state
