/**
 * 生图把关：
 *   - 一轮对话里（学生发一句话到智能体答完）生图最多 6 张。第 7 张先弹 dsh 自带的确认框，问老师还要不要接着生成；
 *     老师点了同意才画，之后每多 6 张再问一次。老师没同意，这一轮后面的生图一律不画。
 *   - 同一轮里连着两次没画成（被内容审核拦下、服务出错、描述里要字被挡回），第三次不再试，让智能体停下来告诉老师。
 * 为什么：智能体为了把字画对，会一轮接一轮地重画（一轮十几张），不会自己停下来说“这条路走不通”。
 *
 * 做在 dsh 的“工具执行前检查”（tools/pre-execute）上——dsh 自带的自动审查也挂在这里——按会话记录数这一轮
 * 生过几张、结果怎样。不靠给模型写规矩，不改 dsh 源码。只管 media_image；词卡的插图由打印工具自己按内容记住、不重画。
 */
export const name = 'beike-guard'
export const IMAGE_TOOL = 'mcp__beike_lookup__media_image'
// 一轮最多几张（默认 6 张）；管理员要调就设 BEIKE_IMAGE_LIMIT
export const LIMIT = Math.max(1, Math.floor(Number(process.env.BEIKE_IMAGE_LIMIT)) || 6)
const TAG = '（生图把关）'

const textOf = message => ((message && message.content) || [])
  .filter(block => block && block.type === 'text').map(block => block.text).join('\n')
const rejected = text => /the user rejected tool|approval for tool .* was cancelled/.test(text || '')
const byGate = text => (text || '').includes(TAG)
const short = text => String(text || '').replace(/^Error:\s*/, '').replace(/\s+/g, ' ').slice(0, 60)

function lastTurn(events) {
  for (let i = events.length - 1; i >= 0; i -= 1) {
    if (events[i].type === 'turn/start') return events[i].data && events[i].data.turn
  }
  return undefined
}

function deny(text) {
  return { kind: 'deny', reason: TAG + text }
}

function ask(done) {
  const zh = `这一轮已经生成了 ${done} 张图，还要接着生成吗？`
  return {
    kind: 'ask',
    reason: `beike-guard: ${done} images already generated in this turn`,
    displayReason: { en: `${done} images have been generated in this turn. Generate more?`, zh, 'zh-CN': zh },
  }
}

/**
 * 这一次生图放不放行。events 是会话记录（dsh 的 SessionEvent），callId 是这次调用。
 * 返回 dsh 的 PreToolDecision：{kind:'allow'} / {kind:'ask', …} / {kind:'deny', reason}。
 */
export function judge(events, callId, limit = LIMIT) {
  const own = events.find(e => e.type === 'tool/call' && e.data && e.data.callId === callId)
  const turn = own ? own.data.turn : lastTurn(events)
  const calls = events.filter(e => e.type === 'tool/call' && e.data && e.data.name === IMAGE_TOOL && e.data.turn === turn)
  const results = new Map()
  for (const e of events) {
    const message = e.type === 'tool/result' && e.data ? e.data.message : null
    if (!message) continue
    const id = message.toolCallId || (message.source && message.source.callId)
    results.set(id, { error: message.isError === true, text: textOf(message) })
  }
  let ordinal = calls.findIndex(e => e.data.callId === callId) + 1
  if (ordinal === 0) ordinal = calls.length + 1
  const earlier = calls.slice(0, ordinal - 1).map(e => results.get(e.data.callId)).filter(Boolean)

  if (earlier.some(r => rejected(r.text))) {
    return deny('老师没同意接着生成图片，这一轮不再生图。先把已经生成的图交给老师看，等老师下一句话。')
  }
  const ran = earlier.filter(r => !byGate(r.text))
  const lastTwo = ran.slice(-2)
  if (lastTwo.length === 2 && lastTwo.every(r => r.error)) {
    return deny(`这一轮已经连着两次没画成（${lastTwo.map(r => short(r.text)).join('；')}），第三次不试了。`
      + '先停下来，把哪张没画成、可能是什么原因告诉老师，等老师决定。')
  }
  if (ordinal <= limit) return { kind: 'allow' }
  const head = Math.floor((ordinal - 1) / limit) * limit + 1   // 这一批的第一张：第 7、13、19……张
  if (ordinal > head) {
    const first = results.get(calls[head - 1] && calls[head - 1].data.callId)
    if (first && !rejected(first.text) && !byGate(first.text)) return { kind: 'allow' }   // 老师已经点了同意
  }
  return ask(ordinal - 1)
}

export function apply(ctx) {
  ctx.on('tools/pre-execute', async (exec, next) => {
    if (exec.name !== IMAGE_TOOL || !exec.agent) return next()
    const session = exec.agent.session
    // 整份会话记录：dsh 自带的自动审查也这样取（还没有按轮次分页读的接口）
    const events = session && typeof session.snapshotEvents === 'function' ? session.snapshotEvents() : null
    if (!events) return next()
    const ours = judge(events, exec.callId)
    const downstream = await next()
    if (downstream.kind !== 'allow') return downstream
    return ours.kind === 'allow' ? downstream : ours
  })
}
