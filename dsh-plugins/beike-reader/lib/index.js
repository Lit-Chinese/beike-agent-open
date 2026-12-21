/**
 * 书页预览与文件下载 · 服务器这一半：在 dsh 的登录围栏里加三个接口（和 dsh 自己的 /api 一样要登录）。
 *
 *   GET  /api/beike.book?hit=…            这一段所在的那一页（引的那段标出来）
 *   GET  /api/beike.book?book=…&page=…    书上第几页；&pdf=… 按 PDF 页翻；只给 book 是目录
 *   POST /api/beike.resolve {titles:[…]}  回答里的书名是不是书库里的书
 *   GET  /api/beike.download?sessionId=…&seq=…&index=…   下载这个会话交付（present）过的文件
 *   POST /api/beike.ppt-confirm {outline_id, sha256, session}  学生在大纲卡片上点“确认大纲”
 *   GET  /api/beike.ppt-status?session=…              大纲卡片查大纲还是不是最新、确认了没有
 *   GET  /api/beike.ppt-activity?since=毫秒&session=…  输入框上方“这一轮课件改动”：做了、改了、没做成的每一次
 *   GET  /api/beike.ppt-page?page=N&which=current|previous&session=…   某一页改后/改前的页面数据（网页上画小图）
 *   POST /api/beike.ppt-fill {session}                给做好的页补上缺的配图和朗读，补到了导出新一版
 *   POST /api/beike.ppt-words {session}               词表改了：只改了拼音、英文的页按新词表换上，导出过就再导出一版
 *   GET  /api/beike.print-status?since=毫秒&session=…  输入框上方“打印素材”：这一轮做了哪几版词卡、核对单、改了什么
 *   GET  /api/beike.print-page?job=…&page=N&session=…  某一版词卡第 N 页的小图（从 PDF 画的）
 *
 * 查书交给 scripts/kb_preview.py（只读书库，不登记读取记录）。下载只认会话里 present 登记过的文件，
 * 和 dsh 自带的“用本机程序打开”走同一套核对（ui-deliverables 的 present-open）。
 * 课件、打印素材的接口都带 session（眼前这个对话），服务端查它在“我的备课”的哪节课里（dsh-plugins/beike-lessons）。
 * 不改 dsh 源码。
 */
import { lessonHome, lessonOfSession } from '../../beike-lessons/lib/lessons.js'
import {
  handleBook, handleDownload, handlePptActivity, handlePptConfirm, handlePptFill, handlePptPage, handlePptStatus,
  handlePptWords, handlePrintPage, handlePrintStatus, handleResolve,
} from './routes.js'

export const name = 'beike-reader'
export const inject = ['connection', 'sessionQuery', 'workspaceFiles', 'sandboxPolicy', 'workspaceRegistry']

export function apply(ctx) {
  const home = lessonHome()
  const lessons = home ? { find: sessionId => lessonOfSession(ctx, sessionId, home) } : null
  ctx.connection.fetch.register({
    path: '/api/beike.book', methods: ['GET'], requestBody: 'buffered', fetch: request => handleBook(request),
  })
  ctx.connection.fetch.register({
    path: '/api/beike.resolve', methods: ['POST'], requestBody: 'buffered', fetch: request => handleResolve(request),
  })
  ctx.connection.fetch.register({
    path: '/api/beike.download', methods: ['GET'], requestBody: 'buffered', fetch: request => handleDownload(ctx, request),
  })
  // PPT 工作区的大纲卡片：学生点“确认大纲”、卡片查大纲状态
  ctx.connection.fetch.register({
    path: '/api/beike.ppt-confirm', methods: ['POST'], requestBody: 'buffered', fetch: request => handlePptConfirm(request, undefined, lessons),
  })
  ctx.connection.fetch.register({
    path: '/api/beike.ppt-status', methods: ['GET'], requestBody: 'buffered', fetch: request => handlePptStatus(request, undefined, lessons),
  })
  // 这一轮课件改动：改了什么、没改成是哪条规则挡的；页面改前改后
  ctx.connection.fetch.register({
    path: '/api/beike.ppt-activity', methods: ['GET'], requestBody: 'buffered', fetch: request => handlePptActivity(request, undefined, lessons),
  })
  ctx.connection.fetch.register({
    path: '/api/beike.ppt-page', methods: ['GET'], requestBody: 'buffered', fetch: request => handlePptPage(request, undefined, lessons),
  })
  // 补上缺的配图和朗读（放密钥之前做的页、当时网络不通的页）
  ctx.connection.fetch.register({
    path: '/api/beike.ppt-fill', methods: ['POST'], requestBody: 'buffered', fetch: request => handlePptFill(request, undefined, lessons),
  })
  // 词表改了：只改了拼音、英文的页按新词表换上，导出过就再导出一版
  ctx.connection.fetch.register({
    path: '/api/beike.ppt-words', methods: ['POST'], requestBody: 'buffered', fetch: request => handlePptWords(request, undefined, lessons),
  })
  // 简单任务的打印素材（词卡 PDF）：这一轮做了哪几版、每页小图
  ctx.connection.fetch.register({
    path: '/api/beike.print-status', methods: ['GET'], requestBody: 'buffered', fetch: request => handlePrintStatus(request, undefined, lessons),
  })
  ctx.connection.fetch.register({
    path: '/api/beike.print-page', methods: ['GET'], requestBody: 'buffered', fetch: request => handlePrintPage(request, undefined, lessons),
  })
}
