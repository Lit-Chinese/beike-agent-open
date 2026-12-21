// 登录门：用户名和密码登录，在任何设备上都能打开。
//
//   node gate.mjs <监听端口> <dsh 端口>
//
// 容器里在 <监听端口> 收请求：没登录的给登录页（用户名、密码），登录了再原样转给 127.0.0.1:<dsh 端口>。
// dsh 自己的登录（每次启动换一条的登录链接 → 30 天的签名 cookie）由门在服务器这边替用户办：拿启动器写下的这次启动的口令
// （BEIKE_WEB_TOKEN_FILE）去 dsh 换 cookie，转请求时带上。浏览器只拿得到门的登录 cookie；dsh 重启、登录链接换了也不用重新登录。
// 原来的 forward.mjs（不管登录、原样转发）留着，要退回就把 docker-compose.yml 里的命令改回它。
//
// 状态放 BEIKE_GATE_DIR（默认 /srv/state/gate）：
//   users.json  账号：用户名 → scrypt 加盐摘要（没有明文密码）；用 gate-user.mjs 加、改、删
//   secret      签登录 cookie 的钥匙（第一次启动时生成）
// 防猜密码：同一个地址 10 分钟里错 5 次、同一个账号错 10 次，就锁 10 分钟。
//
// 自己注册（每人只能看见自己备的课，看不到别人的）。BEIKE_GATE_REGISTER=1 时：
//   /register  注册页：账号（小写字母、数字、下划线，3—20 个，可以是 001 这样的纯数字）、密码（至少 8 位，输两遍）。同一个地址一小时最多注册 30 个。
//   （限制放得宽，是为了一台电脑能一口气注册 001—010 这样的一批账号）
//   每个账号一份自己的 dsh（backends.mjs）：门按登录的是谁转给他自己那一份；负责人的账号（root）照旧是原来那一份。
import http from 'node:http'
import net from 'node:net'
import { createHmac, randomBytes, scryptSync, timingSafeEqual } from 'node:crypto'
import { chmodSync, closeSync, constants as fsConstants, existsSync, mkdirSync, openSync, readFileSync, renameSync, statSync, writeFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { createBackends, nextUid } from './backends.mjs'
import { createRelay, relayEnv } from './relay.mjs'
import { LOGO_PATH, loadAssets, renderPage } from './page.mjs'
import { createAdmin } from './admin.mjs'

export const COOKIE = 'beike-login'
const DAY = 24 * 60 * 60 * 1000
const LOCK_MS = 10 * 60 * 1000
const IP_TRIES = 5
const USER_TRIES = 10
// 页面和不用登录就能取的图（靓中文标志、网页图标）在 page.mjs
const ASSETS = loadAssets(join(dirname(fileURLToPath(import.meta.url)), 'assets'))
export { LOGO_PATH }
export const SIGNUP_NAME = /^[a-z0-9][a-z0-9_]{2,19}$/
const RESERVED = new Set(['root', 'admin', 'administrator', 'demo', 'test', 'system', 'teacher', 'gate', 'dsh', 'beike'])
const SIGNUPS_PER_IP = 30
const SIGNUPS_PER_HOUR = 60
const HOUR = 60 * 60 * 1000
const TOKEN_SHAPE = /^[A-Za-z0-9_-]{8,200}$/

// ── 账号和密码摘要（gate-user.mjs 也用这几个） ─────────────────────────
export const SCRYPT = { N: 16384, r: 8, p: 1, keylen: 64 }
const b64 = buf => Buffer.from(buf).toString('base64url')

export function hashPassword(password, salt = randomBytes(16)) {
  const hash = scryptSync(String(password).normalize('NFC'), salt, SCRYPT.keylen, { N: SCRYPT.N, r: SCRYPT.r, p: SCRYPT.p })
  return { scrypt: `N=${SCRYPT.N},r=${SCRYPT.r},p=${SCRYPT.p}`, salt: b64(salt), hash: b64(hash) }
}

export function checkPassword(record, password) {
  if (!record || typeof record.salt !== 'string' || typeof record.hash !== 'string') return false
  const params = Object.fromEntries(String(record.scrypt || '').split(',').map(kv => kv.split('=')).map(([k, v]) => [k, Number(v)]))
  const want = Buffer.from(record.hash, 'base64url')
  const got = scryptSync(String(password).normalize('NFC'), Buffer.from(record.salt, 'base64url'), want.length,
    { N: params.N || SCRYPT.N, r: params.r || SCRYPT.r, p: params.p || SCRYPT.p })
  return got.length === want.length && timingSafeEqual(got, want)
}

export function usersFile(dir) { return join(dir, 'users.json') }

export function readUsers(dir) {
  try {
    const data = JSON.parse(readFileSync(usersFile(dir), 'utf8'))
    return data && typeof data.users === 'object' && data.users ? data.users : {}
  } catch { return {} }
}

export function writeUsers(dir, users) {
  mkdirSync(dir, { recursive: true, mode: 0o700 })
  const tmp = usersFile(dir) + '.tmp'
  writeFileSync(tmp, JSON.stringify({ version: 1, users }, null, 1), { mode: 0o600 })
  renameSync(tmp, usersFile(dir))
  chmodSync(usersFile(dir), 0o600)
}

export const NAME = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,31}$/

// 终端里输密码：每输一个字显示一个 *（看得出收到了）；粘贴时终端加的隐藏控制符（ESC[200~ … ESC[201~）、方向键这类转义序列都不算进密码
export function takeKeys(state, chunk) {
  for (const ch of chunk) {
    if (state.escape) {   // 转义序列：ESC [ … 字母或 ~ 结束
      state.escape += ch
      if (state.escape.length > 1 && /[A-Za-z~]/.test(ch)) state.escape = ''
      continue
    }
    if (ch === '\u001b') { state.escape = ch; continue }
    if (ch === '\r' || ch === '\n') { state.done = true; return }
    if (ch === '\u0003') { state.cancel = true; return }
    if (ch === '\u007f' || ch === '\b') { if (state.value) { state.value = [...state.value].slice(0, -1).join(''); state.erase += 1 } continue }
    if (ch >= ' ') { state.value += ch; state.stars += 1 }
  }
}

// ── 门 ─────────────────────────────────────────────────────────
export function createGate({ targetPort, gateDir, tokenFile, targetHost = '127.0.0.1', now = () => Date.now(),
  backends = null, register = false, owner = 'root', stateRoot = dirname(gateDir) }) {
  // 转给谁：有 backends 时按账号转（每人一份 dsh），没有时都转给 targetPort 那一份
  const route = (user) => {
    if (!backends) return { port: targetPort, tokenFile }
    let record = users()[user]
    if (record && !Number.isInteger(record.uid) && !backends.isOwner(user)) {
      // 管理员用 gate-user.mjs 建的账号也各用各的：第一次进来时补一个系统身份编号
      const all = { ...readUsers(gateDir) }
      all[user] = { ...all[user], uid: nextUid(all) }
      writeUsers(gateDir, all)
      record = all[user]
    }
    return backends.target(user, record)
  }
  mkdirSync(gateDir, { recursive: true, mode: 0o700 })
  const secretFile = join(gateDir, 'secret')
  if (!existsSync(secretFile)) writeFileSync(secretFile, b64(randomBytes(32)), { mode: 0o600 })
  const secret = Buffer.from(readFileSync(secretFile, 'utf8').trim(), 'base64url')

  let cached = { mtime: -1, users: {} }
  const users = () => {   // 账号文件改了（加人、改密码）马上生效，不用重启
    let mtime = 0
    try { mtime = statSync(usersFile(gateDir)).mtimeMs } catch { /* 还没有账号 */ }
    if (mtime !== cached.mtime) cached = { mtime, users: readUsers(gateDir) }
    return cached.users
  }

  // 管理员后台：负责人的账号和标了 admin 的账号能看所有人的在线情况、文件、对话；只读
  const admin = createAdmin({ stateRoot, users, owner, backends, now })

  const sign = body => b64(createHmac('sha256', secret).update(body).digest())
  const issue = (user, remember) => {
    const body = b64(JSON.stringify({ u: user, rev: users()[user].rev || 0, iat: now(), exp: now() + 30 * DAY }))
    const cookie = `${COOKIE}=v1.${body}.${sign(body)}; Path=/; HttpOnly; SameSite=Lax`
    return remember ? `${cookie}; Max-Age=${30 * 24 * 3600}` : cookie
  }
  const session = (headers) => {
    const raw = cookieOf(headers.cookie, COOKIE)
    if (!raw) return null
    const [version, body, signature] = raw.split('.')
    if (version !== 'v1' || !body || !signature) return null
    const want = Buffer.from(sign(body)), got = Buffer.from(signature)
    if (want.length !== got.length || !timingSafeEqual(want, got)) return null
    let data
    try { data = JSON.parse(Buffer.from(body, 'base64url').toString('utf8')) } catch { return null }
    const record = users()[data.u]
    if (!record || (record.rev || 0) !== data.rev || !(data.exp > now())) return null   // 改了密码、删了账号，旧登录就作废
    return data.u
  }

  // 猜密码的：按地址、按账号数错几次
  const fails = new Map()
  const locked = key => { const f = fails.get(key); return f && f.until > now() }
  const fail = (key, limit) => {
    const f = fails.get(key) || { n: 0, since: now(), until: 0 }
    if (now() - f.since > LOCK_MS) Object.assign(f, { n: 0, since: now() })
    f.n += 1
    if (f.n >= limit) f.until = now() + LOCK_MS
    fails.set(key, f)
  }

  // 转给 dsh 的连接：普通请求共用一个连接池，WebSocket 的两头都记着，关门时一起断（测试要靠它干净结束）
  const agent = new http.Agent({ keepAlive: true })
  const tunnels = new Set()

  // dsh 的登录 cookie：每一份 dsh、每个访问地址（Host）换一个，换来以后存着（口令换了，也就是那份 dsh 重启了，就重新换）
  const dshCookies = new Map()
  const dshCookie = (where, authority) => new Promise((resolve) => {
    let token = ''
    // 口令文件在注册账号自己能写的地方：不跟着链接读（O_NOFOLLOW），也只认口令的样子，免得把 root 才能读的文件内容送出去
    try {
      const fd = openSync(where.tokenFile, fsConstants.O_RDONLY | fsConstants.O_NOFOLLOW)
      try { token = readFileSync(fd, 'utf8').slice(0, 300).trim() } finally { closeSync(fd) }
    } catch { return resolve('') }
    if (!TOKEN_SHAPE.test(token)) return resolve('')
    const key = `${where.port}|${authority}`
    const known = dshCookies.get(key)
    if (known && known.token === token) return resolve(known.cookie)
    const req = http.request({ host: targetHost, port: where.port, method: 'GET', path: '/?token=' + encodeURIComponent(token),
      agent, headers: { host: authority } }, (res) => {
      res.resume()
      const set = [].concat(res.headers['set-cookie'] || []).map(c => c.split(';')[0]).find(c => c.startsWith('dsh-auth-')) || ''
      if (set) dshCookies.set(key, { token, cookie: set })
      resolve(set)
    })
    req.on('error', () => resolve(''))
    req.end()
  })
  const upstreamHeaders = (headers, extra) => {
    const out = { ...headers }
    const kept = String(headers.cookie || '').split(';').map(s => s.trim()).filter(s => s && !s.startsWith(COOKIE + '=') && !s.startsWith('dsh-auth-'))
    if (extra) kept.push(extra)
    if (kept.length) out.cookie = kept.join('; ')
    else delete out.cookie
    return out
  }

  const server = http.createServer(async (req, res) => {
    const url = new URL(req.url || '/', 'http://gate.invalid')
    const user = session(req.headers)
    if (url.pathname === '/login') return login(req, res, url, user)
    if (url.pathname === '/register' && register) return signup(req, res, user)
    if (url.pathname === '/logout') {
      res.writeHead(303, { location: '/login', 'set-cookie': `${COOKIE}=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax`, 'cache-control': 'no-store' })
      return res.end()
    }
    // 标志、证书、网页图标、应用清单：不用登录就能取；/favicon.svg 这几个地址给靓中文的，不给 dsh 的
    const asset = ASSETS.get(url.pathname)
    if (asset && (req.method === 'GET' || req.method === 'HEAD')) {
      res.writeHead(200, { 'content-type': asset.type, 'cache-control': 'public, max-age=86400', 'x-content-type-options': 'nosniff' })
      return res.end(req.method === 'HEAD' ? undefined : asset.body)
    }
    if (url.pathname === '/__gate/me') {
      res.writeHead(user ? 200 : 401, { 'content-type': 'application/json; charset=utf-8', 'cache-control': 'no-store' })
      return res.end(JSON.stringify(user ? { user, ...(admin.isAdmin(user) ? { admin: true } : {}) } : { error: '没有登录' }))
    }
    if (!user) {
      const wantsPage = req.method === 'GET' && /text\/html/.test(String(req.headers.accept || ''))
      if (wantsPage) {
        res.writeHead(303, { location: '/login?next=' + encodeURIComponent(url.pathname + url.search.replace(/[?&]token=[^&]*/, '')),
          'cache-control': 'no-store' })
        return res.end()
      }
      res.writeHead(401, { 'content-type': 'text/plain; charset=utf-8', 'cache-control': 'no-store' })
      return res.end('请先登录')
    }
    if (url.searchParams.has('token')) {   // 以前的 dsh 登录链接：已经登录了，去掉口令再进
      url.searchParams.delete('token')
      res.writeHead(303, { location: url.pathname + url.search, 'cache-control': 'no-store' })
      return res.end()
    }
    if (url.pathname === '/__gate/admin' || url.pathname.startsWith('/__gate/admin/')) {
      return admin.handle(req, res, url, user).catch((error) => {
        log(`管理员后台出错：${error.message}`)
        if (!res.headersSent) { res.writeHead(500, { 'content-type': 'text/plain; charset=utf-8' }); res.end('后台出错了，再刷新一次') }
      })
    }
    proxy(req, res, user)
  })

  async function proxy(req, res, user, retried = false) {
    const authority = String(req.headers.host || '')
    const where = route(user)
    if (where.busy) return busy(res)
    if (where.queued) return queued(res, where)
    if (where.starting) return starting(res, true)
    const dsh = await dshCookie(where, authority)
    if (!dsh) return starting(res)
    const key = `${where.port}|${authority}`
    const upstream = http.request({ host: targetHost, port: where.port, method: req.method, path: req.url,
      agent, headers: upstreamHeaders(req.headers, dsh) }, (up) => {
      // dsh 的 cookie 作废了（比如它的签名钥匙换了）：没有请求体的请求换一个新的 cookie 再来一次
      if (up.statusCode === 401 && !retried && (req.method === 'GET' || req.method === 'HEAD')) {
        up.resume()
        dshCookies.delete(key)
        return proxy(req, res, user, true)
      }
      if (up.statusCode === 401) dshCookies.delete(key)
      res.writeHead(up.statusCode || 502, up.headers)
      up.pipe(res)
    })
    upstream.on('error', () => { if (!res.headersSent) starting(res); else res.destroy() })
    if (backends) backends.touch(user)
    if (req.method === 'GET' || req.method === 'HEAD') upstream.end()
    else req.pipe(upstream)
  }

  function starting(res, own = false) {
    res.writeHead(503, { 'content-type': 'text/html; charset=utf-8', 'cache-control': 'no-store', 'retry-after': '3' })
    res.end(page(own
      ? '<p class="tip">正在准备你的备课空间，第一次进来要等十几秒，好了会自动打开……</p><script>setTimeout(()=>location.reload(),3000)</script>'
      : '<p class="tip">系统正在启动，请过几秒再刷新。</p><script>setTimeout(()=>location.reload(),4000)</script>', '正在准备'))
  }

  // 排队页：前面还有几个人、已经等了多久；5 秒刷新一次，轮到了就直接打开备课空间
  function queued(res, where) {
    // 排队页的说法：前面还有几人排队、大约还要等几分钟
    const mins = Math.floor((where.waitedMs || 0) / 60000)
    const wait = where.waitMinutes > 60 ? '一个小时以上' : `约 ${where.waitMinutes || 1} 分钟`
    const ahead = where.ahead > 0 ? `前面还有 <b>${where.ahead}</b> 人排队` : '下一个就是你'
    res.writeHead(503, { 'content-type': 'text/html; charset=utf-8', 'cache-control': 'no-store', 'retry-after': '5' })
    res.end(page(`<p class="tip"><b>排队中</b>：${ahead}，请耐心等候${wait}。</p>`
      + `<p class="tip">现在同时最多 ${where.max} 人在用，有人用完就轮到你${mins ? `（已经等了 ${mins} 分钟）` : ''}。</p>`
      + '<p class="tip">这个页面会自己刷新，别关掉；轮到你会自动打开。</p>'
      + '<script>setTimeout(()=>location.reload(),5000)</script>', '排队中'))
  }

  function busy(res) {
    res.writeHead(503, { 'content-type': 'text/html; charset=utf-8', 'cache-control': 'no-store', 'retry-after': '60' })
    res.end(page('<p class="tip">现在同时在用的人太多了，服务器忙不过来。请过几分钟再刷新。</p>', '请稍后'))
  }

  // WebSocket：登录了才转给 dsh，带上 dsh 的 cookie
  server.on('upgrade', async (req, socket, head) => {
    socket.on('error', () => socket.destroy())
    const user = session(req.headers)
    const where = user ? route(user) : {}
    const dsh = user && where.port ? await dshCookie(where, String(req.headers.host || '')) : ''
    if (!user || !dsh) {
      socket.end(`HTTP/1.1 ${user ? '503 Service Unavailable' : '401 Unauthorized'}\r\nConnection: close\r\nContent-Length: 0\r\n\r\n`)
      return
    }
    tunnels.add(socket)
    if (backends) {
      backends.socket(user, +1)
      socket.on('close', () => backends.socket(user, -1))
    }
    socket.on('close', () => tunnels.delete(socket))
    const upstream = net.connect(where.port, targetHost, () => {
      const headers = upstreamHeaders(req.headers, dsh)
      const lines = [`${req.method} ${req.url} HTTP/${req.httpVersion}`]
      for (let i = 0; i < req.rawHeaders.length; i += 2) {
        const name = req.rawHeaders[i]
        if (name.toLowerCase() === 'cookie') continue
        lines.push(`${name}: ${req.rawHeaders[i + 1]}`)
      }
      if (headers.cookie) lines.push(`Cookie: ${headers.cookie}`)
      upstream.write(lines.join('\r\n') + '\r\n\r\n')
      if (head && head.length) upstream.write(head)
      socket.pipe(upstream)
      upstream.pipe(socket)
    })
    tunnels.add(upstream)
    upstream.on('close', () => { tunnels.delete(upstream); socket.destroy() })
    upstream.on('error', () => socket.destroy())
    socket.on('close', () => upstream.destroy())
  })

  /** 关门：不再收新请求，连着的（包括 WebSocket 两头、到 dsh 的连接池）全部断开。 */
  server.shutdown = () => {
    if (backends) backends.shutdown()
    for (const s of tunnels) s.destroy()
    agent.destroy()
    server.closeAllConnections()
    server.close()
  }

  async function login(req, res, url, user) {
    const next = safeNext(url.searchParams.get('next'))
    if (req.method === 'GET') {
      if (user) { res.writeHead(303, { location: next, 'cache-control': 'no-store' }); return res.end() }
      return form(res, 200, '', next)
    }
    if (req.method !== 'POST') { res.writeHead(405); return res.end() }
    const raw = await readBody(req, 4096)
    const fields = new URLSearchParams(raw)
    const name = String(fields.get('username') || '').trim()
    const password = String(fields.get('password') || '')
    const ip = String(req.socket.remoteAddress || '')
    const target = safeNext(fields.get('next') || next)
    if (locked('ip:' + ip) || locked('user:' + name)) {
      log(`锁着：${name || '（空）'} 来自 ${ip}`)
      return form(res, 429, '试错太多次了，10 分钟后再试。', target, name)
    }
    const record = NAME.test(name) ? users()[name] : undefined
    if (!record || !checkPassword(record, password)) {
      fail('ip:' + ip, IP_TRIES)
      if (record) fail('user:' + name, USER_TRIES)
      log(`登录没成：${name || '（空）'} 来自 ${ip}`)
      return form(res, 401, Object.keys(users()).length ? '用户名或密码不对。' : '还没有账号：请管理员先建一个（见部署说明）。', target, name)
    }
    fails.delete('ip:' + ip)
    log(`登录：${name} 来自 ${ip}`)
    res.writeHead(303, { location: target, 'set-cookie': issue(name, fields.get('remember') === 'on'), 'cache-control': 'no-store' })
    res.end()
  }

  function form(res, status, error, next, name = '') {
    res.writeHead(status, { 'content-type': 'text/html; charset=utf-8', 'cache-control': 'no-store',
      'x-frame-options': 'DENY', 'referrer-policy': 'no-referrer' })
    res.end(page(`
<form method="post" action="/login" autocomplete="on">
  <input type="hidden" name="next" value="${esc(next)}">
  <h2>欢迎来备课</h2><p class="motto">懂你所教，造你所想</p>
  <label>用户名<input name="username" autocomplete="username" value="${esc(name)}" required autofocus></label>
  <label>密码<input name="password" type="password" autocomplete="current-password" required></label>
  <label class="keep"><input type="checkbox" name="remember"> 记住我 30 天</label>
  ${error ? `<p class="err" role="alert">${esc(error)}</p>` : ''}
  <button type="submit">登录</button>
  ${register ? '<p class="tip">没有账号？<a href="/register">注册一个</a></p>' : ''}
</form>`, '登录', true))
  }

  // 注册：同一个地址一小时最多注册几个、全站一小时最多注册几个（防有人用程序刷账号）
  const signups = []
  async function signup(req, res, user) {
    if (req.method === 'GET') {
      if (user) { res.writeHead(303, { location: '/', 'cache-control': 'no-store' }); return res.end() }
      return signupForm(res, 200, '')
    }
    if (req.method !== 'POST') { res.writeHead(405); return res.end() }
    const fields = new URLSearchParams(await readBody(req, 4096))
    const name = String(fields.get('username') || '').trim().toLowerCase()
    const password = String(fields.get('password') || '')
    const again = String(fields.get('password2') || '')
    const ip = String(req.socket.remoteAddress || '')
    while (signups.length && now() - signups[0].at > HOUR) signups.shift()
    if (signups.filter(s => s.ip === ip).length >= SIGNUPS_PER_IP || signups.length >= SIGNUPS_PER_HOUR) {
      log(`注册太频繁：${name || '（空）'} 来自 ${ip}`)
      return signupForm(res, 429, '这一会儿注册的人太多了，过一个小时再来。', name)
    }
    let error = ''
    if (!SIGNUP_NAME.test(name)) error = '账号只能用小写字母、数字和下划线，3 到 20 个字（比如 001、zhangsan）。'
    else if (RESERVED.has(name) || users()[name]) error = '这个账号已经有人用了，换一个。'
    else if (password.length < 8) error = '密码至少 8 位。'
    else if (password.length > 128) error = '密码太长了。'
    else if (password !== again) error = '两次输的密码不一样。'
    else if (password.toLowerCase() === name) error = '密码不能和账号一样。'
    if (error) return signupForm(res, 400, error, name)
    const all = { ...readUsers(gateDir) }
    if (all[name]) return signupForm(res, 400, '这个账号已经有人用了，换一个。', name)
    all[name] = { ...hashPassword(password), rev: 0, created: new Date(now()).toISOString(), uid: nextUid(all), self: true }
    writeUsers(gateDir, all)
    signups.push({ ip, at: now() })
    log(`注册：${name} 来自 ${ip}`)
    res.writeHead(303, { location: '/', 'set-cookie': issue(name, false), 'cache-control': 'no-store' })
    res.end()
  }

  function signupForm(res, status, error, name = '') {
    res.writeHead(status, { 'content-type': 'text/html; charset=utf-8', 'cache-control': 'no-store',
      'x-frame-options': 'DENY', 'referrer-policy': 'no-referrer' })
    res.end(page(`
<form method="post" action="/register" autocomplete="on">
  <h2>创建账号</h2><p class="motto">懂你所教，造你所想</p>
  <p class="tip">注册以后，你备的课只有你自己看得见。</p>
  <label>账号<input name="username" autocomplete="username" value="${esc(name)}" required autofocus
    pattern="[a-z0-9][a-z0-9_]{2,19}" title="小写字母、数字和下划线，3 到 20 个字，比如 001"></label>
  <label>密码<input name="password" type="password" autocomplete="new-password" minlength="8" required></label>
  <label>再输一遍密码<input name="password2" type="password" autocomplete="new-password" minlength="8" required></label>
  ${error ? `<p class="err" role="alert">${esc(error)}</p>` : ''}
  <button type="submit">注册并登录</button>
  <p class="tip">已经有账号了？<a href="/login">去登录</a></p>
</form>`, '注册', true))
  }

  return server
}

function page(inner, title = '登录', hero = false) {
  return renderPage({ inner, title, hero, assets: ASSETS })
}

export function cookieOf(header, name) {
  for (const part of String(header || '').split(';')) {
    const at = part.indexOf('=')
    if (at > 0 && part.slice(0, at).trim() === name) return part.slice(at + 1).trim()
  }
  return ''
}

function safeNext(value) {
  const next = String(value || '/')
  return next.startsWith('/') && !next.startsWith('//') && !next.startsWith('/\\') && !next.startsWith('/login') ? next : '/'
}

function esc(text) {
  return String(text).replace(/[&<>"']/g, ch => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]))
}

function readBody(req, limit) {
  return new Promise((resolve) => {
    let size = 0
    const chunks = []
    req.on('data', (chunk) => {
      size += chunk.length
      if (size > limit) { req.destroy(); return resolve('') }
      chunks.push(chunk)
    })
    req.on('end', () => resolve(Buffer.concat(chunks).toString('utf8')))
    req.on('error', () => resolve(''))
  })
}

function log(line) { console.log(`[登录门] ${new Date().toISOString()} ${line}`) }

if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) {
  const [listenPort, targetPort] = process.argv.slice(2).map(Number)
  if (!listenPort || !targetPort) throw new Error('用法：node gate.mjs <监听端口> <dsh 端口>')
  const gateDir = process.env.BEIKE_GATE_DIR || '/srv/state/gate'
  const tokenFile = process.env.BEIKE_WEB_TOKEN_FILE || '/srv/state/home/.beike-web-token'
  const register = process.env.BEIKE_GATE_REGISTER === '1'
  // 注册账号的 dsh 拿不到真密钥：模型、百炼、图库的请求经这里的密钥中转（relay.mjs）换上真密钥再出去
  const relayPort = Number(process.env.BEIKE_RELAY_PORT || 3070)
  if (register) {
    createRelay({ log }).listen(relayPort, '127.0.0.1', () => log(`密钥中转在 127.0.0.1:${relayPort}`))
  }
  // 开了注册就每人一份 dsh：负责人的账号（BEIKE_GATE_OWNER，默认 root）还是原来那一份，在 targetPort
  const backends = register ? createBackends({
    stateRoot: process.env.BEIKE_STATE_ROOT || dirname(gateDir),
    launcher: join(dirname(fileURLToPath(import.meta.url)), '..', '..', 'scripts', 'run_beike_web.mjs'),
    maxRunning: Number(process.env.BEIKE_MAX_RUNNING || 3),
    idleMs: Number(process.env.BEIKE_IDLE_MINUTES || 30) * 60 * 1000,
    trustedHosts: String(process.env.BEIKE_TRUSTED_HOSTS || '').split(',').map(s => s.trim()).filter(Boolean),
    legacy: { user: process.env.BEIKE_GATE_OWNER || 'root', port: targetPort, tokenFile },
    extraEnv: relayEnv(`http://127.0.0.1:${relayPort}`),
  }) : null
  const gate = createGate({ targetPort, gateDir, tokenFile, backends, register, owner: process.env.BEIKE_GATE_OWNER || 'root',
    stateRoot: process.env.BEIKE_STATE_ROOT || dirname(gateDir) })
  gate.listen(listenPort, '0.0.0.0',
    () => log(`0.0.0.0:${listenPort} → 127.0.0.1:${targetPort}（账号在 ${gateDir}${register ? '；开了注册，每人一份 dsh' : ''}）`))
  for (const signal of ['SIGINT', 'SIGTERM']) process.on(signal, () => { gate.shutdown(); process.exit(0) })
}
