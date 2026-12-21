// 模式两级选择：第一级“简单任务 / 复杂任务”，选了复杂任务才出第二级“教案 / PPT / 游戏”。
// 选了什么就写进“新会话默认模式”，眼前还没开始的会话也换成它。需要 jsdom 和 React（借 dsh 源码的 node_modules）。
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
const sleep = ms => new Promise(r => setTimeout(r, ms))
async function settle(fn) { await act(async () => { fn() }); await act(async () => { await sleep(80) }) }

test('两级选择：简单任务 / 复杂任务，复杂下面才有教案、PPT、游戏；当前空会话立刻换，浏览器记住下次用', { skip: JSDOM ? false : '没有 jsdom 或 React' }, async () => {
  const dom = new JSDOM('<!doctype html><body><div id="root"></div></body>', { url: 'http://127.0.0.1:3090/' })
  const w = dom.window
  const saved = {}
  for (const k of ['window', 'document', 'IS_REACT_ACT_ENVIRONMENT']) saved[k] = globalThis[k]
  Object.assign(globalThis, { window: w, document: w.document, IS_REACT_ACT_ENVIRONMENT: true })
  const calls = []
  const sessions = { byId: { s1: { blank: true, projectionValues: { agentPreset: 'beike-lesson' } } } }
  const remote = {
    agentPresets: {
      list: async () => ({ ok: true, value: { presets: [{ id: 'beike-simple' }, { id: 'beike-lesson', isDefault: true }, { id: 'beike-ppt' }, { id: 'beike-game' }] } }),
      select: async (sid, id) => {
        calls.push(['select', sid, id])
        const one = sessions.byId[sid]
        if (!one.blank) return { ok: false, error: { message: 'locked' } }
        one.projectionValues = { agentPreset: id }
        return { ok: true, value: id }
      },
    },
    // 部署配置已经定了默认模式，dsh 不许网页改（改了会报错）：两级选择不许再去碰它
    settings: { update: async () => { calls.push(['settings']); return { ok: false, error: { message: 'overridden by a home patch' } } } },
  }
  w.__BEIKE_MODES_TEST__ = {}
  let def
  w.__ModuleLoader__ = { load(d) { def = d } }
  await import(pathToFileURL(CLIENT).href + '?t=' + Date.now())
  const disposers = []
  const plugin = def.factory(n => (n === 'react' ? React : {}))
  assert.deepEqual(plugin.inject, ['slots', 'remote', 'remote.agentPresets'])
  const registered = []
  plugin.apply({ remote, effect: (fn) => { const d = fn(); if (typeof d === 'function') disposers.push(d) },
    slots: { inject: (_name, fn) => fn(), register: (opts) => { registered.push(opts); return () => {} } } })
  assert.deepEqual(registered, [{ name: 'conversation.hero.agentPreset', priority: -1 }], '比 dsh 自带的选择框靠前')
  const Picker = w.__BEIKE_MODES_TEST__.ModePicker
  const view = sid => React.createElement(Picker, { sessionId: sid, useSessions: sel => sel(sessions) })
  const root = createRoot(w.document.getElementById('root'))
  const btn = text => [...w.document.querySelectorAll('button')].find(b => b.textContent === text)
  const on = () => [...w.document.querySelectorAll('button.on')].map(b => b.textContent)
  const click = text => settle(() => btn(text).dispatchEvent(new w.MouseEvent('click', { bubbles: true })))
  try {
    await settle(() => root.render(view('s1')))
    assert.deepEqual(on(), ['复杂任务', '教案'], '眼前的会话是教案：第一级复杂任务，第二级教案')
    assert.match(w.document.body.textContent, /和智能体一起写教案/)
    await click('简单任务')
    assert.deepEqual(on(), ['简单任务'])
    assert.equal(btn('PPT'), undefined, '简单任务下没有第二级')
    await click('复杂任务')
    assert.deepEqual(on(), ['复杂任务', '教案'], '回到上次选的复杂任务')
    await click('PPT')
    assert.deepEqual(on(), ['复杂任务', 'PPT'])
    assert.deepEqual(calls, [['select', 's1', 'beike-simple'], ['select', 's1', 'beike-lesson'], ['select', 's1', 'beike-ppt']])
    assert.doesNotMatch(w.document.body.textContent, /没记住|overridden/, '不再去改 dsh 的默认模式设置')

    // 下一个新建的空会话（部署默认是教案）：自动换成上次选的 PPT
    calls.length = 0
    sessions.byId.s2 = { blank: true, projectionValues: { agentPreset: 'beike-lesson' } }
    await settle(() => root.render(view('s2')))
    await settle(() => root.render(view('s2')))
    assert.deepEqual(calls, [['select', 's2', 'beike-ppt']])
    assert.deepEqual(on(), ['复杂任务', 'PPT'])

    // 已经开始的会话：选了只记住，下次用；不去换它
    sessions.byId.s3 = { blank: false, projectionValues: { agentPreset: 'beike-ppt' } }
    calls.length = 0
    await settle(() => root.render(view('s3')))
    await click('游戏')
    assert.deepEqual(calls, [], '开始了的会话不去换')
    assert.equal(w.localStorage.getItem('beike-modes:last'), 'beike-game')
  } finally {
    act(() => root.unmount())
    disposers.forEach(f => f())
    Object.assign(globalThis, saved)
  }
})
