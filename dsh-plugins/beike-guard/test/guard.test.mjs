// 生图把关：一轮最多生 6 张，第 7 张先问老师；老师没同意这一轮就不再生图；连着两次没画成就停。
// 按 dsh 会话记录的真实格式造记录（字段照真实会话记录：tool/call 带 turn、callId、name；
// tool/result 的 message 带 toolCallId、isError、content）。
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { IMAGE_TOOL, apply, judge } from '../lib/index.js'

function log() {
  const events = []
  let turn = 0
  let n = 0
  const api = {
    events,
    turn() { turn += 1; events.push({ type: 'turn/start', data: { turn } }); return api },
    call(name = IMAGE_TOOL) {
      n += 1
      const callId = `call_${n}`
      events.push({ type: 'tool/call', data: { turn, step: n, callId, name, arguments: '{}' } })
      return callId
    },
    result(callId, text = '{"path":"素材/图片_x.png"}', isError = false) {
      events.push({ type: 'tool/result', data: { turn, message: { role: 'tool', toolCallId: callId, isError,
        source: { kind: 'tool', callId }, content: [{ type: 'text', text }] } } })
      return api
    },
    image(ok = true) {
      const id = api.call()
      return api.result(id, ok ? '{"path":"素材/图片_x.png"}' : 'Error: 图没生成出来：图片服务的内容安全层拒绝了生成请求', !ok)
    },
  }
  return api
}

test('一轮前 6 张照常画，第 7 张先问老师', () => {
  const s = log().turn()
  for (let i = 0; i < 6; i += 1) {
    const id = s.call()
    assert.deepEqual(judge(s.events, id), { kind: 'allow' }, `第 ${i + 1} 张`)
    s.result(id)
  }
  const seventh = s.call()
  const decision = judge(s.events, seventh)
  assert.equal(decision.kind, 'ask')
  assert.equal(decision.displayReason.zh, '这一轮已经生成了 6 张图，还要接着生成吗？')
})

test('老师点了同意，接下来 5 张直接画，到第 13 张再问一次', () => {
  const s = log().turn()
  for (let i = 0; i < 7; i += 1) s.image()        // 第 7 张老师同意了、画好了
  for (let i = 8; i <= 12; i += 1) {
    const id = s.call()
    assert.deepEqual(judge(s.events, id), { kind: 'allow' }, `第 ${i} 张`)
    s.result(id)
  }
  const thirteenth = s.call()
  assert.equal(judge(s.events, thirteenth).kind, 'ask')
  assert.match(judge(s.events, thirteenth).displayReason.zh, /已经生成了 12 张/)
})

test('老师没同意：这一轮后面的生图一律不画，也不再问', () => {
  const s = log().turn()
  for (let i = 0; i < 6; i += 1) s.image()
  const seventh = s.call()
  s.result(seventh, `Error: the user rejected tool "${IMAGE_TOOL}"`, true)
  const again = s.call()
  const decision = judge(s.events, again)
  assert.equal(decision.kind, 'deny')
  assert.match(decision.reason, /老师没同意/)
})

test('连着两次没画成，第三次不试；不连着的不算', () => {
  const s = log().turn()
  s.image(false)
  s.image(true)
  s.image(false)
  assert.deepEqual(judge(s.events, s.call()), { kind: 'allow' }, '失败、成功、失败：不算连着')
  const t = log().turn()
  t.image(false)
  t.image(false)
  const third = t.call()
  const decision = judge(t.events, third)
  assert.equal(decision.kind, 'deny')
  assert.match(decision.reason, /连着两次没画成（图没生成出来：图片服务的内容安全层拒绝了/)
  t.result(third, 'Error: ' + decision.reason, true)
  assert.equal(judge(t.events, t.call()).kind, 'deny', '挡下以后再来还是挡')
})

test('新的一轮重新数', () => {
  const s = log().turn()
  for (let i = 0; i < 6; i += 1) s.image()
  s.image(false)
  s.image(false)
  s.turn()
  assert.deepEqual(judge(s.events, s.call()), { kind: 'allow' })
})

test('几张同时生成：第 7 张还没等到老师点，第 8 张也要问', () => {
  const s = log().turn()
  for (let i = 0; i < 6; i += 1) s.image()
  s.call()
  const eighth = s.call()
  assert.equal(judge(s.events, eighth).kind, 'ask')
})

test('挂在工具执行前的检查口上：只管 media_image，别的检查先说不行的照别的', async () => {
  let handler = null
  apply({ on(name, fn) { assert.equal(name, 'tools/pre-execute'); handler = fn } })
  const s = log().turn()
  for (let i = 0; i < 6; i += 1) s.image()
  const seventh = s.call()
  const agent = { session: { snapshotEvents: () => s.events } }
  const allow = async () => ({ kind: 'allow' })
  assert.equal((await handler({ name: IMAGE_TOOL, callId: seventh, agent }, allow)).kind, 'ask')
  assert.deepEqual(await handler({ name: 'mcp__beike_lookup__pinyin', callId: 'x', agent }, allow), { kind: 'allow' })
  const denied = { kind: 'deny', reason: '别的检查不让' }
  assert.deepEqual(await handler({ name: IMAGE_TOOL, callId: seventh, agent }, async () => denied), denied)
  assert.deepEqual(await handler({ name: IMAGE_TOOL, callId: seventh }, allow), { kind: 'allow' }, '没有会话的调用不管')
})
