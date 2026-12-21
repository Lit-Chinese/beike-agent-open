// 打字不出乱码：插件要是把页面上任何变化（包括在输入框里打字）都当成回答变了，
// 每 0.6 秒重扫一遍、重画书名标记，就会打断输入法拼字。这里模拟一个对话页，数插件扫页面、重画标记的次数：
// 输入框里打字不许扫；输入法拼字时不许重画；标记没变不许重画；回答里新出现的书名要补标上。
// 需要 jsdom（借 dsh 源码的 node_modules）；找不到就跳过。
import assert from 'node:assert/strict'
import { existsSync } from 'node:fs'
import { createRequire } from 'node:module'
import { dirname, join } from 'node:path'
import { test } from 'node:test'
import { fileURLToPath, pathToFileURL } from 'node:url'

const here = dirname(fileURLToPath(import.meta.url))
const CLIENT = join(here, '../lib/client.js')
const candidates = [process.env.BEIKE_DSH_REPO, join(here, '../../../.local/dsh'), '/opt/dsh']
  .filter(Boolean).map(root => join(root, 'package.json')).filter(existsSync)
let JSDOM = null
for (const pkg of candidates) {
  try { JSDOM = createRequire(pkg)('jsdom').JSDOM; break } catch (_error) { /* 这一处没有 jsdom，换下一处 */ }
}

test('打字时插件不动页面，回答里的新书名照样标上', { skip: JSDOM ? false : '没有 jsdom' }, async () => {
  const dom = new JSDOM(`<!doctype html><body><div data-slot="main.conversation">
    <div data-chat-flow-kind="assistant-step"><div><p id="ans">见《综合课教学方法与技巧》第 45 页。</p></div></div>
    <div><div contenteditable="true" id="ed"><p id="edp">n</p></div></div></div></body>`, { url: 'http://127.0.0.1:3090/' })
  const w = dom.window
  const saved = {}
  const globals = {
    window: w, document: w.document, NodeFilter: w.NodeFilter, MutationObserver: w.MutationObserver, Element: w.Element,
    requestAnimationFrame: fn => setTimeout(fn, 16),
  }
  for (const k of Object.keys(globals).concat(['CSS', 'Highlight', 'fetch'])) saved[k] = globalThis[k]
  Object.assign(globalThis, globals)
  const count = { scans: 0, sets: 0 }
  let last = null
  globalThis.CSS = w.CSS = { highlights: { set(_name, h) { count.sets++; last = h }, delete() {} } }
  globalThis.Highlight = w.Highlight = class { constructor(...ranges) { this.ranges = ranges } }
  const qsa = w.document.querySelectorAll.bind(w.document)
  w.document.querySelectorAll = (sel) => { if (String(sel).includes('assistant-step')) count.scans++; return qsa(sel) }
  globalThis.fetch = async () => ({ json: async () => ({ ok: true, books: { 综合课教学方法与技巧: { book_id: 'bkx', title: '综合课教学方法与技巧' } } }) })
  let def
  w.__ModuleLoader__ = { load(d) { def = d } }
  await import(pathToFileURL(CLIENT).href + '?t=' + Date.now())
  const react = { createElement() {}, Fragment: 'f', useSyncExternalStore() {}, useRef() {}, useEffect() {} }
  const disposers = []
  def.factory(n => (n === 'react' ? react : {})).apply({
    effect: (fn) => { const d = fn(); if (typeof d === 'function') disposers.push(d) }, slots: { inject() {}, register() {} },
  })
  const sleep = ms => new Promise(r => setTimeout(r, ms))
  try {
    await sleep(1500)
    assert.equal(last && last.ranges.length, 1, '打开页面：书名标上')
    const before = { ...count }

    const edp = w.document.getElementById('edp')
    for (let i = 0; i < 20; i++) { edp.firstChild.nodeValue += 'i'; await sleep(100) }
    await sleep(900)
    assert.deepEqual(count, before, '输入框里打字：不扫页面、不重画')

    const ed = w.document.getElementById('ed')
    ed.dispatchEvent(new w.Event('compositionstart', { bubbles: true }))
    w.document.getElementById('ans').append('另见《综合课教学方法与技巧》第 46 页。')
    await sleep(1500)
    assert.equal(count.sets, before.sets, '输入法拼字时：不重画')
    ed.dispatchEvent(new w.Event('compositionend', { bubbles: true }))
    await sleep(1500)
    assert.equal(last.ranges.length, 2, '拼完以后：新书名补标上')

    const drawn = count.sets
    w.document.getElementById('ans').append('这是普通的一句话。')
    await sleep(1000)
    assert.equal(count.sets, drawn, '标记没变：不重画')
  } finally {
    disposers.forEach(f => f())
    Object.assign(globalThis, saved)
  }
})
