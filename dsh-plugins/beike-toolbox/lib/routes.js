/**
 * 小工具的接口：一个 /api/beike.toolbox，动作只认 toolbox_cli.py 里那几个（index.js 只负责登记）。可单独测试。
 * 用哪节课：网页带上眼前这个对话的编号（session），服务端查这个对话在“我的备课”的哪节课里（lessons.find），
 * 把那节课交给 toolbox_cli.py（环境变量）；不接受网页传来的路径。lessons 不给（老配置）就用启动时绑定的那一节课。
 */
import { spawn } from 'node:child_process'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { LessonError, lessonEnv, markSynced } from '../../beike-lessons/lib/lessons.js'

const SCRIPT = join(dirname(fileURLToPath(import.meta.url)), '../../../scripts/toolbox_cli.py')
const PYTHON = process.env.BEIKE_PYTHON || 'python3'
const NO_STORE = { 'cache-control': 'no-store' }
const MAX_BODY = 64 * 1024
// 动作 → 最长等多久：做词卡要画插图、做练习要排两份 PDF，给足时间
export const ACTIONS = {
  lesson: 20000, title: 20000, candidates: 30000, words_add: 30000, word_update: 30000, word_remove: 20000,
  level: 30000, pinyin: 20000, cards: 300000, exercise: 120000, refresh: 300000, copybook: 120000, copybook_chars: 30000, uno: 120000, radical: 120000,
}

/** 跑一次 toolbox_cli.py：参数从标准输入给（一段 JSON），结果是一段 JSON。 */
export function runCli(action, args, signal, timeoutMs, script = SCRIPT, env = process.env) {
  return new Promise((resolve, reject) => {
    const child = spawn(PYTHON, [script, action], { stdio: ['pipe', 'pipe', 'pipe'], signal, env })
    const timer = setTimeout(() => child.kill('SIGKILL'), timeoutMs)
    let out = ''
    let err = ''
    child.stdout.setEncoding('utf8').on('data', (d) => { out += d })
    child.stderr.setEncoding('utf8').on('data', (d) => { err += d })
    child.on('error', (error) => { clearTimeout(timer); reject(error) })
    child.on('close', (code) => {
      clearTimeout(timer)
      if (code !== 0) return reject(new Error(err.slice(-400) || `toolbox_cli 退出码 ${code}`))
      try { resolve(JSON.parse(out)) } catch (error) { reject(error) }
    })
    child.stdin.end(JSON.stringify(args))
  })
}

export const NOT_IN_LESSON = '这个对话不在“我的备课”的任何一节课里。先在左边“我的备课”里选一节课，或者新建一节课。'

/**
 * lessons = { find(会话编号) → 那节课或 null, rename(那节课, 新名字) → 改好名的那节课 }（index.js 按 dsh 的工作区给）。
 */
export async function handleToolbox(request, run = runCli, lessons = null) {
  const raw = await request.text().catch(() => '')
  if (raw.length > MAX_BODY) return Response.json({ ok: false, error: '内容太长了，分几次做' }, { status: 413, headers: NO_STORE })
  let body = null
  try { body = JSON.parse(raw) } catch (_error) { /* 下面按参数不对处理 */ }
  const action = body && typeof body.action === 'string' ? body.action : ''
  if (!Object.hasOwn(ACTIONS, action)) return Response.json({ ok: false, error: '不认得的动作' }, { status: 400, headers: NO_STORE })
  const args = body.args && typeof body.args === 'object' && !Array.isArray(body.args) ? body.args : {}
  let lesson = null
  if (lessons) {
    lesson = lessons.find(typeof body.session === 'string' ? body.session : '')
    if (!lesson) return Response.json({ ok: false, error: NOT_IN_LESSON }, { status: 409, headers: NO_STORE })
  }
  try {
    if (lesson && action === 'title') lesson = await lessons.rename(lesson, args.title)   // “我的备课”里的名字跟着改
    const out = await run(action, args, request.signal, ACTIONS[action], SCRIPT, lesson ? lessonEnv(lesson) : process.env)
    if (lesson && out && out.ok) markSynced(lesson.id, lesson.title)   // 课包里的名字刚跟上了
    return Response.json(out, { headers: NO_STORE })
  } catch (error) {
    if (error instanceof LessonError) return Response.json({ ok: false, error: error.message }, { headers: NO_STORE })
    return Response.json({ ok: false, error: '没做成，请再试一次' }, { status: 500, headers: NO_STORE })
  }
}
