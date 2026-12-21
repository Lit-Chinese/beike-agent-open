// 自己注册、每人一份 dsh：自己的账号只能看见自己备的课，看不到别人的。
// 门后面接真的 backends.mjs，启动器换成假的（test/fake-launcher.mjs）：它把“是给谁起的”写在页面上。
import test from 'node:test'
import assert from 'node:assert/strict'
import http from 'node:http'
import net from 'node:net'
import { randomBytes } from 'node:crypto'
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { createGate, COOKIE, hashPassword, writeUsers } from '../gate.mjs'
import { createBackends } from '../backends.mjs'
import { relayEnv } from '../relay.mjs'

const here = dirname(fileURLToPath(import.meta.url))
const pw = () => 'pw-' + randomBytes(9).toString('base64url')
const sleep = ms => new Promise(r => setTimeout(r, ms))

async function setup({ maxRunning = 3, idleMs = 30 * 60 * 1000 } = {}) {
  const dir = mkdtempSync(join(tmpdir(), 'beike-accounts-'))
  const gateDir = join(dir, 'gate')
  // 负责人那一份（root）：一直开着的假 dsh
  const ownerToken = join(dir, 'owner-token')
  const owner = http.createServer((req, res) => {
    const url = new URL(req.url, 'http://x')
    if (url.searchParams.get('token') === 'owner-token-0001') { res.writeHead(303, { 'set-cookie': 'dsh-auth-x=owner; Path=/' }); return res.end() }
    if (!String(req.headers.cookie || '').includes('dsh-auth-x=owner')) { res.writeHead(401); return res.end() }
    res.end('owner=root（原来那一份）')
  })
  await new Promise(r => owner.listen(0, '127.0.0.1', r))
  writeFileSync(ownerToken, 'owner-token-0001')
  const rootPassword = pw()
  writeUsers(gateDir, { root: { ...hashPassword(rootPassword), rev: 0 } })
  let clock = Date.now()
  process.env.DEEPSEEK_API_KEY = 'real-deepseek-key'   // 登录门手里的真密钥：不许传给注册账号的 dsh
  process.env.DASHSCOPE_API_KEY = 'real-dashscope-key'
  const backends = createBackends({ stateRoot: dir, launcher: join(here, 'fake-launcher.mjs'), basePort: 23000 + Math.floor(Math.random() * 3000),
    maxRunning, idleMs, runAs: false, now: () => clock, log: () => {},
    legacy: { user: 'root', port: owner.address().port, tokenFile: ownerToken }, extraEnv: relayEnv('http://127.0.0.1:3070') })
  const gate = createGate({ targetPort: owner.address().port, gateDir, tokenFile: ownerToken, backends, register: true, now: () => clock })
  await new Promise(r => gate.listen(0, '127.0.0.1', r))
  const port = gate.address().port
  const ask = (path, { method = 'GET', cookie = '', body, accept = 'text/html' } = {}) => new Promise((resolve, reject) => {
    const req = http.request({ host: '127.0.0.1', port, method, path, agent: false,
      headers: { host: `127.0.0.1:${port}`, accept, ...(cookie ? { cookie } : {}),
        ...(body ? { 'content-type': 'application/x-www-form-urlencoded' } : {}) } }, (res) => {
      let text = ''
      res.setEncoding('utf8')
      res.on('data', d => { text += d })
      res.on('end', () => resolve({ status: res.statusCode, headers: res.headers, text }))
    })
    req.on('error', reject)
    if (body) req.write(body)
    req.end()
  })
  const signup = (username, password, password2 = password) =>
    ask('/register', { method: 'POST', body: new URLSearchParams({ username, password, password2 }).toString() })
  const loginCookie = res => String([].concat(res.headers['set-cookie'] || [])[0] || '').split(';')[0]
  const page = async (cookie) => {   // 第一次进来要等那一份 dsh 起来
    for (let i = 0; i < 60; i++) {
      const r = await ask('/', { cookie })
      if (r.status !== 503) return r
      await sleep(150)
    }
    throw new Error('dsh 一直没起来')
  }
  const done = () => { gate.shutdown(); owner.close(); rmSync(dir, { recursive: true, force: true }) }
  return { dir, gateDir, ask, signup, loginCookie, page, done, backends, rootPassword, port, tick: ms => { clock += ms } }
}

test('注册页：登录页有入口；账号、密码不合规矩的不收，说清楚哪里不对', async () => {
  const t = await setup()
  try {
    assert.match((await t.ask('/login')).text, /href="\/register"/)
    assert.match((await t.ask('/register')).text, /注册以后，你备的课只有你自己看得见/)
    assert.match((await t.ask('/register')).text, /input\[type=password\][\s\S]*'显示密码'/, '注册页的两个密码框也有小眼睛')
    const cases = [['ab', '只能用小写字母、数字和下划线'], ['01', '只能用小写字母、数字和下划线'], ['a-b-c', '只能用小写字母、数字和下划线'], ['张三', '只能用小写字母、数字和下划线'], ['_ab', '只能用小写字母、数字和下划线'], ['root', '已经有人用了'], ['admin', '已经有人用了']]
    for (const [name, want] of cases) assert.match((await t.signup(name, pw())).text, new RegExp(want), name)
    assert.match((await t.signup('alice', 'short')).text, /至少 8 位/)
    assert.match((await t.signup('alice', pw(), pw())).text, /两次输的密码不一样/)
    assert.match((await t.signup('alice', 'alice')).text, /至少 8 位|不能和账号一样/)
    assert.match((await t.signup('alice12', 'alice12')).text, /至少 8 位|不能和账号一样/)
    const users = JSON.parse(readFileSync(join(t.gateDir, 'users.json'), 'utf8')).users
    assert.deepEqual(Object.keys(users), ['root'], '不合规矩的一个都没建')
  } finally { t.done() }
})

test('注册了就登录；每人一份自己的 dsh：页面、WebSocket 都只到自己那一份，看不到别人的；负责人还是原来那一份', async () => {
  const t = await setup()
  try {
    const a = await t.signup('alice', pw())
    assert.equal(a.status, 303)
    const alice = t.loginCookie(a)
    assert.ok(alice.startsWith(COOKIE + '='))
    const first = await t.ask('/', { cookie: alice })
    assert.equal(first.status, 503, '第一次进来先等它起来')
    assert.match(first.text, /正在准备你的备课空间/)
    const pageA = await t.page(alice)
    assert.match(pageA.text, /owner=alice home=.*users\/2000\d\/home lockdown=1/)
    assert.match(pageA.text, /key=relay dash=relay url=http:\/\/127\.0\.0\.1:3070\/deepseek\/anthropic/, '注册账号只拿到假密钥和中转地址')
    assert.doesNotMatch(pageA.text, /real-/)
    const bob = t.loginCookie(await t.signup('bob_2', pw()))
    assert.match((await t.page(bob)).text, /owner=bob_2 home=.*users\/2000\d\/home/)
    assert.match((await t.page(alice)).text, /owner=alice/, 'alice 还是 alice 那一份')
    const users = JSON.parse(readFileSync(join(t.gateDir, 'users.json'), 'utf8')).users
    assert.ok(users.alice.uid !== users.bob_2.uid && users.alice.self, '各有各的系统身份编号')
    assert.ok(!('password' in users.alice) && users.alice.hash, '只存摘要')
    const root = await t.ask('/login', { method: 'POST', body: new URLSearchParams({ username: 'root', password: t.rootPassword }).toString() })
    assert.match((await t.ask('/', { cookie: t.loginCookie(root) })).text, /owner=root（原来那一份）/)
    // WebSocket 也按人转：bob 发的话只到 bob 那一份
    const echo = await new Promise((resolve, reject) => {
      const sock = net.connect(t.port, '127.0.0.1', () => {
        sock.write(`GET /ws HTTP/1.1\r\nHost: 127.0.0.1:${t.port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nCookie: ${bob}\r\n\r\n`)
      })
      let got = ''
      sock.on('data', (d) => {
        got += d
        if (got.includes('101') && !got.includes('你好')) sock.write('你好')
        if (got.includes('：你好')) { sock.destroy(); resolve(got) }
      })
      sock.on('error', reject)
      setTimeout(() => { sock.destroy(); resolve(got) }, 3000)
    })
    assert.match(echo, /bob_2：你好/)
  } finally { t.done() }
})

test('同时在用的人满了：停掉最久没用、没开着网页的那一份；闲置 30 分钟自动停', async () => {
  const t = await setup({ maxRunning: 1 })
  try {
    const alice = t.loginCookie(await t.signup('alice', pw()))
    await t.page(alice)
    assert.deepEqual([...t.backends.running.keys()], ['alice'])
    const bob = t.loginCookie(await t.signup('bobby', pw()))
    t.tick(5000)
    assert.match((await t.page(bob)).text, /owner=bobby/)
    assert.deepEqual([...t.backends.running.keys()], ['bobby'], '满了：alice 那一份停了')
    t.tick(31 * 60 * 1000)
    t.backends.sweep()
    assert.equal(t.backends.running.size, 0, '闲置 30 分钟停掉')
    assert.match((await t.page(alice)).text, /owner=alice/, '再来时重新启动，课还在原来的文件夹')
  } finally { t.done() }
})

test('批量账号：001 这样的纯数字账号能注册；一台电脑一口气注册 10 个不被挡', async () => {
  const t = await setup()
  try {
    for (let i = 1; i <= 10; i++) assert.equal((await t.signup(String(i).padStart(3, '0'), pw())).status, 303, String(i))
    assert.match((await t.signup('001', pw())).text, /已经有人用了/)
  } finally { t.done() }
})

test('防刷账号：同一个地址一小时最多注册 30 个', async () => {
  const t = await setup()
  try {
    for (let i = 0; i < 30; i++) assert.equal((await t.signup('user' + i, pw())).status, 303)
    const sixth = await t.signup('user30', pw())
    assert.equal(sixth.status, 429)
    assert.match(sixth.text, /过一个小时再来/)
    t.tick(61 * 60 * 1000)
    assert.equal((await t.signup('user30', pw())).status, 303, '过了一小时可以了')
  } finally { t.done() }
})

test('UT-GATE-QUEUE 人满了排队：开着网页的不挤掉；先来先进、不许插队；排队页关了半分钟就出队', async () => {
  const t = await setup({ maxRunning: 1 })
  try {
    const once = cookie => t.ask('/', { cookie })   // 只问一次（排队时回 503，不等）
    const alice = t.loginCookie(await t.signup('alice', pw()))
    await t.page(alice)
    t.backends.socket('alice', +1)   // alice 开着网页在用
    const bob = t.loginCookie(await t.signup('bobby', pw()))
    const carol = t.loginCookie(await t.signup('carol', pw()))
    let r = await once(bob)
    assert.equal(r.status, 503)
    assert.match(r.text, /排队中[\s\S]*下一个就是你，请耐心等候约 5 分钟[\s\S]*同时最多 1 人/, 'bob 排第一；还没数据，按每人 5 分钟估')
    assert.match(r.text, /location\.reload\(\),5000/, '排队页自己刷新')
    assert.match((await once(carol)).text, /前面还有 <b>1<\/b> 人排队，请耐心等候约 10 分钟/, 'carol 排第二：两个人的时间')
    assert.deepEqual([...t.backends.running.keys()], ['alice'], '开着网页的 alice 没被挤掉')
    t.tick(3 * 60 * 1000)
    t.backends.queue.forEach(q => { q.seen = Date.now() + 3 * 60 * 1000 })   // 排队页一直在刷（假时钟往前走了，让他们也“刚刚来过”）
    assert.match((await once(bob)).text, /已经等了 3 分钟/)
    t.backends.socket('alice', -1)   // alice 关了网页
    const dave = t.loginCookie(await t.signup('davey', pw()))
    t.backends.queue.forEach(q => { q.seen = Date.now() + 3 * 60 * 1000 })
    r = await once(dave)
    assert.match(r.text, /前面还有 <b>2<\/b> 人排队/, '后来的 dave 不能插到 bob、carol 前面')
    assert.match((await t.page(bob)).text, /owner=bobby/, '空出来：排第一的 bob 进去了')
    assert.deepEqual([...t.backends.running.keys()], ['bobby'])
    t.backends.socket('bobby', +1)
    assert.match((await once(carol)).text, /下一个就是你/, 'carol 往前挪了一位')
    t.tick(31 * 1000)   // carol、dave 都半分钟没刷（关了排队页）
    t.backends.queue.find(q => q.name === 'davey').seen += 31 * 1000   // 只有 dave 还在刷
    assert.match((await once(dave)).text, /下一个就是你/, 'carol 走了，dave 排到第一')
    assert.deepEqual(t.backends.queue.map(q => q.name), ['davey'])
  } finally { t.done() }
})
