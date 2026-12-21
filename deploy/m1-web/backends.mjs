// 每个账号一份自己的 dsh：自己的账号只能看见自己备的课，看不到别人的。
//
// dsh 网页版是给一个人用的：会话、工作区、设置都在一个数据目录里，没有“这是谁的”。所以每个注册的账号单独起一份：
//   /srv/state/users/<编号>/home      这个人的 dsh 数据（对话、设置）
//   /srv/state/users/<编号>/tasks     这个人的“我的备课”（每节课一个文件夹：教案、PPT、游戏、素材……）
//   /srv/state/users/<编号>/runtime   这个人的课包、备课工具的运行记录
// 编号就是这个账号的系统身份编号（20001 起，记在账号表里）。不用账号名当文件夹名：dsh 读文件时要能列出 users/，
// 列得出来就看得见文件夹名，用编号谁也看不出是谁；各人的文件夹本身只有自己能进。
// 登录门（gate.mjs）按登录的是谁，把请求转给他自己那一份；第一次进来时现启动（十几秒），闲置 30 分钟自动停，省内存。
// 在容器里用 root 跑时，每个账号用一个单独的系统身份（uid）跑自己的 dsh，自己的文件夹只有自己能读写：
// 智能体在服务器上读文件，也读不到别人的课。负责人自己的账号（root）照旧用原来那一份（/srv/state/home 等），一直开着。
// 自己注册的账号用收紧配置（BEIKE_LOCKDOWN=1：没有终端、插件管理、命令行）。
import { spawn } from 'node:child_process'
import net from 'node:net'
import { appendFileSync, chmodSync, chownSync, existsSync, lstatSync, mkdirSync, readdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'

export const UID_BASE = 20000
// 注册账号 dsh 的界面设置：和负责人那一份一样的两层（基础＋网页版），不装别的插件；
// 设置层只记“预览版说明已看过”（dsh 0.2.1-rc.4 的说明版本；换 dsh 版本时跟着改，不然每人进来都弹）
const PROFILE_MANIFEST = `${JSON.stringify({ name: 'dsh-profile-web', private: true, dependencies: {},
  dsh: { profile: { bundles: ['@deepseek-ai/dsh-base', '@deepseek-ai/dsh-web-app'] } } }, null, 2)}\n`
const PROFILE_PATCH = `- id: ui-settings-general
  name: "@deepseek-ai/dsh-client-ui-settings-general"
  config:
    welcomeNoticeVersion: 2026-09-28.1
`
export const SECRET_NAME = /KEY|SECRET|TOKEN|PASSWORD|CREDENTIAL/i

export function createBackends({
  stateRoot, launcher, basePort = 3100, maxRunning = 3, idleMs = 30 * 60 * 1000, startTimeoutMs = 120 * 1000,
  trustedHosts = [], legacy = null, extraEnv = {}, runAs = typeof process.getuid === 'function' && process.getuid() === 0,
  now = () => Date.now(), log = line => console.log(`[账号] ${new Date().toISOString()} ${line}`),
}) {
  const running = new Map()   // 账号 → { child, port, tokenFile, ready, last, ws, starting }
  // 人满了就排队，先来先进；后来的不许插队。
  // 排队页每 5 秒自己刷新一次（刷新就是“还在排”），半分钟没来就当他走了
  const queue = []            // [{ name, since, seen }]
  const QUEUE_STALE_MS = 30 * 1000
  // 要等多久：看最近有人排队时，隔多久空出一个位子（最近 10 次）；还没数据就按每人 5 分钟估
  const freed = []
  const DEFAULT_GAP_MS = 5 * 60 * 1000
  function waitMinutes(ahead) {
    const gaps = freed.slice(1).map((t, i) => t - freed[i]).filter(g => g > 0)
    const gap = gaps.length ? gaps.reduce((a, b) => a + b, 0) / gaps.length : DEFAULT_GAP_MS
    return Math.max(1, Math.ceil((ahead + 1) * gap / 60000))
  }

  if (runAs) {
    // 原来那一份（负责人的课）收紧权限：注册的账号读不到。各人的文件夹在 users/ 下（dsh 要能列 users/，所以是 755）
    for (const name of ['home', 'tasks', 'chain-runtime', 'gate']) {
      try { chmodSync(join(stateRoot, name), 0o700) } catch { /* 还没有 */ }
    }
    mkdirSync(join(stateRoot, 'users'), { recursive: true })
    chmodSync(join(stateRoot, 'users'), 0o755)
  }

  const dirs = uid => {
    const top = join(stateRoot, 'users', String(uid))
    return { top, home: join(top, 'home'), tasks: join(top, 'tasks'), runtime: join(top, 'runtime') }
  }

  function identity(name, uid) {
    const d = dirs(uid)
    for (const dir of [d.top, d.home, d.tasks, d.runtime]) {
      if (existsSync(d.top) && lstatSync(dir, { throwIfNoEntry: false })?.isSymbolicLink()) rmSync(dir)   // 不跟着链接改权限
      mkdirSync(dir, { recursive: true, mode: 0o700 })
    }
    if (!runAs) return
    // 容器重建后 /etc/passwd 是新的：每次启动前补上这个账号的系统身份（不登录、没有 shell）
    const login = `bk${uid}`
    const passwd = readFileSync('/etc/passwd', 'utf8')
    if (!passwd.split('\n').some(line => line.split(':')[2] === String(uid))) {
      appendFileSync('/etc/group', `${login}:x:${uid}:\n`)
      appendFileSync('/etc/passwd', `${login}:x:${uid}:${uid}:${name}:${d.home}:/usr/sbin/nologin\n`)
    }
    // 课和课包：这个人自己读写
    for (const dir of [d.tasks, d.runtime]) {
      chownSync(dir, uid, uid)
      chmodSync(dir, 0o700)
    }
    // dsh 的数据目录（会话、附件）归这个人：dsh 存附件时要改它的权限、还要能打开上面每一层（所以 users/ 是 755、上一层 750）。
    // 但 dsh 启动时当配置读、能带代码的几个文件，每次启动前（这个人的进程全停了以后）由 root 删掉重写：
    //   .env、cordis.patch.yml（整个数据目录的设置层）、profiles/web/ 里的 package.json（装了哪些插件）、
    //   cordis.patch.yml（这个界面的设置层，能写 !!js）、pnpm-workspace.yaml、node_modules/（插件放这里）
    // 运行中被改了也不生效：收紧配置关了 dsh 的热重载（hmr），下次启动前又被重写。上一层归 root：整个数据目录换不掉。
    chownSync(d.top, 0, uid)
    chmodSync(d.top, 0o750)
    chownSync(d.home, uid, uid)
    chmodSync(d.home, 0o700)
    const profile = join(d.home, 'profiles', 'web')
    rmSync(join(d.home, 'profiles'), { recursive: true, force: true })
    mkdirSync(join(profile, 'node_modules'), { recursive: true, mode: 0o755 })
    const locked = {
      [join(d.home, '.env')]: '',
      [join(d.home, 'cordis.patch.yml')]: '[]\n',
      [join(profile, 'package.json')]: PROFILE_MANIFEST,
      [join(profile, 'cordis.patch.yml')]: PROFILE_PATCH,
      [join(profile, 'pnpm-workspace.yaml')]: 'packages:\n  - .\n\nnodeLinker: hoisted\nautoInstallPeers: false\n',
    }
    for (const [file, text] of Object.entries(locked)) {
      rmSync(file, { recursive: true, force: true })
      writeFileSync(file, text, { mode: 0o644, flag: 'wx' })
    }
    chownSync(profile, 0, uid)
    chmodSync(profile, 0o1770)
  }

  /** 这个账号的进程一个不留（自己另开进程组躲开的也算），启动前、停掉时都清一遍。 */
  function killUid(uid) {
    if (!runAs) return
    for (const pid of readdirSync('/proc').filter(entry => /^\d+$/.test(entry))) {
      try {
        const status = readFileSync(`/proc/${pid}/status`, 'utf8')
        if (new RegExp(`^Uid:\\s+${uid}\\s`, 'm').test(status)) process.kill(Number(pid), 'SIGKILL')
      } catch { /* 进程刚好没了 */ }
    }
  }

  function portOf(uid) { return basePort + (uid - UID_BASE) }

  function start(name, uid) {
    killUid(uid)
    identity(name, uid)
    const d = dirs(uid)
    const port = portOf(uid)
    const tokenFile = join(d.home, '.beike-web-token')
    rmSync(tokenFile, { force: true })   // 等这一次启动写下新的口令才算起来了
    // 登录门自己的环境里有真密钥：像密钥的名字一律不往下传，要用的由 extraEnv 给（密钥中转的假密钥和地址，见 relay.mjs）
    const env = Object.fromEntries(Object.entries(process.env).filter(([key]) => !SECRET_NAME.test(key)))
    Object.assign(env, extraEnv, { HOME: d.home, BEIKE_DSH_HOME: d.home, BEIKE_TASKS_DIR: d.tasks, BEIKE_TASK_ROOT: d.runtime,
      BEIKE_OWNER_ID: name, BEIKE_TASK_ID: 'first-lesson', BEIKE_WEB_TOKEN_FILE: tokenFile, BEIKE_LOCKDOWN: '1' })
    delete env.BEIKE_GATE_DIR
    const args = [launcher, '--host', '127.0.0.1', '--port', String(port)]
    for (const host of trustedHosts) args.push('--trusted-host', host)
    const child = spawn(process.execPath, args, {
      cwd: d.home, env, detached: true, stdio: ['ignore', 'pipe', 'pipe'], ...(runAs ? { uid, gid: uid } : {}),
    })
    const entry = { child, port, tokenFile, uid, ready: false, last: now(), ws: 0, started: now() }
    running.set(name, entry)
    for (const stream of [child.stdout, child.stderr]) {
      stream.on('data', (chunk) => {
        for (const line of String(chunk).split('\n')) {
          if (line.trim() && !/[?&]token=/.test(line)) log(`${name}：${line.slice(0, 300)}`)   // 登录口令不进日志
        }
      })
    }
    child.on('exit', (code) => {
      if (running.get(name) === entry) running.delete(name)
      log(`${name} 的 dsh 停了（${code ?? '信号'}）`)
    })
    child.on('error', error => log(`${name} 的 dsh 没起来：${error.message}`))
    log(`给 ${name} 启动 dsh（端口 ${port}）`)
    waitReady(name, entry)
    return entry
  }

  function waitReady(name, entry) {
    const check = () => {
      if (running.get(name) !== entry) return
      if (now() - entry.started > startTimeoutMs) {
        log(`${name} 的 dsh ${Math.round(startTimeoutMs / 1000)} 秒还没起来，停掉`)
        stop(name)
        return
      }
      if (!existsSync(entry.tokenFile)) return setTimeout(check, 400)
      const socket = net.connect(entry.port, '127.0.0.1', () => {
        socket.destroy()
        entry.ready = true
        log(`${name} 的 dsh 起来了（${Math.round((now() - entry.started) / 1000)} 秒）`)
      })
      socket.on('error', () => setTimeout(check, 400))
    }
    check()
  }

  function stop(name) {
    const entry = running.get(name)
    if (!entry) return
    running.delete(name)
    if (queue.length) { freed.push(now()); if (freed.length > 10) freed.shift() }   // 有人在等时空出一个位子
    try { process.kill(-entry.child.pid, 'SIGTERM') } catch { /* 已经停了 */ }
    setTimeout(() => {
      try { process.kill(-entry.child.pid, 'SIGKILL') } catch { /* 停了 */ }
      if (!running.has(name)) killUid(entry.uid)
    }, 10000).unref()
  }

  /**
   * 这个账号该转到哪：{ port, tokenFile } 准备好了；{ starting: true } 正在启动；
   * { queued: true, ahead, max, waitedMs, waitMinutes } 人满了在排队（前面还有 ahead 人、估计还要等 waitMinutes 分钟）；{ busy: true } 账号不对（不该出现）。
   * record 是账号表里的这一项（自己注册的有 uid；负责人的账号走原来那一份）。
   */
  function target(name, record) {
    if (legacy && name === legacy.user) return { port: legacy.port, tokenFile: legacy.tokenFile }
    if (!record || !Number.isInteger(record.uid)) return { busy: true }   // 不该走到这里：账号没有系统身份编号
    let entry = running.get(name)
    if (!entry) {
      const t = now()
      for (let i = queue.length - 1; i >= 0; i--) if (t - queue[i].seen > QUEUE_STALE_MS) queue.splice(i, 1)
      let at = queue.findIndex(q => q.name === name)
      if (at < 0) { queue.push({ name, since: t, seen: t }); at = queue.length - 1 } else queue[at].seen = t
      // 空位要够排在他前面的人加他自己；不够就先停掉关了网页的，还不够就接着排
      while (at >= maxRunning - running.size && evict()) { /* 停一份再看 */ }
      if (at >= maxRunning - running.size) {
        return { queued: true, ahead: at, max: maxRunning, waitedMs: t - queue[at].since, waitMinutes: waitMinutes(at) }
      }
      queue.splice(at, 1)
      entry = start(name, record.uid)
    }
    entry.last = now()
    return entry.ready ? { port: entry.port, tokenFile: entry.tokenFile } : { starting: true }
  }

  /** 人满了：停掉最久没动、也没开着网页的那一份；都开着就不停。 */
  function evict() {
    const idle = [...running.entries()].filter(([, e]) => e.ready && e.ws === 0).sort((a, b) => a[1].last - b[1].last)
    if (!idle.length) return false
    log(`同时在用的人满了（${maxRunning}），停掉最久没用的：${idle[0][0]}`)
    stop(idle[0][0])
    return true
  }

  function touch(name) { const e = running.get(name); if (e) e.last = now() }
  function socket(name, delta) { const e = running.get(name); if (e) { e.ws = Math.max(0, e.ws + delta); e.last = now() } }

  /** 闲着的停掉：网页都关了、30 分钟没有请求。 */
  function sweep() {
    for (const [name, e] of running) {
      if (e.ready && e.ws === 0 && now() - e.last > idleMs) {
        log(`${name} 闲置 ${Math.round((now() - e.last) / 60000)} 分钟，停掉`)
        stop(name)
      }
    }
  }
  const timer = setInterval(sweep, 60 * 1000)
  timer.unref()

  function shutdown() {
    clearInterval(timer)
    for (const name of [...running.keys()]) stop(name)
  }

  const isOwner = name => Boolean(legacy) && name === legacy.user
  return { target, touch, socket, sweep, shutdown, running, queue, dirs, isOwner }
}

/** 新账号的系统身份编号：比已有的都大一。 */
export function nextUid(users) {
  const used = Object.values(users).map(u => u && u.uid).filter(Number.isInteger)
  return Math.max(UID_BASE, ...used) + 1
}
