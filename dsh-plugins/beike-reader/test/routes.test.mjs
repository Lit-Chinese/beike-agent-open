// 书页预览与文件下载插件的服务器接口：参数只转认得的几样、下载只认会话交付过的文件、中文文件名。
// 跑法：node --test dsh-plugins/beike-reader/test/（tests/test_kb_preview.py 也会顺带跑）
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { attachment, handleBook, handleDownload, handleResolve, runPreview } from '../lib/routes.js'

const req = (path, init) => new Request('http://localhost:3090' + path, init)

test('书页接口只转认得的参数', async () => {
  const seen = []
  const run = async (q) => { seen.push(q); return { ok: true } }
  await handleBook(req('/api/beike.book?hit=496f93d1c6&book=x&rm=1'), run)
  await handleBook(req('/api/beike.book?book=' + encodeURIComponent('对外汉语教学设计导论') + '&page=12&evil=1'), run)
  await handleBook(req('/api/beike.book?book=abc&pdf=7&page=3'), run)
  await handleBook(req('/api/beike.book?book=abc&page=-1'), run)
  assert.deepEqual(seen, [
    { hit: '496f93d1c6' },
    { book: '对外汉语教学设计导论', page: 12 },
    { book: 'abc', pdf: 7 },
    { book: 'abc' },
  ])
  const bad = await handleBook(req('/api/beike.book'), run)
  assert.equal(bad.status, 400)
})

test('书名核对最多 50 个，只收字符串', async () => {
  let got
  const run = async (q) => { got = q; return { ok: true, books: {} } }
  const titles = Array.from({ length: 60 }, (_, i) => '书' + i).concat([3, null])
  await handleResolve(req('/api/beike.resolve', { method: 'POST', body: JSON.stringify({ titles }) }), run)
  assert.equal(got.resolve.length, 50)
  assert.ok(got.resolve.every(t => typeof t === 'string'))
  const bad = await handleResolve(req('/api/beike.resolve', { method: 'POST', body: 'not json' }), run)
  assert.equal(bad.status, 400)
})

test('中文文件名按 RFC 5987 给', () => {
  const header = attachment('教案_第29课 晚会开得非常成功.docx')
  assert.match(header, /^attachment; filename="[\x20-\x7e]+"; filename\*=UTF-8''/)
  assert.ok(header.includes(encodeURIComponent('教案_第29课 晚会开得非常成功.docx')))
})

function fakeCtx(event, bytes = new Uint8Array([80, 75, 3, 4])) {
  const calls = []
  return {
    calls,
    sandboxPolicy: { workspaceRoot: '/srv/tasks/t1' },
    sessionQuery: {
      async readEvent(q) {
        calls.push(['readEvent', q])
        if (!event) throw Object.assign(new Error('no'), { code: 'SESSION_QUERY_EVENT_NOT_FOUND' })
        return { target: event, session: { cwd: '/srv/tasks/t1' } }
      },
    },
    workspaceFiles: {
      async readBytes(scope, path) {
        calls.push(['readBytes', scope, path])
        return { absolutePath: '/srv/tasks/t1/' + path, data: bytes }
      },
    },
  }
}

test('下载：只给会话交付过的文件，带下载头', async () => {
  const ctx = fakeCtx({ type: 'deliverables/presented', data: { turn: 1, files: [{ path: '教案/教案_第29课.docx' }] } })
  const res = await handleDownload(ctx, req('/api/beike.download?sessionId=s1&seq=12&index=0'))
  assert.equal(res.status, 200)
  assert.match(res.headers.get('content-disposition'), /filename\*=UTF-8''/)
  assert.equal(res.headers.get('content-type'), 'application/vnd.openxmlformats-officedocument.wordprocessingml.document')
  assert.deepEqual([...new Uint8Array(await res.arrayBuffer())], [80, 75, 3, 4])
  assert.deepEqual(ctx.calls[1], ['readBytes', { sessionId: 's1', workspaceRoot: '/srv/tasks/t1' }, '教案/教案_第29课.docx'])
})

test('下载：不是交付记录、序号不对、参数不全都不给', async () => {
  const other = fakeCtx({ type: 'message', data: { files: [{ path: '/etc/passwd' }] } })
  assert.equal((await handleDownload(other, req('/api/beike.download?sessionId=s1&seq=3&index=0'))).status, 404)
  const presented = fakeCtx({ type: 'deliverables/presented', data: { files: [{ path: 'a.docx' }] } })
  assert.equal((await handleDownload(presented, req('/api/beike.download?sessionId=s1&seq=3&index=5'))).status, 404)
  assert.equal((await handleDownload(presented, req('/api/beike.download?sessionId=s1&seq=x&index=0'))).status, 400)
  const gone = fakeCtx(null)
  assert.equal((await handleDownload(gone, req('/api/beike.download?sessionId=s1&seq=3&index=0'))).status, 404)
})

test('真的跑一次 kb_preview.py（书库没建时它也回 JSON）', async () => {
  const out = await runPreview({ resolve: ['对外汉语教学设计导论'] })
  assert.equal(typeof out, 'object')
  assert.ok('ok' in out)
})

test('确认大纲：只收格式对的大纲编号和校验值，任务由服务端绑定', async () => {
  const { handlePptConfirm, handlePptStatus } = await import('../lib/routes.js')
  const seen = []
  const run = async (args) => { seen.push(args.slice(1)); return { ok: true, status: 'confirmed' } }
  const good = { outline_id: 'a'.repeat(32), sha256: 'b'.repeat(64) }
  const ok = await handlePptConfirm(req('/api/beike.ppt-confirm', { method: 'POST', body: JSON.stringify(good) }), run)
  assert.equal((await ok.json()).status, 'confirmed')
  assert.deepEqual(seen, [['confirm', good.outline_id, good.sha256]])
  for (const bad of [{ outline_id: '../x', sha256: good.sha256 }, { outline_id: good.outline_id, sha256: 'zz' }, {}]) {
    const res = await handlePptConfirm(req('/api/beike.ppt-confirm', { method: 'POST', body: JSON.stringify(bad) }), run)
    assert.equal(res.status, 400)
  }
  const status = await handlePptStatus(req('/api/beike.ppt-status'), async args => ({ ok: true, args: args.slice(1) }))
  assert.deepEqual((await status.json()).args, ['status'])
})

test('改动记录和看页：参数只收认得的', async () => {
  const { handlePptActivity, handlePptPage } = await import('../lib/routes.js')
  const seen = []
  const run = async (args) => { seen.push(args.slice(1)); return { ok: true } }
  await handlePptActivity(req('/api/beike.ppt-activity?since=1790750000000'), run)
  await handlePptPage(req('/api/beike.ppt-page?page=9&which=previous'), run)
  await handlePptPage(req('/api/beike.ppt-page?page=9'), run)
  assert.deepEqual(seen, [['activity', '1790750000000'], ['page', '9', 'previous'], ['page', '9', 'current']])
  for (const bad of ['/api/beike.ppt-activity?since=abc', '/api/beike.ppt-activity?since=-1']) {
    assert.equal((await handlePptActivity(req(bad), run)).status, 400)
  }
  for (const bad of ['/api/beike.ppt-page?page=x', '/api/beike.ppt-page?page=3&which=../../etc', '/api/beike.ppt-page']) {
    assert.equal((await handlePptPage(req(bad), run)).status, 400)
  }
})

test('补图：只调 ppt_tools.py fill，给足时间', async () => {
  const { handlePptFill } = await import('../lib/routes.js')
  const seen = []
  const run = async (args, _signal, timeout) => { seen.push([args.slice(1), timeout]); return { ok: true, filled: [] } }
  const res = await handlePptFill(req('/api/beike.ppt-fill', { method: 'POST', body: '{}' }), run)
  assert.equal((await res.json()).ok, true)
  assert.deepEqual(seen, [[['fill'], 600000]])
})

test('打印素材：本轮做了哪几版、看某页小图，参数只收认得的', async () => {
  const { handlePrintPage, handlePrintStatus } = await import('../lib/routes.js')
  const seen = []
  const run = async (args) => { seen.push(args.slice(1)); return { ok: true } }
  await handlePrintStatus(req('/api/beike.print-status?since=1790750000000'), run)
  await handlePrintStatus(req('/api/beike.print-status'), run)
  await handlePrintPage(req('/api/beike.print-page?job=1790795280440&page=2'), run)
  assert.deepEqual(seen, [['status', '1790750000000'], ['status', '0'], ['page', '1790795280440', '2']])
  for (const bad of ['/api/beike.print-status?since=abc', '/api/beike.print-status?since=-1']) {
    assert.equal((await handlePrintStatus(req(bad), run)).status, 400)
  }
  for (const bad of ['/api/beike.print-page?job=../../etc&page=1', '/api/beike.print-page?job=1790795280440&page=x',
    '/api/beike.print-page?job=12&page=1', '/api/beike.print-page']) {
    assert.equal((await handlePrintPage(req(bad), run)).status, 400)
  }
})

test('每课一个课包：课件、打印素材的接口按带来的对话找课，交给 Python 的是那节课；对话不在任何一节课里就退回', async () => {
  const { handlePptConfirm, handlePptStatus, handlePptActivity, handlePptPage, handlePptFill, handlePptWords, handlePrintStatus, handlePrintPage } = await import('../lib/routes.js')
  const lessons = { find: id => (id === 's-a' ? { id: 'lesson-a', folder: '/x/lesson-a', title: '买水果' } : null) }
  const seen = []
  const run = async (args, _signal, _timeout, env) => { seen.push([args[1], env.BEIKE_TASK_ID, env.BEIKE_TASK_DIR]); return { ok: true } }
  const id = 'a'.repeat(32)
  const sha = 'b'.repeat(64)
  const post = body => req('/api/x', { method: 'POST', body: JSON.stringify(body) })
  const calls = [
    s => handlePptConfirm(post({ outline_id: id, sha256: sha, session: s }), run, lessons),
    s => handlePptStatus(req('/api/beike.ppt-status?session=' + s), run, lessons),
    s => handlePptActivity(req('/api/beike.ppt-activity?since=5&session=' + s), run, lessons),
    s => handlePptPage(req('/api/beike.ppt-page?page=2&which=current&session=' + s), run, lessons),
    s => handlePptFill(post({ session: s }), run, lessons),
    s => handlePptWords(post({ session: s }), run, lessons),
    s => handlePrintStatus(req('/api/beike.print-status?since=5&session=' + s), run, lessons),
    s => handlePrintPage(req('/api/beike.print-page?job=1234567890123&page=1&session=' + s), run, lessons),
  ]
  for (const one of calls) {
    assert.equal((await one('s-a')).status, 200)
    const lost = await one('s-x')
    assert.equal(lost.status, 409)
    assert.match((await lost.json()).error, /不在“我的备课”的任何一节课里/)
  }
  assert.deepEqual(seen.map(r => r[0]), ['confirm', 'status', 'activity', 'page', 'fill', 'words', 'status', 'page'])
  assert.ok(seen.every(r => r[1] === 'lesson-a' && r[2] === '/x/lesson-a'), JSON.stringify(seen))
})
