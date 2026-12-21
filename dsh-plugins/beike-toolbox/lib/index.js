/**
 * 小工具 · 服务器这一半：在 dsh 的登录围栏里加一个接口（和 dsh 自己的 /api 一样要登录）。
 *
 *   POST /api/beike.toolbox {action, args, session}   小工具的每个动作（本课词表、查等级、加拼音、做词卡、做练习……）
 *
 * 背后是 scripts/toolbox_cli.py。用哪节课：服务端查 session 这个对话在“我的备课”的哪节课里（dsh 的工作区），
 * 不接受网页传来的路径。没开每课一个课包（老配置）就用启动时绑定的那一节课。不改 dsh 源码。
 */
import { lessonHome, lessonOfSession, renameLesson } from '../../beike-lessons/lib/lessons.js'
import { handleToolbox, runCli } from './routes.js'

export const name = 'beike-toolbox'
export const inject = ['connection', 'workspaceRegistry']

export function apply(ctx) {
  const home = lessonHome()
  const lessons = home ? {
    find: sessionId => lessonOfSession(ctx, sessionId, home),
    rename: (lesson, title) => renameLesson(ctx, lesson, title, home),
  } : null
  ctx.connection.fetch.register({
    path: '/api/beike.toolbox', methods: ['POST'], requestBody: 'buffered', fetch: request => handleToolbox(request, runCli, lessons),
  })
}
