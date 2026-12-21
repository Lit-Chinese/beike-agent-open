// 我的备课（每课一个课程包）：一节课 = 备课目录下一个文件夹 = dsh 的一个工作区。
// 这里用一个假的 dsh 工作区表（create/list/setTitle，和 dsh 的 WorkspaceRegistry 一样的用法）把服务器这一半走一遍；
// 课包名字同步那一步真跑 toolbox_cli.py。
import assert from 'node:assert/strict'
import { existsSync, mkdirSync, mkdtempSync, readFileSync, realpathSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { test } from 'node:test'
import { apply, BEIKE_TOOL, handleLessons, judgeLesson, NO_LESSON } from '../lib/index.js'
import {
  cleanTitle, createLesson, lessonEnv, lessonIdOf, lessonOfSession, listLessons, removedLessons, renameLesson, renameOldLessons,
  restoreLesson,
} from '../lib/lessons.js'

function place() {
  const dir = realpathSync(mkdtempSync(join(tmpdir(), 'bkl-')))
  const env = { ...process.env, BEIKE_TASKS_DIR: join(dir, 'tasks'), BEIKE_TASK_ROOT: join(dir, 'runtime'), BEIKE_OWNER_ID: 'demo',
    BEIKE_WRITING_SPEC: join(dir, 'spec.md') }
  writeFileSync(env.BEIKE_WRITING_SPEC, '# 教案写作规范\n')
  mkdirSync(join(env.BEIKE_TASKS_DIR, 'demo'), { recursive: true })
  return { dir, env, home: join(env.BEIKE_TASKS_DIR, 'demo'), done: () => rmSync(dir, { recursive: true, force: true }) }
}

/** 假的 dsh：工作区表 + 正开着的会话（会话的文件夹记在 header.cwd）。 */
function fakeDsh() {
  const rows = []
  const sessions = new Map()
  let n = 0
  const registry = {
    list: () => rows.slice(),
    async create(path, title) {
      const found = rows.find(w => w.path === path)
      if (found) return found
      n += 1
      const w = { id: `ws${n}`, path, title: title || path.split('/').pop(), sessionIds: [],
        async setTitle(next) { w.title = next } }
      rows.unshift(w)
      return w
    },
    delete(id) { rows.splice(rows.findIndex(w => w.id === id), 1) },
  }
  return {
    workspaceRegistry: registry,
    get: name => (name === 'sessions' ? { get: id => sessions.get(id) } : undefined),
    open(id, cwd) { sessions.set(id, { header: { cwd } }); const w = rows.find(r => r.path === cwd); if (w) w.sessionIds.push(id) },
  }
}

const noRun = async () => ({ ok: true })

test('课名的写法和课包一样：空白并成一个、两头去掉、最多 30 个字', () => {
  assert.equal(cleanTitle('  第 3 课\n 买水果  '), '第 3 课 买水果')
  assert.equal(cleanTitle('课'.repeat(40)).length, 30)
  assert.equal(cleanTitle(undefined), '')
})

test('只有这位老师备课目录下一层、编号合规的文件夹才算一节课', () => {
  const p = place()
  try {
    assert.equal(lessonIdOf(join(p.home, 'lesson-1'), p.home), 'lesson-1')
    assert.equal(lessonIdOf(join(p.home, 'lesson-1', '教案'), p.home), null, '课里面的子文件夹不算')
    assert.equal(lessonIdOf(join(p.dir, 'tasks', 'other', 'lesson-1'), p.home), null, '别的老师的课不算')
    assert.equal(lessonIdOf(join(p.home, '.hidden'), p.home), null)
    assert.equal(lessonIdOf('/etc', p.home), null)
    assert.equal(lessonIdOf(undefined, p.home), null)
  } finally { p.done() }
})

test('新建一节课：建好四个文件夹、拷一份写作规范、登记成工作区（名字就是课名）；重名、空名退回', async () => {
  const p = place()
  const dsh = fakeDsh()
  try {
    const made = await createLesson(dsh, '  第 3 课  买水果 ', { env: p.env, run: noRun })
    assert.match(made.id, /^lesson-\d{8}-[0-9a-f]{6}$/)
    assert.equal(made.title, '第 3 课 买水果')
    assert.equal(made.path, join(p.home, made.id))
    for (const sub of ['教案', 'PPT', '游戏', '资料']) assert.ok(existsSync(join(made.path, sub)), sub)
    assert.equal(readFileSync(join(made.path, '资料', '教案写作规范.md'), 'utf8'), '# 教案写作规范\n')
    assert.deepEqual(listLessons(dsh, p.home).map(l => [l.id, l.title]), [[made.id, '第 3 课 买水果']])
    await assert.rejects(createLesson(dsh, '第 3 课 买水果', { env: p.env, run: noRun }), /已经有一节课叫“第 3 课 买水果”了/)
    await assert.rejects(createLesson(dsh, '   ', { env: p.env, run: noRun }), /给这节课起个名字/)
    const other = await createLesson(dsh, '第 4 课 问路', { env: p.env, run: noRun })
    assert.notEqual(other.id, made.id)
  } finally { p.done() }
})

test('这个对话在哪节课里：看会话的文件夹；不在任何一节课里就是 null', async () => {
  const p = place()
  const dsh = fakeDsh()
  try {
    const a = await createLesson(dsh, '买水果', { env: p.env, run: noRun })
    const b = await createLesson(dsh, '问路', { env: p.env, run: noRun })
    dsh.open('s-a', a.path)
    dsh.open('s-b', b.path)
    dsh.open('s-x', '/tmp')
    assert.deepEqual(lessonOfSession(dsh, 's-a', p.home).id, a.id)
    assert.deepEqual(lessonOfSession(dsh, 's-b', p.home).title, '问路')
    assert.equal(lessonOfSession(dsh, 's-x', p.home), null)
    assert.equal(lessonOfSession(dsh, 'nobody', p.home), null)
    assert.equal(lessonOfSession(dsh, '', p.home), null)
    const env = lessonEnv(lessonOfSession(dsh, 's-b', p.home), p.env)
    assert.equal(env.BEIKE_TASK_ID, b.id)
    assert.equal(env.BEIKE_TASK_DIR, b.path)
    assert.equal(env.BEIKE_LESSON_TITLE, '问路')
  } finally { p.done() }
})

test('备课工具的 task_id 必须是这个对话所在的那节课；别的工具不管', () => {
  const lesson = { id: 'lesson-a', title: '买水果' }
  assert.ok(BEIKE_TOOL.test('mcp__beike_lookup__lesson_get'))
  assert.ok(BEIKE_TOOL.test('mcp__beike_chain__chain_open'))
  assert.deepEqual(judgeLesson('read_file', { task_id: 'zzz' }, null), { kind: 'allow' })
  assert.deepEqual(judgeLesson('mcp__beike_lookup__lesson_get', { task_id: 'lesson-a' }, lesson), { kind: 'allow' })
  const wrong = judgeLesson('mcp__beike_lookup__lesson_edit', { task_id: 'lesson-b' }, lesson)
  assert.equal(wrong.kind, 'deny')
  assert.match(wrong.reason, /task_id 要填这个对话所在那节课的编号“lesson-a”（“买水果”），刚才填的是“lesson-b”/)
  assert.match(judgeLesson('mcp__beike_lookup__lesson_get', {}, lesson).reason, /刚才填的是“”/)
  assert.match(judgeLesson('mcp__beike_lookup__lesson_get', { task_id: 'x' }, null).reason, /不在“我的备课”的任何一节课里/)
})

test('拿掉过的课能找回来，名字用课包里记的；老版本的“备课任务 xxx”改成课包里的名字', async () => {
  const p = place()
  const dsh = fakeDsh()
  try {
    const a = await createLesson(dsh, '买水果', { env: p.env, run: noRun })
    mkdirSync(join(p.env.BEIKE_TASK_ROOT, 'demo', a.id, 'lesson'), { recursive: true })
    writeFileSync(join(p.env.BEIKE_TASK_ROOT, 'demo', a.id, 'lesson', 'meta.json'), JSON.stringify({ title: '买水果' }))
    dsh.workspaceRegistry.delete(dsh.workspaceRegistry.list()[0].id)
    assert.deepEqual(removedLessons(dsh, p.env), [{ id: a.id, title: '买水果' }])
    const back = await restoreLesson(dsh, a.id, { env: p.env })
    assert.equal(back.title, '买水果')
    assert.deepEqual(removedLessons(dsh, p.env), [])
    await assert.rejects(restoreLesson(dsh, a.id, { env: p.env }), /已经在“我的备课”里了/)
    await assert.rejects(restoreLesson(dsh, '../etc', { env: p.env }), /没有这节课/)

    mkdirSync(join(p.home, 'demo-lesson'))
    mkdirSync(join(p.home, 'old-2'))
    await dsh.workspaceRegistry.create(join(p.home, 'demo-lesson'), '备课任务 demo-lesson')
    await dsh.workspaceRegistry.create(join(p.home, 'old-2'), '备课任务 old-2')
    mkdirSync(join(p.env.BEIKE_TASK_ROOT, 'demo', 'old-2', 'lesson'), { recursive: true })
    writeFileSync(join(p.env.BEIKE_TASK_ROOT, 'demo', 'old-2', 'lesson', 'meta.json'), JSON.stringify({ title: '认识颜色' }))
    const renamed = await renameOldLessons(dsh, p.env)
    assert.deepEqual(renamed.sort((x, y) => x.id.localeCompare(y.id)), [{ id: 'demo-lesson', title: '第一节课' }, { id: 'old-2', title: '认识颜色' }])
  } finally { p.done() }
})

test('小工具里给课改名：“我的备课”里跟着改；别的课已经叫这个就不改', async () => {
  const p = place()
  const dsh = fakeDsh()
  try {
    const a = await createLesson(dsh, '买水果', { env: p.env, run: noRun })
    await createLesson(dsh, '问路', { env: p.env, run: noRun })
    dsh.open('s-a', a.path)
    const lesson = lessonOfSession(dsh, 's-a', p.home)
    const renamed = await renameLesson(dsh, lesson, '第 3 课 买水果', p.home)
    assert.equal(renamed.title, '第 3 课 买水果')
    assert.equal(lessonOfSession(dsh, 's-a', p.home).title, '第 3 课 买水果')
    await assert.rejects(renameLesson(dsh, renamed, '问路', p.home), /已经有一节课叫“问路”了/)
    await assert.rejects(renameLesson(dsh, renamed, '  ', p.home), /课名不能空着/)
  } finally { p.done() }
})

test('接口：新建、列出（含拿掉过的）、找回；不认得的动作、坏 JSON 退回', async () => {
  const p = place()
  const dsh = fakeDsh()
  const saved = { ...process.env }
  Object.assign(process.env, p.env)
  const req = body => new Request('http://127.0.0.1/api/beike.lessons', { method: 'POST', body: typeof body === 'string' ? body : JSON.stringify(body) })
  try {
    const made = await (await handleLessons(dsh, req({ action: 'create', title: '买水果' }), { env: p.env, run: noRun })).json()
    assert.equal(made.ok, true)
    assert.equal(made.title, '买水果')
    const dup = await handleLessons(dsh, req({ action: 'create', title: '买水果' }), { env: p.env, run: noRun })
    assert.equal(dup.status, 400)
    assert.match((await dup.json()).error, /已经有一节课叫“买水果”了/)
    const list = await (await handleLessons(dsh, req({ action: 'list' }), { env: p.env })).json()
    assert.deepEqual(list.lessons.map(l => l.title), ['买水果'])
    assert.deepEqual(list.removed, [])
    assert.equal((await handleLessons(dsh, req({ action: 'rm' }), { env: p.env })).status, 400)
    assert.equal((await handleLessons(dsh, req('not json'), { env: p.env })).status, 400)
    assert.equal((await handleLessons(dsh, req('x'.repeat(5000)), { env: p.env })).status, 413)
  } finally {
    process.env = saved
    p.done()
  }
})

test('插件装上以后：系统提示里的课编号跟着对话走；工具执行前挡住填错的课；侧边栏改了名，课包里的名字跟上', async () => {
  const p = place()
  const dsh = fakeDsh()
  const saved = { ...process.env }
  Object.assign(process.env, p.env)
  try {
    const a = await createLesson(dsh, '买水果', { env: p.env, run: noRun })
    const b = await createLesson(dsh, '问路', { env: p.env, run: noRun })
    const variables = {}
    let hook = null
    const ctx = Object.assign(dsh, {
      systemPrompt: { variable: (name, fn) => { variables[name] = fn } },
      on: (event, fn) => { if (event === 'tools/pre-execute') hook = fn },
      connection: { fetch: { register: () => {} } },
    })
    apply(ctx)
    const agentIn = cwd => ({ session: { header: { cwd } } })
    assert.equal(variables.beike_lesson({ agent: agentIn(a.path) }), a.id)
    assert.equal(variables.beike_lesson({ agent: agentIn(b.path) }), b.id)
    assert.equal(variables.beike_lesson({ agent: agentIn('/tmp') }), NO_LESSON)
    assert.equal(variables.beike_lesson({}), NO_LESSON)

    const allow = async () => ({ kind: 'allow' })
    const call = (name, args, cwd = a.path) => hook({ name, arguments: args, agent: agentIn(cwd) }, allow)
    assert.deepEqual(await call('read_file', {}), { kind: 'allow' }, '别的工具照常')
    const wrong = await call('mcp__beike_lookup__lesson_get', { task_id: b.id })
    assert.equal(wrong.kind, 'deny')
    assert.match(wrong.reason, new RegExp(`“${a.id}”（“买水果”）`))

    // 侧边栏把 a 改名，下一次用到 a 的备课工具之前，课包里的名字先跟上（真跑 toolbox_cli.py）
    dsh.workspaceRegistry.list().find(w => w.path === a.path).title = '第 3 课 买水果'
    assert.deepEqual(await call('mcp__beike_lookup__lesson_get', { task_id: a.id }), { kind: 'allow' })
    const meta = JSON.parse(readFileSync(join(p.env.BEIKE_TASK_ROOT, 'demo', a.id, 'lesson', 'meta.json'), 'utf8'))
    assert.equal(meta.title, '第 3 课 买水果')
    // 助理给课起名：侧边栏跟着改
    assert.deepEqual(await call('mcp__beike_lookup__lesson_edit', { task_id: b.id, title: ' 第 4 课 问路 ' }, b.path), { kind: 'allow' })
    assert.equal(dsh.workspaceRegistry.list().find(w => w.path === b.path).title, '第 4 课 问路')
  } finally {
    process.env = saved
    p.done()
  }
})
