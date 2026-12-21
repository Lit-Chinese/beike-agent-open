/**
 * 书页预览与文件下载、课件和打印素材的接口怎么处理（index.js 只负责登记）。可单独测试。
 * 课件、打印素材用哪节课：网页带上眼前这个对话的编号（session），服务端查这个对话在“我的备课”的哪节课里
 * （lessons.find，见 dsh-plugins/beike-lessons），把那节课交给 Python 程序（环境变量）。lessons 不给（老配置）就用启动时绑定的。
 */
import { spawn } from 'node:child_process'
import { basename, dirname, extname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { lessonEnv } from '../../beike-lessons/lib/lessons.js'

const SCRIPT = join(dirname(fileURLToPath(import.meta.url)), '../../../scripts/kb_preview.py')
const PPT_SCRIPT = join(dirname(fileURLToPath(import.meta.url)), '../../../scripts/ppt_tools.py')
const PRINT_SCRIPT = join(dirname(fileURLToPath(import.meta.url)), '../../../scripts/print_cards.py')
const PYTHON = process.env.BEIKE_PYTHON || 'python3'
const TIMEOUT_MS = 15000
const NO_STORE = { 'cache-control': 'no-store' }
const MIME = {
  '.docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
  '.pptx': 'application/vnd.openxmlformats-officedocument.presentationml.presentation',
  '.xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
  '.pdf': 'application/pdf', '.md': 'text/markdown; charset=utf-8', '.txt': 'text/plain; charset=utf-8',
  '.html': 'text/html; charset=utf-8', '.json': 'application/json', '.csv': 'text/csv; charset=utf-8',
  '.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.gif': 'image/gif', '.svg': 'image/svg+xml',
  '.mp3': 'audio/mpeg', '.wav': 'audio/wav', '.mp4': 'video/mp4', '.zip': 'application/zip',
}

/** 跑一次 kb_preview.py：参数是一段 JSON，结果也是一段 JSON。 */
export function runPreview(query, signal, script = SCRIPT) {
  return runJson([script, JSON.stringify(query)], signal)
}

/** 跑一个 Python 脚本，结果是一段 JSON（课件确认、课件状态也用它）。 */
export function runJson(args, signal, timeoutMs = TIMEOUT_MS, env = process.env) {
  return new Promise((resolve, reject) => {
    const child = spawn(PYTHON, args, { stdio: ['ignore', 'pipe', 'pipe'], signal, env })
    const timer = setTimeout(() => child.kill('SIGKILL'), timeoutMs)
    let out = ''
    let err = ''
    child.stdout.setEncoding('utf8').on('data', (d) => { out += d })
    child.stderr.setEncoding('utf8').on('data', (d) => { err += d })
    child.on('error', (error) => { clearTimeout(timer); reject(error) })
    child.on('close', (code) => {
      clearTimeout(timer)
      if (code !== 0) return reject(new Error(err.slice(-400) || `kb_preview 退出码 ${code}`))
      try { resolve(JSON.parse(out)) } catch (error) { reject(error) }
    })
  })
}

const int = (v) => (v !== null && /^\d{1,6}$/.test(v) ? Number(v) : undefined)

/** 书页、目录：参数只收认得的几样，别的一概不转。 */
export async function handleBook(request, run = runPreview) {
  const q = new URL(request.url).searchParams
  const query = {}
  if (q.get('hit')) query.hit = q.get('hit').slice(0, 20)
  else if (q.get('book')) {
    query.book = q.get('book').slice(0, 120)
    if (int(q.get('pdf')) !== undefined) query.pdf = int(q.get('pdf'))
    else if (int(q.get('page')) !== undefined) query.page = int(q.get('page'))
  } else return Response.json({ ok: false, error: '要给 hit 或 book' }, { status: 400, headers: NO_STORE })
  try {
    return Response.json(await run(query, request.signal), { headers: NO_STORE })
  } catch (error) {
    return Response.json({ ok: false, error: '查书页没成功' }, { status: 500, headers: NO_STORE })
  }
}

export async function handleResolve(request, run = runPreview) {
  let titles = []
  try {
    const body = await request.json()
    titles = Array.isArray(body && body.titles) ? body.titles.filter(t => typeof t === 'string').slice(0, 50) : []
  } catch (_error) {
    return Response.json({ ok: false, error: '请求不是 JSON' }, { status: 400, headers: NO_STORE })
  }
  try {
    return Response.json(await run({ resolve: titles }, request.signal), { headers: NO_STORE })
  } catch (_error) {
    return Response.json({ ok: false, error: '核对书名没成功' }, { status: 500, headers: NO_STORE })
  }
}

/** 下载头：中文文件名按 RFC 5987 给，老浏览器看 ASCII 那一份。 */
export function attachment(name) {
  const ascii = name.replace(/[^\x20-\x7e]/g, '_').replace(/["\\]/g, '_') || 'download'
  return `attachment; filename="${ascii}"; filename*=UTF-8''${encodeURIComponent(name)}`
}

export async function handleDownload(ctx, request) {
  const q = new URL(request.url).searchParams
  const sessionId = q.get('sessionId')
  const seq = int(q.get('seq'))
  const index = int(q.get('index'))
  if (!sessionId || seq === undefined || index === undefined) return new Response('参数不对', { status: 400 })
  try {
    const { target, session } = await ctx.sessionQuery.readEvent({ sessionId, seq, before: 0, after: 0 }, request.signal)
    const files = target && target.type === 'deliverables/presented' && target.data && Array.isArray(target.data.files)
      ? target.data.files : []
    const file = files[index]
    if (!file || typeof file.path !== 'string') return new Response('这个会话没有交付过这个文件', { status: 404 })
    const read = await ctx.workspaceFiles.readBytes({
      sessionId, workspaceRoot: session.cwd ?? ctx.sandboxPolicy.workspaceRoot,
    }, file.path, {}, request.signal)
    const fileName = basename(read.absolutePath || file.path)
    return new Response(read.data, {
      headers: {
        ...NO_STORE,
        'content-type': MIME[extname(fileName).toLowerCase()] || 'application/octet-stream',
        'content-disposition': attachment(fileName),
        'x-content-type-options': 'nosniff',
      },
    })
  } catch (error) {
    const code = error && (error.code || (error.remote && error.remote.code))
    const missing = /not-found|NOT_FOUND|ENOENT|ENOTDIR|not-regular-file/.test(String(code || error && error.message))
    return new Response(missing ? '文件已经不在了' : '下载没成功', { status: missing ? 404 : 500 })
  }
}


const NOT_IN_LESSON = '这个对话不在“我的备课”的任何一节课里'

/**
 * 这一次用哪节课：lessons = { find(会话编号) → 那节课或 null }（index.js 按 dsh 的工作区给）。
 * 返回给 Python 程序的环境变量；这个对话不在任何一节课里就返回 null。lessons 不给（老配置）用启动时绑定的。
 */
function envFor(lessons, sessionId) {
  if (!lessons) return process.env
  const lesson = lessons.find(typeof sessionId === 'string' ? sessionId : '')
  return lesson ? lessonEnv(lesson) : null
}
const notInLesson = () => Response.json({ ok: false, error: NOT_IN_LESSON }, { status: 409, headers: NO_STORE })
const sessionParam = request => new URL(request.url).searchParams.get('session') || ''

/**
 * 学生在大纲卡片上点“确认大纲”：只有这里能把大纲标成已确认（智能体没有确认的工具）。
 * 哪节课由服务端按对话查，不接受网页传来的路径。
 */
export async function handlePptConfirm(request, run = runJson, lessons = null) {
  let body = {}
  try { body = await request.json() } catch (_error) { /* 下面按参数不对处理 */ }
  const id = String(body.outline_id || '')
  const sha = String(body.sha256 || '')
  if (!/^[0-9a-f]{32}$/.test(id) || !/^[0-9a-f]{64}$/.test(sha)) {
    return Response.json({ ok: false, error: '大纲编号不对' }, { status: 400, headers: NO_STORE })
  }
  const env = envFor(lessons, body.session)
  if (!env) return notInLesson()
  try {
    return Response.json(await run([PPT_SCRIPT, 'confirm', id, sha], request.signal, TIMEOUT_MS, env), { headers: NO_STORE })
  } catch (_error) {
    return Response.json({ ok: false, error: '确认没成功，请再点一次' }, { status: 500, headers: NO_STORE })
  }
}

/** 大纲卡片打开时问一下：这份大纲还是不是最新的、确认了没有。 */
export async function handlePptStatus(request, run = runJson, lessons = null) {
  const env = envFor(lessons, sessionParam(request))
  if (!env) return notInLesson()
  try {
    return Response.json(await run([PPT_SCRIPT, 'status'], request.signal, TIMEOUT_MS, env), { headers: NO_STORE })
  } catch (_error) {
    return Response.json({ ok: false, error: '查不到课件状态' }, { status: 500, headers: NO_STORE })
  }
}

/** 输入框上方的“这一轮课件改动”：从某个时刻起，工具记下的每一次做页、改页、没做成（ppt_tools.py activity）。 */
export async function handlePptActivity(request, run = runJson, lessons = null) {
  const since = new URL(request.url).searchParams.get('since') || '0'
  if (!/^\d{1,15}$/.test(since)) return Response.json({ ok: false, error: 'since 要是毫秒数' }, { status: 400, headers: NO_STORE })
  const env = envFor(lessons, sessionParam(request))
  if (!env) return notInLesson()
  try {
    return Response.json(await run([PPT_SCRIPT, 'activity', since], request.signal, TIMEOUT_MS, env), { headers: NO_STORE })
  } catch (_error) {
    return Response.json({ ok: false, error: '查不到改动记录' }, { status: 500, headers: NO_STORE })
  }
}

/** 看某一页：改后（current）或改前（previous）的页面数据，网页上画成小图（ppt_tools.py page）。 */
export async function handlePptPage(request, run = runJson, lessons = null) {
  const q = new URL(request.url).searchParams
  const page = q.get('page') || ''
  const which = q.get('which') || 'current'
  if (!/^\d{1,3}$/.test(page) || !['current', 'previous'].includes(which)) {
    return Response.json({ ok: false, error: '页码不对' }, { status: 400, headers: NO_STORE })
  }
  const env = envFor(lessons, q.get('session') || '')
  if (!env) return notInLesson()
  try {
    return Response.json(await run([PPT_SCRIPT, 'page', page, which], request.signal, TIMEOUT_MS, env), { headers: NO_STORE })
  } catch (_error) {
    return Response.json({ ok: false, error: '取不到这一页' }, { status: 500, headers: NO_STORE })
  }
}

/**
 * 输入框上方“补上缺的图和朗读”：给做好的页补配图、朗读（内容和已有的图不动），补到了就导出新一版（ppt_tools.py fill）。
 * 一页一两张图、一段朗读，几秒一页；整份最多给 10 分钟。
 */
export async function handlePptFill(request, run = runJson, lessons = null) {
  let body = {}
  try { body = await request.json() } catch (_error) { /* 没带对话编号：下面按不在任何一节课里处理 */ }
  const env = envFor(lessons, body && body.session)
  if (!env) return notInLesson()
  try {
    return Response.json(await run([PPT_SCRIPT, 'fill'], request.signal, 10 * 60 * 1000, env), { headers: NO_STORE })
  } catch (_error) {
    return Response.json({ ok: false, error: '补图没成功，请再点一次' }, { status: 500, headers: NO_STORE })
  }
}

/**
 * 输入框上方“按新词表更新”：词表改了以后，只改了拼音、英文的页按原来的内容重做（拼音、英文按新词表换上，
 * 图和朗读不动），导出过就再导出一版（ppt_tools.py words）。汉字改了、词删了的页列出来交给助理重写。
 */
export async function handlePptWords(request, run = runJson, lessons = null) {
  let body = {}
  try { body = await request.json() } catch (_error) { /* 没带对话编号：下面按不在任何一节课里处理 */ }
  const env = envFor(lessons, body && body.session)
  if (!env) return notInLesson()
  try {
    return Response.json(await run([PPT_SCRIPT, 'words'], request.signal, 10 * 60 * 1000, env), { headers: NO_STORE })
  } catch (_error) {
    return Response.json({ ok: false, error: '没更新成，请再点一次' }, { status: 500, headers: NO_STORE })
  }
}

/** 输入框上方“打印素材”：从某个时刻起做了哪几版词卡（print_cards.py status），每版的核对单、改动、缺的插图。 */
export async function handlePrintStatus(request, run = runJson, lessons = null) {
  const since = new URL(request.url).searchParams.get('since') || '0'
  if (!/^\d{1,15}$/.test(since)) return Response.json({ ok: false, error: 'since 要是毫秒数' }, { status: 400, headers: NO_STORE })
  const env = envFor(lessons, sessionParam(request))
  if (!env) return notInLesson()
  try {
    return Response.json(await run([PRINT_SCRIPT, 'status', since], request.signal, TIMEOUT_MS, env), { headers: NO_STORE })
  } catch (_error) {
    return Response.json({ ok: false, error: '查不到打印素材' }, { status: 500, headers: NO_STORE })
  }
}

/** 某一版词卡第几页的小图（print_cards.py page，出 PDF 时从 PDF 画的，所见即所印）。 */
export async function handlePrintPage(request, run = runJson, lessons = null) {
  const q = new URL(request.url).searchParams
  const job = q.get('job') || ''
  const page = q.get('page') || ''
  if (!/^\d{10,16}$/.test(job) || !/^\d{1,3}$/.test(page)) {
    return Response.json({ ok: false, error: '版本编号或页码不对' }, { status: 400, headers: NO_STORE })
  }
  const env = envFor(lessons, q.get('session') || '')
  if (!env) return notInLesson()
  try {
    return Response.json(await run([PRINT_SCRIPT, 'page', job, page], request.signal, TIMEOUT_MS, env), { headers: NO_STORE })
  } catch (_error) {
    return Response.json({ ok: false, error: '取不到这一页' }, { status: 500, headers: NO_STORE })
  }
}
