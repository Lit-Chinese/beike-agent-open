// 登录门（gate.mjs）的账号：加、改密码、删、列出来。密码在终端里输两遍，屏幕上不显示；只存 scrypt 加盐摘要，没有明文。
//
//   node gate-user.mjs add <用户名>      加一个账号（已经有了就是改密码）
//   node gate-user.mjs passwd <用户名>   改密码；这个账号原来的登录全部作废
//   node gate-user.mjs remove <用户名>   删掉
//   node gate-user.mjs list              有哪些账号
//   node gate-user.mjs admin <用户名>    标成管理员（能看 /__gate/admin 后台：所有人的在线情况、文件、对话）；unadmin 去掉
//
// 账号存在 BEIKE_GATE_DIR（默认 /srv/state/gate）的 users.json；加人、改密码马上生效，不用重启。
// 在服务器上从 Mac 运行：sh beike-dsh/deploy/m1-web/add-user-from-mac.sh <用户名>
// 不在终端里跑（测试）时，两遍密码从标准输入按行读。
import { hashPassword, NAME, readUsers, takeKeys, writeUsers } from './gate.mjs'

const gateDir = process.env.BEIKE_GATE_DIR || '/srv/state/gate'
const [action, name] = process.argv.slice(2)

function lines() {
  const queue = []
  const waiting = []
  let buffer = ''
  let ended = false
  process.stdin.setEncoding('utf8')
  process.stdin.on('data', (chunk) => {
    buffer += chunk
    let at
    while ((at = buffer.indexOf('\n')) >= 0) {
      const line = buffer.slice(0, at).replace(/\r$/, '')
      buffer = buffer.slice(at + 1)
      if (waiting.length) waiting.shift()(line)
      else queue.push(line)
    }
  })
  process.stdin.on('end', () => { ended = true; while (waiting.length) waiting.shift()(buffer) })
  return () => new Promise((resolve) => {
    if (queue.length) return resolve(queue.shift())
    if (ended) return resolve('')
    waiting.push(resolve)
  })
}

function askHidden(question) {
  return new Promise((resolve) => {
    const stdin = process.stdin
    process.stdout.write(question)
    stdin.setRawMode(true)
    stdin.resume()
    stdin.setEncoding('utf8')
    const state = { value: '', escape: '', done: false, cancel: false, stars: 0, erase: 0 }
    const onData = (chunk) => {
      takeKeys(state, chunk)
      if (state.stars) { process.stdout.write('*'.repeat(state.stars)); state.stars = 0 }
      if (state.erase) { process.stdout.write('\b \b'.repeat(state.erase)); state.erase = 0 }
      if (state.cancel) { stdin.setRawMode(false); process.stdout.write('\n'); process.exit(130) }
      if (state.done) {
        stdin.setRawMode(false)
        stdin.pause()
        stdin.off('data', onData)
        process.stdout.write('\n')
        resolve(state.value)
      }
    }
    stdin.on('data', onData)
  })
}

async function newPassword(user) {
  const next = process.stdin.isTTY ? null : lines()
  const ask = q => (next ? next() : askHidden(q))
  for (let attempt = 1; attempt <= 3; attempt += 1) {   // 输错了当场再输，不用重新运行
    const first = await ask(`给 ${user} 设密码（屏幕上只显示 *）：`)
    const problem = !first ? '没收到密码。如果开着中文输入法，先切成英文（ABC）再输。'
      : [...first].length < 8 ? `密码至少 8 位，刚才收到 ${[...first].length} 位。如果开着中文输入法，先切成英文（ABC）再输。`
        : first.toLowerCase() === user.toLowerCase() ? '密码不能和用户名一样。' : ''
    if (!problem) {
      const again = await ask('再输一遍：')
      if (again === first) return first
      console.error('两遍不一样。')
    } else {
      console.error(problem)
    }
    if (!next && attempt < 3) console.error('再来一次（按 Ctrl+C 不改了）。')
    else break
  }
  fail('没改。')
}

function fail(message) {
  console.error(message)
  process.exit(1)
}

const users = readUsers(gateDir)
if (action === 'list') {
  const names = Object.keys(users)
  console.log(names.length ? names.map(n => `${n}（${users[n].created || ''} 建${users[n].admin ? '，管理员' : ''}）`).join('\n') : '还没有账号。')
} else if (action === 'add' || action === 'passwd') {
  if (!NAME.test(name || '')) fail('用户名只能用字母、数字和 _ . -，最长 32 个，比如 root。')
  if (action === 'passwd' && !users[name]) fail(`没有 ${name} 这个账号。`)
  const password = await newPassword(name)
  const old = users[name]
  // 改密码时原来的系统身份编号（uid，对应这个人的课和对话所在的目录）和管理员标记要留着
  users[name] = { ...(old || {}), ...hashPassword(password), rev: old ? (old.rev || 0) + 1 : 0,
    created: old?.created || new Date().toISOString().slice(0, 10), changed: new Date().toISOString().slice(0, 10) }
  writeUsers(gateDir, users)
  console.log(old ? `${name} 的密码改好了，原来的登录都作废了。` : `账号 ${name} 建好了。`)
} else if (action === 'remove') {
  if (!users[name]) fail(`没有 ${name} 这个账号。`)
  delete users[name]
  writeUsers(gateDir, users)
  console.log(`删掉了 ${name}，它的登录都作废了。`)
} else if (action === 'admin' || action === 'unadmin') {
  // 管理员账号要先注册或用 add 建好，这里只加、去“管理员”标记，不碰密码
  if (!users[name]) fail(`没有 ${name} 这个账号。先注册或者用 add 建好，再标成管理员。`)
  if (action === 'admin') users[name] = { ...users[name], admin: true }
  else { const { admin, ...rest } = users[name]; users[name] = rest }
  writeUsers(gateDir, users)
  console.log(action === 'admin' ? `${name} 现在是管理员了：登录后打开 /__gate/admin 看后台。` : `${name} 不再是管理员。`)
} else {
  fail('用法：node gate-user.mjs add|passwd|remove|admin|unadmin <用户名>，或者 node gate-user.mjs list')
}
