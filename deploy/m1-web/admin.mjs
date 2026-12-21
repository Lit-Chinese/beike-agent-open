// 管理员后台：管理员能看到所有人的情况——账号和在线情况、每人做的文件、每人的对话记录。
// 只读不改：不删文件、不改账号、不替人登录。
//
//   /__gate/admin                          所有账号：建号时间、在线情况、几节课、几段对话、最近一次动静
//   /__gate/admin/u/<账号>                  这个人的每节课（成品文件可下载、过程记录）和每段对话
//   /__gate/admin/u/<账号>/file?p=…         下载一个文件（只认这个人的 tasks/、runtime/ 里面的，不跟链接）
//   /__gate/admin/u/<账号>/chat?s=…         看一段对话（学生说的、智能体答的、思考过程、用了哪些工具）
//        &fmt=md 下载成文字稿；&fmt=jsonl 下载原始记录（研究分析用）
//   /__gate/admin/u/<账号>/export           这个人全部对话合成一份文字稿下载
//
// 谁是管理员：负责人的账号（BEIKE_GATE_OWNER，默认 root），加上 users.json 里标了 admin: true 的
// （node gate-user.mjs admin <账号> 标上；unadmin 去掉）。别的账号来访一律 403。
//
// 读的是各人自己能写的目录（dsh 和工具以这个人的身份在里面写），所以：不跟符号链接、路径不许出界、只读普通文件。
import { closeSync, constants as fsConstants, createReadStream, fstatSync, lstatSync, openSync, readdirSync, readFileSync } from 'node:fs'
import { join, extname, basename, sep } from 'node:path'
import { promisify } from 'node:util'
import zlib from 'node:zlib'

const unzstd = promisify(zlib.zstdDecompress)
const SESSION_MAX = 64 * 1024 * 1024   // 一段对话的压缩记录最多读这么大，免得一个异常文件拖住登录门
const MODES = { 'beike-simple': '简单任务', 'beike-lesson': '教案', 'beike-ppt': 'PPT', 'beike-game': '游戏' }
const INLINE = { '.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.webp': 'image/webp', '.gif': 'image/gif',
  '.wav': 'audio/wav', '.mp3': 'audio/mpeg', '.pdf': 'application/pdf' }

// ── 读 dsh 的对话记录 ────────────────────────────────────────────
// dsh 把一段对话存成一串独立的 zstd 帧（头一帧是会话头，之后每次追加一帧）；Node 一次性解压只解第一帧，所以按帧切开再解。
export function zstdFrames(buf) {
  const out = []
  let i = 0
  while (i + 4 <= buf.length) {
    const magic = buf.readUInt32LE(i)
    if ((magic & 0xFFFFFFF0) === 0x184D2A50) {   // 可跳过帧
      if (i + 8 > buf.length) break
      i += 8 + buf.readUInt32LE(i + 4)
      continue
    }
    if (magic !== 0xFD2FB528) throw new Error('对话记录格式不对')
    const start = i
    let p = i + 4
    const fhd = buf[p++]
    const single = (fhd >> 5) & 1
    p += (single ? 0 : 1) + [0, 1, 2, 4][fhd & 3] + [single ? 1 : 0, 2, 4, 8][fhd >> 6]
    let complete = false
    while (p + 3 <= buf.length) {
      const h = buf[p] | (buf[p + 1] << 8) | (buf[p + 2] << 16)
      p += 3 + (((h >> 1) & 3) === 1 ? 1 : h >>> 3)
      if (h & 1) { complete = true; break }
    }
    if ((fhd >> 2) & 1) p += 4
    if (!complete || p > buf.length) break   // 最后一帧没写完（正在写或者写断了）：前面完整的照样看
    out.push(buf.subarray(start, p))
    i = p
  }
  return out
}

export async function readSessionEvents(file) {
  const raw = readPlain(file, SESSION_MAX)
  let text
  if (file.endsWith('.zstd')) {
    const parts = []
    for (const frame of zstdFrames(raw)) parts.push(await unzstd(frame))
    text = Buffer.concat(parts).toString('utf8')
  } else {
    text = raw.toString('utf8')
  }
  const events = []
  for (const line of text.split('\n')) {
    if (!line.trim()) continue
    try { events.push(JSON.parse(line)) } catch { /* 写断的一行：跳过 */ }
  }
  return events
}

// 只读普通文件、不跟链接（O_NOFOLLOW 管最后一节，safePath 管前面每一节）
function readPlain(file, limit) {
  const fd = openSync(file, fsConstants.O_RDONLY | fsConstants.O_NOFOLLOW)
  try {
    const st = fstatSync(fd)
    if (!st.isFile()) throw new Error('不是文件')
    if (st.size > limit) throw new Error('文件太大')
    return readFileSync(fd)
  } finally { closeSync(fd) }
}

// rel 是相对 base 的路径：不许有 ..、绝对路径、空节；从 base 往下每一节都不能是符号链接
export function safePath(base, rel) {
  const parts = String(rel || '').split('/')
  if (!rel || parts.some(s => !s || s === '.' || s === '..' || s.includes('\0') || s.includes('\\'))) return null
  let at = base
  for (const part of parts) {
    at = join(at, part)
    let st
    try { st = lstatSync(at) } catch { return null }
    if (st.isSymbolicLink()) return null
  }
  return at.startsWith(base + sep) ? at : null
}

function list(dir) {
  try { return readdirSync(dir, { withFileTypes: true }).filter(d => !d.name.startsWith('.') && !d.isSymbolicLink()) } catch { return [] }
}
function stat(file) { try { return lstatSync(file) } catch { return null } }

// 一节课里所有文件（往下最多三层），相对 base
function walk(base, rel, depth = 0, out = []) {
  for (const d of list(join(base, rel))) {
    const child = rel ? `${rel}/${d.name}` : d.name
    if (d.isDirectory() && depth < 3) walk(base, child, depth + 1, out)
    else if (d.isFile()) {
      const st = stat(join(base, child))
      if (st) out.push({ rel: child, size: st.size, mtime: st.mtimeMs })
    }
  }
  return out
}

function readJson(file) { try { return JSON.parse(readPlain(file, 1024 * 1024).toString('utf8')) } catch { return null } }

// ── 一个人的数据在哪 ─────────────────────────────────────────────
export function createAdmin({ stateRoot, users, owner = 'root', backends = null, now = () => Date.now() }) {
  const isAdmin = name => Boolean(name) && (name === owner || users()[name]?.admin === true)
  const dirsOf = (name) => {
    const record = users()[name]
    if (!record) return null
    if (name === owner) return { home: join(stateRoot, 'home'), tasks: join(stateRoot, 'tasks'), runtime: join(stateRoot, 'chain-runtime') }
    if (!Number.isInteger(record.uid)) return null   // 还没登录过一次，没有自己的目录
    const top = join(stateRoot, 'users', String(record.uid))
    return { home: join(top, 'home'), tasks: join(top, 'tasks'), runtime: join(top, 'runtime') }
  }

  // 每节课：tasks/<工作区>/<课>/
  const lessonsOf = (dirs) => {
    const out = []
    for (const ws of list(dirs.tasks).filter(d => d.isDirectory())) {
      for (const lesson of list(join(dirs.tasks, ws.name)).filter(d => d.isDirectory())) {
        const key = `${ws.name}/${lesson.name}`
        const meta = readJson(join(dirs.runtime, key, 'lesson', 'meta.json'))
        const files = walk(dirs.tasks, key).map(f => ({ ...f, p: `tasks/${f.rel}`, show: f.rel.slice(key.length + 1) }))
        const traces = walk(dirs.runtime, key).filter(f => /\.(json|jsonl)$/.test(f.rel) && !/\/vr\//.test(f.rel))
          .map(f => ({ ...f, p: `runtime/${f.rel}`, show: f.rel.slice(key.length + 1) }))
        const last = Math.max(0, ...files.map(f => f.mtime), ...traces.map(f => f.mtime))
        out.push({ key, title: meta?.title || lesson.name, files, traces, last })
      }
    }
    return out.sort((a, b) => b.last - a.last)
  }

  // 每段对话：home/sessions/<按目录起的名>/<session-…>/session.vN.jsonl[.zstd]（取最新一代）
  const sessionFiles = (dirs) => {
    const out = []
    const root = join(dirs.home, 'sessions')
    for (const group of list(root).filter(d => d.isDirectory())) {
      for (const s of list(join(root, group.name)).filter(d => d.isDirectory() && d.name.startsWith('session-'))) {
        const names = list(join(root, group.name, s.name)).filter(d => d.isFile() && /^session(\.v\d+)?\.jsonl(\.zstd)?$/.test(d.name))
          .map(d => d.name).sort((a, b) => (Number(/\.v(\d+)\./.exec(b)?.[1] || 0) - Number(/\.v(\d+)\./.exec(a)?.[1] || 0)))
        if (!names.length) continue
        const file = join(root, group.name, s.name, names[0])
        const st = stat(file)
        if (st) out.push({ id: `${group.name}/${s.name}`, file, size: st.size, mtime: st.mtimeMs })
      }
    }
    return out
  }

  const summaries = new Map()   // 文件 → { mtime, size, summary }：没变就不重新解
  const summarize = async (dirs, s) => {
    const known = summaries.get(s.file)
    if (known && known.mtime === s.mtime && known.size === s.size) return known.summary
    let summary
    try {
      const events = await readSessionEvents(s.file)
      const head = events.find(e => e.type === 'session') || {}
      const titles = events.filter(e => e.type === 'session/title')
      const asks = events.filter(isStudentSays)
      const modes = [...new Set(events.filter(e => e.type === 'agent-preset/selected').map(e => MODES[e.data?.agentPreset] || e.data?.agentPreset))]
      const cwd = String(head.cwd || '')
      summary = { id: s.id, title: titles.at(-1)?.data?.title || (asks[0] ? said(asks[0]).slice(0, 20) : '（还没说话）'),
        lesson: cwd.startsWith(dirs.tasks + sep) ? cwd.slice(dirs.tasks.length + 1) : '',
        created: head.createdAt || 0, last: Math.max(head.createdAt || 0, ...events.map(e => e.time || 0)),
        asks: asks.length, tools: events.filter(e => e.type === 'tool/call').length, modes }
    } catch (error) {
      summary = { id: s.id, title: '（记录读不出来：' + error.message + '）', lesson: '', created: 0, last: s.mtime, asks: 0, tools: 0, modes: [] }
    }
    summaries.set(s.file, { mtime: s.mtime, size: s.size, summary })
    return summary
  }
  const sessionsOf = async (dirs) => {
    const out = []
    for (const s of sessionFiles(dirs)) out.push(await summarize(dirs, s))
    return out.sort((a, b) => b.last - a.last)
  }

  const online = (name) => {
    if (!backends) return { text: '—', rank: 0 }
    const e = backends.running.get(name)
    const waiting = backends.queue.findIndex(q => q.name === name)
    if (e && e.ws > 0) return { text: `在用（开着 ${e.ws} 个页面）`, rank: 3 }
    if (e && !e.ready) return { text: '正在打开', rank: 2 }
    if (e) return { text: `开着，${Math.round((now() - e.last) / 60000)} 分钟没动`, rank: 2 }
    if (waiting >= 0) return { text: `排队中（前面 ${waiting} 人）`, rank: 1 }
    return { text: '没在线', rank: 0 }
  }

  // ── 路由 ──────────────────────────────────────────────────────
  async function handle(req, res, url, user) {
    if (!isAdmin(user)) return send(res, 403, shell('只有管理员能看', `<p class="empty">这一页只有管理员能看。<a href="/">回到备课</a></p>`))
    if (req.method !== 'GET' && req.method !== 'HEAD') return send(res, 405, '只能看，不能改')
    const parts = url.pathname.split('/').filter(Boolean).slice(2)   // 去掉 __gate/admin
    if (!parts.length) return send(res, 200, await home(user))
    let name
    try { name = decodeURIComponent(parts[1] || '') } catch { name = '' }
    if (parts[0] !== 'u' || !Object.hasOwn(users(), name)) return send(res, 404, shell('没有这个账号', '<p class="empty">没有这个账号。<a href="/__gate/admin">回到总览</a></p>'))
    const dirs = dirsOf(name)
    const what = parts[2] || ''
    if (!what) return send(res, 200, await person(name, dirs))
    if (!dirs) return send(res, 404, '这个账号还没登录过，没有东西')
    if (what === 'file') return file(req, res, dirs, url.searchParams.get('p'))
    if (what === 'chat') return chat(res, name, dirs, url.searchParams.get('s'), url.searchParams.get('fmt'))
    if (what === 'export') return exportAll(res, name, dirs)
    return send(res, 404, '没有这一页')
  }

  async function home(me) {
    const all = users()
    const rows = []
    for (const name of Object.keys(all)) {
      const dirs = dirsOf(name)
      const lessons = dirs ? lessonsOf(dirs) : []
      const sessions = dirs ? await sessionsOf(dirs) : []
      const last = Math.max(0, ...lessons.map(l => l.last), ...sessions.map(s => s.last))
      const files = lessons.reduce((n, l) => n + l.files.filter(f => !f.rel.includes('/资料/')).length, 0)
      rows.push({ name, created: all[name].created || '', admin: isAdmin(name), on: online(name), lessons: lessons.length, files, sessions: sessions.length,
        asks: sessions.reduce((n, s) => n + s.asks, 0), last })
    }
    rows.sort((a, b) => b.on.rank - a.on.rank || b.last - a.last || a.name.localeCompare(b.name))
    const live = rows.filter(r => r.on.rank >= 2).length
    const body = `
      <p class="lead">共 ${rows.length} 个账号，现在 ${live} 人开着${backends ? `（最多同时 ${esc(String(backendsMax()))} 人）` : ''}。点账号看这个人的课、文件和对话。</p>
      <table><thead><tr><th>账号</th><th>在线情况</th><th>最近一次动静</th><th>课</th><th>文件</th><th>对话</th><th>说了几句</th><th>建号</th></tr></thead><tbody>
      ${rows.map(r => `<tr><td><a href="/__gate/admin/u/${encodeURIComponent(r.name)}">${esc(r.name)}</a>${r.admin ? ' <span class="tag">管理员</span>' : ''}</td>
        <td class="${r.on.rank >= 2 ? 'on' : 'off'}">${esc(r.on.text)}</td><td>${r.last ? when(r.last) : '—'}</td>
        <td>${r.lessons}</td><td>${r.files}</td><td>${r.sessions}</td><td>${r.asks}</td><td>${esc(String(r.created).slice(0, 16).replace('T', ' '))}</td></tr>`).join('')}
      </tbody></table>`
    return shell('管理员后台', body, me)
  }
  const backendsMax = () => process.env.BEIKE_MAX_RUNNING || '—'

  async function person(name, dirs) {
    if (!dirs) return shell(name, `<p class="empty">${esc(name)} 建了号但还没登录过，没有课和对话。</p>`, '', name)
    const lessons = lessonsOf(dirs)
    const sessions = await sessionsOf(dirs)
    const link = (p, text) => `<a href="/__gate/admin/u/${encodeURIComponent(name)}/file?p=${encodeURIComponent(p)}">${esc(text)}</a>`
    const lessonHtml = lessons.map(l => {
      const groups = new Map()
      for (const f of l.files) {
        const folder = f.show.includes('/') ? f.show.split('/')[0] : '（课包根目录）'
        if (!groups.has(folder)) groups.set(folder, [])
        groups.get(folder).push(f)
      }
      const talk = sessions.filter(s => s.lesson === l.key)
      return `<section class="card"><h3>${esc(l.title)} <small>${esc(l.key)}</small></h3>
        ${[...groups].map(([folder, files]) => `<div class="folder"><b>${esc(folder)}</b><ul>${files.sort((a, b) => b.mtime - a.mtime)
          .map(f => `<li>${link(f.p, f.show.split('/').slice(1).join('/') || f.show)} <small>${size(f.size)} · ${when(f.mtime)}</small></li>`).join('')}</ul></div>`).join('') || '<p class="empty">还没有文件</p>'}
        ${l.traces.length ? `<details><summary>过程记录（思维链、课包历史，研究用）</summary><ul>${l.traces.map(f => `<li>${link(f.p, f.show)} <small>${size(f.size)} · ${when(f.mtime)}</small></li>`).join('')}</ul></details>` : ''}
        <p class="sub">这节课的对话：${talk.length ? talk.map(s => chatLink(name, s)).join('、') : '无'}</p></section>`
    }).join('')
    const sessionHtml = sessions.length ? `<table><thead><tr><th>对话</th><th>哪节课</th><th>用过的模式</th><th>开始</th><th>最后</th><th>说了几句</th><th>用了几次工具</th><th>下载</th></tr></thead><tbody>
      ${sessions.map(s => `<tr><td>${chatLink(name, s)}</td><td>${esc(lessons.find(l => l.key === s.lesson)?.title || s.lesson || '—')}</td><td>${esc(s.modes.join('、') || '—')}</td>
        <td>${s.created ? when(s.created) : '—'}</td><td>${when(s.last)}</td><td>${s.asks}</td><td>${s.tools}</td>
        <td><a href="${chatUrl(name, s.id)}&fmt=md">文字稿</a> · <a href="${chatUrl(name, s.id)}&fmt=jsonl">原始记录</a></td></tr>`).join('')}</tbody></table>`
      : '<p class="empty">还没有对话</p>'
    return shell(name, `
      <p class="lead">在线情况：${esc(online(name).text)}。${sessions.length ? `<a class="btn" href="/__gate/admin/u/${encodeURIComponent(name)}/export">全部对话下载成一份文字稿</a>` : ''}</p>
      <h2>对话记录（${sessions.length}）</h2>${sessionHtml}
      <h2>课和文件（${lessons.length} 节课）</h2>${lessonHtml || '<p class="empty">还没有课</p>'}`, '', name)
  }
  const chatUrl = (name, id) => `/__gate/admin/u/${encodeURIComponent(name)}/chat?s=${encodeURIComponent(id)}`
  const chatLink = (name, s) => `<a href="${chatUrl(name, s.id)}">${esc(s.title)}</a>`

  function file(req, res, dirs, p) {
    const m = /^(tasks|runtime)\/(.+)$/.exec(String(p || ''))
    const full = m && safePath(dirs[m[1]], m[2])
    let fd
    try {
      if (!full) throw new Error()
      fd = openSync(full, fsConstants.O_RDONLY | fsConstants.O_NOFOLLOW)
      if (!fstatSync(fd).isFile()) throw new Error()
    } catch {
      if (fd !== undefined) closeSync(fd)
      return send(res, 404, '没有这个文件')
    }
    const st = fstatSync(fd)
    const ext = extname(full).toLowerCase()
    const inline = INLINE[ext]
    const nameStar = encodeURIComponent(basename(full))
    // 学生做的网页（游戏、VR）不在这个地址上直接打开：一律下载，免得里面的脚本借管理员的登录做事
    res.writeHead(200, { 'content-type': inline || 'application/octet-stream', 'content-length': st.size,
      'content-disposition': `${inline ? 'inline' : 'attachment'}; filename*=UTF-8''${nameStar}`,
      'x-content-type-options': 'nosniff', 'content-security-policy': 'sandbox', 'cache-control': 'no-store' })
    if (req.method === 'HEAD') { closeSync(fd); return res.end() }
    createReadStream(null, { fd }).pipe(res)
  }

  async function loadChat(dirs, id) {
    const m = /^([^/]+)\/(session-[A-Za-z0-9-]+)$/.exec(String(id || ''))
    if (!m) return null
    const s = sessionFiles(dirs).find(x => x.id === id)
    if (!s) return null
    return { s, events: await readSessionEvents(s.file), summary: await summarize(dirs, s) }
  }

  async function chat(res, name, dirs, id, fmt) {
    let got
    try { got = await loadChat(dirs, id) } catch (error) { return send(res, 500, '记录读不出来：' + error.message) }
    if (!got) return send(res, 404, '没有这段对话')
    const stem = `${name}_${got.summary.title}`.replace(/[\\/:*?"<>|\s]+/g, '_').slice(0, 60)
    if (fmt === 'jsonl') return download(res, `${stem}.jsonl`, got.events.map(e => JSON.stringify(e)).join('\n') + '\n', 'application/x-ndjson')
    if (fmt === 'md') return download(res, `${stem}.md`, transcriptMd(name, got.summary, got.events), 'text/markdown')
    return send(res, 200, shell(got.summary.title, `
      <p class="lead">${esc(name)} · ${got.summary.created ? when(got.summary.created) : ''} 开始 · 说了 ${got.summary.asks} 句 · 用了 ${got.summary.tools} 次工具
        · <a href="${chatUrl(name, got.s.id)}&fmt=md">下载文字稿</a> · <a href="${chatUrl(name, got.s.id)}&fmt=jsonl">下载原始记录</a></p>
      ${transcriptHtml(got.events)}`, '', name))
  }

  async function exportAll(res, name, dirs) {
    const parts = [`# ${name} 的全部对话\n\n导出时间：${when(now())}\n`]
    const list = sessionFiles(dirs)
    const loaded = []
    for (const s of list) {
      try { loaded.push({ summary: await summarize(dirs, s), events: await readSessionEvents(s.file) }) } catch { /* 读不出的跳过，单看那段会说原因 */ }
    }
    loaded.sort((a, b) => a.summary.created - b.summary.created)
    for (const x of loaded) parts.push(transcriptMd(name, x.summary, x.events, '##'))
    return download(res, `${name}_全部对话.md`, parts.join('\n\n---\n\n'), 'text/markdown')
  }

  return { handle, isAdmin }
}

// ── 把记录排成人看得懂的样子 ─────────────────────────────────────
// 学生自己打的字：user/message 且来源是用户（dsh 自己塞的“当前运行环境”也是 user/message，但没有用户来源）
const isStudentSays = e => e.type === 'user/message' && e.data?.source?.kind === 'user'
const said = e => (e.data?.content || []).map(c => c.type === 'text' ? c.text : c.type === 'image' ? '［图片］' : c.type === 'file' ? `［文件 ${c.name || ''}］` : '').join('')
const clip = (text, n) => text.length > n ? text.slice(0, n) + `……（共 ${text.length} 字，下载原始记录看全文）` : text

function steps(events) {
  // 统一成一列：{ kind: 'mode'|'user'|'think'|'say'|'tool'|'result'|'stop', time, … }
  const out = []
  for (const e of events) {
    const d = e.data || {}
    if (e.type === 'agent-preset/selected') out.push({ kind: 'mode', time: e.time, text: MODES[d.agentPreset] || d.agentPreset })
    else if (isStudentSays(e)) out.push({ kind: 'user', time: e.time, text: said(e) })
    else if (e.type === 'assistant/message') {
      for (const c of d.message?.content || []) {
        if (c.type === 'reasoning' && c.text) out.push({ kind: 'think', time: e.time, text: c.text })
        else if (c.type === 'text' && c.text) out.push({ kind: 'say', time: e.time, text: c.text })
      }
    } else if (e.type === 'tool/call') out.push({ kind: 'tool', time: e.time, name: d.name, text: String(d.arguments || '') })
    else if (e.type === 'tool/result') {
      const text = (d.message?.content || []).map(c => c.type === 'text' ? c.text : `［${c.type}］`).join('')
      out.push({ kind: 'result', time: e.time, error: Boolean(d.message?.isError), text })
    } else if (e.type === 'turn/end' && d.reason?.kind && d.reason.kind !== 'completed') {
      out.push({ kind: 'stop', time: e.time, text: d.reason.kind === 'cancelled' || d.reason.kind === 'aborted' ? '这一轮被停下了' : `这一轮没做完（${d.reason.kind}）` })
    }
  }
  // 连着两次选同一个模式只留一次
  return out.filter((s, i) => !(s.kind === 'mode' && out.slice(0, i).reverse().find(x => x.kind === 'mode')?.text === s.text))
}

const toolName = n => String(n || '').replace(/^mcp__beike_[a-z]+__/, '')

function transcriptHtml(events) {
  return `<div class="chat">${steps(events).map((s) => {
    const t = `<time>${when(s.time, true)}</time>`
    if (s.kind === 'mode') return `<div class="mode">${t} 切到「${esc(s.text)}」模式</div>`
    if (s.kind === 'user') return `<div class="user">${t}<b>学生</b><p>${esc(s.text)}</p></div>`
    if (s.kind === 'say') return `<div class="say">${t}<b>智能体</b><p>${esc(s.text)}</p></div>`
    if (s.kind === 'think') return `<details class="think"><summary>${t} 智能体的思考过程</summary><p>${esc(s.text)}</p></details>`
    if (s.kind === 'tool') return `<details class="tool"><summary>${t} 用工具：${esc(toolName(s.name))}</summary><pre>${esc(clip(s.text, 4000))}</pre></details>`
    if (s.kind === 'result') return `<details class="tool${s.error ? ' err' : ''}"><summary>${t} 工具${s.error ? '报错' : '结果'}</summary><pre>${esc(clip(s.text, 6000))}</pre></details>`
    return `<div class="mode">${t} ${esc(s.text)}</div>`
  }).join('')}</div>`
}

function transcriptMd(name, summary, events, level = '#') {
  const lines = [`${level} ${summary.title}`, '', `账号：${name}　课：${summary.lesson || '—'}　开始：${summary.created ? when(summary.created) : '—'}　说了 ${summary.asks} 句`, '']
  for (const s of steps(events)) {
    const t = when(s.time, true)
    if (s.kind === 'mode') lines.push(`*[${t}] 切到「${s.text}」模式*`, '')
    else if (s.kind === 'user') lines.push(`**[${t}] 学生：**`, '', s.text, '')
    else if (s.kind === 'say') lines.push(`**[${t}] 智能体：**`, '', s.text, '')
    else if (s.kind === 'think') lines.push(`<details><summary>[${t}] 智能体的思考过程</summary>`, '', s.text, '', '</details>', '')
    else if (s.kind === 'tool') lines.push(`> [${t}] 用工具：${toolName(s.name)}　${clip(s.text.replace(/\s+/g, ' '), 300)}`, '')
    else if (s.kind === 'result') lines.push(`> [${t}] 工具${s.error ? '报错' : '结果'}：${clip(s.text.replace(/\s+/g, ' '), 300)}`, '')
    else lines.push(`*[${t}] ${s.text}*`, '')
  }
  return lines.join('\n')
}

// ── 小工具 ──────────────────────────────────────────────────────
function esc(text) { return String(text ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c])) }
function size(n) { return n >= 1048576 ? (n / 1048576).toFixed(1) + ' MB' : n >= 1024 ? Math.round(n / 1024) + ' KB' : n + ' 字节' }
const FMT = new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Shanghai', month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false })
const FMT_S = new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Shanghai', hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false })
function when(ms, short = false) { return ms ? (short ? FMT_S : FMT).format(new Date(ms)) : '' }

function send(res, status, body) {
  res.writeHead(status, { 'content-type': typeof body === 'string' && body.startsWith('<!doctype') ? 'text/html; charset=utf-8' : 'text/plain; charset=utf-8',
    'cache-control': 'no-store', 'x-content-type-options': 'nosniff', 'x-frame-options': 'DENY', 'referrer-policy': 'no-referrer' })
  res.end(body)
}
function download(res, filename, text, type) {
  const body = Buffer.from(text, 'utf8')
  res.writeHead(200, { 'content-type': `${type}; charset=utf-8`, 'content-length': body.length, 'cache-control': 'no-store',
    'content-disposition': `attachment; filename*=UTF-8''${encodeURIComponent(filename)}`, 'x-content-type-options': 'nosniff' })
  res.end(body)
}

function shell(title, body, me = '', who = '') {
  return `<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>${esc(title)} · 管理员后台</title><link rel="icon" href="/favicon.svg">
<style>
:root{--ink:#1f2a44;--sub:#6b7489;--line:#e4e8f0;--brand:#2f5bd3;--bg:#f6f8fc}
*{box-sizing:border-box}body{margin:0;font:14px/1.6 -apple-system,"PingFang SC","Microsoft YaHei",sans-serif;color:var(--ink);background:var(--bg)}
header{background:#fff;border-bottom:1px solid var(--line);padding:12px 24px;display:flex;align-items:center;gap:14px}
header img{height:26px}header .crumb{color:var(--sub)}header .crumb a{color:var(--sub)}header .right{margin-left:auto}
main{max-width:1180px;margin:0 auto;padding:20px 24px 60px}h1{font-size:20px;margin:6px 0 4px}h2{font-size:16px;margin:28px 0 10px}
a{color:var(--brand);text-decoration:none}a:hover{text-decoration:underline}.lead{color:var(--sub)}
table{width:100%;border-collapse:collapse;background:#fff;border:1px solid var(--line);border-radius:10px;overflow:hidden}
th,td{padding:8px 10px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}th{background:#fafbfe;font-weight:600;color:var(--sub);font-size:13px}
td.on{color:#1c8a4a;font-weight:600}td.off{color:var(--sub)}.tag{font-size:12px;background:#eef2ff;color:var(--brand);padding:1px 6px;border-radius:6px}
.card{background:#fff;border:1px solid var(--line);border-radius:10px;padding:12px 16px;margin:10px 0}.card h3{margin:0 0 6px;font-size:15px}
small{color:var(--sub);font-weight:400}.folder ul{margin:2px 0 8px;padding-left:20px}.sub{color:var(--sub);margin:6px 0 0}.empty{color:var(--sub)}
.btn{display:inline-block;margin-left:8px;padding:3px 10px;border:1px solid var(--brand);border-radius:8px}
.chat{display:flex;flex-direction:column;gap:8px}.chat time{color:var(--sub);font-size:12px;margin-right:8px}
.user,.say{background:#fff;border:1px solid var(--line);border-radius:10px;padding:8px 14px}.user{border-left:4px solid var(--brand)}
.user p,.say p,.think p{white-space:pre-wrap;margin:4px 0 0}.mode{color:var(--sub);font-size:13px;text-align:center}
details{background:#fff;border:1px dashed var(--line);border-radius:8px;padding:4px 12px;font-size:13px;color:var(--sub)}
details.err summary{color:#b54708}pre{white-space:pre-wrap;word-break:break-all;font-size:12px;max-height:420px;overflow:auto}
</style></head><body><header><img src="/__gate/logo.webp" alt="靓中文"><span class="crumb"><a href="/__gate/admin">管理员后台</a>${who ? ` › <a href="/__gate/admin/u/${encodeURIComponent(who)}">${esc(who)}</a>` : ''}</span>
<span class="right"><a href="/">回到备课</a></span></header><main><h1>${esc(title)}</h1>${body}</main></body></html>`
}
