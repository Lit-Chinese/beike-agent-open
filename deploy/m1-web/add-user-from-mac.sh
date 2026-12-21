#!/bin/sh
# 在 Mac 的“终端”里运行：给备课系统网页版加登录账号、改密码、删账号、看有哪些账号。
#   sh deploy/m1-web/add-user-from-mac.sh root           加 root（已经有了就是改密码）
#   sh deploy/m1-web/add-user-from-mac.sh list           看有哪些账号
#   sh deploy/m1-web/add-user-from-mac.sh remove 名字     删一个账号
#   sh deploy/m1-web/add-user-from-mac.sh admin 名字      把已有的账号标成管理员（登录后开 /__gate/admin 看所有人的情况）；unadmin 去掉
#   sh deploy/m1-web/add-user-from-mac.sh batch 001 010   一次建 001、002……010 这批账号，用同一个密码
#   sh deploy/m1-web/add-user-from-mac.sh each 001 010    一次建这批账号，每个账号逐个输自己的密码
# 密码在这个终端里输两遍，屏幕上不显示；不会进聊天窗口、日志和 git。服务器上只存加盐的摘要（scrypt），没有明文。
# 改了密码，这个账号原来在各处的登录都作废；不用重启服务。
# 第一次加账号时，服务器上的登录门要是还没打开（还在用登录链接），会顺便打开它（服务重启约 10 秒），再打开登录页。
set -eu
KEY="$HOME/.ssh/id_ed25519_beike"
SERVER="root@your-server.example.com"
TOOL="node /srv/app/beike-dsh/deploy/m1-web/gate-user.mjs"
case "${1:-root}" in
  list) exec ssh -i "$KEY" "$SERVER" "docker exec beike-dsh-m1 $TOOL list" ;;
  batch)
    # 一次建 001—010 这样的一批账号、同一个密码。密码只在这个终端里输两遍（不显示），
    # 经加密的 SSH 交给服务器上的 gate-user.mjs（从标准输入读两遍），不进命令行参数、日志和聊天
    from="${2:-}"; to="${3:-}"
    case "$from$to" in ''|*[!0-9]*) echo "用法：sh add-user-from-mac.sh batch 001 010"; exit 1 ;; esac
    width=${#from}
    [ -t 0 ] || { echo "要在“终端”窗口里运行，才能输密码。"; exit 1; }
    printf "这批账号共用的密码（至少 8 位，屏幕上不显示）："; stty -echo; read -r pw; stty echo; echo
    printf "再输一遍："; stty -echo; read -r pw2; stty echo; echo
    [ "$pw" = "$pw2" ] || { echo "两遍不一样，没建。"; exit 1; }
    [ ${#pw} -ge 8 ] || { echo "密码至少 8 位，刚才是 ${#pw} 位，没建。"; exit 1; }
    n=$(expr "$from" + 0); last=$(expr "$to" + 0)   # 去掉前面的 0：001 → 1
    while [ "$n" -le "$last" ]; do
      user=$(printf "%0${width}d" "$n")
      printf '%s\n%s\n' "$pw" "$pw" | ssh -i "$KEY" "$SERVER" "docker exec -i beike-dsh-m1 $TOOL add $user" | tail -1
      n=$((n + 1))
    done
    pw=; pw2=
    echo "建好了。登录地址：http://your-server.example.com:8095（账号 $from 到 $to）"
    exit 0 ;;
  each)
    # 这批账号每个一个密码。逐个问：轮到哪个账号就输它的密码两遍（不显示），
    # 同样经 SSH 的标准输入交给 gate-user.mjs，不进命令行参数、日志和聊天
    from="${2:-}"; to="${3:-}"
    case "$from$to" in ''|*[!0-9]*) echo "用法：sh add-user-from-mac.sh each 001 010"; exit 1 ;; esac
    width=${#from}
    [ -t 0 ] || { echo "要在“终端”窗口里运行，才能输密码。"; exit 1; }
    n=$(expr "$from" + 0); last=$(expr "$to" + 0)
    while [ "$n" -le "$last" ]; do
      user=$(printf "%0${width}d" "$n")
      while :; do
        printf "账号 %s 的密码（至少 8 位，屏幕上不显示）：" "$user"; stty -echo; read -r pw; stty echo; echo
        printf "再输一遍："; stty -echo; read -r pw2; stty echo; echo
        [ "$pw" = "$pw2" ] || { echo "两遍不一样，这个账号重输。"; continue; }
        [ ${#pw} -ge 8 ] || { echo "密码至少 8 位，刚才是 ${#pw} 位，这个账号重输。"; continue; }
        break
      done
      printf '%s\n%s\n' "$pw" "$pw" | ssh -i "$KEY" "$SERVER" "docker exec -i beike-dsh-m1 $TOOL add $user" | tail -1
      n=$((n + 1))
    done
    pw=; pw2=
    echo "建好了。登录地址：http://your-server.example.com:8095（账号 $from 到 $to）"
    exit 0 ;;
  remove) action=remove; user="${2:-}" ;;
  admin|unadmin)
    case "${2:-}" in ''|*[!A-Za-z0-9_.-]*) echo "用法：sh add-user-from-mac.sh admin 账号名"; exit 1 ;; esac
    exec ssh -i "$KEY" "$SERVER" "docker exec beike-dsh-m1 $TOOL $1 $2" ;;
  *) action=add; user="${1:-root}" ;;
esac
case "$user" in
  ''|*[!A-Za-z0-9_.-]*) echo "用户名只能用字母、数字和 _ . -，比如 root。"; exit 1 ;;
esac
if [ "$action" = add ] && [ ! -t 0 ]; then echo "要在“终端”窗口里运行，才能输密码。"; exit 1; fi
ssh -t -i "$KEY" "$SERVER" "docker exec -it beike-dsh-m1 $TOOL $action $user" || exit 1
[ "$action" = add ] || exit 0

# 第一次加账号：服务器上的登录门还没打开（还在用登录链接）就打开它——容器按新配置重启，约 10 秒
if ! ssh -i "$KEY" "$SERVER" "docker inspect -f '{{.Config.Cmd}}' beike-dsh-m1 | grep -q gate.mjs"; then
  echo "打开登录门：服务重启，约 10 秒……"
  ssh -i "$KEY" "$SERVER" "cd /srv/beike-dsh-m1/app/beike-dsh/deploy/m1-web && docker compose -p beike-dsh-m1 up -d" || exit 1
fi
PUBLIC="http://your-server.example.com:8095"
for i in $(seq 40); do
  [ "$(curl -s -m 5 -o /dev/null -w '%{http_code}' "$PUBLIC/login")" = 200 ] && break
  sleep 2
done
if [ "$(curl -s -m 5 -o /dev/null -w '%{http_code}' "$PUBLIC/login")" != 200 ]; then
  echo "登录页没打开（可能还在启动）。过一会儿再开 $PUBLIC ；还不行就在服务器上看 docker compose -p beike-dsh-m1 logs。"
  exit 1
fi
echo "好了：打开 $PUBLIC ，用 $user 和刚才的密码登录。别的电脑、手机直接开这个地址。"
command -v open >/dev/null 2>&1 && open "$PUBLIC/login"
exit 0
