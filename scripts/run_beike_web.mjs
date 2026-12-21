// 备课系统网页版（教案、PPT、游戏三个并列工作区）的启动器。Mac 本地和服务器容器里用的是同一份。
//
//   node scripts/run_beike_web.mjs [--port 3090] [--host 127.0.0.1] [--trusted-host 域名:端口]…
//                                            [--task demo-lesson] [--home home-beike] [--open-browser]
//
// 一个进程是一位老师的“我的备课”：每节课一个文件夹（备课目录/<教师>/<课的编号>），就是侧边栏里的一个工作区，
// 这节课的对话都建在它的文件夹里（dsh-plugins/beike-lessons，每课一个课包）。
// 教师编号取 BEIKE_OWNER_ID，不设时用 demo；--task 或 BEIKE_TASK_ID 是第一节课（默认打开的那节）的编号，不设时用 demo-lesson。
//
// 各处位置默认放在仓库里的 .local/（不进 git；scripts/setup_dsh.sh 把 dsh 装到 .local/dsh）；在服务器上用环境变量指到实际位置：
//   BEIKE_DSH_REPO        dsh 源码，要已经装好依赖、编译过（默认 .local/dsh；版本见 DSH_VERSION）
//   BEIKE_LOCAL_DIR       本机数据的总目录（默认 .local）：下面三项不设时都放在这里
//   BEIKE_DSH_HOME        dsh 的数据（会话、设置；默认 <本机数据>/<--home>）
//   BEIKE_TASKS_DIR       备课目录：各位老师的课的文件夹的上两级（默认 <本机数据>/beike-tasks）
//   BEIKE_TASK_ROOT       备课工具的运行记录（默认 beike-dsh/data/chain/_runtime/tasks）
//   BEIKE_OFFICE_RUNTIME  dsh 做 Word/PPT 用的办公运行时；设成空字符串表示不用，
//                         改用本机 Python 里装好的 python-docx（默认 <本机数据>/office-runtime/primary-runtime，没有就不用）
//   BEIKE_FONT_DIR        打印素材（词卡 PDF）另找字体的文件夹。不用设：仓库自带 third_party/fonts（思源黑体、文鼎楷体、霞鹜文楷，
//                         和服务器系统里装的是同一批文件，两边排出来一模一样）
//   DEEPSEEK_API_KEY      模型密钥；Mac 上不设时读 ~/.dsh/.credentials.yaml
//   BEIKE_WEB_TOKEN_FILE  dsh 这次启动的登录口令写到哪（默认 dsh 数据目录下的 .beike-web-token，只有自己能读）：
//                         服务器上的登录门（deploy/m1-web/gate.mjs）拿它替登录了的人办 dsh 的登录
//   BEIKE_LOCKDOWN        设成 1：自己注册的账号用的收紧配置（config/dsh-beike-lockdown.patch.yml：关终端、插件管理、自动化任务；
//                         模式里去掉命令行、后台任务和技能，也不挂办公技能）。登录门给注册的账号启动时设
//
// 配置文件里不写死路径：config/dsh-beike-workspaces.patch.yml 里的 @BEIKE_DSH@ 在启动时
// 换成本机 beike-dsh 的实际位置，生成到 dsh 数据目录下的 beike-effective/ 里再交给 dsh。
import { createRequire } from 'node:module'
import { randomUUID } from 'node:crypto'
import {
  chmodSync, copyFileSync, existsSync, mkdirSync, readdirSync, readFileSync, realpathSync, statSync, unlinkSync, writeFileSync,
} from 'node:fs'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { execFileSync, spawn } from 'node:child_process'
import { LOCKED_TOOLS, withoutPlugins } from './beike_lockdown.mjs'

const project = resolve(dirname(fileURLToPath(import.meta.url)), '..')   // beike-dsh
const local = resolve(process.env.BEIKE_LOCAL_DIR || join(project, '.local'))
const repo = process.env.BEIKE_DSH_REPO || join(project, '.local', 'dsh')

let apiKey = process.env.DEEPSEEK_API_KEY
if (!apiKey) {
  // 只有 Mac 本地会走到这里：密钥存在 dsh 自己的凭据文件里
  try {
    const yaml = createRequire(join(repo, 'package.json'))('js-yaml')
    const saved = readFileSync(join(process.env.HOME || '', '.dsh', '.credentials.yaml'), 'utf8')
    apiKey = yaml.load(saved).refs?.DEEPSEEK_API_KEY
  } catch { /* 只用环境变量部署时没有这个文件 */ }
}
if (!apiKey) throw new Error('没找到 DeepSeek 的 API key。')

const argv = process.argv.slice(2)
const option = (name, fallback) => {
  const at = argv.indexOf(name)
  return at >= 0 ? argv[at + 1] : fallback
}
const options = name => argv.flatMap((arg, i) => arg === name && argv[i + 1] ? [argv[i + 1]] : [])
const port = option('--port', '3090')
const host = option('--host', '127.0.0.1')

const valid = /^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/
const owner = process.env.BEIKE_OWNER_ID || 'demo'
const task = option('--task', process.env.BEIKE_TASK_ID || 'demo-lesson')
const homeName = option('--home', 'home-beike')
if (!valid.test(owner) || !valid.test(task)) throw new Error('教师编号或任务编号不合法。')
if (!valid.test(homeName)) throw new Error('--home 只能是一个目录名。')

// 第一节课的文件夹（教案、PPT、游戏、资料）。别的课由网页上“新建一节课”建（beike-lessons）。
const tasksDir = resolve(process.env.BEIKE_TASKS_DIR || join(local, 'beike-tasks'))
const cwd = join(tasksDir, owner, task)
for (const dir of ['教案', 'PPT', '游戏', '资料']) mkdirSync(join(cwd, dir), { recursive: true })
const taskRoot = process.env.BEIKE_TASK_ROOT || join(project, 'data/chain/_runtime/tasks')

// dsh 的会话只能在自己的“工作区”文件夹里写文件，新会话默认建在“默认工作区”。
// 所以启动前把第一节课的文件夹登记成 dsh 的默认工作区（名字用课包里记的课名）。
const home = process.env.BEIKE_DSH_HOME || join(local, homeName)
registerTaskFolder(join(home, 'storages', 'workspace.json'), realpathSync(cwd), packTitle(join(taskRoot, owner, task)) || '第一节课')

// 同一份 dsh 数据同时只跑一个：上次没关掉的先停掉，再运行这条命令就等于重启，不会“端口被占”
const pidFile = join(home, 'beike-web.pid')
stopPrevious(pidFile)

// 按本机实际位置生成给 dsh 的配置
const effective = join(home, 'beike-effective')
mkdirSync(effective, { recursive: true })
const lockdown = process.env.BEIKE_LOCKDOWN === '1'
const workspacesPatch = join(effective, 'workspaces.patch.yml')
const workspaces = readFileSync(join(project, 'config/dsh-beike-workspaces.patch.yml'), 'utf8').replaceAll('@BEIKE_DSH@', project)
writeFileSync(workspacesPatch, lockdown ? withoutPlugins(workspaces, LOCKED_TOOLS) : workspaces)
const officePatch = join(effective, 'office.patch.yml')
writeFileSync(officePatch, lockdown ? '[]\n' : officeRows(process.env.BEIKE_OFFICE_RUNTIME ?? join(local, 'office-runtime', 'primary-runtime')))
// 教案写作规范每次启动时从定稿摘一份：每节课的“资料”里放一份，新建的课从这里拷（beike-lessons）
const writingSpecFile = join(effective, '教案写作规范.md')
writeFileSync(writingSpecFile, writingSpec())
for (const lesson of readdirSync(join(tasksDir, owner))) {
  const folder = join(tasksDir, owner, lesson)
  if (/^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/.test(lesson) && statSync(folder).isDirectory()) {
    mkdirSync(join(folder, '资料'), { recursive: true })
    copyFileSync(writingSpecFile, join(folder, '资料', '教案写作规范.md'))
  }
}

const env = {
  ...process.env,
  DEEPSEEK_API_KEY: apiKey,
  DSH_HOME: home,
  DSH_TELEMETRY_MODE: 'DISABLED',
  PATH: `${join(repo, 'node_modules/.bin')}:${process.env.PATH}`,
  BEIKE_OWNER_ID: owner,
  BEIKE_TASK_ID: task,
  BEIKE_TASK_ROOT: taskRoot,
  // 每课一个课包：工具、小工具按“这个对话在哪节课里”找课的文件夹（备课目录/<教师>/<课的编号>）
  BEIKE_TASKS_DIR: realpathSync(tasksDir),
  BEIKE_WRITING_SPEC: writingSpecFile,
  // 老配置（没有 BEIKE_TASKS_DIR 的工具）用的第一节课
  BEIKE_TASK_DIR: realpathSync(cwd),
}
const args = [join(repo, 'apps/cli/lib/bin.js'), '--profile', 'web',
  '--patch', join(project, 'config/dsh-beike-base.patch.yml'),
  '--patch', officePatch,
  '--patch', workspacesPatch,
  ...(lockdown ? ['--patch', join(project, 'config/dsh-beike-lockdown.patch.yml')] : []),
  '--host', host, '--port', port]
for (const authority of options('--trusted-host')) args.push('--trusted-host', authority)
if (!argv.includes('--open-browser')) args.push('--no-open')

// dsh 启动时把带登录口令的地址打出来：照常打到屏幕（日志）上，同时把口令记进 tokenFile 给登录门用
const tokenFile = process.env.BEIKE_WEB_TOKEN_FILE || join(home, '.beike-web-token')
const child = spawn(process.execPath, args, { cwd, env, stdio: ['inherit', 'pipe', 'pipe'] })
for (const [from, to] of [[child.stdout, process.stdout], [child.stderr, process.stderr]]) {
  from.on('data', (chunk) => {
    to.write(chunk)
    const found = String(chunk).match(/[?&]token=([A-Za-z0-9_-]{20,})/)
    if (found) {
      writeFileSync(tokenFile, found[1], { mode: 0o600 })
      chmodSync(tokenFile, 0o600)
    }
  })
}
writeFileSync(pidFile, String(process.pid))
for (const signal of ['SIGINT', 'SIGTERM']) process.on(signal, () => child.kill(signal))
child.on('error', error => { console.error(error.message); process.exitCode = 1 })
child.on('exit', code => {
  process.exitCode = code ?? 1
  try { if (readFileSync(pidFile, 'utf8') === String(process.pid)) unlinkSync(pidFile) } catch { /* 已被新启动的那份接管 */ }
})

/** dsh 的办公技能；有和本机平台对得上的办公运行时就挂上，没有就让技能用本机 Python。 */
function officeRows(runtime) {
  const rows = ['- insert:', '    - id: skill-office', "      name: '@deepseek-ai/dsh-skill-office'"]
  if (runtime && existsSync(join(runtime, 'runtime.json'))) {
    rows.push('    - id: workspace-dependencies', "      name: '@deepseek-ai/dsh-tool-workspace-dependencies'",
      '      config:', `        source: '${runtime}'`)
  }
  return rows.join('\n') + '\n'
}

/** 停掉上次用同一份 dsh 数据启动、还没关的那一份。只认本启动器，别的进程不碰。 */
function stopPrevious(file) {
  let pid
  try { pid = Number(readFileSync(file, 'utf8')) } catch { return }
  if (!Number.isInteger(pid) || pid <= 0 || pid === process.pid) return
  let command = ''
  try { command = execFileSync('ps', ['-o', 'command=', '-p', String(pid)], { encoding: 'utf8' }) } catch { return }
  if (!command.includes('run_beike_web.mjs')) return
  console.log('上次启动的还开着，先把它停掉……')
  try { process.kill(pid, 'SIGTERM') } catch { return }
  const pause = new Int32Array(new SharedArrayBuffer(4))
  for (let waited = 0; waited < 10000; waited += 200) {
    try { process.kill(pid, 0) } catch { return }
    Atomics.wait(pause, 0, 0, 200)
  }
  throw new Error(`上次启动的那一份（进程 ${pid}）停不下来，请在它的终端里按 Ctrl+C。`)
}

/**
 * 把任务文件夹登记进 dsh 的工作区表，并设为默认。dsh 还没启动过时新建这张表；
 * 已有的表只补登记、改默认，不动别的工作区和会话。
 */
function registerTaskFolder(file, path, title) {
  const now = new Date().toISOString()
  let data
  try {
    data = JSON.parse(readFileSync(file, 'utf8'))
  } catch {
    data = { unit: { name: 'workspace', version: 2 },
      global: { initialized: true, workspaceIds: [], archivedSessionIds: [], pinnedSessionIds: [] },
      tables: { workspaces: {} } }
  }
  const rows = data.tables.workspaces
  let id = Object.keys(rows).find(key => rows[key].path === path)
  if (id === undefined) {
    id = randomUUID()
    rows[id] = { path, title, sessionIds: [], createdAt: now, updatedAt: now }
    data.global.workspaceIds.push(id)
  }
  data.global.defaultWorkspaceId = id
  mkdirSync(dirname(file), { recursive: true })
  writeFileSync(file, JSON.stringify(data, null, 2))
}

/** 课包里记的课名（运行目录 lesson/meta.json）；没起过名是空的。 */
function packTitle(runtime) {
  try {
    return String(JSON.parse(readFileSync(join(runtime, 'lesson', 'meta.json'), 'utf8')).title || '').replace(/\s+/g, ' ').trim().slice(0, 30)
  } catch {
    return ''
  }
}

/** 从《教案智能体设计说明（定稿）》里摘出给智能体用的部分：模板、四类内容、逐节说明、最后检查。 */
function writingSpec() {
  const text = readFileSync(join(project, 'docs/教案智能体设计说明_定稿.md'), 'utf8')
  const cut = (from, to) => {
    const start = text.indexOf(from)
    if (start < 0) throw new Error(`定稿里找不到“${from}”`)
    const end = text.indexOf(to, start)
    return text.slice(start, end < 0 ? undefined : end)
  }
  return '# 教案写作规范\n\n摘自《教案智能体设计说明（定稿）》第一、二、三、五部分。'
    + '括号里的地图编号是给开发看的，写教案和跟学生说话时都不要出现。\n\n'
    + cut('## 一、规范后的模板', '## 四、') + cut('## 五、最后检查', '## 附录 A')
}
