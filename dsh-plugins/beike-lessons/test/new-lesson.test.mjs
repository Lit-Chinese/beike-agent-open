// “新建一节课”小框（dsh 挑文件夹的位置上放的）：在模拟的浏览器（jsdom）里真打字、真点按钮，背后接真的接口
// （假的 dsh 工作区表）。再看“工作区”的字样换成“我的备课”。需要 jsdom 和 React（借 dsh 源码的 node_modules）；缺了就跳过。
import assert from 'node:assert/strict'
import { existsSync, mkdirSync, mkdtempSync, realpathSync, rmSync, writeFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { tmpdir } from 'node:os'
import { dirname, join } from 'node:path'
import { test } from 'node:test'
import { fileURLToPath, pathToFileURL } from 'node:url'
import { handleLessons } from '../lib/index.js'

const here = dirname(fileURLToPath(import.meta.url))
const CLIENT = join(here, '../lib/client.js')
let JSDOM = null
let React = null
let createRoot = null
let act = null
for (const root of [process.env.BEIKE_DSH_REPO, join(here, '../../../.local/dsh'), '/opt/dsh'].filter(Boolean)) {
  const pkg = join(root, 'packages/client/ui-conversation/package.json')
  if (!existsSync(pkg)) continue
  try {
    const req = createRequire(pkg)
    JSDOM = createRequire(join(root, 'package.json'))('jsdom').JSDOM
    const boot = new JSDOM('<!doctype html><body></body>', { url: 'http://127.0.0.1:3090/' })
    globalThis.window = boot.window
    globalThis.document = boot.window.document
    React = req('react')
    createRoot = req('react-dom/client').createRoot
    act = React.act || req('react-dom/test-utils').act
    break
  } catch (_error) { JSDOM = null }
}
const skip = !JSDOM ? '没有 jsdom 或 React' : false
const sleep = ms => new Promise(r => setTimeout(r, ms))

function fakeDsh() {
  const rows = []
  let n = 0
  return {
    workspaceRegistry: {
      list: () => rows.slice(),
      async create(path, title) {
        const found = rows.find(w => w.path === path)
        if (found) return found
        n += 1
        const w = { id: `ws${n}`, path, title: title || path.split('/').pop(), sessionIds: [], async setTitle(t) { w.title = t } }
        rows.unshift(w)
        return w
      },
      delete(id) { rows.splice(rows.findIndex(w => w.id === id), 1) },
    },
    get: () => undefined,
  }
}

async function setup() {
  const dir = realpathSync(mkdtempSync(join(tmpdir(), 'bkl-ui-')))
  const env = { ...process.env, BEIKE_TASKS_DIR: join(dir, 'tasks'), BEIKE_TASK_ROOT: join(dir, 'runtime'), BEIKE_OWNER_ID: 'demo' }
  mkdirSync(join(env.BEIKE_TASKS_DIR, 'demo'), { recursive: true })
  const dsh = fakeDsh()
  const dom = new JSDOM('<!doctype html><body><div id="root"></div></body>', { url: 'http://127.0.0.1:3090/', pretendToBeVisual: true })
  const w = dom.window
  const saved = {}
  const globals = { window: w, document: w.document, Element: w.Element, HTMLElement: w.HTMLElement, IS_REACT_ACT_ENVIRONMENT: true }
  for (const k of Object.keys(globals).concat(['fetch'])) saved[k] = globalThis[k]
  Object.assign(globalThis, globals)
  globalThis.fetch = async (url, init) => handleLessons(dsh, new Request(new URL(url).href, { method: 'POST', body: init.body }),
    { env, run: async () => ({ ok: true }) })
  w.__BEIKE_LESSONS_TEST__ = {}
  let def
  w.__ModuleLoader__ = { load(d) { def = d } }
  await import(pathToFileURL(CLIENT).href + '?t=' + Date.now() + Math.random())
  const plugin = def.factory(n => (n === 'react' ? React : {}))
  const disposers = []
  const locale = {
    snapshot: { active: 'zh' },
    translate(ns, key) { return ns + ':' + key },
    register: () => () => {},
  }
  plugin.apply({ effect: (fn) => { const d = fn(); if (typeof d === 'function') disposers.push(d) }, slots: { inject() {}, register() {} }, locale })
  const T = w.__BEIKE_LESSONS_TEST__
  const root = createRoot(w.document.getElementById('root'))
  const outcome = []
  const view = (open = true, busy = false) => React.createElement(T.NewLessonFlow, {
    open, busy, onPicked: p => outcome.push(['picked', p]), onCancel: () => outcome.push(['cancel']), onError: m => outcome.push(['error', m]) })
  const $ = sel => w.document.querySelector(sel)
  const button = label => [...w.document.querySelectorAll('button')].find(b => b.textContent.trim() === label)
  const click = async (el) => { assert.ok(el, '要点的按钮不在页面上'); await act(async () => { el.dispatchEvent(new w.MouseEvent('click', { bubbles: true })) }) }
  const type = async (el, value) => {
    await act(async () => {
      Object.getOwnPropertyDescriptor(w.HTMLInputElement.prototype, 'value').set.call(el, value)
      el.dispatchEvent(new w.Event('input', { bubbles: true }))
    })
  }
  const settle = async () => { await act(async () => { await sleep(60) }) }
  const cleanup = () => {
    act(() => root.unmount())
    disposers.forEach(f => f())
    Object.assign(globalThis, saved)
    rmSync(dir, { recursive: true, force: true })
  }
  return { w, T, dsh, env, root, view, outcome, $, button, click, type, settle, locale, cleanup }
}

test('新建一节课：只填课名；空着、重名说清楚；建好交回文件夹，dsh 接着登记、打开', { skip }, async () => {
  const t = await setup()
  try {
    await act(async () => { t.root.render(t.view(false)) })
    assert.equal(t.$('[data-beike-new-lesson]'), null, '没打开时什么也不画')
    await act(async () => { t.root.render(t.view(true)) })
    await t.settle()
    assert.match(t.$('[data-beike-new-lesson]').textContent, /新建一节课.*每节课一个课包/)
    await t.click(t.button('新建'))
    assert.match(t.$('[role="alert"]').textContent, /给这节课起个名字/)
    assert.deepEqual(t.outcome, [])

    await t.type(t.$('[aria-label="课名"]'), '第 3 课 买水果')
    await t.click(t.button('新建'))
    await t.settle()
    assert.equal(t.outcome.length, 1)
    const [kind, path] = t.outcome[0]
    assert.equal(kind, 'picked')
    assert.ok(path.startsWith(join(t.env.BEIKE_TASKS_DIR, 'demo', 'lesson-')), path)
    assert.ok(existsSync(join(path, '教案')))
    assert.equal(t.dsh.workspaceRegistry.list()[0].title, '第 3 课 买水果', '“我的备课”里叫这个名字')

    // 再开一次：同名的退回，说清楚
    await act(async () => { t.root.render(t.view(false)) })
    await act(async () => { t.root.render(t.view(true)) })
    await t.settle()
    assert.equal(t.$('[aria-label="课名"]').value, '', '每次打开都是空的')
    await t.type(t.$('[aria-label="课名"]'), '第 3 课 买水果')
    await t.click(t.button('新建'))
    await t.settle()
    assert.match(t.$('[role="alert"]').textContent, /已经有一节课叫“第 3 课 买水果”了/)
    assert.equal(t.outcome.length, 1)
    await t.click(t.button('取消'))
    assert.deepEqual(t.outcome[1], ['cancel'])
  } finally {
    t.cleanup()
  }
})

test('拿掉过的课在小框里列出来，点一下放回“我的备课”（名字用课包里记的）', { skip }, async () => {
  const t = await setup()
  try {
    const folder = join(t.env.BEIKE_TASKS_DIR, 'demo', 'lesson-20261004-abcdef')
    mkdirSync(folder)
    mkdirSync(join(t.env.BEIKE_TASK_ROOT, 'demo', 'lesson-20261004-abcdef', 'lesson'), { recursive: true })
    writeFileSync(join(t.env.BEIKE_TASK_ROOT, 'demo', 'lesson-20261004-abcdef', 'lesson', 'meta.json'), JSON.stringify({ title: '认识颜色' }))
    await act(async () => { t.root.render(t.view(true)) })
    await t.settle()
    assert.match(t.$('.bkl-back').textContent, /拿掉过的课.*认识颜色/)
    await t.click(t.button('认识颜色'))
    await t.settle()
    assert.deepEqual(t.outcome, [['picked', folder]])
    assert.equal(t.dsh.workspaceRegistry.list()[0].title, '认识颜色')
  } finally {
    t.cleanup()
  }
})

test('“工作区”的字样换成“我的备课”：只换中文界面里这几句，别的照旧；dsh 改了内部写法就不动', { skip }, async () => {
  const t = await setup()
  try {
    const tr = (ns, key, params) => t.locale.translate(ns, key, params)
    assert.equal(tr('workspace', 'section.workspaces'), '我的备课')
    assert.equal(tr('workspace', 'menu.addWorkspace'), '新建一节课…')
    assert.equal(tr('workspace', 'conflict.named', { name: '买水果' }), '已经有一节课叫“买水果”了。')
    assert.equal(tr('workspace', 'session.new'), 'workspace:session.new', '没换的照旧')
    assert.equal(tr('common', 'section.workspaces'), 'common:section.workspaces', '别的组照旧')
    t.locale.snapshot.active = 'en'
    assert.equal(tr('workspace', 'section.workspaces'), 'workspace:section.workspaces', '英文界面照旧')
    assert.doesNotThrow(() => t.T.relabel({}), 'dsh 没有 translate 了也不出错')
  } finally {
    t.cleanup()
  }
})
