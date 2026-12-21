// PPT 工作区的课件状态：输入框上方一行小标签，详细的在右侧抽屉（卡片铺在输入框上方，收起了也有一长条，影响阅读）。
// 标签：大纲待确认（带确认按钮）、本轮改了几页（点开看每页改了什么、改前改后小图、被哪条规则挡回）、缺几处图和朗读（带“补上”）。
// 需要 jsdom 和 React（借 dsh 源码的 node_modules）；找不到就跳过。
import assert from 'node:assert/strict'
import { existsSync } from 'node:fs'
import { createRequire } from 'node:module'
import { dirname, join } from 'node:path'
import { test } from 'node:test'
import { fileURLToPath, pathToFileURL } from 'node:url'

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
    React = req('react')
    createRoot = req('react-dom/client').createRoot
    act = React.act || req('react-dom/test-utils').act
    break
  } catch (_error) { JSDOM = null }
}
const skip = JSDOM ? false : '没有 jsdom 或 React'
const sleep = ms => new Promise(r => setTimeout(r, ms))
async function settle(fn) {
  await act(async () => { fn() })
  await act(async () => { await sleep(400) })
}
const OUTLINE = {
  outline_id: 'a'.repeat(32), sha256: 'b'.repeat(64), version: 2, status: 'awaiting_confirmation',
  title: '我当过英语老师', theme: { id: 'molan', label: '墨蓝' },
  pages: [
    { page: 1, page_type: 'cover', label: '封面', title: '我当过英语老师', purpose: '', needs_image: false },
    { page: 2, page_type: 'vocab_word', label: '生词精讲', title: '生词：当', purpose: '讲“当”', needs_image: true },
  ],
}
const SLIDE = text => ({ content: { canvas: { background: { color: '#F7F4EC' }, elements: [
  { id: 'a', type: 'text', left: 60, top: 100, width: 600, height: 60, fontSizePt: 30, defaultFontName: 'SimSun', defaultColor: '#222',
    content: '<p style="font-size:30pt;color:#222" onclick="alert(1)">' + text + '</p><script>window.hacked=1</script>' },
] } } })

async function setup(server) {
  const dom = new JSDOM('<!doctype html><body><div id="root"></div></body>', { url: 'http://127.0.0.1:3090/' })
  const w = dom.window
  const saved = {}
  const globals = {
    window: w, document: w.document, NodeFilter: w.NodeFilter, MutationObserver: w.MutationObserver, Element: w.Element,
    CustomEvent: w.CustomEvent, DOMParser: w.DOMParser, requestAnimationFrame: fn => setTimeout(fn, 16), IS_REACT_ACT_ENVIRONMENT: true,
  }
  for (const k of Object.keys(globals).concat(['fetch'])) saved[k] = globalThis[k]
  Object.assign(globalThis, globals)
  server.calls = []
  globalThis.fetch = async (url, init) => {
    const u = new URL(url)
    server.calls.push(u.pathname + (init && init.method === 'POST' ? ' POST' : ''))
    // 每一次都带着眼前这个对话：服务器按它找是“我的备课”里的哪节课
    server.sessions = (server.sessions || []).concat([init && init.method === 'POST' ? JSON.parse(init.body).session : u.searchParams.get('session')])
    if (u.pathname === '/api/beike.ppt-status') {
      return { json: async () => ({ ok: true, outline: server.outline, missing_media: server.missing || [], words_changed: server.words || [] }) }
    }
    if (u.pathname === '/api/beike.ppt-words') {
      server.words = (server.words || []).filter(w => w.redo)
      return { json: async () => ({ ok: true, ...server.wordsResult }) }
    }
    if (u.pathname === '/api/beike.ppt-confirm') {
      server.confirms = (server.confirms || []).concat([JSON.parse(init.body)])
      server.outline = Object.assign({}, server.outline, { status: 'confirmed' })
      return { json: async () => ({ ok: true, status: 'confirmed' }) }
    }
    if (u.pathname === '/api/beike.ppt-activity') {
      const since = Number(u.searchParams.get('since'))
      return { json: async () => ({ ok: true, now: server.now || 1_000_000, items: (server.items || []).filter(i => i.ts >= since) }) }
    }
    if (u.pathname === '/api/beike.ppt-page') return { json: async () => ({ ok: true, slide: SLIDE(u.searchParams.get('which') === 'previous' ? '请进。' : '请喝茶。') }) }
    if (u.pathname === '/api/beike.ppt-fill') {
      server.missing = []
      return { json: async () => ({ ok: true, filled: [{ page: 3, label: '情境导入' }, { page: 16, label: '课文呈现' }], still_missing: [],
        export: { name: '课件_我当过英语老师_第2版.pptx', version: 2, abs_path: '/srv/state/tasks/demo/demo-lesson/PPT/课件_我当过英语老师_第2版.pptx' } }) }
    }
    return { json: async () => ({ ok: false }) }
  }
  w.__BEIKE_READER_TEST__ = {}
  let def
  w.__ModuleLoader__ = { load(d) { def = d } }
  await import(pathToFileURL(CLIENT).href + '?t=' + Date.now() + Math.random())
  const disposers = []
  def.factory(n => (n === 'react' ? React : {})).apply({
    effect: (fn) => { const d = fn(); if (typeof d === 'function') disposers.push(d) }, slots: { inject() {}, register() {} },
  })
  const T = w.__BEIKE_READER_TEST__
  const root = createRoot(w.document.getElementById('root'))
  const view = (state, actions = {}, preset = 'beike-ppt') => {
    const sessions = { byId: { s1: { projectionValues: { agentPreset: preset } } } }
    const props = { sessionId: 's1', useSessions: sel => sel(sessions), useSession: sel => sel({ running: state.running }), inputActions: actions }
    return React.createElement(React.Fragment, null, React.createElement(T.PptBar, props), React.createElement(T.PptPanel))
  }
  const click = el => el.dispatchEvent(new w.MouseEvent('click', { bubbles: true }))
  const button = text => [...w.document.querySelectorAll('button')].find(b => b.textContent === text || b.textContent.startsWith(text))
  const bar = () => (w.document.querySelector('[data-beike-ppt-bar]') || {}).textContent || ''
  const panel = () => (w.document.querySelector('[data-beike-ppt-panel]') || {}).textContent || ''
  const cleanup = () => { act(() => root.unmount()); disposers.forEach(f => f()); Object.assign(globalThis, saved) }
  return { w, T, root, view, click, button, bar, panel, cleanup }
}

test('大纲待确认：输入框上方一个小标签带确认按钮；看大纲在右侧抽屉；确认后发开工的话、标签收起', { skip }, async () => {
  const server = { outline: Object.assign({}, OUTLINE, { kept: [1], pages: [Object.assign({}, OUTLINE.pages[0], { kept: true }), OUTLINE.pages[1]] }) }
  const t = await setup(server)
  try {
    const said = []
    const state = { running: false }
    await settle(() => t.root.render(t.view(state, { setDraft: x => said.push(['draft', x]), submit: () => said.push(['submit']) })))
    assert.match(t.bar(), /大纲等你确认 · 第 2 版 2 页（沿用 1 页）/)
    assert.equal(t.panel(), '', '抽屉默认不开')
    await settle(() => t.click(t.button('看大纲')))
    assert.match(t.panel(), /课件大纲《我当过英语老师》/)
    assert.match(t.panel(), /确认后沿用已做好的 1 页（连配图、朗读），只做改动的 1 页。/)
    assert.equal(t.w.document.querySelectorAll('.bkr-kept').length, 1)
    await settle(() => t.click(t.w.document.querySelector('[data-beike-ppt-bar] .bkr-confirm')))
    assert.deepEqual(server.confirms, [{ outline_id: OUTLINE.outline_id, sha256: OUTLINE.sha256, session: 's1' }])
    assert.deepEqual([...new Set(server.sessions)], ['s1'], '课件的每个接口都带上了这个对话')
    assert.deepEqual(said, [['draft', '大纲确认了，开始逐页做吧。'], ['submit']])
    assert.doesNotMatch(t.bar(), /大纲等你确认/)
    assert.equal(t.panel(), '', '确认后抽屉关上')
  } finally { t.cleanup() }
})

test('不是 PPT 会话什么都不显示、也不问服务器；出了新大纲马上显示', { skip }, async () => {
  const server = { outline: OUTLINE }
  const t = await setup(server)
  try {
    await settle(() => t.root.render(t.view({ running: false }, {}, 'beike-lesson')))
    assert.equal(t.w.document.querySelector('[data-beike-ppt-bar]'), null)
    assert.deepEqual(server.calls, [])
    server.outline = null
    await settle(() => t.root.render(t.view({ running: false })))
    assert.equal(t.w.document.querySelector('[data-beike-ppt-bar]'), null, '还没有大纲、没有改动：一行都不出')
    server.outline = OUTLINE
    await settle(() => t.w.dispatchEvent(new t.w.CustomEvent('beike:ppt-outline')))
    assert.match(t.bar(), /大纲等你确认/)
  } finally { t.cleanup() }
})

test('本轮改动：一个小标签，点开抽屉看每页改了什么、改前改后、被哪条规则挡回（原因是大白话）', { skip }, async () => {
  const server = { outline: Object.assign({}, OUTLINE, { status: 'confirmed' }), now: 1_000_000, items: [] }
  const t = await setup(server)
  try {
    const state = { running: true }
    await settle(() => t.root.render(t.view(state)))
    server.items = [
      { ts: 1_000_100, kind: 'page', ok: false, page: 9, label: '生词复习', reason: '「第 1 个的拼音」不能空着，这种页型每一格都要填', rule: '生词复习页型的要求' },
      { ts: 1_000_200, kind: 'page', ok: true, page: 9, label: '生词复习', title: '看拼音，说词语', action: 'redo',
        changes: [{ where: '例句 1 · 中文', before: '请进。', after: '请喝茶。' }], media: ['朗读没配上'],
        warnings: ['第 9 页朗读音频未完成：本轮没有生成音频文件。云端语音失败：音频智能体尚未配置 Qwen TTS。请设置 DASHSCOPE_API_KEY'] },
      { ts: 1_000_300, kind: 'page', ok: true, page: 10, label: '生词复习', title: '生词答案', action: 'new', changes: [], media: [], warnings: [] },
    ]
    state.running = false
    await settle(() => t.root.render(t.view(state)))
    assert.equal(t.bar(), '本轮：改了 2 页 · 挡回 1 次 ›')
    await settle(() => t.click(t.button('本轮：')))
    const text = t.panel()
    assert.match(text, /第 9 页 · 生词复习《看拼音，说词语》改了 1 处/)
    assert.match(text, /被挡回过：「第 1 个的拼音」不能空着，这种页型每一格都要填（生词复习页型的要求）/)
    assert.match(text, /例句 1 · 中文：请进。 → 请喝茶。/)
    assert.match(text, /朗读没配上：当时服务器没有配音密钥/)
    assert.doesNotMatch(text, /DASHSCOPE_API_KEY/, '不给学生看技术名词')
    assert.match(text, /第 10 页 · 生词复习《生词答案》新做的/)
    assert.equal(t.w.document.querySelectorAll('.bkr-slide').length, 3, '改前、改后、新页三张小图')
    assert.ok(!t.w.hacked, '页面里的脚本没有跑')
  } finally { t.cleanup() }
})

test('一轮做完一页没动：一个淡淡的小标签，点 × 就不看了', { skip }, async () => {
  const server = { outline: Object.assign({}, OUTLINE, { status: 'confirmed' }), now: 2_000_000, items: [] }
  const t = await setup(server)
  try {
    const state = { running: true }
    await settle(() => t.root.render(t.view(state)))
    state.running = false
    await settle(() => t.root.render(t.view(state)))
    assert.match(t.bar(), /本轮没有改动课件/)
    await settle(() => t.click(t.w.document.querySelector('.bkr-chip-x')))
    assert.equal(t.w.document.querySelector('[data-beike-ppt-bar]'), null)
  } finally { t.cleanup() }
})

test('缺图缺朗读：小标签带“补上”，服务器补完导出新一版，标签上给下载，抽屉里看补好的页', { skip }, async () => {
  const server = { outline: Object.assign({}, OUTLINE, { status: 'confirmed' }),
    missing: [{ page: 3, label: '情境导入', image: 1, audio: 0 }, { page: 16, label: '课文呈现', image: 0, audio: 1 }] }
  const t = await setup(server)
  try {
    await settle(() => t.root.render(t.view({ running: false })))
    assert.match(t.bar(), /缺 1 张图、1 段朗读 ›/)
    await settle(() => t.click(t.button('缺')))
    assert.match(t.panel(), /第 3 页（情境导入）缺图/)
    assert.match(t.panel(), /第 16 页（课文呈现）缺朗读/)
    await settle(() => t.click(t.w.document.querySelector('[data-beike-ppt-bar] .bkr-confirm')))
    assert.ok(server.calls.includes('/api/beike.ppt-fill POST'))
    assert.match(t.bar(), /补好了 2 页 · 第 2 版 ›/)
    const link = t.w.document.querySelector('[data-beike-ppt-bar] a[download]')
    assert.ok(link && link.getAttribute('href').includes(encodeURIComponent('/srv/state/tasks/demo/demo-lesson/PPT/课件_我当过英语老师_第2版.pptx')))
    assert.match(t.panel(), /补好了 2 页：第 3 页、第 16 页/)
    assert.equal(t.w.document.querySelectorAll('[data-beike-ppt-panel] .bkr-slide').length, 2)
  } finally { t.cleanup() }
})

test('页面文字只留排版；提醒翻成大白话', { skip }, async () => {
  const t = await setup({})
  try {
    const html = t.T.safeHtml('<p style="font-size:18pt;color:#123;position:fixed" onclick="x()">你好<script>bad()</script><img src=x onerror="bad()"><a href="javascript:bad()">链接</a></p>')
    assert.equal(html, '<p style="font-size:18.8px;color:#123">你好bad()链接</p>')
    assert.equal(t.T.plainNote('第 3 页配图未完成：本轮没有生成图片文件。图片智能体尚未配置 Qwen Image。请设置 DASHSCOPE_API_KEY'), '配图没配上：当时服务器没有生图密钥')
    assert.equal(t.T.plainNote('第 6 页和大纲不一样：大纲里点名要出现的“毕业 bì yè”这一页没有'), '和大纲不一致：少了“毕业 bì yè”')
  } finally { t.cleanup() }
})

test('词表改过，课件端要收到提示：小标签说哪几页用的是旧词；“按新词表更新”换上新的拼音、英文并导出新一版；汉字改了的页交给助理重写', { skip }, async () => {
  const easy = { page: 3, label: '生词精讲', words: [{ id: 'w1', hanzi: '请', what: '英文改了' }], redo: false }
  const hard = { page: 4, label: '课文对话', words: [{ id: 'w2', hanzi: '今天', what: '汉字改了', now: '今日' }], redo: true }
  const server = { outline: Object.assign({}, OUTLINE, { status: 'confirmed' }), words: [easy, hard],
    wordsResult: { updated: [easy], rewrite: [hard],
      export: { name: '课件_我当过英语老师_第3版.pptx', version: 3, abs_path: '/srv/state/tasks/demo/l1/PPT/课件_我当过英语老师_第3版.pptx' } } }
  const t = await setup(server)
  try {
    const said = []
    await settle(() => t.root.render(t.view({ running: false }, { setDraft: x => said.push(x) })))
    assert.match(t.bar(), /词表改过：第 3、4 页用的是旧词 ›/)
    await settle(() => t.click(t.button('词表改过')))
    assert.match(t.panel(), /第 3 页 · 生词精讲：「请」英文改了/)
    assert.match(t.panel(), /第 4 页 · 课文对话：「今天」汉字改了（现在是「今日」）——汉字改了或词删了，程序换不了，要重写这一页/)
    await settle(() => t.click(t.button('交给助理重写这几页')))
    assert.deepEqual(said, ['词表改了：第 4 页用的「今天」汉字改了（现在是「今日」）。请按现在的词表重写这几页。'])
    assert.equal(t.panel(), '', '写进输入框以后抽屉关上')

    const before = server.calls.filter(c => c === '/api/beike.ppt-status').length
    await settle(() => t.click(t.w.document.querySelector('[data-beike-ppt-words] .bkr-confirm')))
    assert.ok(server.calls.includes('/api/beike.ppt-words POST'))
    assert.match(t.bar(), /按新词表更新了 1 页 · 第 3 版 · 1 页要重写 ›/)
    assert.ok(t.w.document.querySelector('[data-beike-ppt-bar] a[download]'), '标签上给新一版的下载')
    assert.ok(server.calls.filter(c => c === '/api/beike.ppt-status').length > before, '更新完再问一次课件状态')
    await settle(() => t.click(t.button('按新词表更新了')))
    assert.match(t.panel(), /✓ 按新词表更新了：第 3 页（拼音、英文换成新的，别的没动）/)
    assert.match(t.panel(), /已导出 课件_我当过英语老师_第3版.pptx/)

    // 小工具里又改了词表：课件标签不用等下一轮，马上再问一次
    const again = server.calls.filter(c => c === '/api/beike.ppt-status').length
    await settle(() => t.w.dispatchEvent(new t.w.CustomEvent('beike:lesson-changed')))
    assert.ok(server.calls.filter(c => c === '/api/beike.ppt-status').length > again)
  } finally { t.cleanup() }
})
