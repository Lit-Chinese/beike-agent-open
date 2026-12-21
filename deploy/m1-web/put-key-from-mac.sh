#!/bin/sh
# 把密钥放到服务器上，启动（或按新密钥重启）备课系统网页版，最后打开登录页。
#   sh deploy/m1-web/put-key-from-mac.sh          用这台 Mac 上存好的密钥
#   sh deploy/m1-web/put-key-from-mac.sh --ask    换新密钥：在“终端”窗口里粘贴（不显示；直接回车＝用存好的）
# 放哪几把：
#   DeepSeek（必须）：读本机 dsh 存的 ~/.dsh/.credentials.yaml
#   百炼 DASHSCOPE_API_KEY（课件配图、朗读用）：读仓库根目录的 .env，本机没有就不放
#   Pexels、Pixabay（图库，可选）：仓库根目录 .env 里有就一起放
# 密钥只在两台机器之间传，不显示在屏幕上，也不进 git。服务器上存在 /srv/beike-dsh-m1/secrets.env，只有 root 能读。
# 密钥不要贴进聊天窗口，换新密钥用 --ask。
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
cd "$HERE/../.."
KEY="$HOME/.ssh/id_ed25519_beike"
SERVER="root@your-server.example.com"

ASK_DEEPSEEK=""
ASK_DASHSCOPE=""
if [ "${1:-}" = "--ask" ]; then
  if [ ! -t 0 ]; then echo "要在“终端”窗口里运行，才能粘贴密钥。"; exit 1; fi
  trap 'stty echo 2>/dev/null' EXIT
  trap 'stty echo 2>/dev/null; exit 130' INT
  ask() {
    printf '%s' "$1" >&2
    stty -echo
    IFS= read -r answer || answer=""
    stty echo
    printf '\n' >&2
    printf '%s' "$answer"
  }
  ASK_DEEPSEEK=$(ask "DeepSeek 密钥（粘贴后回车，屏幕上不显示；直接回车＝用这台 Mac 上 dsh 存的）：")
  ASK_DASHSCOPE=$(ask "百炼（通义千问）密钥（同上；直接回车＝用仓库根目录 .env 里的）：")
fi

BEIKE_REPO="$(cd "$HERE/../.." && pwd)" BEIKE_ASK_DEEPSEEK="$ASK_DEEPSEEK" BEIKE_ASK_DASHSCOPE="$ASK_DASHSCOPE" node -e '
const fs = require("node:fs")
const asked = { DEEPSEEK_API_KEY: process.env.BEIKE_ASK_DEEPSEEK.trim(), DASHSCOPE_API_KEY: process.env.BEIKE_ASK_DASHSCOPE.trim() }
let key = asked.DEEPSEEK_API_KEY
if (!key) {
  const yaml = require("node:module").createRequire((process.env.BEIKE_DSH_REPO || process.env.BEIKE_REPO + "/.local/dsh") + "/package.json")("js-yaml")
  const file = require("node:os").homedir() + "/.dsh/.credentials.yaml"
  key = fs.existsSync(file) ? yaml.load(fs.readFileSync(file, "utf8"))?.refs?.DEEPSEEK_API_KEY : ""
}
if (!key) { console.error("没有 DeepSeek 密钥：这台 Mac 的 dsh 里没存，也没粘贴。"); process.exit(1) }
const lines = ["DEEPSEEK_API_KEY=" + key]
const envFile = process.env.BEIKE_REPO + "/.env"
const env = fs.existsSync(envFile) ? fs.readFileSync(envFile, "utf8") : ""
for (const name of ["DASHSCOPE_API_KEY", "PEXELS_API_KEY", "PIXABAY_API_KEY"]) {
  const m = env.match(new RegExp("^" + name + "=(.+)$", "m"))
  const value = asked[name] || (m ? m[1].trim().replace(/^["\x27]|["\x27]$/g, "") : "")
  if (value) lines.push(name + "=" + value)
}
if (lines.some(line => /\s/.test(line))) { console.error("密钥里不能有空格或换行，请重新复制。"); process.exit(1) }
for (const name of ["DEEPSEEK_API_KEY", "DASHSCOPE_API_KEY"]) if (asked[name]) console.error(name + "：用刚粘贴的")
process.stdout.write(lines.join("\n") + "\n")
' | ssh -i "$KEY" "$SERVER" '
set -e
umask 077
tmp=$(mktemp /srv/beike-dsh-m1/.secrets.XXXXXX)
cat > "$tmp"
if ! grep -q "^DEEPSEEK_API_KEY=." "$tmp"; then rm -f "$tmp"; echo "没收到密钥，服务器上什么都没改。"; exit 1; fi
mv "$tmp" /srv/beike-dsh-m1/secrets.env
for name in DEEPSEEK_API_KEY DASHSCOPE_API_KEY PEXELS_API_KEY PIXABAY_API_KEY; do
  if grep -q "^$name=." /srv/beike-dsh-m1/secrets.env; then echo "  $name：已放"; else echo "  $name：本机没有，没放"; fi
done
echo "密钥已放到服务器，正在启动……"
cd /srv/beike-dsh-m1/app/beike-dsh/deploy/m1-web
docker compose -p beike-dsh-m1 up -d
'
# 接着等服务起来、打开登录页
sh "$HERE/open-from-mac.sh"
