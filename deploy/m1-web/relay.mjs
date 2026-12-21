// 密钥中转：自己注册的账号，它那一份 dsh 手里没有真密钥。
//
// dsh 的读文件工具能读服务器上任意路径（只限制写，不限制读），智能体被人一说“读 /proc/self/environ”，
// 就能把自己进程里的环境变量（模型密钥）念出来。所以给注册账号的 dsh 和它带起来的工具只发一个假密钥“relay”，
// 外加一个本机地址：请求先到这里（登录门进程里，root 身份，注册账号的进程读不到它的内存和环境），
// 换上真密钥再转给 DeepSeek、百炼、图库。负责人自己的账号（root）照旧直接用真密钥。
//
//   /deepseek/…  → https://api.deepseek.com/…      （x-api-key 或 Authorization 换成真的）
//   /dashscope/… → https://dashscope.aliyuncs.com/… （Authorization: Bearer 真密钥）
//   /pexels/…    → https://api.pexels.com/…         （Authorization: 真密钥）
//   /pixabay/…   → https://pixabay.com/…            （查询参数 key=真密钥）
// 只开在 127.0.0.1；只转这几处，别的路径一律 404。
import http from 'node:http'
import https from 'node:https'

export const RELAY_KEY = 'relay'

export function upstreams(env = process.env) {
  return {
    deepseek: { origin: 'https://api.deepseek.com', key: env.DEEPSEEK_API_KEY, auth: 'deepseek' },
    dashscope: { origin: 'https://dashscope.aliyuncs.com', key: env.DASHSCOPE_API_KEY, auth: 'bearer' },
    pexels: { origin: 'https://api.pexels.com', key: env.PEXELS_API_KEY, auth: 'raw' },
    pixabay: { origin: 'https://pixabay.com', key: env.PIXABAY_API_KEY, auth: 'query' },
  }
}

/** 注册账号的 dsh 用的环境：真密钥换成假的，各家地址指到中转。 */
export function relayEnv(base) {
  return {
    DEEPSEEK_API_KEY: RELAY_KEY,
    DEEPSEEK_BASE_URL: `${base}/deepseek/anthropic`,
    DEEPSEEK_SEARCH_BASE_URL: `${base}/deepseek/anthropic/v1`,
    // 课件工具（pptkit）走 DeepSeek 的 OpenAI 写法，和 dsh 的地址不一样，启动器转交时改名
    BEIKE_PPT_DEEPSEEK_BASE_URL: `${base}/deepseek/v1`,
    DASHSCOPE_API_KEY: RELAY_KEY,
    DASHSCOPE_BASE_URL: `${base}/dashscope/compatible-mode/v1`,
    QWEN_IMAGE_BASE_URL: `${base}/dashscope`,
    QWEN_TTS_BASE_URL: `${base}/dashscope/api/v1`,
    PEXELS_API_KEY: RELAY_KEY,
    PEXELS_API_URL: `${base}/pexels/v1/search`,
    PIXABAY_API_KEY: RELAY_KEY,
    PIXABAY_API_URL: `${base}/pixabay/api/`,
  }
}

const HOP = new Set(['host', 'connection', 'keep-alive', 'proxy-connection', 'transfer-encoding', 'upgrade', 'te', 'trailer'])

export function createRelay({ env = process.env, request = https.request, log = () => {} } = {}) {
  const targets = upstreams(env)
  return http.createServer((req, res) => {
    const match = /^\/([a-z]+)(\/.*)?$/.exec(req.url || '')
    const target = match && targets[match[1]]
    if (!target || !target.key) {
      res.writeHead(404, { 'content-type': 'text/plain; charset=utf-8' })
      res.end('没有这个转发地址，或者服务器上没配这家的密钥')
      return
    }
    const url = new URL(match[2] || '/', target.origin)
    if (url.origin !== target.origin) { res.writeHead(400); res.end(); return }
    const headers = {}
    for (const [name, value] of Object.entries(req.headers)) if (!HOP.has(name)) headers[name] = value
    delete headers['x-api-key']
    delete headers.authorization
    if (target.auth === 'deepseek') {
      // dsh 用 x-api-key（Anthropic 写法），课件工具用 Authorization: Bearer（OpenAI 写法）
      if ('x-api-key' in req.headers) headers['x-api-key'] = target.key
      else headers.authorization = `Bearer ${target.key}`
    } else if (target.auth === 'bearer') headers.authorization = `Bearer ${target.key}`
    else if (target.auth === 'raw') headers.authorization = target.key
    else url.searchParams.set('key', target.key)
    const out = request(url, { method: req.method, headers }, (upstream) => {
      const back = {}
      for (const [name, value] of Object.entries(upstream.headers)) if (!HOP.has(name)) back[name] = value
      res.writeHead(upstream.statusCode || 502, back)
      upstream.pipe(res)
    })
    out.on('error', (error) => {
      log(`转发 ${match[1]} 出错：${error.message}`)
      if (!res.headersSent) res.writeHead(502, { 'content-type': 'text/plain; charset=utf-8' })
      res.end('转发出错')
    })
    res.on('close', () => { if (!res.writableFinished) out.destroy() })
    req.pipe(out)
  })
}
