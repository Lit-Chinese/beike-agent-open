// 本机预览“小工具”的样子（只给开发看样子用，不用 dsh 的登录口令）：
//
//   node scripts/dev/toolbox_preview.mjs [--port 3092]
//
// 浏览器打开 http://127.0.0.1:3092 ：一个仿 dsh 的页面（左下角能切“新会话页 / 对话进行中”），装着真的 beike-toolbox 插件、
// dsh 自己的配色，背后接真的 /api/beike.toolbox。这节课放在 /tmp/beike-toolbox-preview，不碰真的备课任务。
// 只监听 127.0.0.1；/api/file 只给这节课任务文件夹里的文件。
import http from 'node:http'
import { createRequire } from 'node:module'
import { existsSync, mkdirSync, readFileSync, realpathSync, statSync } from 'node:fs'
import { dirname, join, resolve, sep } from 'node:path'
import { fileURLToPath } from 'node:url'

const project = resolve(dirname(fileURLToPath(import.meta.url)), '../..')   // beike-dsh
const root = resolve(project, '..')
const dsh = process.env.BEIKE_DSH_REPO || join(project, '.local', 'dsh')
const port = Number(process.argv[process.argv.indexOf('--port') + 1]) || 3092
const home = process.env.BEIKE_PREVIEW_DIR || '/tmp/beike-toolbox-preview'
const taskDir = join(home, 'task')
for (const dir of [taskDir, join(home, 'runtime')]) mkdirSync(dir, { recursive: true })
Object.assign(process.env, {
  BEIKE_TASK_DIR: taskDir, BEIKE_TASK_ROOT: join(home, 'runtime'), BEIKE_OWNER_ID: 'demo', BEIKE_TASK_ID: 'preview',
})
const fonts = join(project, 'third_party', 'fonts')
if (!process.env.BEIKE_FONT_DIR && existsSync(fonts)) process.env.BEIKE_FONT_DIR = fonts

const { handleToolbox } = await import(join(project, 'dsh-plugins/beike-toolbox/lib/routes.js'))
const req = createRequire(join(dsh, 'packages/client/ui-conversation/package.json'))
const reactDir = dirname(req.resolve('react/package.json'))
const reactDomDir = dirname(req.resolve('react-dom/package.json'))
const files = {
  '/vendor/react.js': [join(reactDir, 'umd/react.development.js'), 'text/javascript'],
  '/vendor/react-dom.js': [join(reactDomDir, 'umd/react-dom.development.js'), 'text/javascript'],
  '/plugin.js': [join(project, 'dsh-plugins/beike-toolbox/lib/client.js'), 'text/javascript'],
}
const theme = () => ['ui-theme/src/styles/design-platform.css', 'ui-theme/src/styles/base.css']
  .map(p => readFileSync(join(dsh, 'packages/client', p), 'utf8')).join('\n')

const PAGE = `<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>小工具预览（本机）</title>
<link rel="stylesheet" href="/theme.css">
<style>
body { margin: 0; background: var(--dsw-alias-bg-base); color: var(--dsw-alias-label-primary);
  font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', 'PingFang SC', 'Microsoft YaHei', sans-serif; font-size: 14px; }
.app { display: flex; height: 100vh; }
.side { width: 230px; flex: none; border-right: 1px solid var(--dsw-alias-border-l3); padding: 16px 12px; font-size: 13px;
  background: var(--dsw-alias-bg-secondary, #f7f7f8); }
.side b { display: block; margin: 0 6px 8px; }
.side div { padding: 6px 8px; border-radius: 8px; color: var(--dsw-alias-label-secondary); }
.side .on { background: var(--dsw-alias-bg-base); color: var(--dsw-alias-label-primary); }
.main { flex: 1; display: flex; flex-direction: column; align-items: center; justify-content: center; padding: 24px; overflow: auto; }
.main.chatting { justify-content: flex-end; }
.stack { width: min(760px, 100%); }
.brand { font-size: 26px; font-weight: 600; text-align: center; margin-bottom: 18px; }
.modes { display: flex; gap: 6px; align-items: center; margin-bottom: 10px; font-size: 13.5px; }
.modes span { padding: 4px 12px; border-radius: 8px; background: rgba(0,0,0,.05); color: var(--dsw-alias-label-secondary); }
.modes span.on { background: var(--dsw-alias-bg-base); box-shadow: 0 1px 3px rgba(0,0,0,.12); color: var(--dsw-alias-label-primary); font-weight: 600; }
.chat { color: var(--dsw-alias-label-tertiary); margin-bottom: 24px; line-height: 1.8; }
.composer { border: 1px solid var(--dsw-alias-border-l2); border-radius: 18px; padding: 12px 14px; min-height: 92px;
  display: flex; flex-direction: column; justify-content: space-between; background: var(--dsw-alias-bg-base);
  box-shadow: 0 2px 10px rgba(0,0,0,.05); }
.composer textarea { border: 0; outline: 0; resize: none; font: inherit; background: transparent; color: inherit; min-height: 40px; }
.tools { display: flex; gap: 8px; align-items: center; }
.switch { position: fixed; left: 12px; bottom: 12px; font-size: 12px; }
</style>
<script src="/vendor/react.js"></script><script src="/vendor/react-dom.js"></script></head>
<body><div id="app"></div>
<script>let def; window.__ModuleLoader__ = { load(d) { def = d } }</script>
<script src="/plugin.js"></script>
<script>
const h = React.createElement
const regs = []
const state = { blank: true, preset: 'beike-simple', draft: '' }
const plugin = def.factory(n => (n === 'react' ? React : {}))
plugin.apply({
  effect: fn => fn(),
  slots: { inject(_name, fn) { fn() }, register(meta, comp) { regs.push([meta, comp]) } },
  remote: { agentPresets: { select: async (_sid, id) => { state.preset = id; render(); return { ok: true } } } },
})
const slot = name => (regs.find(([meta]) => meta.name === name) || [])[1]
const inputActions = { setDraft: (t) => { state.draft = t; render() }, submit: () => {} }
function App() {
  const sessions = { byId: { s1: { blank: state.blank, projectionValues: { agentPreset: state.preset } } } }
  const props = { sessionId: 's1', useSessions: sel => sel(sessions), inputActions }
  return h('div', { className: 'app' },
    h('aside', { className: 'side' }, h('b', null, '备课任务'), h('div', { className: 'on' }, state.blank ? '新会话' : '帮我准备买水果这节课'),
      h('div', null, '上一个对话')),
    h('main', { className: 'main' + (state.blank ? '' : ' chatting') }, h('div', { className: 'stack' },
      state.blank ? h('div', { className: 'brand' }, '今天备什么课？') : h('div', { className: 'chat' }, '（这里是对话内容）'),
      state.blank ? h('div', { className: 'modes' }, h('span', { className: state.preset === 'beike-simple' ? 'on' : '' }, '简单任务'),
        h('span', { className: state.preset === 'beike-simple' ? '' : 'on' }, '复杂任务')) : null,
      h(slot('conversation.input.dock'), props),
      h('div', { className: 'composer' },
        h('textarea', { value: state.draft, placeholder: '说说要做什么，比如“帮我准备一节买水果的课”',
          onChange: e => { state.draft = e.target.value; render() } }),
        h('div', { className: 'tools' }, h(slot('conversation.input.left'), props))))),
    h(slot('shell.overlay'), {}),
    h('div', { className: 'switch' }, h('button', { onClick: () => { state.blank = !state.blank; render() } },
      state.blank ? '切到：对话进行中' : '切到：新会话页')))
}
const rootEl = ReactDOM.createRoot(document.getElementById('app'))
function render() { rootEl.render(h(App)) }
render()
</script></body></html>`

const server = http.createServer(async (req, res) => {
  const url = new URL(req.url, `http://127.0.0.1:${port}`)
  try {
    if (url.pathname === '/') return send(res, 200, 'text/html; charset=utf-8', PAGE)
    if (url.pathname === '/theme.css') return send(res, 200, 'text/css; charset=utf-8', theme())
    if (files[url.pathname]) return send(res, 200, files[url.pathname][1] + '; charset=utf-8', readFileSync(files[url.pathname][0]))
    if (url.pathname === '/api/beike.toolbox' && req.method === 'POST') {
      const body = await new Promise((ok) => { let b = ''; req.setEncoding('utf8').on('data', d => { b += d }).on('end', () => ok(b)) })
      const out = await handleToolbox(new Request(url.href, { method: 'POST', body }))
      return send(res, out.status, 'application/json; charset=utf-8', await out.text())
    }
    if (url.pathname === '/api/file') {   // 只给这节课任务文件夹里的文件
      const wanted = realpathSync(url.searchParams.get('path') || '/')
      if (!wanted.startsWith(realpathSync(taskDir) + sep) || !statSync(wanted).isFile()) return send(res, 404, 'text/plain', 'not found')
      res.writeHead(200, { 'content-type': wanted.endsWith('.pdf') ? 'application/pdf' : 'application/octet-stream' })
      return res.end(readFileSync(wanted))
    }
    return send(res, 404, 'text/plain', 'not found')
  } catch (error) {
    return send(res, 500, 'text/plain; charset=utf-8', String(error && error.message))
  }
})
function send(res, status, type, body) { res.writeHead(status, { 'content-type': type, 'cache-control': 'no-store' }); res.end(body) }
server.listen(port, '127.0.0.1', () => console.log(`小工具预览：http://127.0.0.1:${port}（这节课在 ${home}）`))
