# 备课系统网页版 · 服务器部署说明

用 Docker 在一台 Linux 服务器（x86_64）上跑备课系统网页版：容器里是 dsh（版本见仓库根目录 `DSH_VERSION`）、本项目的启动器和一层登录门。所有依赖都装在容器里（Node 22、Python 包、中文字体），服务器系统本身不用加装别的。

本目录的 compose 文件和三个 `*-from-mac.sh` 脚本里写的是一套示例值：目录 `/srv/beike-dsh-m1`、服务器地址 `your-server.example.com`、端口 `8095`、SSH 密钥 `~/.ssh/id_ed25519_beike`、容器名 `beike-dsh-m1`。部署时请按自己的情况改这些文件。

## 一、目录约定（示例）

| 东西 | 位置 |
|---|---|
| 程序目录（只读挂进容器的 `/srv/app`） | `/srv/beike-dsh-m1/app` |
| 本仓库的内容 | `/srv/beike-dsh-m1/app/beike-dsh`（compose 里的启动命令按这个路径写） |
| dsh 源码和依赖（构建镜像的上下文） | `/srv/beike-dsh-m1/build`，其中 `dsh/` 是 dsh 源码 |
| 会话、设置、备课任务文件夹、备课工具运行记录、账号（挂进容器的 `/srv/state`） | `/srv/beike-dsh-m1/state` |
| 模型密钥（只有 root 能读，不进 git） | `/srv/beike-dsh-m1/secrets.env` |
| 镜像 / 容器 / Compose 项目名 | `beike-dsh-m1:<dsh 提交号>` / `beike-dsh-m1` / `beike-dsh-m1` |
| 端口 | 对外 `8095`。容器里 dsh 在 127.0.0.1:3090，登录门 `gate.mjs` 在 3091 收请求转给它 |

把仓库放到程序目录时，只拷 git 跟踪的文件（例如 `git archive`），不要把本机的 `.env`、`.local/`、`node_modules` 带上去。

## 二、构建镜像

dsh 的依赖约 1.8G。服务器下载慢时，可以在网络好的机器上用 `prepare-node-modules.sh` 在 x86_64 Linux 容器里按 pnpm-lock 装好、打包，再传到服务器解开。

```sh
# 在自己电脑上、仓库根目录。dsh 源码在 .local/dsh（由 scripts/setup_dsh.sh 准备）
sh deploy/m1-web/prepare-node-modules.sh .local/dsh /tmp/beike-out
# 传源码（不带 node_modules）和依赖包
rsync -az --delete --exclude=node_modules .local/dsh/ root@your-server.example.com:/srv/beike-dsh-m1/build/dsh/
rsync --partial /tmp/beike-out/dsh-node_modules-linux-x64.tgz root@your-server.example.com:/srv/beike-dsh-m1/build/
```

```sh
# 在服务器上：解开依赖，构建镜像
cd /srv/beike-dsh-m1/build && tar -xzf dsh-node_modules-linux-x64.tgz -C dsh
docker build -t beike-dsh-m1:<dsh 提交号> -f /srv/beike-dsh-m1/app/beike-dsh/deploy/m1-web/Dockerfile /srv/beike-dsh-m1/build
```

- Dockerfile 里系统包和 Python 包默认走阿里云内网镜像源（只在阿里云的机器上可用）。在别处构建时用 `--build-arg DEBIAN_MIRROR=… --build-arg PIP_INDEX=…` 换成能访问的源，写法见 Dockerfile 开头的注释。
- 镜像标签要和 `docker-compose.yml`、`docker-compose.test.yml` 里的 `image:` 一致。
- 升级 dsh：改 `DSH_VERSION`，重做上面两步，换一个镜像标签，再改 compose 里的 `image:`。旧标签的镜像留着，要退回就把标签改回去再 `up -d`。

### 课件导出器的依赖（pptkit/export/node_modules）

PPT 导出 .pptx 用 Node 的 pptxgenjs。它是纯 JavaScript，没有要按平台编的原生件，在别的机器上装好的可以直接拿到服务器用。`node_modules/` 不进 git，可以在服务器上直接 `npm ci`，也可以在自己电脑上装好打包传上去：

```sh
# 在自己电脑上。macOS 上加 COPYFILE_DISABLE=1，不让 ._ 开头的附属文件打进包
cd pptkit/export && npm ci
COPYFILE_DISABLE=1 tar -czf /tmp/pptkit-export-node_modules.tgz node_modules
scp /tmp/pptkit-export-node_modules.tgz root@your-server.example.com:/tmp/
```

```sh
# 在服务器上。容器把整个程序目录挂进去，解开就生效，不用重建镜像
cd /srv/beike-dsh-m1/app/beike-dsh/pptkit/export && rm -rf node_modules && tar -xzf /tmp/pptkit-export-node_modules.tgz
```

## 三、放密钥

把 `secrets.env.example` 复制成 `/srv/beike-dsh-m1/secrets.env`，填上密钥后 `chmod 600`。`DEEPSEEK_API_KEY` 必须有；`DASHSCOPE_API_KEY`（阿里百炼：配图、朗读、备用模型）、`PEXELS_API_KEY`、`PIXABAY_API_KEY`（图库）可选。

也可以用 `put-key-from-mac.sh` 从自己的 Mac 传：它读本机 dsh 存的 DeepSeek 密钥（`~/.dsh/.credentials.yaml`）和仓库根目录 `.env` 里的其他几把，经 SSH 写到服务器的 `secrets.env`，屏幕上不显示；然后启动（或重启）服务，并打开登录页。

```sh
sh deploy/m1-web/put-key-from-mac.sh          # 用本机存好的密钥
sh deploy/m1-web/put-key-from-mac.sh --ask    # 换新密钥：在终端里逐个粘贴（不显示；直接回车＝用本机存好的）
```

## 四、启动和日常操作（在服务器上）

```sh
cd /srv/beike-dsh-m1/app/beike-dsh/deploy/m1-web
docker compose -p beike-dsh-m1 up -d        # 启动；改了配置后再执行一次等于按新配置重启
docker compose -p beike-dsh-m1 restart      # 只重启
docker compose -p beike-dsh-m1 logs -f      # 看日志（Ctrl+C 退出）
docker compose -p beike-dsh-m1 down         # 停掉
```

改完代码的生效方式：

- 插件画面（如 `dsh-plugins/chain-cards/lib/client.js`）：刷新网页即可。
- 备课工具（`scripts/chain_mcp.py` 等）：新建会话才生效。
- 配置和人设（`config/*.patch.yml`）、启动器：要重启容器。

在自己的 Mac 上可以用 `open-from-mac.sh` 打开登录页；公网地址不通时（比如云服务器的安全组没放行端口），它会自动退回 SSH 隧道，改开 `http://localhost:8095`：

```sh
sh deploy/m1-web/open-from-mac.sh           # 用默认浏览器
sh deploy/m1-web/open-from-mac.sh Safari    # 指定浏览器
```

### 测试副本

`docker-compose.test.yml` 是另一套互不影响的容器（项目名 `beike-dsh-m1-test`，程序目录 `test-app`、数据目录 `state-test`，只开在服务器本机 `127.0.0.1:8096`，经 SSH 隧道访问）。换 dsh 版本、上新功能之前可以先在这里试，用法见该文件开头的注释。

## 五、登录门和账号

dsh 只肯监听 127.0.0.1，并且自带的登录是“每次启动换一条的登录链接 → 30 天的 cookie”。容器里由登录门 `gate.mjs` 对外收请求：没登录的给登录页，登录了才转给 dsh；dsh 自己的登录由门在服务器这边替用户办好，所以服务重启、登录链接换了，已经登录的人不受影响，登录链接也不用往外发。

- **加账号、改密码**（在 Mac 的终端里运行；密码输两遍，屏幕上不显示，服务器上只存 scrypt 加盐摘要）：

  ```sh
  sh deploy/m1-web/add-user-from-mac.sh root          # 加 root；已经有了就是改密码，原来的登录都作废
  sh deploy/m1-web/add-user-from-mac.sh list          # 有哪些账号
  sh deploy/m1-web/add-user-from-mac.sh remove 名字    # 删账号
  sh deploy/m1-web/add-user-from-mac.sh admin 名字     # 把已有的账号标成管理员；unadmin 去掉
  sh deploy/m1-web/add-user-from-mac.sh batch 001 010  # 一次建 001—010，同一个密码
  sh deploy/m1-web/add-user-from-mac.sh each 001 010   # 同上，但每个账号逐个输自己的密码
  ```

  这个脚本经 SSH 在容器里运行 `gate-user.mjs`（`add`、`passwd`、`remove`、`list`、`admin`、`unadmin`），也可以直接在服务器上 `docker exec -it beike-dsh-m1 node /srv/app/beike-dsh/deploy/m1-web/gate-user.mjs add 名字`。账号存在 `state/gate/users.json`，只有 root 能读；加人、改密码马上生效，不用重启。
- **管理员后台**：`root`（`BEIKE_GATE_OWNER`）和标成管理员的账号登录后可以开 `/__gate/admin`，看账号和在线情况、每人的课和文件、每段对话。
- **记住我**：登录页上勾了，这台浏览器记住 30 天；不勾，关掉浏览器就退出。侧栏底下有“退出登录”。
- **防猜密码**：同一个地址 10 分钟里错 5 次、同一个账号错 10 次，就锁 10 分钟。门的日志（`docker compose -p beike-dsh-m1 logs`）里记着谁、从哪登录成没成，不记密码。
- **不用登录门**：把 `docker-compose.yml` 启动命令里的 `gate.mjs` 换成 `forward.mjs`（原样转发），就回到 dsh 自带的登录链接。

## 六、对公网开放

- `docker-compose.yml` 的端口映射是对外 `8095`；只想本机访问就写成 `127.0.0.1:8095:3091`。
- dsh 只认 localhost 和明确列出的地址，别的一律拒绝。用公网地址访问时，启动命令里的 `--trusted-host 地址:端口` 和环境变量 `BEIKE_TRUSTED_HOSTS`（给注册账号那几份 dsh 用）两处都要写上；换成域名时两处都加。
- 云服务器的安全组或防火墙要放行这个端口。
- **默认走 http，不加密**：在公共 Wi-Fi 这类不可信的网络上，密码和登录状态可能被截获。正式使用建议在前面加一层带 HTTPS 证书的反向代理。

## 七、注册页和每人一份 dsh

`BEIKE_GATE_REGISTER=1` 时登录页有“没有账号？注册一个”。

- **注册**：账号（小写字母开头，字母、数字、下划线，3—20 个）＋密码（至少 8 位，输两遍）→ 直接进。同一个地址一小时最多注册 30 个，全站一小时最多 60 个。`root`（负责人自己的账号）用的是容器启动时就起来的那一份 dsh。
- **每人一份**（`backends.mjs`）：登录门按登录的是谁，转给他自己那一份 dsh。数据在 `state/users/<编号>/`（编号＝账号表里的 `uid`，20001 起；用编号不用账号名，从文件夹名看不出是谁）：`home` 对话和设置、`tasks` 我的备课、`runtime` 课包。第一次进来现启动（几秒到十几秒，页面上有提示、会自动刷新）；`BEIKE_IDLE_MINUTES` 分钟没动静自动停；同时最多开 `BEIKE_MAX_RUNNING` 份，满了先停掉最久没用、没开着网页的那份；都在用就排队：页面写“排队中：前面还有 N 人排队，请耐心等候约 M 分钟”，5 秒自动刷新，先来先进、不许插队，轮到了自动打开。
- **隔离靠系统账号**：每份 dsh 用自己的系统身份（`bk<编号>`，没有密码、不能登录）跑，自己的文件夹只有自己能进；`root` 那一份（`state/home`、`tasks`、`chain-runtime`、`gate`）收成 700。注册账号读不到别人的课、`root` 的课、账号表和别的进程的环境变量，也改不了程序。
- **注册账号拿不到密钥**（`relay.mjs`）：dsh 的读文件工具能读任意路径（只限写），所以注册账号那份 dsh 和它的工具只拿到假密钥 `relay`，DeepSeek、百炼、图库的请求先到登录门里的 `127.0.0.1:3070`（`BEIKE_RELAY_PORT`），换上真密钥再出去。
- **收紧配置**（`config/dsh-beike-lockdown.patch.yml`，`BEIKE_LOCKDOWN=1`）：注册账号没有终端、插件管理、“更多”里的浏览插件和创造模式、自动化任务、设置热重载；模式里去掉命令行、后台任务、技能。dsh 启动时当配置读、能带代码的几个文件（`.env`、两层 `cordis.patch.yml`、`profiles/web` 的 `package.json` 和 `node_modules`）每次启动前由 root 删掉重写，启动前先停掉这个账号的所有进程。

## 八、配置项

写在 `docker-compose.yml` 的 `environment:` 里（完整清单见 `docs/spec/07_配置与环境变量.md`）：

| 变量 | 作用 | 不写时 |
|---|---|---|
| `BEIKE_GATE_DIR` | 账号表和签登录 cookie 的钥匙放哪 | `/srv/state/gate` |
| `BEIKE_WEB_TOKEN_FILE` | 启动器把 dsh 这次启动的登录口令写在这个文件里，门拿它替人登录 | `/srv/state/home/.beike-web-token` |
| `BEIKE_GATE_REGISTER` | `1`＝开注册页、每人一份 dsh、密钥中转 | 不开 |
| `BEIKE_GATE_OWNER` | 用容器启动时那一份 dsh 的账号 | `root` |
| `BEIKE_MAX_RUNNING` | 注册账号同时开着的 dsh 最多几份 | 3 |
| `BEIKE_IDLE_MINUTES` | 多少分钟没动静自动停 | 30 |
| `BEIKE_TRUSTED_HOSTS` | 注册账号那几份 dsh 认的公网地址，逗号分隔 | 空 |
| `BEIKE_RELAY_PORT` | 密钥中转的端口 | 3070 |
| `BEIKE_STATE_ROOT` | `users/` 所在的数据根目录 | `BEIKE_GATE_DIR` 的上一级 |

每份 dsh 都要占内存，`BEIKE_MAX_RUNNING` 和 compose 里的 `mem_limit` 请按服务器内存一起定。

## 九、已知限制

- dsh 自带的系统原生件（会话文件锁、命令沙箱启动器）只有 C 源码，镜像构建时按 dsh 官方做法现编（见 Dockerfile）。漏了这一步，每轮对话都会报 “Cannot find module …/linux-x64/bin/glibc/system.node”。
- 命令沙箱用 Linux 的 Landlock。在较老的内核上（如 5.15）Landlock 版本老，dsh 自检结果会是“部分生效”：工作区外、会话存档目录都写不进去；工作区里写文件、改名、`mv`、复制、用 python-docx 生成 Word 都正常；程序直接用 rename 系统调用跨目录搬文件会报 “Invalid cross-device link”（`mv` 和 Python 的 `shutil.move` 会自动改成复制再删，不受影响）。内核 6.x 才是完整版。bubblewrap 在默认的 Docker 容器里用不了，dsh 会自动跳过它。
- dsh 只肯监听 127.0.0.1，拒绝 `--host 0.0.0.0`。容器外的端口映射够不到容器里的 127.0.0.1，所以加了一道转发（`gate.mjs` 或 `forward.mjs`），没有改 dsh 源码。
- dsh 自带的 LibreOffice（把 Word 渲染成图、检查排版）没有 Linux 原生版，所以容器里不做渲染检查。生成 Word 本身用 python-docx，不受影响。
- 第一次打开 dsh 会弹“预览版说明”，确认记在 `state/home/profiles/web/cordis.patch.yml` 的 `welcomeNoticeVersion`。

## 十、安全说明

dsh 网页版是为可信用户设计的：智能体能在容器里执行命令、读写工作区。上面的系统账号隔离、密钥中转和收紧配置能挡住注册账号碰别人的课和密钥，但注册账号仍可能在自己的系统身份下占用服务器的 CPU、内存和网络。公开开放注册之前请自行评估，并加访问限制（例如邀请码、只对内网开放）。

## 十一、测试

```sh
node --test deploy/m1-web/test/*.test.mjs    # 登录门、注册、每人一份、密钥中转、管理员后台
```
