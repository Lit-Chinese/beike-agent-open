// 小工具的接口：只认 toolbox_cli.py 里那几个动作；内容太长、不是 JSON、动作不认得都退回；真跑一次 toolbox_cli.py。
import assert from 'node:assert/strict'
import { mkdtempSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { test } from 'node:test'
import { ACTIONS, handleToolbox, NOT_IN_LESSON, runCli } from '../lib/routes.js'

const req = (body, raw) => new Request('http://127.0.0.1:3090/api/beike.toolbox', {
  method: 'POST', headers: { 'content-type': 'application/json' }, body: raw !== undefined ? raw : JSON.stringify(body) })

test('只认登记过的动作，参数只收对象，太长的退回', async () => {
  const seen = []
  const run = async (action, args, _signal, timeout) => { seen.push([action, args, timeout]); return { ok: true } }
  assert.equal((await handleToolbox(req({ action: 'lesson' }), run)).status, 200)
  assert.equal((await handleToolbox(req({ action: 'cards', args: { word_ids: ['w1'] } }), run)).status, 200)
  assert.deepEqual(seen, [['lesson', {}, ACTIONS.lesson], ['cards', { word_ids: ['w1'] }, 300000]], '做词卡给足五分钟')
  for (const bad of [{ action: 'rm' }, { action: '__proto__' }, { action: 'constructor' }, {}]) {
    assert.equal((await handleToolbox(req(bad), run)).status, 400, JSON.stringify(bad))
  }
  assert.equal((await handleToolbox(req(null, 'not json'), run)).status, 400)
  assert.equal((await handleToolbox(req({ action: 'pinyin', args: { text: '好'.repeat(70000) } }), run)).status, 413)
  const arrayArgs = []
  await handleToolbox(req({ action: 'lesson', args: ['x'] }), async (a, args) => { arrayArgs.push(args); return { ok: true } })
  assert.deepEqual(arrayArgs, [{}], '参数不是对象就当空的')
  const broken = await handleToolbox(req({ action: 'lesson' }), async () => { throw new Error('boom') })
  assert.equal(broken.status, 500)
  assert.equal((await broken.json()).error, '没做成，请再试一次')
})

test('真跑一次 toolbox_cli.py：这节课绑定在服务端的环境里，不认网页传来的路径', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'bkt-'))
  const saved = { ...process.env }
  Object.assign(process.env, { BEIKE_TASK_DIR: join(dir, 'task'), BEIKE_TASK_ROOT: join(dir, 'runtime'), BEIKE_OWNER_ID: 'demo', BEIKE_TASK_ID: 't1' })
  try {
    const added = await runCli('words_add', { items: [{ hanzi: '苹果' }], task_dir: '/etc' }, undefined, 30000)
    assert.equal(added.ok, true)
    assert.deepEqual(added.words.map(w => [w.hanzi, w.pinyin, w.levels]), [['苹果', 'píng guǒ', ['三级']]])
    const wrong = await runCli('word_update', { id: 'w9', fields: { english: 'x' } }, undefined, 30000)
    assert.deepEqual(wrong, { ok: false, error: '词表里没有 w9 这一项（可能已经删了）。' })
  } finally {
    process.env = saved
    rmSync(dir, { recursive: true, force: true })
  }
})

test('每课一个课包：服务器按网页带来的对话找课，把那节课交给 toolbox_cli.py；对话不在任何一节课里就退回', async () => {
  const lessons = {
    find: id => ({ 's-a': { id: 'lesson-a', folder: '/x/lesson-a', title: '买水果' }, 's-b': { id: 'lesson-b', folder: '/x/lesson-b', title: '问路' } })[id] || null,
    rename: async (lesson, title) => { lessons.renamed = [lesson.id, title]; return { ...lesson, title } },
  }
  const seen = []
  const run = async (action, args, _signal, _timeout, _script, env) => {
    seen.push([action, env.BEIKE_TASK_ID, env.BEIKE_TASK_DIR, env.BEIKE_LESSON_TITLE])
    return { ok: true }
  }
  const body = (action, session, args) => req({ action, session, args })
  assert.equal((await handleToolbox(body('lesson', 's-a'), run, lessons)).status, 200)
  assert.equal((await handleToolbox(body('words_add', 's-b', { items: [{ hanzi: '路' }] }), run, lessons)).status, 200)
  const lost = await handleToolbox(body('lesson', 's-x'), run, lessons)
  assert.equal(lost.status, 409)
  assert.equal((await lost.json()).error, NOT_IN_LESSON)
  assert.equal((await handleToolbox(body('lesson', undefined), run, lessons)).status, 409, '没带对话就不知道是哪节课')
  await handleToolbox(body('title', 's-a', { title: '第 3 课 买水果' }), run, lessons)
  assert.deepEqual(lessons.renamed, ['lesson-a', '第 3 课 买水果'], '“我的备课”里的名字跟着改')
  assert.deepEqual(seen, [
    ['lesson', 'lesson-a', '/x/lesson-a', '买水果'],
    ['words_add', 'lesson-b', '/x/lesson-b', '问路'],
    ['title', 'lesson-a', '/x/lesson-a', '第 3 课 买水果'],
  ])
})

test('真跑两节课：一节课加的词不会出现在另一节课里，课包里的名字跟着“我的备课”', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'bkt-'))
  const saved = { ...process.env }
  Object.assign(process.env, { BEIKE_TASK_ROOT: join(dir, 'runtime'), BEIKE_OWNER_ID: 'demo' })
  const lessons = {
    find: id => ({ 's-a': { id: 'lesson-a', folder: join(dir, 'lesson-a'), title: '买水果' },
      's-b': { id: 'lesson-b', folder: join(dir, 'lesson-b'), title: '问路' } })[id] || null,
  }
  const call = async (session, action, args) => (await handleToolbox(req({ action, session, args }), runCli, lessons)).json()
  try {
    assert.equal((await call('s-a', 'words_add', { items: [{ hanzi: '苹果' }, { hanzi: '香蕉' }] })).ok, true)
    assert.equal((await call('s-b', 'words_add', { items: [{ hanzi: '左边' }] })).ok, true)
    const a = await call('s-a', 'lesson')
    const b = await call('s-b', 'lesson')
    assert.deepEqual(a.words.map(w => w.hanzi), ['苹果', '香蕉'])
    assert.deepEqual(b.words.map(w => w.hanzi), ['左边'])
    assert.equal(a.title, '买水果')
    assert.equal(b.title, '问路')
  } finally {
    process.env = saved
    rmSync(dir, { recursive: true, force: true })
  }
})
