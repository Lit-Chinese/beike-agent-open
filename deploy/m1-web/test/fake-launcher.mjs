// 测试用的假启动器：像 run_beike_web.mjs 一样按 --port 起一个“dsh”，把这次的口令写进 BEIKE_WEB_TOKEN_FILE；
// 页面上写出它是给谁起的（BEIKE_OWNER_ID、数据目录、是否收紧），测试拿它看门有没有转对人。
import http from 'node:http'
import { randomBytes } from 'node:crypto'
import { writeFileSync } from 'node:fs'
const port = Number(process.argv[process.argv.indexOf('--port') + 1])
const token = randomBytes(12).toString('hex')
const who = `owner=${process.env.BEIKE_OWNER_ID} home=${process.env.BEIKE_DSH_HOME} lockdown=${process.env.BEIKE_LOCKDOWN || ''} key=${process.env.DEEPSEEK_API_KEY} dash=${process.env.DASHSCOPE_API_KEY} url=${process.env.DEEPSEEK_BASE_URL}`
const server = http.createServer((req, res) => {
  const url = new URL(req.url, 'http://x')
  if (url.searchParams.get('token') === token) {
    res.writeHead(303, { location: './', 'set-cookie': `dsh-auth-x=${token}; Path=/` })
    return res.end()
  }
  if (!String(req.headers.cookie || '').includes(`dsh-auth-x=${token}`)) { res.writeHead(401); return res.end() }
  res.writeHead(200, { 'content-type': 'text/plain; charset=utf-8' })
  res.end(who)
})
server.on('upgrade', (req, socket) => {
  socket.write('HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n\r\n')
  socket.on('data', d => socket.write(`${process.env.BEIKE_OWNER_ID}：${d}`))
})
server.listen(port, '127.0.0.1', () => {
  setTimeout(() => writeFileSync(process.env.BEIKE_WEB_TOKEN_FILE, token), 200)
})
process.on('SIGTERM', () => process.exit(0))
