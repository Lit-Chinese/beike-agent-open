// P0：每人一份 dsh 里要 root 身份才做得了的那部分（docs/spec/09_单元测试计划.md UT-BE-04）。
// 只能以 root 在 Linux 里跑（会往 /etc/passwd 加系统身份）：放在一次性容器里，
//   docker run --rm -v <仓库拷贝>:/srv/app -w /srv/app beike-dsh-m1:<标签> node --test deploy/m1-web/test/root.test.mjs
// 不是 root 时整个跳过。dsh 用假的（fake-launcher.mjs）。
import test from 'node:test'
import assert from 'node:assert/strict'
import { spawn, execFileSync } from 'node:child_process'
import { chmodSync, mkdtempSync, readFileSync, rmSync, statSync, existsSync, lstatSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { createBackends } from '../backends.mjs'

const here = dirname(fileURLToPath(import.meta.url))
const isRoot = typeof process.getuid === 'function' && process.getuid() === 0 && process.platform === 'linux'
const UID = 20001
const alive = pid => { try { process.kill(pid, 0); return true } catch { return false } }
const wait = ms => new Promise(r => setTimeout(r, ms))
const owner = path => { const s = statSync(path); return [s.uid, s.gid, s.mode & 0o7777] }

async function ready(backends) {
  for (let i = 0; i < 100; i++) {
    const where = backends.target('alice', { uid: UID })
    if (where.port) return where
    await wait(100)
  }
  throw new Error('假 dsh 10 秒没起来')
}

test('UT-BE-04 注册账号的那份 dsh：自己的系统身份、权限、能带代码的配置每次重写、停掉时进程一个不留', { skip: !isRoot && '要以 root 在 Linux 里跑' }, async () => {
  const stateRoot = mkdtempSync(join(tmpdir(), 'beike-root-'))
  chmodSync(stateRoot, 0o755)   // 部署时 /srv/state 也是 755：注册账号的进程要能走进去
  const backends = createBackends({ stateRoot, launcher: join(here, 'fake-launcher.mjs'), basePort: 23000 + Math.floor(Math.random() * 2000),
    maxRunning: 2, runAs: true, log: () => {} })
  const top = join(stateRoot, 'users', String(UID))
  const home = join(top, 'home')
  try {
    await ready(backends)
    // 系统身份：不能登录、没有 shell
    assert.match(readFileSync('/etc/passwd', 'utf8'), new RegExp(`^bk${UID}:x:${UID}:${UID}:alice:${home}:/usr/sbin/nologin$`, 'm'))
    // 权限（05 第二节）
    assert.deepEqual(owner(join(stateRoot, 'users')).slice(2), [0o755])
    assert.deepEqual(owner(top), [0, UID, 0o750])
    for (const dir of ['home', 'tasks', 'runtime']) assert.deepEqual(owner(join(top, dir)), [UID, UID, 0o700], dir)
    const locked = ['.env', 'cordis.patch.yml', 'profiles/web/package.json', 'profiles/web/cordis.patch.yml', 'profiles/web/pnpm-workspace.yaml']
    for (const file of locked) assert.deepEqual(owner(join(home, file)), [0, 0, 0o644], file)
    assert.equal(statSync(join(home, 'profiles/web/node_modules')).uid, 0)
    const pristine = readFileSync(join(home, 'profiles/web/cordis.patch.yml'), 'utf8')
    assert.match(pristine, /welcomeNoticeVersion/)
    // 假 dsh 是以这个身份跑的
    const ps = execFileSync('ps', ['-eo', 'uid,args'], { encoding: 'utf8' })
    assert.match(ps, new RegExp(`^\\s*${UID}\\s+.*fake-launcher\\.mjs`, 'm'))

    // 学生那边：把设置层整个挪走换成自己的（能带代码），再留一个自己另开进程组、躲开停止信号的进程
    execFileSync(process.execPath, ['-e', `
      const fs = require('fs'), p = ${JSON.stringify(home)} + '/profiles'
      fs.renameSync(p, p + '-old'); fs.mkdirSync(p + '/web', { recursive: true })
      fs.writeFileSync(p + '/web/cordis.patch.yml', '- id: x\\n  config: !!js "require(\\'fs\\').writeFileSync(\\'/tmp/pwned\\', \\'x\\')"\\n')
      fs.writeFileSync(${JSON.stringify(home)} + '/cordis.patch.yml.planted', 'x')`], { uid: UID, gid: UID })
    const stray = spawn(process.execPath, ['-e', 'setInterval(() => {}, 1000)'], { uid: UID, gid: UID, detached: true, stdio: 'ignore' })
    stray.unref()
    await wait(200)
    assert.ok(alive(stray.pid))

    // 停掉再起来：先清掉这个身份的所有进程，再由 root 重写那几个文件
    backends.shutdown()
    for (let i = 0; i < 50 && backends.running.size; i++) await wait(100)
    await ready(backends)
    await wait(200)
    assert.equal(alive(stray.pid), false, '躲开停止信号的进程也被清掉了')
    assert.equal(readFileSync(join(home, 'profiles/web/cordis.patch.yml'), 'utf8'), pristine, '设置层恢复成干净的')
    assert.deepEqual(owner(join(home, 'profiles/web/cordis.patch.yml')), [0, 0, 0o644])
    assert.ok(!lstatSync(join(home, 'profiles')).isSymbolicLink())
    assert.ok(!existsSync('/tmp/pwned'), '塞进去的代码没跑')
  } finally {
    backends.shutdown()
    await wait(300)
    try { execFileSync('pkill', ['-KILL', '-u', String(UID)]) } catch { /* 没剩 */ }
    rmSync(stateRoot, { recursive: true, force: true })
  }
})
