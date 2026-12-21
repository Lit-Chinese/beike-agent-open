/**
 * 我的备课 · 服务器这一半（每课一个课程包，以及侧边栏的“我的备课”列表）。
 *
 * 一节课 = 这位老师备课目录下的一个文件夹 = dsh 侧边栏里的一个工作区（见 lessons.js）。这一半管四件事：
 *   - 系统提示里的 {{beike_lesson}}：这个对话所在那节课的编号。人设末尾写着“task_id 一律填它”。
 *   - 工具执行前核对（dsh 的 tools/pre-execute，生图把关也挂在这里）：备课工具（mcp__beike_…）的 task_id
 *     必须是这个对话所在的那节课，不是就挡回去、告诉模型该填哪个——不靠模型自觉，一节课的词表不会写进另一节课。
 *     课在“我的备课”里改过名，先让课包里的名字跟上；助理用 lesson_edit 给课起名，侧边栏跟着改。
 *   - POST /api/beike.lessons {action:'create', title}   新建一节课（网页上“新建一节课”对话框调它）
 *     POST /api/beike.lessons {action:'list'}            “我的备课”里有哪些课、拿掉过哪些课
 *     POST /api/beike.lessons {action:'restore', id}     把拿掉过的课放回“我的备课”
 *   - 启动时把老版本登记的“备课任务 xxx”改成课包里的名字。
 * 不改 dsh 源码。
 */
import {
  cleanTitle, createLesson, LessonError, lessonAt, lessonHome, lessonIdOf, listLessons, markSynced, removedLessons,
  renameOldLessons, restoreLesson, syncTitle,
} from './lessons.js'

export const name = 'beike-lessons'
export const inject = ['connection', 'systemPrompt', 'workspaceRegistry']
export const BEIKE_TOOL = /^mcp__beike_[a-z]+__/
export const NO_LESSON = '（这个对话不在“我的备课”的任何一节课里）'
const TAG = '（课包核对）'
const NO_STORE = { 'cache-control': 'no-store' }
const MAX_BODY = 4096

/** 这一次备课工具调用放不放行：task_id 是不是这个对话所在的那节课。lesson 是那节课（不在任何课里是 null）。 */
export function judgeLesson(toolName, args, lesson) {
  if (!BEIKE_TOOL.test(toolName)) return { kind: 'allow' }
  if (!lesson) {
    return { kind: 'deny', reason: TAG + '这个对话不在“我的备课”的任何一节课里，备课工具用不了。'
      + '请老师在左边“我的备课”里选一节课（或者新建一节课），在那节课里开新对话。' }
  }
  const asked = args && typeof args === 'object' ? args.task_id : undefined
  if (asked !== lesson.id) {
    return { kind: 'deny', reason: TAG + `task_id 要填这个对话所在那节课的编号“${lesson.id}”`
      + (lesson.title ? `（“${lesson.title}”）` : '') + `，刚才填的是“${String(asked ?? '')}”。改好再调一次。` }
  }
  return { kind: 'allow' }
}

/** /api/beike.lessons：新建一节课、列出“我的备课”。 */
export async function handleLessons(ctx, request, options = {}) {
  const raw = await request.text().catch(() => '')
  if (raw.length > MAX_BODY) return Response.json({ ok: false, error: '内容太长了' }, { status: 413, headers: NO_STORE })
  let body = null
  try { body = JSON.parse(raw) } catch (_error) { /* 下面按参数不对处理 */ }
  const action = body && typeof body.action === 'string' ? body.action : ''
  try {
    if (action === 'create') {
      return Response.json({ ok: true, ...(await createLesson(ctx, body.title, options)) }, { headers: NO_STORE })
    }
    if (action === 'restore') {
      return Response.json({ ok: true, ...(await restoreLesson(ctx, body.id, options)) }, { headers: NO_STORE })
    }
    if (action === 'list') {
      return Response.json({ ok: true, lessons: listLessons(ctx), removed: removedLessons(ctx, options.env) }, { headers: NO_STORE })
    }
    return Response.json({ ok: false, error: '不认得的动作' }, { status: 400, headers: NO_STORE })
  } catch (error) {
    if (error instanceof LessonError) return Response.json({ ok: false, error: error.message }, { status: 400, headers: NO_STORE })
    return Response.json({ ok: false, error: '没建成，请再试一次' }, { status: 500, headers: NO_STORE })
  }
}

export function apply(ctx) {
  const home = lessonHome()
  const cwdOf = agent => (agent && agent.session && agent.session.header ? agent.session.header.cwd : undefined)

  // 人设末尾“task_id 一律填 {{beike_lesson}}”。没开每课一个课包（老配置）就是启动时绑定的那一个任务
  ctx.systemPrompt.variable('beike_lesson', context =>
    (home ? lessonIdOf(cwdOf(context.agent), home) : process.env.BEIKE_TASK_ID) || NO_LESSON)
  // 人设末尾“任务文件夹是 {{beike_cwd}}”。dsh 0.1.7 自带 {{cwd}}，0.2 起去掉了（会话能换目录），这里按会话建立时的文件夹给，新旧版都能用
  ctx.systemPrompt.variable('beike_cwd', context => cwdOf(context.agent) || '')

  ctx.on('tools/pre-execute', async (exec, next) => {
    if (!home || !exec.agent || !BEIKE_TOOL.test(exec.name)) return next()
    const lesson = lessonAt(ctx, cwdOf(exec.agent), home)
    const ours = judgeLesson(exec.name, exec.arguments, lesson)
    if (ours.kind !== 'allow') return ours
    const title = /__lesson_edit$/.test(exec.name) && exec.arguments ? cleanTitle(exec.arguments.title) : ''
    if (title && lesson.workspace) {   // 助理给这节课起名：侧边栏跟着改
      if (title !== lesson.workspace.title) await lesson.workspace.setTitle(title).catch(() => {})
      markSynced(lesson.id, title)
    } else {
      await syncTitle(lesson)
    }
    return next()
  })

  ctx.connection.fetch.register({
    path: '/api/beike.lessons', methods: ['POST'], requestBody: 'buffered', fetch: request => handleLessons(ctx, request),
  })

  renameOldLessons(ctx).catch((error) => { ctx.logger?.warn?.(`beike-lessons: 老课改名没成：${error.message}`) })
}
