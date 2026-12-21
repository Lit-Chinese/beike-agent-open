// 简单任务的打印素材（词卡 PDF）：输入框上方一行小标签，点开右侧抽屉。
// 抽屉里是打印工具自己记下的结果：程序读回 PDF 的核对单、每页小图、和上一版比改了什么、没画成的插图、要核对的拼音——
// 不是智能体转述的（它说“拼音我逐张核对过”，靠的只是自己看图）。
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
const CARDS = [
  { no: 1, hanzi: '你好', pinyin: 'nǐ hǎo', pinyin_source: '按《等级标准》词表逐词拼的', english: 'hello', picture_status: 'reused' },
  { no: 2, hanzi: '对不起', pinyin: 'duìbuqǐ', pinyin_source: '《等级标准》一级词表', english: "I'm sorry", picture_status: 'reused' },
  { no: 3, hanzi: '国家', pinyin: 'guójiā', pinyin_source: '《等级标准》一级词表', english: 'country', picture_status: 'failed' },
]
const JOB1 = {
  id: '1790795280440', at: 1_000_100, ok: true, title: '你好、对不起、国家', layout: '一页三张', style: '卡通', version: 1, pages: 1,
  pdf: '素材/词卡_你好对不起国家_一页三张_第1版.pdf', pdf_abs: '/srv/state/tasks/demo/demo-lesson/素材/词卡_你好对不起国家_一页三张_第1版.pdf',
  cards: CARDS.map(c => Object.assign({}, c, { english: c.no === 2 ? 'sorry' : c.english, picture_status: 'new' })),
  check: '程序核对通过：3 张卡的汉字、拼音、英文都从 PDF 里原样读回来了，字体已装进文件。',
  changes: [], to_check: [], missing_pictures: [],
}
const JOB2 = Object.assign({}, JOB1, {
  id: '1790795280895', at: 1_000_200, version: 2, layout: '一页一张', pages: 3,
  pdf_abs: '/srv/state/tasks/demo/demo-lesson/素材/词卡_你好对不起国家_一页一张_第2版.pdf',
  cards: CARDS, changes: ['版式：一页三张 → 一页一张', "第 2 张（对不起）：英文 sorry → I'm sorry"],
  to_check: ['第 1 张（你好）：好：注了 hǎo（还可读 hào）；词表里没有这个整词，是逐词拼起来的，连写请核对'],
  missing_pictures: ['第 3 张（国家）：图没生成出来：图片服务的内容安全层拒绝了生成请求。常见原因：画面里有国旗'],
})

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
  globalThis.fetch = async (url) => {
    const u = new URL(url)
    server.calls.push(u.pathname + u.search)
    if (u.pathname === '/api/beike.print-status') {
      const since = Number(u.searchParams.get('since'))
      return { json: async () => ({ ok: true, now: server.now || 1_000_000, jobs: (server.jobs || []).filter(j => j.at >= since) }) }
    }
    if (u.pathname === '/api/beike.print-page') {
      return { json: async () => ({ ok: true, image: 'data:image/jpeg;base64,' + u.searchParams.get('job') + '-' + u.searchParams.get('page') }) }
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
  const view = (state, preset = 'beike-simple') => {
    const sessions = { byId: { s1: { projectionValues: { agentPreset: preset } } } }
    const props = { sessionId: 's1', useSessions: sel => sel(sessions), useSession: sel => sel({ running: state.running }), inputActions: {} }
    return React.createElement(React.Fragment, null, React.createElement(T.PrintBar, props), React.createElement(T.PrintPanel))
  }
  const click = el => el.dispatchEvent(new w.MouseEvent('click', { bubbles: true }))
  const button = text => [...w.document.querySelectorAll('button')].find(b => b.textContent === text || b.textContent.startsWith(text))
  const bar = () => (w.document.querySelector('[data-beike-print-bar]') || {}).textContent || ''
  const panel = () => (w.document.querySelector('[data-beike-print-panel]') || {}).textContent || ''
  const cleanup = () => { act(() => root.unmount()); disposers.forEach(f => f()); Object.assign(globalThis, saved) }
  return { w, T, root, view, click, button, bar, panel, cleanup }
}

test('这一轮做了词卡：一个小标签（第几版、几张、核对通过、缺几张插图、几处请核对），带下载', { skip }, async () => {
  const server = { jobs: [JOB1, JOB2] }
  const t = await setup(server)
  try {
    t.w.sessionStorage.setItem('beike-print-turn:s1', '1000000')
    await settle(() => t.root.render(t.view({ running: false })))
    assert.equal(t.bar(), '词卡第 2 版 · 3 张 · 核对通过 · 缺 1 张插图 · 1 处请核对 ›下载×')
    assert.ok(t.w.document.querySelector('[data-beike-print-bar] .bkr-chip-warn'), '缺插图的标成要留意')
    const link = t.w.document.querySelector('[data-beike-print-bar] a.bkr-dl')
    assert.ok(link.getAttribute('href').endsWith('/api/file?path=' + encodeURIComponent(JOB2.pdf_abs)), link.getAttribute('href'))
    assert.equal(t.panel(), '', '抽屉默认不开')
  } finally { t.cleanup() }
})

test('点开抽屉：程序的核对结果、和上一版比改了什么、没画成的插图、要核对的拼音、每张卡、每页小图', { skip }, async () => {
  const server = { jobs: [JOB1, JOB2] }
  const t = await setup(server)
  try {
    t.w.sessionStorage.setItem('beike-print-turn:s1', '1000000')
    await settle(() => t.root.render(t.view({ running: false })))
    await settle(() => t.click(t.button('词卡第 2 版')))
    const text = t.panel()
    assert.match(text, /第 2 版 · 一页一张 · 3 页/)
    assert.match(text, /✓ 程序核对通过：3 张卡的汉字、拼音、英文都从 PDF 里原样读回来了/)
    assert.match(text, /和上一版比版式：一页三张 → 一页一张第 2 张（对不起）：英文 sorry → I'm sorry/)
    assert.match(text, /插图没画成（位置留了虚线框）第 3 张（国家）：图没生成出来/)
    assert.match(text, /请核对第 1 张（你好）：好：注了 hǎo（还可读 hào）/)
    const rows = [...t.w.document.querySelectorAll('.bkr-print-table tbody tr')].map(tr => [...tr.children].map(td => td.textContent))
    assert.deepEqual(rows[1], ['2', '对不起', 'duìbuqǐ', '《等级标准》一级词表', "I'm sorry", '沿用'])
    assert.deepEqual(rows[2].slice(-1), ['没画成'])
    const images = [...t.w.document.querySelectorAll('[data-beike-print-panel] img.bkr-print-img')].map(img => img.getAttribute('src'))
    assert.deepEqual(images, ['1', '2', '3'].map(n => 'data:image/jpeg;base64,' + JOB2.id + '-' + n), '每页小图都是这一版 PDF 画的')
    await settle(() => t.click(t.button('第 1 版')))
    assert.match(t.panel(), /第 1 版 · 一页三张 · 1 页/)
    assert.doesNotMatch(t.panel(), /和上一版比/, '第 1 版没有上一版')
  } finally { t.cleanup() }
})

test('没做成的也说清楚；不是简单任务的会话什么都不显示、也不问服务器', { skip }, async () => {
  const server = { jobs: [{ id: '1790795280999', at: 1_000_300, ok: false, title: '国家', layout: '一页三张',
    error: 'PDF 做出来了，但核对没通过，所以没交：第 1 张的拼音「guójiā」没能从 PDF 里原样读回来' }] }
  const t = await setup(server)
  try {
    t.w.sessionStorage.setItem('beike-print-turn:s1', '1000000')
    await settle(() => t.root.render(t.view({ running: false }, 'beike-ppt')))
    assert.equal(t.w.document.querySelector('[data-beike-print-bar]'), null)
    assert.deepEqual(server.calls, [])
    await settle(() => t.root.render(t.view({ running: false })))
    assert.match(t.bar(), /^词卡没做成 ›/)
    await settle(() => t.click(t.button('词卡没做成')))
    assert.match(t.panel(), /核对没通过，所以没交：第 1 张的拼音「guójiā」没能从 PDF 里原样读回来/)
  } finally { t.cleanup() }
})

test('一轮开始时用服务器的钟记下起点；这一轮还没做词卡就一行都不出', { skip }, async () => {
  const server = { now: 2_000_000, jobs: [JOB1] }
  const t = await setup(server)
  try {
    await settle(() => t.root.render(t.view({ running: true })))
    assert.ok(server.calls.includes('/api/beike.print-status?since=99999999999999&session=s1'), '带着这个对话：服务器按它找是哪节课')
    assert.equal(t.w.sessionStorage.getItem('beike-print-turn:s1'), '1997000')
    assert.equal(t.w.document.querySelector('[data-beike-print-bar]'), null, '上一轮做的不算这一轮')
  } finally { t.cleanup() }
})

test('认读版、回忆版在小标签和抽屉里标出是哪一版', { skip }, async () => {
  const server = { jobs: [Object.assign({}, JOB1, { id: '1790795281000', at: 1_000_400, version: 3, card_version: '认读',
    pdf_abs: '/srv/state/tasks/demo/demo-lesson/素材/词卡_你好对不起国家_认读_一页三张_第3版.pdf' })] }
  const t = await setup(server)
  try {
    t.w.sessionStorage.setItem('beike-print-turn:s1', '1000000')
    await settle(() => t.root.render(t.view({ running: false })))
    assert.match(t.bar(), /^词卡（认读）第 3 版 · 3 张 · 核对通过 ›/)
    await settle(() => t.click(t.button('词卡（认读）')))
    assert.match(t.panel(), /第 3 版 · 认读版 · 一页三张 · 1 页/)
  } finally { t.cleanup() }
})
