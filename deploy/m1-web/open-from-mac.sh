#!/bin/sh
# 在自己电脑上打开服务器上的备课系统网页版。
#   sh deploy/m1-web/open-from-mac.sh            用默认浏览器
#   sh deploy/m1-web/open-from-mac.sh Safari     指定浏览器（也可以是 "Google Chrome"、"Microsoft Edge"）
#
# 进门要用户名和密码（登录门 gate.mjs）：任何电脑、手机打开
# http://your-server.example.com:8095 输账号、密码就行。账号用 add-user-from-mac.sh 加、改密码。
# 公网地址不通时（比如云服务器的安全组没放行 8095），自动退回 SSH 隧道 + http://localhost:8095。
KEY="$HOME/.ssh/id_ed25519_beike"
SERVER="root@your-server.example.com"
PUBLIC="http://your-server.example.com:8095"
APP="${1:-}"

if curl -s -m 6 -o /dev/null "$PUBLIC/login"; then
  BASE="$PUBLIC"
else
  echo "公网地址 $PUBLIC 暂时不通（服务器的安全组（防火墙）可能还没放行 8095），先走 SSH 隧道。"
  if ! lsof -nP -iTCP:8095 -sTCP:LISTEN >/dev/null 2>&1; then
    ssh -i "$KEY" -f -N -o ExitOnForwardFailure=yes -o ServerAliveInterval=30 -L 8095:127.0.0.1:8095 "$SERVER" || exit 1
  fi
  BASE="http://localhost:8095"
fi

URL="$BASE/"
if command -v open >/dev/null 2>&1 && { if [ -n "$APP" ]; then open -a "$APP" "$URL"; else open "$URL"; fi; }; then
  echo "已在${APP:-默认浏览器}里打开 $BASE ：输用户名和密码登录。别的电脑、手机直接开这个地址就行。"
else
  echo "在浏览器里打开：$URL"
fi
