// 登录门测试共用的夹具（docs/spec/09_单元测试计划.md 第三节）：一个跟真的一样的假 dsh、一个起好的登录门、发请求的小工具。
// 假 dsh：用这次启动的口令换 cookie，没有 cookie 一律 401，WebSocket 也要 cookie；它收到的每个请求记在 seen 里。
import http from 'node:http'
import net from 'node:net'
import { randomBytes } from 'node:crypto'
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { dirname, join } from 'node:path'
import { spawnSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'
import { createGate } from '../gate.mjs'

const here = dirname(fileURLToPath(import.meta.url))
export const TOOL = join(here, '..', 'gate-user.mjs')
export const PASSWORD = 'pw-' + randomBytes(9).toString('base64url')

export function fakeDsh(token) {
  const seen = []
  const name = host => 'dsh-auth-' + Buffer.from(String(host)).toString('hex')
  const server = http.createServer((req, res) => {
    seen.push({ method: req.method, url: req.url, cookie: req.headers.cookie || '' })
    const url = new URL(req.url, 'http://x')
    if (url.searchParams.has('token')) {
      if (url.searchParams.get('token') !== server.token) { res.writeHead(401); return res.end() }
      res.writeHead(303, { location: './', 'set-cookie': `${name(req.headers.host)}=ok-${server.generation}; Path=/; HttpOnly` })
      return res.end()
    }
    if (!String(req.headers.cookie || '').includes(`${name(req.headers.host)}=ok-${server.generation}`)) {
      res.writeHead(401)
      return res.end('dsh 401')
    }
    if (req.method === 'POST') {
      let body = ''
      req.on('data', d => { body += d })
      req.on('end', () => { res.writeHead(200, { 'content-type': 'text/plain' }); res.end('收到：' + body) })
      return
    }
    res.writeHead(200, { 'content-type': 'text/html; charset=utf-8' })
    res.end('<html>dsh 页面 ' + url.pathname + '</html>')
  })
  server.token = token
  server.generation = 1
  server.on('upgrade', (req, socket) => {
    if (!String(req.headers.cookie || '').includes(`${name(req.headers.host)}=ok-${server.generation}`)) {
      socket.end('HTTP/1.1 401 Unauthorized\r\n\r\n')
      return
    }
    socket.write('HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n\r\n')
    socket.on('data', d => socket.write('回声：' + d))
  })
  return { server, seen }
}

export async function setup() {
  const dir = mkdtempSync(join(tmpdir(), 'beike-gate-'))
  const tokenFile = join(dir, 'token')
  const token = randomBytes(24).toString('base64url')
  writeFileSync(tokenFile, token)
  const dsh = fakeDsh(token)
  await new Promise(r => dsh.server.listen(0, '127.0.0.1', r))
  let clock = Date.now()
  const gate = createGate({ targetPort: dsh.server.address().port, gateDir: join(dir, 'gate'), tokenFile, now: () => clock })
  await new Promise(r => gate.listen(0, '127.0.0.1', r))
  const port = gate.address().port
  const user = (action, name, input) => spawnSync(process.execPath, [TOOL, action, name].filter(Boolean),
    { input, encoding: 'utf8', env: { ...process.env, BEIKE_GATE_DIR: join(dir, 'gate') } })
  const ask = (path, { method = 'GET', headers = {}, body, from } = {}) => new Promise((resolve, reject) => {
    const req = http.request({ host: '127.0.0.1', port, method, path, agent: false, ...(from ? { localAddress: from } : {}), headers: { host: `127.0.0.1:${port}`, ...headers } }, (res) => {
      let text = ''
      res.setEncoding('utf8')
      res.on('data', d => { text += d })
      res.on('end', () => resolve({ status: res.statusCode, headers: res.headers, text }))
    })
    req.on('error', reject)
    if (body) req.write(body)
    req.end()
  })
  const login = (name, password, extra = '', from) => ask('/login', { method: 'POST', from, body: `username=${encodeURIComponent(name)}&password=${encodeURIComponent(password)}${extra}`,
    headers: { 'content-type': 'application/x-www-form-urlencoded' } })
  const cookie = res => String([].concat(res.headers['set-cookie'] || [])[0] || '').split(';')[0]
  const socket = (headers) => new Promise((resolve) => {
    const s = net.connect(port, '127.0.0.1', () => {
      s.write(`GET /ws HTTP/1.1\r\nHost: 127.0.0.1:${port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n${headers}\r\n`)
    })
    let got = ''
    s.on('data', (d) => {
      got += d
      if (got.includes('101')) { s.write('你好'); setTimeout(() => { s.destroy(); resolve(got) }, 150) }
    })
    s.on('close', () => resolve(got))
  })
  const close = () => {   // 连着的也断掉，测试才结束得了
    gate.shutdown()
    dsh.server.closeAllConnections()
    dsh.server.close()
    rmSync(dir, { recursive: true, force: true })
  }
  return { dir, dsh, gate, port, user, ask, login, cookie, socket, close, tick: ms => { clock += ms } }
}

