// 管理员后台：管理员能看到所有人的情况——账号和在线情况、每人做的文件、每人的对话记录。
// 只读；只有负责人账号和标了 admin 的能进；读的是各人自己能写的目录，所以不跟链接、路径不出界、学生做的网页只能下载。
import test from 'node:test'
import assert from 'node:assert/strict'
import http from 'node:http'
import { randomBytes } from 'node:crypto'
import { mkdirSync, mkdtempSync, readFileSync, rmSync, symlinkSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { spawnSync } from 'node:child_process'
import { zstdCompressSync } from 'node:zlib'
import { createGate, hashPassword, readUsers, writeUsers } from '../gate.mjs'
import { readSessionEvents, safePath, zstdFrames } from '../admin.mjs'
import { TOOL } from './helpers.mjs'

const pw = () => 'pw-' + randomBytes(9).toString('base64url')
const T0 = Date.UTC(2026, 10, 7, 1, 0, 0)

// 跟 dsh 一样：头一帧只有会话头，之后每批事件一帧
function sessionFile(file, events, { tornTail = false } = {}) {
  const frames = [events.slice(0, 1), events.slice(1, 4), events.slice(4)].filter(f => f.length)
    .map(batch => zstdCompressSync(Buffer.from(batch.map(e => JSON.stringify(e)).join('\n') + '\n')))
  if (tornTail) frames.push(zstdCompressSync(Buffer.from('{"type":"user/message","data":{}}\n')).subarray(0, 9))
  writeFileSync(file, Buffer.concat(frames))
}

function lessonEvents(cwd) {
  const say = (seq, text, source = { kind: 'user' }) => ({ type: 'user/message', seq, time: T0 + seq * 1000, data: { role: 'user', ...(source ? { source } : {}), content: [{ type: 'text', text }] } })
  return [
    { type: 'session', version: 4, id: 'session-aaa', createdAt: T0, cwd, agentPreset: 'beike-lesson' },
    { type: 'agent-preset/selected', seq: 0, time: T0, data: { agentPreset: 'beike-lesson' } },
    say(1, '帮我写《圣诞节快到了》的教案'),
    say(2, 'Current runtime context. 只是运行环境，不是学生说的', null),
    { type: 'assistant/message', seq: 3, time: T0 + 3000, data: { message: { role: 'assistant', content: [
      { type: 'reasoning', text: '先查课包里的生词' }, { type: 'text', text: '好的，我先看看这一课的生词。<b>加粗</b>' }] } } },
    { type: 'tool/call', seq: 4, time: T0 + 4000, data: { name: 'mcp__beike_lookup__lesson_get', arguments: '{"task_id":"lesson-a"}' } },
    { type: 'tool/result', seq: 5, time: T0 + 5000, data: { message: { role: 'tool', isError: true, content: [{ type: 'text', text: '大纲还没确认' }] } } },
    { type: 'session/title', seq: 6, time: T0 + 6000, data: { title: '圣诞节教案' } },
    { type: 'turn/end', seq: 7, time: T0 + 7000, data: { reason: { kind: 'completed' } } },
  ]
}

async function setup() {
  const root = mkdtempSync(join(tmpdir(), 'beike-admin-'))
  const gateDir = join(root, 'gate')
  const passwords = { root: pw(), boss: pw(), stu: pw(), fresh: pw() }
  writeUsers(gateDir, {
    root: { ...hashPassword(passwords.root), rev: 0 },
    boss: { ...hashPassword(passwords.boss), rev: 0, uid: 20001, admin: true },
    stu: { ...hashPassword(passwords.stu), rev: 0, uid: 20002, created: '2026-11-06T15:25:00.000Z', self: true },
    fresh: { ...hashPassword(passwords.fresh), rev: 0, created: '2026-11-07' },
  })
  // stu 的一节课：成品、一个指向账号文件的链接（不许被读出去）、思维链轨迹、一段对话
  const top = join(root, 'users', '20002')
  const lesson = join(top, 'tasks', 'ws', 'lesson-a')
  for (const d of ['教案', 'PPT', '游戏', '资料']) mkdirSync(join(lesson, d), { recursive: true })
  writeFileSync(join(lesson, '教案', '圣诞节_教案.docx'), 'DOCX-BYTES')
  writeFileSync(join(lesson, 'PPT', '课件_第1版.pptx'), 'PPTX')
  writeFileSync(join(lesson, '游戏', 'VR场景_第1版.html'), '<script>fetch("/__gate/admin")</script>')
  writeFileSync(join(lesson, '资料', '教案写作规范.md'), '规范')
  symlinkSync(join(gateDir, 'users.json'), join(lesson, '教案', '偷看账号.docx'))
  symlinkSync(gateDir, join(lesson, '偷看目录'))
  mkdirSync(join(top, 'runtime', 'ws', 'lesson-a', 'lesson'), { recursive: true })
  mkdirSync(join(top, 'runtime', 'ws', 'lesson-a', 'trace'), { recursive: true })
  writeFileSync(join(top, 'runtime', 'ws', 'lesson-a', 'lesson', 'meta.json'), JSON.stringify({ title: '第26课 圣诞节快到了' }))
  writeFileSync(join(top, 'runtime', 'ws', 'lesson-a', 'trace', 'trace.json'), '{"steps":[]}')
  const sdir = join(top, 'home', 'sessions', '--grp--', 'session-aaa')
  mkdirSync(sdir, { recursive: true })
  sessionFile(join(sdir, 'session.v4.jsonl.zstd'), lessonEvents(lesson), { tornTail: true })

  const dsh = http.createServer((req, res) => res.end('dsh'))
  await new Promise(r => dsh.listen(0, '127.0.0.1', r))
  writeFileSync(join(root, 'token'), 'x')
  const gate = createGate({ targetPort: dsh.address().port, gateDir, tokenFile: join(root, 'token'), now: () => T0 + 3600e3 })
  await new Promise(r => gate.listen(0, '127.0.0.1', r))
  const port = gate.address().port
  const ask = (path, { method = 'GET', cookie = '', body, accept = 'text/html' } = {}) => new Promise((resolve, reject) => {
    const req = http.request({ host: '127.0.0.1', port, method, path, agent: false, headers: { host: `127.0.0.1:${port}`, accept,
      ...(cookie ? { cookie } : {}), ...(body ? { 'content-type': 'application/x-www-form-urlencoded' } : {}) } }, (res) => {
      const chunks = []
      res.on('data', d => chunks.push(d))
      res.on('end', () => resolve({ status: res.statusCode, headers: res.headers, text: Buffer.concat(chunks).toString('utf8') }))
    })
    req.on('error', reject)
    if (body) req.write(body)
    req.end()
  })
  const login = async (name) => {
    const res = await ask('/login', { method: 'POST', body: new URLSearchParams({ username: name, password: passwords[name] }).toString() })
    return String([].concat(res.headers['set-cookie'] || [])[0] || '').split(';')[0]
  }
  const close = () => { gate.shutdown?.(); gate.close(); dsh.close(); rmSync(root, { recursive: true, force: true }) }
  return { root, gateDir, ask, login, close }
}

test('UT-ADMIN-01 没登录去登录；普通账号 403；负责人和标了 admin 的能进', async (t) => {
  const s = await setup(); t.after(s.close)
  const anon = await s.ask('/__gate/admin')
  assert.equal(anon.status, 303)
  assert.match(anon.headers.location, /^\/login\?next=/)
  assert.equal((await s.ask('/__gate/admin/u/stu', { accept: '*/*' })).status, 401)
  const stu = await s.login('stu')
  for (const path of ['/__gate/admin', '/__gate/admin/u/stu', '/__gate/admin/u/stu/file?p=tasks/ws/lesson-a/PPT/课件_第1版.pptx'.replace(/[^\x00-\x7f]/g, c => encodeURIComponent(c))]) {
    const res = await s.ask(path, { cookie: stu })
    assert.equal(res.status, 403, path)
    assert.doesNotMatch(res.text, /PPTX|圣诞节教案/)
  }
  for (const who of ['root', 'boss']) {
    const res = await s.ask('/__gate/admin', { cookie: await s.login(who) })
    assert.equal(res.status, 200, who)
    assert.match(res.text, /管理员后台/)
  }
  assert.deepEqual(JSON.parse((await s.ask('/__gate/me', { cookie: await s.login('boss') })).text), { user: 'boss', admin: true })
  assert.deepEqual(JSON.parse((await s.ask('/__gate/me', { cookie: stu })).text), { user: 'stu' })
  // 只读：不收 POST
  assert.equal((await s.ask('/__gate/admin', { method: 'POST', cookie: await s.login('root'), body: 'x=1' })).status, 405)
})

test('UT-ADMIN-02 总览：每个账号、在线情况、课数、文件数（不算资料夹里的规范）、对话数、说了几句', async (t) => {
  const s = await setup(); t.after(s.close)
  const res = await s.ask('/__gate/admin', { cookie: await s.login('root') })
  assert.match(res.text, /共 4 个账号/)
  const row = res.text.split('<tr>').find(r => r.includes('/__gate/admin/u/stu"'))
  const cells = [...row.matchAll(/<td[^>]*>(.*?)<\/td>/gs)].map(m => m[1].replace(/<[^>]+>/g, '').trim())
  assert.equal(cells[0], 'stu')
  assert.equal(cells[3], '1')   // 课
  assert.equal(cells[4], '3')   // 文件：教案、PPT、游戏（链接不算，资料不算）
  assert.equal(cells[5], '1')   // 对话
  assert.equal(cells[6], '1')   // 学生说了一句（运行环境那条不算）
  assert.match(res.text, /boss<\/a> <span class="tag">管理员/)
})

test('UT-ADMIN-03 个人页：课名、文件按文件夹、过程记录、对话列表；没登录过的账号也不报错', async (t) => {
  const s = await setup(); t.after(s.close)
  const cookie = await s.login('root')
  const res = await s.ask('/__gate/admin/u/stu', { cookie })
  assert.equal(res.status, 200)
  for (const text of ['第26课 圣诞节快到了', '圣诞节_教案.docx', '课件_第1版.pptx', 'trace/trace.json', '圣诞节教案', '全部对话下载成一份文字稿']) assert.ok(res.text.includes(text), text)
  assert.doesNotMatch(res.text, /偷看/)
  const fresh = await s.ask('/__gate/admin/u/fresh', { cookie })
  assert.equal(fresh.status, 200)
  assert.match(fresh.text, /还没登录过/)
  assert.equal((await s.ask('/__gate/admin/u/nobody', { cookie })).status, 404)
  assert.equal((await s.ask('/__gate/admin/u/__proto__', { cookie })).status, 404)
})

test('UT-ADMIN-04 P0 下载只认这个人的 tasks/runtime：不跟链接、不出界；学生做的网页只能下载并加沙箱', async (t) => {
  const s = await setup(); t.after(s.close)
  const cookie = await s.login('root')
  const file = p => s.ask('/__gate/admin/u/stu/file?p=' + encodeURIComponent(p), { cookie })
  const ok = await file('tasks/ws/lesson-a/教案/圣诞节_教案.docx')
  assert.equal(ok.status, 200)
  assert.equal(ok.text, 'DOCX-BYTES')
  assert.match(ok.headers['content-disposition'], /^attachment; filename\*=UTF-8''/)
  assert.equal((await file('runtime/ws/lesson-a/trace/trace.json')).text, '{"steps":[]}')
  const html = await file('tasks/ws/lesson-a/游戏/VR场景_第1版.html')
  assert.equal(html.headers['content-type'], 'application/octet-stream')
  assert.match(html.headers['content-disposition'], /^attachment/)
  assert.equal(html.headers['content-security-policy'], 'sandbox')
  for (const bad of ['tasks/ws/lesson-a/教案/偷看账号.docx', 'tasks/ws/lesson-a/偷看目录/users.json', 'tasks/../../../gate/users.json',
    'tasks/ws/lesson-a/../../../../gate/secret', '/etc/passwd', 'home/sessions/--grp--/session-aaa/session.v4.jsonl.zstd', 'tasks/ws/lesson-a/教案', 'tasks/', '']) {
    const res = await file(bad)
    assert.equal(res.status, 404, bad)
    assert.doesNotMatch(res.text, /scrypt|salt/)
  }
})

test('UT-ADMIN-05 对话：学生说的、智能体答的、思考过程、工具和报错都排出来；运行环境不算学生说的；HTML 转义；写断的最后一帧跳过', async (t) => {
  const s = await setup(); t.after(s.close)
  const cookie = await s.login('boss')
  const id = encodeURIComponent('--grp--/session-aaa')
  const page = await s.ask(`/__gate/admin/u/stu/chat?s=${id}`, { cookie })
  assert.equal(page.status, 200)
  for (const text of ['帮我写《圣诞节快到了》的教案', '先查课包里的生词', '用工具：lesson_get', '工具报错', '大纲还没确认', '切到「教案」模式', '&lt;b&gt;加粗']) assert.ok(page.text.includes(text), text)
  assert.doesNotMatch(page.text, /Current runtime context/)
  const md = await s.ask(`/__gate/admin/u/stu/chat?s=${id}&fmt=md`, { cookie })
  assert.match(md.headers['content-disposition'], /attachment; filename\*=UTF-8''stu_/)
  assert.match(md.text, /\*\*\[\d\d:\d\d:\d\d\] 学生：\*\*\n\n帮我写/)
  const raw = await s.ask(`/__gate/admin/u/stu/chat?s=${id}&fmt=jsonl`, { cookie })
  assert.equal(raw.text.trim().split('\n').length, lessonEvents('x').length)
  const all = await s.ask('/__gate/admin/u/stu/export', { cookie })
  assert.match(all.text, /^# stu 的全部对话/)
  assert.match(all.text, /## 圣诞节教案/)
  for (const bad of ['../x/session-aaa', '--grp--/../../gate', '--grp--/session-zzz', '']) {
    assert.equal((await s.ask(`/__gate/admin/u/stu/chat?s=${encodeURIComponent(bad)}`, { cookie })).status, 404, bad)
  }
})

test('UT-ADMIN-06 zstd 多帧：每帧单独解；safePath 拒绝 .. 和链接', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'beike-admin-z-'))
  try {
    const file = join(dir, 's.jsonl.zstd')
    sessionFile(file, lessonEvents('/x'), { tornTail: true })
    assert.equal(zstdFrames(readFileSync(file)).length, 3)
    assert.equal((await readSessionEvents(file)).length, lessonEvents('/x').length)
    mkdirSync(join(dir, 'a'))
    writeFileSync(join(dir, 'a', 'b'), '1')
    symlinkSync(join(dir, 'a'), join(dir, 'link'))
    assert.equal(safePath(dir, 'a/b'), join(dir, 'a', 'b'))
    for (const bad of ['../a', 'a/../a/b', 'link/b', '/a/b', 'a//b', 'a/./b', 'missing']) assert.equal(safePath(dir, bad), null, bad)
  } finally { rmSync(dir, { recursive: true, force: true }) }
})

test('UT-ADMIN-07 gate-user admin/unadmin 只改标记；改密码保留 uid 和管理员标记', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'beike-admin-u-'))
  try {
    writeUsers(dir, { stu: { ...hashPassword('old-password-1'), rev: 0, uid: 20003, created: '2026-11-06' } })
    const run = (args, input) => spawnSync(process.execPath, [TOOL, ...args], { input, encoding: 'utf8', env: { ...process.env, BEIKE_GATE_DIR: dir } })
    assert.equal(run(['admin', 'nobody']).status, 1)
    assert.equal(run(['admin', 'stu']).status, 0)
    assert.equal(readUsers(dir).stu.admin, true)
    assert.match(run(['list']).stdout, /stu（2026-11-06 建，管理员）/)
    const p = 'new-password-2'
    assert.equal(run(['passwd', 'stu'], `${p}\n${p}\n`).status, 0)
    const after = readUsers(dir).stu
    assert.equal(after.uid, 20003)
    assert.equal(after.admin, true)
    assert.equal(after.rev, 1)
    assert.equal(run(['unadmin', 'stu']).status, 0)
    assert.equal(readUsers(dir).stu.admin, undefined)
    assert.equal(readUsers(dir).stu.uid, 20003)
  } finally { rmSync(dir, { recursive: true, force: true }) }
})
