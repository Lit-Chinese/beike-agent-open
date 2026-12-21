// P0：启动器 scripts/run_beike_web.mjs（docs/spec/09_单元测试计划.md 4.13：UT-LAUNCH-02/05/07/08）。
// 用一个假的 dsh（只把收到的参数和环境写下来、打印一行带口令的地址、然后挂着），全在临时目录里，不起真的 dsh、不用真密钥。
import test from 'node:test'
import assert from 'node:assert/strict'
import { spawn, spawnSync } from 'node:child_process'
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, statSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..')
const LAUNCHER = join(ROOT, 'scripts', 'run_beike_web.mjs')
const TOKEN = 'fakeToken_' + 'x'.repeat(30)

const FAKE_DSH = `
import { writeFileSync } from 'node:fs'
import { join } from 'node:path'
const keep = ['DSH_HOME', 'DSH_TELEMETRY_MODE', 'BEIKE_TASKS_DIR', 'BEIKE_TASK_DIR', 'BEIKE_OWNER_ID', 'BEIKE_TASK_ID', 'BEIKE_WRITING_SPEC', 'DEEPSEEK_API_KEY']
writeFileSync(join(process.env.DSH_HOME, 'fake-dsh.json'), JSON.stringify({ argv: process.argv.slice(2), cwd: process.cwd(),
  env: Object.fromEntries(keep.map(k => [k, process.env[k]])) }))
console.log('dsh web ready: http://127.0.0.1:3999/?token=${TOKEN}')
setInterval(() => {}, 1000)
process.on('SIGTERM', () => process.exit(0))
`

function sandbox() {
  const dir = mkdtempSync(join(tmpdir(), 'beike-launch-'))
  const repo = join(dir, 'dsh')
  mkdirSync(join(repo, 'apps', 'cli', 'lib'), { recursive: true })
  writeFileSync(join(repo, 'apps', 'cli', 'lib', 'bin.js'), FAKE_DSH)
  writeFileSync(join(repo, 'package.json'), '{"type": "module"}')
  const env = { PATH: process.env.PATH, HOME: dir, BEIKE_DSH_REPO: repo, BEIKE_LOCAL_DIR: join(dir, 'local'),
    BEIKE_TASK_ROOT: join(dir, 'runtime'), BEIKE_OFFICE_RUNTIME: '', DEEPSEEK_API_KEY: 'fake-key-for-test' }
  const home = join(dir, 'local', 'home-beike')
  return { dir, repo, env, home, close: () => rmSync(dir, { recursive: true, force: true }) }
}

async function launch(box, extraEnv = {}, args = []) {
  const child = spawn(process.execPath, [LAUNCHER, '--port', '3999', ...args], { env: { ...box.env, ...extraEnv }, stdio: ['ignore', 'pipe', 'pipe'] })
  let out = ''
  child.stdout.on('data', d => { out += d })
  child.stderr.on('data', d => { out += d })
  const tokenFile = join(box.home, '.beike-web-token')
  for (let i = 0; i < 100 && !existsSync(tokenFile); i++) await new Promise(r => setTimeout(r, 100))
  const stop = () => new Promise((resolve) => {
    if (child.exitCode !== null) return resolve()
    child.on('exit', resolve)
    child.kill('SIGTERM')
  })
  return { child, tokenFile, out: () => out, stop, seen: () => JSON.parse(readFileSync(join(box.home, 'fake-dsh.json'), 'utf8')) }
}

const alive = pid => { try { process.kill(pid, 0); return true } catch { return false } }

test('UT-LAUNCH-02 教师编号、课的编号、--home 不合规矩：报错，不启动', () => {
  const box = sandbox()
  try {
    for (const [extra, args, message] of [
      [{ BEIKE_OWNER_ID: 'a/b' }, [], /教师编号或任务编号不合法/],
      [{ BEIKE_OWNER_ID: '../x' }, [], /教师编号或任务编号不合法/],
      [{}, ['--task', 'x y'], /教师编号或任务编号不合法/],
      [{}, ['--home', '../escape'], /--home 只能是一个目录名/],
    ]) {
      const run = spawnSync(process.execPath, [LAUNCHER, '--port', '3999', ...args], { env: { ...box.env, ...extra }, encoding: 'utf8', timeout: 20000 })
      assert.notEqual(run.status, 0, JSON.stringify(extra) + args)
      assert.match(run.stderr, message)
    }
    assert.ok(!existsSync(join(box.home, 'fake-dsh.json')), 'dsh 没被启动')
    assert.ok(!existsSync(join(box.dir, 'escape')), '没在外面建目录')
  } finally { box.close() }
})

test('UT-LAUNCH-05 收紧模式：去掉命令行等四个工具、不挂办公技能、加挂收紧补丁；不收紧时都在', async () => {
  for (const lockdown of [true, false]) {
    const box = sandbox()
    const run = await launch(box, lockdown ? { BEIKE_LOCKDOWN: '1' } : {})
    try {
      const seen = run.seen()
      const workspaces = readFileSync(join(box.home, 'beike-effective', 'workspaces.patch.yml'), 'utf8')
      const office = readFileSync(join(box.home, 'beike-effective', 'office.patch.yml'), 'utf8')
      const patches = seen.argv.filter((_, i, all) => all[i - 1] === '--patch')
      for (const id of ['tool-bash', 'tool-jobs', 'skill-filesystem', 'tool-skill']) {
        assert.equal(new RegExp(`- id: ${id}\\b`).test(workspaces), !lockdown, `${id}（收紧=${lockdown}）`)
      }
      assert.ok(!workspaces.includes('@BEIKE_DSH@'), '仓库位置都替换好了')
      assert.equal(office.trim() === '[]', lockdown, '收紧时办公技能补丁为空')
      assert.equal(patches.some(p => p.endsWith('dsh-beike-lockdown.patch.yml')), lockdown)
      assert.equal(seen.env.DSH_TELEMETRY_MODE, 'DISABLED')
    } finally { await run.stop(); box.close() }
  }
})

test('UT-LAUNCH-07 dsh 打出带口令的地址：口令写进口令文件（只有自己能读），日志照常打', async () => {
  const box = sandbox()
  const run = await launch(box)
  try {
    assert.ok(existsSync(run.tokenFile), run.out())
    assert.equal(readFileSync(run.tokenFile, 'utf8'), TOKEN)
    assert.equal(statSync(run.tokenFile).mode & 0o777, 0o600)
    assert.match(run.out(), /token=/, '地址照常打到日志（登录门那边的日志会滤掉）')
  } finally { await run.stop(); box.close() }
})

test('UT-LAUNCH-08 上次用同一份数据启动、还没关的那一份先停掉；pid 文件指着别的程序时不碰它', async () => {
  const box = sandbox()
  mkdirSync(box.home, { recursive: true })
  const keep = 'setInterval(() => {}, 1000)'
  const previous = spawn(process.execPath, ['-e', keep, 'run_beike_web.mjs'], { stdio: 'ignore' })
  const stranger = spawn(process.execPath, ['-e', keep, 'something-else'], { stdio: 'ignore' })
  try {
    await new Promise(r => setTimeout(r, 300))
    writeFileSync(join(box.home, 'beike-web.pid'), String(previous.pid))
    const first = await launch(box)
    assert.ok(existsSync(first.tokenFile), first.out())
    await new Promise(r => setTimeout(r, 300))
    assert.equal(alive(previous.pid), false, '上一份被停掉了')
    assert.match(first.out(), /上次启动的还开着，先把它停掉/)
    await first.stop()

    writeFileSync(join(box.home, 'beike-web.pid'), String(stranger.pid))
    const second = await launch(box)
    assert.ok(existsSync(second.tokenFile), second.out())
    assert.equal(alive(stranger.pid), true, '别的程序不碰')
    await second.stop()
  } finally {
    for (const p of [previous, stranger]) { try { p.kill('SIGKILL') } catch { /* 已停 */ } }
    box.close()
  }
})
