// P0：登录门和密钥中转的安全约定（docs/spec/09_单元测试计划.md 4.15：UT-GATE-02/03/04/07/08、UT-RELAY-05）。
// 假数据：测试随手生成的账号密码、假 dsh（helpers.mjs）、假上游；不连外网。
import test from 'node:test'
import assert from 'node:assert/strict'
import http from 'node:http'
import net from 'node:net'
import { rmSync, symlinkSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { COOKIE } from '../gate.mjs'
import { createRelay } from '../relay.mjs'
import { setup, PASSWORD } from './helpers.mjs'

const MINUTE = 60 * 1000
const DAY = 24 * 60 * MINUTE
const cookieHeader = res => String([].concat(res.headers['set-cookie'] || [])[0] || '').split(';')[0]

async function loggedIn(t) {
  t.user('add', 'root', `${PASSWORD}\n${PASSWORD}\n`)
  const res = await t.login('root', PASSWORD)
  assert.equal(res.status, 303)
  return cookieHeader(res)
}

function canBind(address) {
  return new Promise((resolve) => {
    const server = net.createServer()
    server.once('error', () => resolve(false))
    server.listen(0, address, () => server.close(() => resolve(true)))
  })
}

test('UT-GATE-02 登录后只跳到站内地址：别的网站、协议相对地址、反斜杠、登录页本身一律回到首页', async () => {
  const t = await setup()
  try {
    t.user('add', 'root', `${PASSWORD}\n${PASSWORD}\n`)
    for (const next of ['//evil.example', '/\\evil.example', 'http://evil.example/', 'https://evil.example', '/login', '/login?next=/x', 'javascript:alert(1)', '']) {
      const res = await t.login('root', PASSWORD, `&next=${encodeURIComponent(next)}`)
      assert.equal(res.status, 303, next)
      assert.equal(res.headers.location, '/', `next=${next}`)
    }
    const good = await t.login('root', PASSWORD, `&next=${encodeURIComponent('/session/abc?x=1')}`)
    assert.equal(good.headers.location, '/session/abc?x=1', '站内地址照常回去')
    const cookie = cookieHeader(good)
    const already = await t.ask('/login?next=' + encodeURIComponent('//evil.example'), { headers: { cookie } })
    assert.equal(already.headers.location, '/', '已登录再打开登录页也一样')
  } finally { t.close() }
})

test('UT-GATE-03 同一个账号换着地址猜：错满 10 次锁 10 分钟（密码对了也进不去），过了再进', async (ctx) => {
  const addresses = ['127.0.0.2', '127.0.0.3', '127.0.0.4', '127.0.0.5']
  for (const address of addresses) {
    if (!(await canBind(address))) return ctx.skip(`本机没有 ${address}（Mac 默认只有 127.0.0.1；在 Linux 镜像里跑）`)
  }
  const t = await setup()
  try {
    t.user('add', 'root', `${PASSWORD}\n${PASSWORD}\n`)
    let tries = 0
    for (const from of addresses.slice(0, 3)) {
      for (let i = 0; i < 4 && tries < 10; i++, tries++) {   // 每个地址都没到“同一地址错 5 次”
        assert.equal((await t.login('root', 'wrong-' + tries, '', from)).status, 401)
      }
    }
    const locked = await t.login('root', PASSWORD, '', addresses[3])
    assert.equal(locked.status, 429, '换一个干净的地址、密码也对，还是进不去')
    assert.match(locked.text, /试错太多次了，10 分钟后再试/)
    t.tick(10 * MINUTE + 1000)
    assert.equal((await t.login('root', PASSWORD, '', addresses[3])).status, 303, '过了 10 分钟能进')
  } finally { t.close() }
})

test('UT-GATE-04 登录 cookie 改了内容、过了期、签名不对，都当没登录', async () => {
  const t = await setup()
  try {
    const cookie = await loggedIn(t)
    assert.equal((await t.ask('/api/x', { headers: { cookie } })).status, 200, '原样的能用')
    const [, payload, sig] = cookie.slice(COOKIE.length + 1).split('.')
    const data = JSON.parse(Buffer.from(payload, 'base64url').toString())
    const forge = changes => `${COOKIE}=v1.${Buffer.from(JSON.stringify({ ...data, ...changes })).toString('base64url')}.${sig}`
    for (const [why, bad] of [
      ['换成别的账号', forge({ u: 'someone' })],
      ['把过期时间往后改', forge({ exp: data.exp + 365 * DAY })],
      ['签名乱写', `${COOKIE}=v1.${payload}.${'A'.repeat(sig.length)}`],
      ['少一段', `${COOKIE}=v1.${payload}`],
      ['不是 v1', `${COOKIE}=v2.${payload}.${sig}`],
    ]) {
      assert.equal((await t.ask('/api/x', { headers: { cookie: bad } })).status, 401, why)
    }
    t.tick(30 * DAY + 1000)
    assert.equal((await t.ask('/api/x', { headers: { cookie } })).status, 401, '30 天后过期')
    assert.equal(t.dsh.seen.filter(r => r.url === '/api/x').length, 1, '只有第一次真到了 dsh')
  } finally { t.close() }
})

test('UT-GATE-07 dsh 口令文件被换成链接、或内容不像口令：门不去读、不拿它去 dsh 换 cookie', async () => {
  for (const [why, plant] of [
    ['换成指向真口令的链接', (t, tokenFile) => {
      const real = join(t.dir, 'real-token'); writeFileSync(real, t.dsh.server.token)
      rmSync(tokenFile); symlinkSync(real, tokenFile)
    }],
    ['内容不像口令（像一份别的文件）', (_t, tokenFile) => writeFileSync(tokenFile, '{"users": {"root": {"hash": "x"}}}')],
    ['内容太短', (_t, tokenFile) => writeFileSync(tokenFile, 'abc')],
  ]) {
    const t = await setup()
    try {
      const cookie = await loggedIn(t)
      plant(t, join(t.dir, 'token'))
      const res = await t.ask('/', { headers: { cookie, accept: 'text/html' } })
      assert.equal(res.status, 503, why)
      assert.equal(t.dsh.seen.filter(r => r.url.includes('token=')).length, 0, `${why}：没拿去 dsh 换 cookie`)
      assert.doesNotMatch(res.text, /users|hash/, `${why}：页面里没有文件内容`)
    } finally { t.close() }
  }
})

test('UT-GATE-08 浏览器自己带的 dsh cookie（伪造的）不转给 dsh，转过去的是门换来的', async () => {
  const t = await setup()
  try {
    const cookie = await loggedIn(t)
    const forged = 'dsh-auth-' + Buffer.from('127.0.0.1').toString('hex') + '=forged-by-browser'
    const res = await t.ask('/page', { headers: { cookie: `${cookie}; ${forged}; theme=dark` } })
    assert.equal(res.status, 200)
    const seen = t.dsh.seen.filter(r => r.url === '/page').pop()
    assert.doesNotMatch(seen.cookie, /forged-by-browser/)
    assert.doesNotMatch(seen.cookie, new RegExp(`${COOKIE}=`), '门自己的登录 cookie 也不给 dsh')
    assert.match(seen.cookie, /=ok-1/, '带的是门换来的真 cookie')
  } finally { t.close() }
})

test('UT-RELAY-05 密钥中转：出错、404、正常转发时，回给调用方的内容和日志里都没有真密钥', async () => {
  const keys = { DEEPSEEK_API_KEY: 'sk-real-deepseek-0001', DASHSCOPE_API_KEY: 'sk-real-dashscope-0002', PIXABAY_API_KEY: 'real-pixabay-0003' }
  const logs = []
  const upstream = http.createServer((req, res) => { res.writeHead(200, { 'content-type': 'application/json' }); res.end('{"ok":true}') })
  await new Promise(r => upstream.listen(0, '127.0.0.1', r))
  let down = false
  const request = (url, options, callback) => {
    if (down) {   // 上游连不上
      const fake = new http.ClientRequest(`http://127.0.0.1:1/`)
      return fake
    }
    return http.request({ host: '127.0.0.1', port: upstream.address().port, path: url.pathname + url.search, method: options.method, headers: options.headers }, callback)
  }
  const relay = createRelay({ env: keys, request, log: line => logs.push(line) })
  await new Promise(r => relay.listen(0, '127.0.0.1', r))
  const ask = async (path, headers = {}) => {
    const res = await fetch(`http://127.0.0.1:${relay.address().port}${path}`, { headers })
    return { status: res.status, text: await res.text(), headers: JSON.stringify([...res.headers]) }
  }
  try {
    const results = [
      await ask('/deepseek/v1/models', { authorization: 'Bearer relay' }),
      await ask('/pixabay/api/?q=apple'),
      await ask('/nowhere/x'),
      await ask('/pexels/v1/search'),   // 没配这家的密钥
    ]
    down = true
    results.push(await ask('/dashscope/api/v1/tasks/x', { authorization: 'Bearer relay' }))
    assert.deepEqual(results.map(r => r.status), [200, 200, 404, 404, 502])
    const everything = JSON.stringify(results) + logs.join('\n')
    for (const key of Object.values(keys)) assert.ok(!everything.includes(key), `没漏出 ${key.slice(0, 8)}…`)
  } finally {
    relay.close(); upstream.close()
  }
})
