// 密钥中转（relay.mjs）：假密钥进来、真密钥出去，只转那几家，别的路径不转。
// 上游用本机一个假服务器代替：它把收到的地址和密钥头原样写回来。
import { test } from 'node:test'
import assert from 'node:assert/strict'
import http from 'node:http'
import { createRelay, relayEnv } from '../relay.mjs'

async function setup() {
  const upstream = http.createServer((req, res) => {
    let body = ''
    req.on('data', d => { body += d })
    req.on('end', () => {
      res.writeHead(200, { 'content-type': 'application/json' })
      res.end(JSON.stringify({ origin: req.headers['x-origin'], path: req.url, apiKey: req.headers['x-api-key'] ?? null,
        auth: req.headers.authorization ?? null, body }))
    })
  })
  await new Promise(r => upstream.listen(0, '127.0.0.1', r))
  const request = (url, options, callback) => http.request({ host: '127.0.0.1', port: upstream.address().port,
    path: url.pathname + url.search, method: options.method, headers: { ...options.headers, 'x-origin': url.origin } }, callback)
  const relay = createRelay({ env: { DEEPSEEK_API_KEY: 'real-ds', DASHSCOPE_API_KEY: 'real-dash', PIXABAY_API_KEY: 'real-px' }, request })
  await new Promise(r => relay.listen(0, '127.0.0.1', r))
  const base = `http://127.0.0.1:${relay.address().port}`
  const ask = async (path, headers = {}, body) => {
    const res = await fetch(base + path, { method: body ? 'POST' : 'GET', headers, body })
    return { status: res.status, json: res.status === 200 ? await res.json() : null }
  }
  return { ask, close: () => { relay.close(); upstream.close() } }
}

test('DeepSeek：dsh 的 x-api-key 和课件工具的 Bearer 都换成真密钥，正文原样转过去', async () => {
  const t = await setup()
  try {
    const a = await t.ask('/deepseek/anthropic/v1/messages', { 'x-api-key': 'relay' }, '{"model":"deepseek-flash"}')
    assert.deepEqual([a.json.origin, a.json.path, a.json.apiKey, a.json.auth, a.json.body],
      ['https://api.deepseek.com', '/anthropic/v1/messages', 'real-ds', null, '{"model":"deepseek-flash"}'])
    const b = await t.ask('/deepseek/v1/chat/completions', { authorization: 'Bearer relay' }, '{}')
    assert.deepEqual([b.json.apiKey, b.json.auth], [null, 'Bearer real-ds'])
  } finally { t.close() }
})

test('百炼用 Bearer，Pixabay 把密钥放进查询参数（覆盖进来的假 key）', async () => {
  const t = await setup()
  try {
    const a = await t.ask('/dashscope/api/v1/services/aigc/text2image/image-synthesis', { authorization: 'Bearer relay' }, '{}')
    assert.deepEqual([a.json.origin, a.json.path, a.json.auth], ['https://dashscope.aliyuncs.com', '/api/v1/services/aigc/text2image/image-synthesis', 'Bearer real-dash'])
    const b = await t.ask('/pixabay/api/?q=apple&key=relay')
    assert.equal(b.json.origin, 'https://pixabay.com')
    assert.equal(new URL(b.json.path, 'http://x').searchParams.get('key'), 'real-px')
    assert.equal(new URL(b.json.path, 'http://x').searchParams.get('q'), 'apple')
  } finally { t.close() }
})

test('不认识的地址、没配密钥的那家都不转；跳不到别的网站', async () => {
  const t = await setup()
  try {
    assert.equal((await t.ask('/evil/x')).status, 404)
    assert.equal((await t.ask('/pexels/v1/search')).status, 404, '服务器上没配 Pexels 密钥')
    assert.equal((await t.ask('/')).status, 404)
    const odd = await t.ask('/deepseek//evil.example.com/x', { 'x-api-key': 'relay' })
    assert.ok(odd.status !== 200 || odd.json.origin === 'https://api.deepseek.com')
  } finally { t.close() }
})

test('relayEnv：注册账号拿到的全是假密钥和本机地址', () => {
  const env = relayEnv('http://127.0.0.1:3070')
  for (const [name, value] of Object.entries(env)) {
    if (/KEY/.test(name)) assert.equal(value, 'relay', name)
    else assert.match(value, /^http:\/\/127\.0\.0\.1:3070\//, name)
  }
})
