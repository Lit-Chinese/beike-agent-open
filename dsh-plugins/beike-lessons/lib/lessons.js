/**
 * 每课一个课包：一节课 = 这位老师备课目录下的一个文件夹 = dsh 侧边栏里的一个“工作区”。
 *
 *   备课目录   BEIKE_TASKS_DIR/<教师>/<课的编号>/   教案、PPT、游戏、资料、素材——学生看得到的成品
 *   运行目录   BEIKE_TASK_ROOT/<教师>/<课的编号>/   lesson/（课包：词表、成品记录）、ppt/、print/……
 *
 * dsh 的会话建在哪个工作区，它的文件夹（会话的 cwd）就是哪节课：助理的工具、小工具、课件和打印的接口都按
 * “这个对话在哪节课里”找课，不接受网页或模型传来的路径。课在“我的备课”里叫什么以 dsh 工作区的名字为准，
 * 课包里的名字跟着它（toolbox_cli.py 读 BEIKE_LESSON_TITLE）。
 *
 * 几个插件共用这一份（beike-lessons、beike-toolbox、beike-reader）：同一个文件只加载一次，名字同步的记录也就只有一份。
 */
import { spawn } from 'node:child_process'
import { randomBytes } from 'node:crypto'
import { copyFileSync, existsSync, mkdirSync, readdirSync, readFileSync, realpathSync, statSync } from 'node:fs'
import { basename, dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

export const LESSON_ID = /^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/
export const SUBFOLDERS = ['教案', 'PPT', '游戏', '资料']
export const MAX_LESSONS = 300
export const TOOLBOX_SCRIPT = join(dirname(fileURLToPath(import.meta.url)), '../../../scripts/toolbox_cli.py')
const PYTHON = process.env.BEIKE_PYTHON || 'python3'

/** 给老师看的错：说清楚哪里不对、怎么办。 */
export class LessonError extends Error {}

/** 课名的写法和课包（lesson_store._clean）一样：空白并成一个、去掉两头、最多 30 个字。 */
export function cleanTitle(value) {
  return Array.from(String(value ?? '').normalize('NFC').replace(/\s+/g, ' ').trim()).slice(0, 30).join('')
}

/** 这位老师的备课目录（每节课一个文件夹）。没设 BEIKE_TASKS_DIR 就是 null：老配置，一个进程一节课。 */
export function lessonHome(env = process.env) {
  const owner = env.BEIKE_OWNER_ID || ''
  if (!env.BEIKE_TASKS_DIR || !LESSON_ID.test(owner)) return null
  const home = join(env.BEIKE_TASKS_DIR, owner)
  try { return realpathSync(home) } catch { return home }
}

/** 这个文件夹是不是这位老师的一节课：是就给课的编号，不是就 null。 */
export function lessonIdOf(path, home = lessonHome()) {
  if (!home || typeof path !== 'string' || !path) return null
  const id = basename(path)
  return LESSON_ID.test(id) && dirname(path) === home ? id : null
}

/** 某个会话的文件夹：正开着的会话看它自己的记录，没开着的看它记在哪个工作区里。 */
export function sessionCwd(ctx, sessionId) {
  if (typeof sessionId !== 'string' || !sessionId || sessionId.length > 200) return undefined
  const sessions = typeof ctx.get === 'function' ? ctx.get('sessions') : undefined
  const live = sessions && typeof sessions.get === 'function' ? sessions.get(sessionId) : undefined
  if (live && live.header && live.header.cwd) return live.header.cwd
  const workspace = ctx.workspaceRegistry.list().find(w => w.sessionIds.includes(sessionId))
  return workspace ? workspace.path : undefined
}

/** 某个文件夹上的那节课：编号、文件夹、在“我的备课”里叫什么。不是课就 null。 */
export function lessonAt(ctx, folder, home = lessonHome()) {
  const id = lessonIdOf(folder, home)
  if (!id) return null
  const workspace = ctx.workspaceRegistry.list().find(w => w.path === folder)
  return { id, folder, title: workspace ? workspace.title : '', workspace }
}

/** 某个会话所在的那节课。 */
export function lessonOfSession(ctx, sessionId, home = lessonHome()) {
  return lessonAt(ctx, sessionCwd(ctx, sessionId), home)
}

/** 给 Python 程序（toolbox_cli、ppt_tools、print_cards）的环境变量：这一次用哪节课。 */
export function lessonEnv(lesson, env = process.env) {
  return { ...env, BEIKE_TASK_ID: lesson.id, BEIKE_TASK_DIR: lesson.folder, BEIKE_LESSON_TITLE: cleanTitle(lesson.title) }
}

/** 跑一次 toolbox_cli.py：参数从标准输入给（一段 JSON），结果是一段 JSON。 */
export function runToolbox(action, args, env, { signal, timeoutMs = 30000, script = TOOLBOX_SCRIPT } = {}) {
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
    child.stdin.end(JSON.stringify(args || {}))
  })
}

// 课的编号 → 课包里的名字已经同步成了什么（侧边栏改了名，下一次用到这节课时课包跟上）
const synced = new Map()

/** 课包里的名字跟上“我的备课”里的名字。已经一样就什么也不做；没同步成不挡事（下次再试）。 */
export async function syncTitle(lesson, run = runToolbox) {
  const want = cleanTitle(lesson.title)
  if (!want || synced.get(lesson.id) === want) return
  try {
    const out = await run('lesson', {}, lessonEnv(lesson))
    if (out && out.ok) synced.set(lesson.id, want)
  } catch (_error) { /* 下次用到这节课再同步 */ }
}

/** 课包里的名字刚由工具自己改成了 title（小工具“这节课叫”、助理 lesson_edit）。 */
export function markSynced(id, title) {
  synced.set(id, cleanTitle(title))
}

/** 新课的编号：lesson-日期-6 位随机。 */
export function newLessonId(now = new Date()) {
  return `lesson-${now.toISOString().slice(0, 10).replaceAll('-', '')}-${randomBytes(3).toString('hex')}`
}

/** 课的文件夹：教案、PPT、游戏、资料四个子目录，资料里放一份教案写作规范（启动器每次启动时摘好的）。 */
export function prepareFolder(folder, env = process.env) {
  for (const dir of SUBFOLDERS) mkdirSync(join(folder, dir), { recursive: true })
  const spec = env.BEIKE_WRITING_SPEC
  if (spec && existsSync(spec)) copyFileSync(spec, join(folder, '资料', '教案写作规范.md'))
}

/** “我的备课”里有哪些课（dsh 工作区里，文件夹是这位老师的课的那些）。 */
export function listLessons(ctx, home = lessonHome()) {
  return ctx.workspaceRegistry.list().filter(w => lessonIdOf(w.path, home))
    .map(w => ({ id: lessonIdOf(w.path, home), title: w.title, workspaceId: String(w.id), path: w.path }))
}

/** 给这节课改名（小工具“这节课叫”）：“我的备课”里的名字跟着改；别的课已经叫这个就不改。 */
export async function renameLesson(ctx, lesson, rawTitle, home = lessonHome()) {
  const title = cleanTitle(rawTitle)
  if (!title) throw new LessonError('课名不能空着。')
  if (listLessons(ctx, home).some(l => l.title === title && l.id !== lesson.id)) throw new LessonError(`已经有一节课叫“${title}”了，换个名字。`)
  if (lesson.workspace && lesson.workspace.title !== title) await lesson.workspace.setTitle(title)
  return { ...lesson, title }
}

/** 课包里记的名字（运行目录 lesson/meta.json，只读）。 */
export function packTitle(id, env = process.env) {
  try {
    return cleanTitle(JSON.parse(readFileSync(join(env.BEIKE_TASK_ROOT || '', env.BEIKE_OWNER_ID || '', id, 'lesson', 'meta.json'), 'utf8')).title)
  } catch {
    return ''
  }
}

/** 从“我的备课”里拿掉过的课：备课目录里还在、dsh 工作区里没有的那些文件夹（新的在前）。 */
export function removedLessons(ctx, env = process.env) {
  const home = lessonHome(env)
  if (!home) return []
  const shown = new Set(ctx.workspaceRegistry.list().map(w => w.path))
  let names = []
  try { names = readdirSync(home) } catch { return [] }
  return names.filter(id => LESSON_ID.test(id) && !shown.has(join(home, id)))
    .map((id) => {
      try { return statSync(join(home, id)).isDirectory() ? { id, at: statSync(join(home, id)).mtimeMs } : null } catch { return null }
    })
    .filter(Boolean).sort((a, b) => b.at - a.at).slice(0, 30)
    .map(({ id }) => ({ id, title: packTitle(id, env) || id }))
}

/** 把拿掉过的课放回“我的备课”，名字用课包里记的。 */
export async function restoreLesson(ctx, id, { env = process.env } = {}) {
  const home = lessonHome(env)
  if (!home || typeof id !== 'string' || !LESSON_ID.test(id)) throw new LessonError('没有这节课。')
  const folder = join(home, id)
  if (!removedLessons(ctx, env).some(r => r.id === id)) throw new LessonError('这节课已经在“我的备课”里了，或者已经不在了。')
  const workspace = await ctx.workspaceRegistry.create(folder, packTitle(id, env) || '找回的课')
  return { id, title: workspace.title, path: workspace.path, workspaceId: String(workspace.id) }
}

/** 新建一节课：建文件夹、登记成 dsh 工作区（名字就是课名）、课包里也记上这个名字。 */
export async function createLesson(ctx, rawTitle, { env = process.env, run = runToolbox } = {}) {
  const home = lessonHome(env)
  if (!home) throw new LessonError('这台服务器没有开“每课一个课包”，请联系管理员。')
  const title = cleanTitle(rawTitle)
  if (!title) throw new LessonError('给这节课起个名字，比如“第 3 课 买水果”。')
  const lessons = listLessons(ctx, home)
  if (lessons.some(l => l.title === title)) throw new LessonError(`已经有一节课叫“${title}”了，换个名字（比如加上日期）。`)
  if (lessons.length >= MAX_LESSONS) throw new LessonError(`“我的备课”里已经有 ${lessons.length} 节课了，先把用不着的拿掉再建。`)
  mkdirSync(home, { recursive: true })
  let id = newLessonId()
  for (let i = 0; existsSync(join(home, id)) && i < 5; i += 1) id = newLessonId()
  const folder = join(home, id)
  prepareFolder(folder, env)
  const workspace = await ctx.workspaceRegistry.create(folder, title)
  const lesson = { id, folder: workspace.path, title: workspace.title }
  await syncTitle(lesson, run)
  return { id, title: workspace.title, path: workspace.path, workspaceId: String(workspace.id) }
}

/**
 * 老版本登记的那一节课叫“备课任务 <编号>”：改成课包里记的名字（小工具里起过名就用它），没起过就叫“第一节课”。
 * 运行目录里的课包只读不写。
 */
export async function renameOldLessons(ctx, env = process.env) {
  const home = lessonHome(env)
  if (!home) return []
  const renamed = []
  for (const workspace of ctx.workspaceRegistry.list()) {
    const id = lessonIdOf(workspace.path, home)
    if (!id || !workspace.title.startsWith('备课任务 ')) continue
    const title = packTitle(id, env) || '第一节课'
    await workspace.setTitle(title)
    renamed.push({ id, title })
  }
  return renamed
}
