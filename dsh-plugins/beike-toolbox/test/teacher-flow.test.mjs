// 模拟一位老师用小工具备“买水果”这节课（模拟真人体验的整套流程测试）。
// 在模拟的浏览器（jsdom）里真点按钮、真打字；背后接真的接口和真的 toolbox_cli.py（真出 PDF、真读回核对），
// 不连外网、不生图（这里的词都不配图）。
// 走一遍：新会话页看到小工具 → 本课词表（起名、贴对话找词、挑词、自己加词、改英文、确认读音）→ 做词卡（认读版）→
// 做练习（挖空）→ 让助理继续改（写进输入框）→ 改词以后列出受影响的成品 → 重做一版 → 对话进行中用“小工具”按钮打开。
// 需要 jsdom 和 React（借 dsh 源码的 node_modules）、排版组件和字体；缺了就跳过。
import assert from 'node:assert/strict'
import { existsSync, mkdtempSync, readdirSync, rmSync } from 'node:fs'
import { createRequire } from 'node:module'
import { tmpdir } from 'node:os'
import { dirname, join } from 'node:path'
import { spawnSync } from 'node:child_process'
import { test } from 'node:test'
import { fileURLToPath, pathToFileURL } from 'node:url'
import { handleToolbox, runCli } from '../lib/routes.js'

const here = dirname(fileURLToPath(import.meta.url))
const CLIENT = join(here, '../lib/client.js')
const LOCAL_FONTS = join(here, '../../../third_party/fonts')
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
    // 先搭好模拟浏览器再加载 React：React 加载时会看有没有浏览器，没有就不监听打字（input 事件），输入框就“打不进字”
    const boot = new JSDOM('<!doctype html><body></body>', { url: 'http://127.0.0.1:3090/' })
    globalThis.window = boot.window
    globalThis.document = boot.window.document
    React = req('react')
    createRoot = req('react-dom/client').createRoot
    act = React.act || req('react-dom/test-utils').act
    break
  } catch (_error) { JSDOM = null }
}
const fontsEnv = existsSync(LOCAL_FONTS) && !process.env.BEIKE_FONT_DIR ? { BEIKE_FONT_DIR: LOCAL_FONTS } : {}
const canPrint = spawnSync('python3', ['-c', 'import fpdf, pypdfium2'], { encoding: 'utf8' }).status === 0
const skip = !JSDOM ? '没有 jsdom 或 React' : !canPrint ? '没有排版组件（fpdf2、pypdfium2）' : false
const DIALOGUE = 'A：你好，苹果多少钱一斤？\nB：五块钱一斤。\nA：我要两斤苹果。'
const sleep = ms => new Promise(r => setTimeout(r, ms))

async function setup({ lessons = null } = {}) {
  const dir = mkdtempSync(join(tmpdir(), 'bkt-flow-'))
  const savedEnv = { ...process.env }
  Object.assign(process.env, { BEIKE_TASK_DIR: join(dir, 'task'), BEIKE_TASK_ROOT: join(dir, 'runtime'),
    BEIKE_OWNER_ID: 'demo', BEIKE_TASK_ID: 't1', ...fontsEnv })
  const dom = new JSDOM('<!doctype html><body><div id="root"></div></body>', { url: 'http://127.0.0.1:3090/', pretendToBeVisual: true })
  const w = dom.window
  const saved = {}
  const globals = {
    window: w, document: w.document, MutationObserver: w.MutationObserver, Element: w.Element,
    HTMLElement: w.HTMLElement, CustomEvent: w.CustomEvent, IS_REACT_ACT_ENVIRONMENT: true,
  }
  for (const k of Object.keys(globals).concat(['fetch'])) saved[k] = globalThis[k]
  Object.assign(globalThis, globals)
  const calls = []
  const delays = {}   // 某个动作故意慢一点（测“前一个慢、后一个先做完”）
  const late = {}     // 某个动作做完了、回复故意晚一点到：late.word_update = [800] 是第一次的回复晚 0.8 秒
  const handled = []  // 后台已经做完的动作（回复可能还没到网页）
  globalThis.fetch = async (url, init) => {   // 网页发的请求交给真的接口（真跑 toolbox_cli.py）
    const u = new URL(url)
    calls.push(u.pathname)
    if (u.pathname !== '/api/beike.toolbox') return new Response('{}', { status: 404 })
    const action = JSON.parse(init.body).action
    if (delays[action]) await sleep(delays[action])
    const res = await handleToolbox(new Request(u.href, { method: 'POST', body: init.body, headers: { 'content-type': 'application/json' } }),
      runCli, typeof lessons === 'function' ? lessons(dir) : lessons)
    handled.push(action)
    const hold = (late[action] || []).shift()
    if (hold) await sleep(hold)
    return res
  }
  const clipboard = []
  Object.defineProperty(w.navigator, 'clipboard', { value: { writeText: async (t) => { clipboard.push(t) } }, configurable: true })
  w.__BEIKE_TOOLBOX_TEST__ = {}
  let def
  w.__ModuleLoader__ = { load(d) { def = d } }
  await import(pathToFileURL(CLIENT).href + '?t=' + Date.now() + Math.random())
  const disposers = []
  const selected = []
  const plugin = def.factory(n => (n === 'react' ? React : {}))
  plugin.apply({
    effect: (fn) => { const d = fn(); if (typeof d === 'function') disposers.push(d) }, slots: { inject() {}, register() {} },
    remote: { agentPresets: { select: async (sessionId, id) => { selected.push([sessionId, id]); return { ok: true } } } },
  })
  const T = w.__BEIKE_TOOLBOX_TEST__
  const root = createRoot(w.document.getElementById('root'))
  const drafts = []
  const inputActions = { setDraft: (x) => drafts.push(x), submit: () => {} }
  const view = ({ blank = true, preset = 'beike-simple', sessionId = 's1' } = {}) => {
    const sessions = { byId: { [sessionId]: { blank, projectionValues: { agentPreset: preset } } } }
    const props = { sessionId, useSessions: sel => sel(sessions), inputActions }
    return React.createElement(React.Fragment, null,
      React.createElement(T.ToolboxHome, props), React.createElement(T.ToolboxEntry, props), React.createElement(T.ToolboxPanel))
  }
  const $ = sel => w.document.querySelector(sel)
  const $$ = sel => [...w.document.querySelectorAll(sel)]
  const text = sel => ($(sel) || {}).textContent || ''
  const button = (label, scope = w.document) => [...scope.querySelectorAll('button')].find(b => b.textContent.trim().startsWith(label))
  const tile = (name, scope = w.document) => [...scope.querySelectorAll('.bkt-tile')].find(b => b.querySelector('.bkt-name').textContent === name)
  const click = async (el) => {
    assert.ok(el, '要点的按钮不在页面上')
    await act(async () => { el.dispatchEvent(new w.MouseEvent('click', { bubbles: true })) })
  }
  const type = async (el, value) => {   // 像人打字一样改输入框（React 认的是原生 setter + input 事件）
    assert.ok(el, '要填的框不在页面上')
    const proto = el.tagName === 'TEXTAREA' ? w.HTMLTextAreaElement.prototype : w.HTMLInputElement.prototype
    await act(async () => {
      Object.getOwnPropertyDescriptor(proto, 'value').set.call(el, value)
      el.dispatchEvent(new w.Event('input', { bubbles: true }))
    })
  }
  const blur = async (el) => { await act(async () => { el.dispatchEvent(new w.FocusEvent('focusout', { bubbles: true })) }) }
  const waitFor = async (check, what, ms = 60000) => {   // 等后台做完（真出 PDF 要一两秒）
    const start = Date.now()
    while (Date.now() - start < ms) {
      await act(async () => { await sleep(80) })
      if (check()) return
    }
    assert.fail('等了 ' + ms / 1000 + ' 秒还没看到：' + what + '\n页面上是：' + text('[data-beike-toolbox-panel]').slice(0, 600))
  }
  const cleanup = () => {
    act(() => root.unmount())
    disposers.forEach(f => f())
    Object.assign(globalThis, saved)
    process.env = savedEnv
    rmSync(dir, { recursive: true, force: true })
  }
  return { w, T, root, view, delays, late, handled, $, $$, text, button, tile, click, type, blur, waitFor, drafts, clipboard, selected, calls, dir, cleanup }
}

test('一位老师用小工具备“买水果”：词表 → 认读版词卡 → 挖空练习 → 让助理接着改 → 改词后重做', { skip, timeout: 240000 }, async () => {
  const t = await setup()
  try {
    // 新会话页：输入框上方一块小工具格子；对话里的“小工具”按钮这时不出
    await act(async () => { t.root.render(t.view()) })
    assert.deepEqual(t.$$('[data-beike-toolbox] .bkt-name').map(e => e.textContent), ['本课词表', '查等级', '加拼音', '做练习', '做词卡', '做字帖', '中文 UNO', '部首卡'])
    assert.equal(t.$('[data-beike-toolbox-entry]'), null)

    // ① 本课词表：起名
    await t.click(t.tile('本课词表', t.$('[data-beike-toolbox]')))
    await t.waitFor(() => t.$('[data-beike-toolbox-panel="words"] [aria-label="这节课的名字"]'), '词表页打开')
    await t.type(t.$('[aria-label="这节课的名字"]'), '买水果')
    await t.click(t.button('保存'))
    await t.waitFor(() => t.text('.bkt-lesson') === '这节课：买水果', '抽屉顶上显示这节课的名字')

    // 贴对话找词，挑“苹果”“斤”加进词表
    await t.type(t.$('[aria-label="课文或对话"]'), DIALOGUE)
    await t.click(t.button('找出词语'))
    await t.waitFor(() => t.$$('.bkt-chip').length > 5, '找出的词')
    const chips = t.$$('.bkt-chip').map(c => c.textContent)
    assert.ok(chips.some(c => c.startsWith('苹果píng guǒ 三级')), '找出的词上直接看得到拼音和等级：' + chips.join(' | '))
    await t.click(t.$$('.bkt-chip').find(c => c.textContent.startsWith('苹果')))
    await t.click(t.$$('.bkt-chip').find(c => c.textContent.startsWith('斤')))
    await t.click(t.button('加进词表（2 个）'))
    await t.waitFor(() => t.$$('.bkt-table tbody tr').length === 2, '词表里有两个词')
    assert.match(t.text('.bkt-ok'), /加进词表了：苹果、斤/)
    assert.ok(t.$$('.bkt-chip').find(c => c.textContent.startsWith('苹果')).disabled, '加过的词在找词结果里标成已在词表')

    // 自己加“多少钱”：表里没有整词，逐词拼，提醒核对
    await t.type(t.$('[aria-label="要加的词"]'), '多少钱')
    await t.click(t.button('加进词表', t.$('[aria-label="要加的词"]').parentElement))
    await t.waitFor(() => t.$$('.bkt-table tbody tr').length === 3, '词表里有三个词')
    const row = t.$('tr[data-word="w3"]')
    assert.equal(row.querySelector('.bkt-py').value, 'duō shao qián', '一个音节一个空格')
    assert.match(row.textContent, /按《等级标准》词表逐词拼的/)
    assert.match(row.textContent, /一个词一个词按词表注的，请核对/)

    // 给苹果写英文（改完离开输入框就存），点“确认”多少钱的读音
    await t.type(t.$('[aria-label="苹果的英文"]'), 'apple')
    await t.blur(t.$('[aria-label="苹果的英文"]'))
    await t.type(t.$('[aria-label="斤的英文"]'), 'jin')
    await t.blur(t.$('[aria-label="斤的英文"]'))
    await t.click(t.button('确认', t.$('tr[data-word="w3"]')))
    await t.waitFor(() => /老师确认过/.test(t.text('tr[data-word="w3"]')), '多少钱的读音标成确认过')
    await t.waitFor(() => t.$('[aria-label="苹果的英文"]').value === 'apple' && t.$('[aria-label="斤的英文"]').value === 'jin', '英文存好')

    // ② 做词卡：认读版、不配图
    await t.click(t.button('‹ 小工具'))
    await t.click(t.tile('做词卡', t.$('[data-beike-toolbox-panel]')))
    await t.waitFor(() => t.button('做词卡（3 张）'), '做词卡页')
    await t.click(t.button('认读版（藏拼音）'))
    await t.click(t.button('不配图'))
    await t.click(t.button('做词卡（3 张）'))
    await t.waitFor(() => t.$('[data-beike-toolbox-result="cards"]'), '词卡做好了')
    const cards = t.text('[data-beike-toolbox-result="cards"]')
    assert.match(cards, /程序核对通过：3 张卡的汉字、英文都从 PDF 里原样读回来了，拼音确实没印出来/)
    assert.ok(t.$('[data-beike-toolbox-result="cards"] img.bkt-page').src.startsWith('data:image/jpeg;base64,'), '第一页的小图')
    const cardLink = t.$('[data-beike-toolbox-result="cards"] a.bkt-dl')
    assert.match(decodeURIComponent(cardLink.href), /api\/file\?path=.*素材\/词卡_买水果_认读_一页三张_第1版\.pdf$/)

    // ③ 做练习：挖空（材料自动用刚才贴的对话，目标词默认是材料里有的词表词）
    await t.click(t.button('‹ 小工具'))
    await t.click(t.tile('做练习', t.$('[data-beike-toolbox-panel]')))
    await t.waitFor(() => t.$('[aria-label="练习材料"]') && t.$('[aria-label="练习材料"]').value.includes('苹果'), '材料带出来了')
    assert.deepEqual(t.$$('.bkt-chip.on').map(c => c.textContent), ['苹果', '斤', '多少钱'])
    await t.click(t.button('出题'))
    await t.waitFor(() => t.$('[data-beike-toolbox-result="exercise"]'), '练习做好了')
    const ex = t.text('[data-beike-toolbox-result="exercise"]')
    assert.match(ex, /学生版里 3 个空都挖开了、答案没印出来，教师版答案都在/)
    assert.equal(t.$$('[data-beike-toolbox-result="exercise"] img.bkt-page').length, 2, '学生版、教师版各一张小图')
    const links = t.$$('[data-beike-toolbox-result="exercise"] a.bkt-dl').map(a => decodeURIComponent(a.href))
    assert.match(links[0], /练习_买水果_挖空_学生版_第1版\.pdf$/)
    assert.match(links[1], /练习_买水果_挖空_教师版_第1版\.pdf$/)
    const files = readdirSync(join(t.dir, 'task', '素材')).sort()
    assert.deepEqual(files, ['练习_买水果_挖空_学生版_第1版.pdf', '练习_买水果_挖空_教师版_第1版.pdf', '词卡_买水果_认读_一页三张_第1版.pdf'])

    // 换一种顺序：出第 2 版
    await t.click(t.button('换一种顺序'))
    await t.waitFor(() => /第 2 版/.test(t.text('[data-beike-toolbox-result="exercise"]')) || t.$$('[data-beike-toolbox-result="exercise"] a.bkt-dl')
      .some(a => decodeURIComponent(a.href).includes('第2版')), '第 2 版')

    // ④ 让助理继续改：开头写进输入框，抽屉收起
    await t.click(t.button('让助理继续改', t.$('[data-beike-toolbox-result="exercise"]')))
    await t.waitFor(() => t.drafts.length === 1, '输入框里写好了开头')
    assert.equal(t.drafts[0], '接着改练习「买水果（挖空）」第 2 版：')
    assert.equal(t.$('[data-beike-toolbox-panel]'), null, '抽屉收起')

    // ⑤ 改了“斤”的英文：用到英文的词卡受影响，只用汉字的挖空练习不受影响；重做一版
    await t.click(t.tile('本课词表', t.$('[data-beike-toolbox]')))
    await t.waitFor(() => t.$('[aria-label="斤的英文"]'), '词表页')
    await t.type(t.$('[aria-label="斤的英文"]'), 'jin (half a kilo)')
    await t.blur(t.$('[aria-label="斤的英文"]'))
    await t.waitFor(() => /这些成品用的还是改之前的词/.test(t.text('[data-beike-toolbox-panel]')), '受影响的成品')
    const stale = t.$$('.bkt-warn li').map(li => li.textContent)
    assert.equal(stale.length, 1, stale.join(' | '))
    assert.match(stale[0], /^买水果（认读版） · 第 1 版：斤英文改了/)
    await t.click(t.button('重做一版'))
    await t.waitFor(() => /重做好了：词卡_买水果_认读_一页三张_第2版\.pdf（旧版留着）/.test(t.text('.bkt-ok')), '重做好了')
    assert.equal(t.$$('.bkt-warn li').length, 0, '不再受影响')

    // ⑥ 对话已经开始：首页格子不出，输入框里有“小工具”按钮
    await act(async () => { t.root.render(t.view({ blank: false })) })
    assert.equal(t.$('[data-beike-toolbox]'), null)
    await t.click(t.$('[data-beike-toolbox-entry]'))
    await t.waitFor(() => t.$('[data-beike-toolbox-panel="home"]'), '小工具抽屉')
    assert.match(t.text('[data-beike-toolbox-panel]'), /这节课做好的/)
  } finally { t.cleanup() }
})

test('不是“简单任务”的对话：还没开始的先切到简单任务再写；已经开始的复制那句话并说明', { skip, timeout: 120000 }, async () => {
  const t = await setup()
  try {
    await act(async () => { t.root.render(t.view({ blank: true, preset: 'beike-lesson' })) })
    await t.click(t.tile('加拼音', t.$('[data-beike-toolbox]')))
    await t.type(t.$('[aria-label="要注音的句子"]'), '你好，苹果多少钱？')
    await t.click(t.button('加拼音', t.$('[data-beike-toolbox-panel]')))
    await t.waitFor(() => /Nǐ hǎo, píng guǒ duō shao qián\?/.test(t.text('[data-beike-toolbox-panel]')), '注好的拼音')
    assert.match(t.text('[data-beike-toolbox-panel]'), /请核对好：注了 hǎo（还可读 hào）/)
    // 做一份练习，再让助理继续改：这个空会话是“教案”模式，先切到“简单任务”
    await t.click(t.button('‹ 小工具'))
    await t.click(t.tile('做练习', t.$('[data-beike-toolbox-panel]')))
    await t.click(t.button('排序'))
    await t.type(t.$('[aria-label="练习材料"]'), DIALOGUE)
    await t.click(t.button('出题'))
    await t.waitFor(() => t.$('[data-beike-toolbox-result="exercise"]'), '对话排序做好了')
    assert.match(t.text('[data-beike-toolbox-result="exercise"]'), /学生版里每句话都在、顺序打乱了/)
    await t.click(t.button('让助理继续改'))
    await t.waitFor(() => t.drafts.length === 1, '写进输入框')
    assert.deepEqual(t.selected, [['s1', 'beike-simple']], '先把空会话切到简单任务')
    // 已经开始的“教案”对话：不能换模式，复制那句话并说明
    await act(async () => { t.root.render(t.view({ blank: false, preset: 'beike-lesson' })) })
    await t.click(t.$('[data-beike-toolbox-entry]'))
    await t.click(t.tile('做练习', t.$('[data-beike-toolbox-panel]')))
    await t.click(t.button('排序'))
    await t.type(t.$('[aria-label="练习材料"]'), DIALOGUE)
    await t.click(t.button('出题'))
    await t.waitFor(() => t.$('[data-beike-toolbox-result="exercise"]'), '又做好一份')
    await t.click(t.button('让助理继续改'))
    await t.waitFor(() => /这个对话不是“简单任务”/.test(t.text('[data-beike-toolbox-result="exercise"]')), '说明')
    assert.equal(t.clipboard.length, 1)
    assert.equal(t.clipboard[0], '接着改练习「对话排序练习」第 2 版：', '没填标题：标题里已经有题型，不再括号重复')
    assert.equal(t.drafts.length, 1, '没往这个对话里写')
  } finally { t.cleanup() }
})

test('出错说人话：词表空着做不了词卡；材料里没有目标词挖不了空', { skip, timeout: 120000 }, async () => {
  const t = await setup()
  try {
    await act(async () => { t.root.render(t.view()) })
    await t.click(t.tile('做词卡', t.$('[data-beike-toolbox]')))
    await t.waitFor(() => /词表还是空的/.test(t.text('[data-beike-toolbox-panel]')), '空词表提示')
    await t.click(t.button('去本课词表'))
    await t.waitFor(() => t.$('[aria-label="要加的词"]'), '词表页')
    await t.type(t.$('[aria-label="要加的词"]'), '葡萄')
    await t.click(t.button('加进词表', t.$('[aria-label="要加的词"]').parentElement))
    await t.waitFor(() => t.$$('.bkt-table tbody tr').length === 1, '加了葡萄')
    await t.click(t.button('‹ 小工具'))
    await t.click(t.tile('做练习', t.$('[data-beike-toolbox-panel]')))
    await t.type(t.$('[aria-label="练习材料"]'), DIALOGUE)
    await t.click(t.$$('.bkt-chip').find(c => c.textContent.startsWith('葡萄')))
    await t.click(t.button('出题'))
    await t.waitFor(() => t.$('.bkt-err'), '出错说明')
    assert.match(t.text('.bkt-err'), /材料里一个目标词都没找到，挖不了空/)
  } finally { t.cleanup() }
})

test('前一个操作慢、后一个先做完：只显示后一个的结果；小图点一下看大图；词卡交给助理时用标题和版本说', { skip, timeout: 120000 }, async () => {
  const t = await setup()
  try {
    await act(async () => { t.root.render(t.view()) })
    await t.click(t.tile('本课词表', t.$('[data-beike-toolbox]')))
    await t.waitFor(() => t.$('[aria-label="这节课的名字"]'), '词表页')
    t.delays.title = 1500
    await t.type(t.$('[aria-label="这节课的名字"]'), '买水果')
    await t.click(t.button('保存'))                     // 慢的
    await t.type(t.$('[aria-label="要加的词"]'), '苹果')
    await t.click(t.button('加进词表', t.$('[aria-label="要加的词"]').parentElement))   // 快的，先做完
    await t.waitFor(() => t.$$('.bkt-table tbody tr').length === 1, '加了苹果')
    await act(async () => { await sleep(1800) })       // 等慢的那个也做完
    assert.doesNotMatch(t.text('.bkt-status'), /名字存好了/, '前一个慢的提示不盖掉后一个')
    assert.equal(t.text('.bkt-lesson'), '这节课：买水果', '慢的那个照样存好了')
    // 做一份讲解版词卡：小图点一下看大图；交给助理那句话用标题和版本
    await t.click(t.button('‹ 小工具'))
    await t.click(t.tile('做词卡', t.$('[data-beike-toolbox-panel]')))
    await t.click(t.button('不配图'))
    await t.click(t.button('做词卡（1 张）'))
    await t.waitFor(() => t.$('[data-beike-toolbox-result="cards"]'), '词卡做好了')
    await t.click(t.$('.bkt-shot'))
    assert.ok(t.$('.bkt-zoom img'), '大图')
    await t.click(t.$('.bkt-zoom'))
    assert.equal(t.$('.bkt-zoom'), null, '点一下收起')
    await t.click(t.button('让助理继续改', t.$('[data-beike-toolbox-result="cards"]')))
    await t.waitFor(() => t.drafts.length === 1, '写进输入框')
    assert.equal(t.drafts[0], '接着改词卡「买水果（讲解版）」第 1 版：')
  } finally { t.cleanup() }
})

test('接连写两个词的英文、回复先后颠倒：网页上两个都还在', { skip, timeout: 120000 }, async () => {
  const t = await setup()
  try {
    await act(async () => { t.root.render(t.view()) })
    await t.click(t.tile('本课词表', t.$('[data-beike-toolbox]')))
    await t.waitFor(() => t.$('[aria-label="要加的词"]'), '词表页')
    for (const word of ['苹果', '斤']) {
      await t.type(t.$('[aria-label="要加的词"]'), word)
      await t.click(t.button('加进词表', t.$('[aria-label="要加的词"]').parentElement))
      await t.waitFor(() => t.$(`[aria-label="${word}的英文"]`), '加了' + word)
    }
    t.late.word_update = [900]   // 苹果那次先存好，回复却最后才到（那时还没有斤的英文）
    await t.type(t.$('[aria-label="苹果的英文"]'), 'apple')
    await t.blur(t.$('[aria-label="苹果的英文"]'))
    await t.waitFor(() => t.handled.includes('word_update'), '苹果的英文已经存进去（回复还压着）')
    await t.type(t.$('[aria-label="斤的英文"]'), 'jin')
    await t.blur(t.$('[aria-label="斤的英文"]'))
    await t.waitFor(() => t.handled.filter(a => a === 'word_update').length === 2, '斤的英文也存进去了')
    await act(async () => { await sleep(150) })    // 斤那次的回复先到、先画出来（跟真浏览器一样一个一个画）
    await act(async () => { await sleep(1500) })   // 苹果那次的旧回复后到
    assert.equal(t.$('[aria-label="苹果的英文"]').value, 'apple')
    assert.equal(t.$('[aria-label="斤的英文"]').value, 'jin', '晚到的旧回复没把刚写的英文盖掉')
  } finally { t.cleanup() }
})

test('做字帖：从词表勾词拆成字、看《等级标准》手写要求，选田字格做出来，交给助理时用标题和版本说', { skip, timeout: 120000 }, async () => {
  const t = await setup()
  try {
    await act(async () => { t.root.render(t.view()) })
    await t.click(t.tile('本课词表', t.$('[data-beike-toolbox]')))
    await t.waitFor(() => t.$('[aria-label="这节课的名字"]'), '词表页')
    await t.type(t.$('[aria-label="这节课的名字"]'), '买水果')
    await t.click(t.button('保存'))
    for (const word of ['苹果', '香蕉', '便宜']) {
      await t.type(t.$('[aria-label="要加的词"]'), word)
      await t.click(t.button('加进词表', t.$('[aria-label="要加的词"]').parentElement))
      await t.waitFor(() => t.$(`[aria-label="${word}的英文"]`), '加了' + word)
    }
    await t.click(t.button('‹ 小工具'))
    await t.click(t.tile('做字帖', t.$('[data-beike-toolbox-panel]')))
    await t.waitFor(() => /要写的字（6 个/.test(t.text('[data-beike-toolbox-panel]')), '拆成 6 个字')
    const chips = t.text('[data-beike-toolbox-panel]')
    assert.match(chips, /便pián · 中等手写/, '便宜的“便”读 pián，标出手写要求')
    assert.match(chips, /蕉jiāo · 手写表里没有/)
    await t.click(t.button('蕉', t.$$('.bkt-chips')[1]))   // 香蕉只练“香”：点一下“蕉”，这次不写
    await t.waitFor(() => /要写的字（5 个/.test(t.text('[data-beike-toolbox-panel]')), '剩 5 个字')
    assert.match(t.text('[data-beike-toolbox-panel]'), /蕉不写/)
    await t.click(t.button('香蕉', t.$('.bkt-chips')))   // 再把整个香蕉去掉
    await t.waitFor(() => /要写的字（4 个/.test(t.text('[data-beike-toolbox-panel]')), '剩 4 个字')
    await t.click(t.button('田字格'))
    await t.click(t.button('大（20 毫米）'))
    assert.match(t.text('[data-beike-toolbox-panel]'), /一行 8 格：示范 1 格 → 描红 3 格 → 写到一半 2 格（按笔顺给前几笔，学生接着写完）→ 自己写 2 格/)
    await t.click(t.button('做字帖（4 个字）'))
    await t.waitFor(() => t.$('[data-beike-toolbox-result="copybook"]'), '字帖做好了')
    const result = t.text('[data-beike-toolbox-result="copybook"]')
    assert.match(result, /程序核对通过：4 个字一字一行/)
    assert.match(result, /下载 字帖_买水果_田字格_第1版\.pdf/)
    await t.click(t.button('让助理继续改', t.$('[data-beike-toolbox-result="copybook"]')))
    await t.waitFor(() => t.drafts.length === 1, '写进输入框')
    assert.equal(t.drafts[0], '接着改字帖「买水果」第 1 版：')
  } finally { t.cleanup() }
})

test('中文 UNO：选词、牌面选英文时没写英文的词说清楚、去掉一种功能牌，算好张数做出来', { skip, timeout: 120000 }, async () => {
  const t = await setup()
  try {
    await act(async () => { t.root.render(t.view()) })
    await t.click(t.tile('本课词表', t.$('[data-beike-toolbox]')))
    await t.waitFor(() => t.$('[aria-label="这节课的名字"]'), '词表页')
    await t.type(t.$('[aria-label="这节课的名字"]'), '买水果')
    await t.click(t.button('保存'))
    for (const word of ['苹果', '香蕉', '贵', '便宜']) {
      await t.type(t.$('[aria-label="要加的词"]'), word)
      await t.click(t.button('加进词表', t.$('[aria-label="要加的词"]').parentElement))
      await t.waitFor(() => t.$(`[aria-label="${word}的英文"]`), '加了' + word)
    }
    await t.type(t.$('[aria-label="苹果的英文"]'), 'apple')
    await t.blur(t.$('[aria-label="苹果的英文"]'))
    await t.waitFor(() => /英文改了|存好|^$/.test(t.text('.bkt-status')) && !t.$('.bkt-busy'), '英文存好')
    await t.click(t.button('‹ 小工具'))
    await t.click(t.tile('中文 UNO', t.$('[data-beike-toolbox-panel]')))
    await t.waitFor(() => /4 个词 × 4 色 = 16 张，功能牌 12 张，万能 4 张，共 32 张/.test(t.text('[data-beike-toolbox-panel]')), '算好张数')
    await t.click(t.button('英文'))
    assert.match(t.text('.bkt-err'), /这几个词还没写英文：香蕉、贵、便宜/)
    assert.ok(t.button('做 UNO 牌').disabled, '没写英文就做不了英文牌面')
    await t.click(t.button('汉字＋拼音'))
    await t.click(t.button('+2', t.$$('.bkt-chips')[1]))   // 不要 +2
    await t.waitFor(() => /功能牌 8 张，万能 4 张，共 28 张/.test(t.text('[data-beike-toolbox-panel]')), '去掉 +2 以后')
    await t.click(t.button('做 UNO 牌（28 张）'))
    await t.waitFor(() => t.$('[data-beike-toolbox-result="uno"]'), 'UNO 做好了')
    const result = t.text('[data-beike-toolbox-result="uno"]')
    assert.match(result, /程序核对通过：29 张牌上的字都从 PDF 里原样读回来了/)
    assert.match(result, /下载 中文UNO_买水果_第1版\.pdf/)
    await t.click(t.button('让助理继续改', t.$('[data-beike-toolbox-result="uno"]')))
    await t.waitFor(() => t.drafts.length === 1, '写进输入框')
    assert.equal(t.drafts[0], '接着改中文 UNO「买水果」第 1 版：')
  } finally { t.cleanup() }
})

test('部首卡：从词表勾词拆成字、独体字标出来、打几个字一起做，交给助理时用标题和版本说', { skip, timeout: 120000 }, async () => {
  const t = await setup()
  try {
    await act(async () => { t.root.render(t.view()) })
    await t.click(t.tile('本课词表', t.$('[data-beike-toolbox]')))
    await t.waitFor(() => t.$('[aria-label="这节课的名字"]'), '词表页')
    await t.type(t.$('[aria-label="这节课的名字"]'), '买水果')
    await t.click(t.button('保存'))
    await t.type(t.$('[aria-label="要加的词"]'), '便宜')
    await t.click(t.button('加进词表', t.$('[aria-label="要加的词"]').parentElement))
    await t.waitFor(() => t.$('[aria-label="便宜的英文"]'), '加了便宜')
    await t.click(t.button('‹ 小工具'))
    await t.click(t.tile('部首卡', t.$('[data-beike-toolbox-panel]')))
    await t.waitFor(() => t.$('[aria-label="部首卡要写的字"]'), '部首卡页')
    await t.type(t.$('[aria-label="部首卡要写的字"]'), '人口')
    await t.waitFor(() => /要做的字（4 个/.test(t.text('[data-beike-toolbox-panel]')), '便 宜 人 口')
    const text = t.text('[data-beike-toolbox-panel]')
    assert.match(text, /便pián · 部首标颜色/)
    assert.match(text, /人rén · 独体字，不拆/)
    assert.match(text, /2 个独体字只画大字、不拆/)
    await t.click(t.button('做部首卡（4 张）'))
    await t.waitFor(() => t.$('[data-beike-toolbox-result="radical"]'), '部首卡做好了')
    const result = t.text('[data-beike-toolbox-result="radical"]')
    assert.match(result, /程序核对通过：4 张卡的部首颜色、拆开的两格都画对了/)
    assert.match(result, /独体字不拆：人、口/)
    await t.click(t.button('让助理继续改', t.$('[data-beike-toolbox-result="radical"]')))
    await t.waitFor(() => t.drafts.length === 1, '写进输入框')
    assert.equal(t.drafts[0], '接着改部首卡「买水果」第 1 版：')
  } finally { t.cleanup() }
})


test('两节课（每课一个课程包）：换到另一节课的对话，抽屉里换成那节课的词表；上一节课来晚的回复不认', { skip, timeout: 120000 }, async () => {
  const titles = { 'lesson-a': '买水果', 'lesson-b': '问路' }
  const t = await setup({
    lessons: dir => ({   // 和服务器一样：按对话找课，课名以“我的备课”里的为准，小工具改名“我的备课”跟着改
      find: id => ({ s1: 'lesson-a', s2: 'lesson-b' })[id] ? { id: ({ s1: 'lesson-a', s2: 'lesson-b' })[id],
        folder: join(dir, ({ s1: 'lesson-a', s2: 'lesson-b' })[id]), title: titles[({ s1: 'lesson-a', s2: 'lesson-b' })[id]] } : null,
      rename: async (lesson, title) => { titles[lesson.id] = title; return { ...lesson, title } },
    }),
  })
  try {
    await act(async () => { t.root.render(t.view({ sessionId: 's1' })) })
    await t.click(t.tile('本课词表', t.$('[data-beike-toolbox]')))
    await t.waitFor(() => t.text('.bkt-lesson') === '这节课：买水果', '抽屉顶上是这个对话所在的课')
    await t.type(t.$('[aria-label="要加的词"]'), '苹果')
    await t.click(t.button('加进词表', t.$('[aria-label="要加的词"]').parentElement))
    await t.waitFor(() => t.$$('.bkt-table tbody tr').length === 1, '买水果的词表里有苹果')

    // 换到“问路”那节课的对话：抽屉里是问路的词表（空的）
    await act(async () => { t.root.render(t.view({ sessionId: 's2' })) })
    await t.waitFor(() => t.text('.bkt-lesson') === '这节课：问路', '换成问路这节课')
    assert.equal(t.$$('.bkt-table tbody tr').length, 0, '问路的词表里没有苹果')
    await t.type(t.$('[aria-label="要加的词"]'), '左边')
    await t.click(t.button('加进词表', t.$('[aria-label="要加的词"]').parentElement))
    await t.waitFor(() => t.$$('.bkt-table tbody tr').length === 1, '问路的词表里有左边')
    assert.equal(t.$('.bkt-table tbody tr .bkt-hz').textContent, '左边')

    // 在问路里改课名：抽屉顶上、课包里都跟着改
    await t.type(t.$('[aria-label="这节课的名字"]'), '第 4 课 问路')
    await t.click(t.button('保存'))
    await t.waitFor(() => t.text('.bkt-lesson') === '这节课：第 4 课 问路', '改了名')
    assert.equal(titles['lesson-b'], '第 4 课 问路', '“我的备课”里的名字跟着改')

    // 回到买水果加“香蕉”，服务器那头慢；没等做完就换到问路——买水果的词表做完才回来，比问路的还新，也不能盖掉问路的
    await act(async () => { t.root.render(t.view({ sessionId: 's1' })) })
    await t.waitFor(() => t.text('.bkt-lesson') === '这节课：买水果' && t.$$('.bkt-table tbody tr').length === 1, '回到买水果')
    t.delays.words_add = 1500
    await t.type(t.$('[aria-label="要加的词"]'), '香蕉')
    await t.click(t.button('加进词表', t.$('[aria-label="要加的词"]').parentElement))
    await act(async () => { t.root.render(t.view({ sessionId: 's2' })) })
    await t.waitFor(() => t.text('.bkt-lesson') === '这节课：第 4 课 问路', '又换到问路')
    await t.waitFor(() => t.handled.filter(a => a === 'words_add').length === 3, '香蕉在后台加好了')
    await act(async () => { await sleep(500) })
    t.delays.words_add = 0
    assert.equal(t.text('.bkt-lesson'), '这节课：第 4 课 问路', '晚到的买水果回复没盖掉')
    assert.deepEqual(t.$$('.bkt-table tbody tr .bkt-hz').map(e => e.textContent), ['左边'])
    await act(async () => { t.root.render(t.view({ sessionId: 's1' })) })
    await t.waitFor(() => t.$$('.bkt-table tbody tr').length === 2, '买水果里苹果、香蕉都在')
  } finally {
    t.cleanup()
  }
})

test('直接改题目：改一道题按改好的重排；换一种顺序照着改好的来；写错了说哪一行', { skip, timeout: 120000 }, async () => {
  const t = await setup()
  try {
    await act(async () => { t.root.render(t.view()) })
    await t.click(t.tile('本课词表', t.$('[data-beike-toolbox]')))
    await t.waitFor(() => t.$('[aria-label="要加的词"]'), '词表页')
    for (const word of ['苹果', '多少钱']) {
      await t.type(t.$('[aria-label="要加的词"]'), word)
      await t.click(t.button('加进词表', t.$('[aria-label="要加的词"]').parentElement))
      await t.waitFor(() => t.$$('.bkt-table tbody tr').some(r => r.textContent.includes(word)), '加了' + word)
    }
    await t.click(t.button('‹ 小工具'))
    await t.click(t.tile('做练习', t.$('[data-beike-toolbox-panel]')))
    await t.waitFor(() => t.$('[aria-label="练习材料"]'), '做练习页')
    await t.type(t.$('[aria-label="练习材料"]'), DIALOGUE)
    await t.type(t.$('[aria-label="练习标题"]'), '买水果')
    await t.click(t.button('出题'))
    await t.waitFor(() => t.$('[data-beike-toolbox-result="exercise"]'), '练习做好了')

    // 点“改题目”：一行一题，要挖的词带着【】
    await t.click(t.button('改题目'))
    const box = t.$('[aria-label="改题目"]')
    assert.equal(box.value, 'A：你好，苹果【多少钱】一斤？\nB：五块钱一斤。\nA：我要两斤【苹果】。')
    assert.match(t.text('[data-beike-edit="exercise"]'), /要挖的词用【】括起来/)
    // 写错了：说哪一行、怎么改；旧的那一版不动
    await t.type(box, 'A：你好，【苹果多少钱一斤？')
    await t.click(t.button('按改好的重排'))
    await t.waitFor(() => /第 1 行的【】没配对/.test(t.text('[data-beike-edit="exercise"]')), '说哪一行没配对')
    assert.ok(t.$$('[data-beike-toolbox-result="exercise"] a.bkt-dl').every(a => decodeURIComponent(a.href).includes('第1版')), '旧的那一版不动')
    // 改好：第一句只挖“苹果”，第二句挖“五块钱”
    await t.type(t.$('[aria-label="改题目"]'), 'A：你好，【苹果】多少钱一斤？\nB：【五块钱】一斤。\nA：我要两斤苹果。')
    await t.click(t.button('按改好的重排'))
    await t.waitFor(() => t.$$('[data-beike-toolbox-result="exercise"] a.bkt-dl').some(a => decodeURIComponent(a.href).includes('学生版_第2版')), '第 2 版')
    assert.equal(t.$('[data-beike-edit="exercise"]'), null, '改好了收起来')
    assert.match(t.text('[data-beike-toolbox-panel]'), /按改好的题目重排成第 2 版（旧版留着）/)
    await t.click(t.button('改题目'))
    assert.equal(t.$('[aria-label="改题目"]').value, 'A：你好，【苹果】多少钱一斤？\nB：【五块钱】一斤。\nA：我要两斤苹果。', '下次打开是改好的样子')
    await t.click(t.button('不改了'))
    // 换一种顺序：照着改好的题目来
    await t.click(t.button('换一种顺序'))
    await t.waitFor(() => t.$$('[data-beike-toolbox-result="exercise"] a.bkt-dl').some(a => decodeURIComponent(a.href).includes('学生版_第3版')), '第 3 版')
    await t.click(t.button('改题目'))
    assert.equal(t.$('[aria-label="改题目"]').value, 'A：你好，【苹果】多少钱一斤？\nB：【五块钱】一斤。\nA：我要两斤苹果。', '没按材料重新出')
  } finally { t.cleanup() }
})

test('改卡片上的字：改的是本课词表里的词，存好按原来的做法重排一版', { skip, timeout: 120000 }, async () => {
  const t = await setup()
  try {
    await act(async () => { t.root.render(t.view()) })
    await t.click(t.tile('本课词表', t.$('[data-beike-toolbox]')))
    await t.waitFor(() => t.$('[aria-label="要加的词"]'), '词表页')
    for (const word of ['苹果', '香蕉']) {
      await t.type(t.$('[aria-label="要加的词"]'), word)
      await t.click(t.button('加进词表', t.$('[aria-label="要加的词"]').parentElement))
      await t.waitFor(() => t.$$('.bkt-table tbody tr').some(r => r.textContent.includes(word)), '加了' + word)
    }
    await t.type(t.$('[aria-label="苹果的英文"]'), 'apple')
    await t.blur(t.$('[aria-label="苹果的英文"]'))
    await t.waitFor(() => t.$('[aria-label="苹果的英文"]').value === 'apple', '英文存好')
    await t.click(t.button('‹ 小工具'))
    await t.click(t.tile('做词卡', t.$('[data-beike-toolbox-panel]')))
    await t.waitFor(() => t.button('做词卡（2 张）'), '做词卡页')
    await t.click(t.button('不配图'))
    await t.type(t.$('[aria-label="词卡标题"]'), '水果')
    await t.click(t.button('做词卡（2 张）'))
    await t.waitFor(() => t.$('[data-beike-toolbox-result="cards"]'), '词卡做好了')

    await t.click(t.button('改卡片上的字'))
    assert.match(t.text('[data-beike-edit="cards"]'), /改的是本课词表里的这几个词/)
    assert.equal(t.$('[aria-label="第 1 张的英文"]').value, 'apple')
    await t.type(t.$('[aria-label="第 1 张的英文"]'), 'an apple')
    await t.type(t.$('[aria-label="第 2 张的英文"]'), 'banana')
    await t.click(t.button('存好并重排'))
    await t.waitFor(() => /改了 2 个词，重排成第 2 版（旧版留着）/.test(t.text('[data-beike-toolbox-panel]')), '重排好了')
    assert.match(decodeURIComponent(t.$('[data-beike-toolbox-result="cards"] a.bkt-dl').href), /词卡_水果_一页三张_第2版\.pdf$/)
    // 词表里也改了
    await t.click(t.button('‹ 小工具'))
    await t.click(t.tile('本课词表', t.$('[data-beike-toolbox-panel]')))
    await t.waitFor(() => t.$('[aria-label="苹果的英文"]') && t.$('[aria-label="苹果的英文"]').value === 'an apple', '词表跟着改了')
    assert.equal(t.$('[aria-label="香蕉的英文"]').value, 'banana')
    assert.doesNotMatch(t.text('[data-beike-toolbox-panel]'), /这些成品用的还是改之前的词/, '新的一版用的就是改好的词')
  } finally { t.cleanup() }
})
