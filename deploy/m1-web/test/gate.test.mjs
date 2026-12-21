// 登录门（gate.mjs）：用户名和密码登录，在别人的设备上也能打开。
// 后面接一个假的 dsh：跟真的一样——用这次启动的口令换 cookie，没有 cookie 一律 401，WebSocket 也要 cookie。
// 账号用 gate-user.mjs 建（测试里密码从标准输入给，是测试自己随手生成的）。
import test from 'node:test'
import assert from 'node:assert/strict'
import { randomBytes } from 'node:crypto'
import { readFileSync, statSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { COOKIE, LOGO_PATH, takeKeys } from '../gate.mjs'
import { setup, PASSWORD } from './helpers.mjs'
import { TEAM, renderPage } from '../page.mjs'

test('账号工具：只存加盐的摘要；两遍不一样、太短、和用户名一样都不改', async () => {
  const t = await setup()
  try {
    assert.match(t.user('add', 'root', `${PASSWORD}\n${PASSWORD}\n`).stdout, /账号 root 建好了/)
    const file = readFileSync(join(t.dir, 'gate', 'users.json'), 'utf8')
    assert.ok(!file.includes(PASSWORD), '文件里没有明文密码')
    assert.match(file, /"scrypt": "N=16384,r=8,p=1"/)
    assert.equal(statSync(join(t.dir, 'gate', 'users.json')).mode & 0o777, 0o600, '只有自己能读')
    assert.match(t.user('add', 'root', `${PASSWORD}\nxxx${PASSWORD}\n`).stderr, /两遍不一样[\s\S]*没改/)
    assert.match(t.user('add', 'alice', 'short\nshort\n').stderr, /密码至少 8 位，刚才收到 5 位/)
    assert.match(t.user('add', 'alice', '\n\n').stderr, /没收到密码。如果开着中文输入法，先切成英文/)
    assert.match(t.user('add', 'teacher01', 'teacher01\nteacher01\n').stderr, /不能和用户名一样/)
    assert.match(t.user('add', 'a b', '').stderr, /用户名只能用/)
    assert.match(t.user('list').stdout, /^root（/)
  } finally { t.close() }
})

test('没登录：打开网页跳到登录页，接口给 401，WebSocket 连不上；还没有账号时说清楚', async () => {
  const t = await setup()
  try {
    const page = await t.ask('/?token=old-link', { headers: { accept: 'text/html' } })
    assert.equal(page.status, 303)
    assert.equal(page.headers.location, '/login?next=%2F', '旧的登录链接里的口令不带到登录页的地址里')
    assert.equal((await t.ask('/api/sessions')).status, 401)
    assert.doesNotMatch(await t.socket(''), /101/)
    const form = await t.ask('/login')
    assert.match(form.text, /用户名[\s\S]*密码[\s\S]*记住我 30 天/)
    assert.match((await t.login('root', 'whatever-123')).text, /还没有账号：请管理员先建一个/)
    assert.equal(t.dsh.seen.length, 0, '没登录的请求一个也没到 dsh')
  } finally { t.close() }
})

test('登录：错的不进、对的进；不勾“记住我”关浏览器就退出，勾了记 30 天；dsh 的 cookie 浏览器拿不到', async () => {
  const t = await setup()
  try {
    t.user('add', 'root', `${PASSWORD}\n${PASSWORD}\n`)
    const wrong = await t.login('root', 'not-the-password')
    assert.equal(wrong.status, 401)
    assert.match(wrong.text, /用户名或密码不对/)
    assert.equal(wrong.headers['set-cookie'], undefined)
    const ok = await t.login('root', PASSWORD, '&next=%2Fsession%2Fabc')
    assert.equal(ok.status, 303)
    assert.equal(ok.headers.location, '/session/abc', '登录完回到原来要去的地方')
    assert.match(String(ok.headers['set-cookie']), new RegExp(`^${COOKIE}=v1\\.[^;]+; Path=/; HttpOnly; SameSite=Lax$`), '不勾记住我：没有 Max-Age')
    const remembered = await t.login('root', PASSWORD, '&remember=on')
    assert.match(String(remembered.headers['set-cookie']), /Max-Age=2592000/)
    const outside = await t.login('root', PASSWORD, '&next=%2F%2Fevil.example')
    assert.equal(outside.headers.location, '/', '只跳站内地址')
    const me = await t.ask('/__gate/me', { headers: { cookie: t.cookie(ok) } })
    assert.deepEqual(JSON.parse(me.text), { user: 'root', admin: true })   // root 是负责人账号，也是管理员
    const home = await t.ask('/', { headers: { cookie: t.cookie(ok) } })
    assert.match(home.text, /dsh 页面 \//)
    assert.ok(!String(home.headers['set-cookie'] || '').includes('dsh-auth-'), '浏览器拿不到 dsh 的 cookie')
  } finally { t.close() }
})

test('登录了：页面、提交、WebSocket 都转给 dsh，带的是 dsh 的 cookie 不是门的；旧登录链接去掉口令再进；退出登录', async () => {
  const t = await setup()
  try {
    t.user('add', 'root', `${PASSWORD}\n${PASSWORD}\n`)
    const mine = t.cookie(await t.login('root', PASSWORD))
    const posted = await t.ask('/api/save', { method: 'POST', body: '{"a":1}', headers: { cookie: `${mine}; other=1` } })
    assert.equal(posted.text, '收到：{"a":1}')
    const forwarded = t.dsh.seen.filter(s => !s.url.includes('token='))
    assert.ok(forwarded.every(s => s.cookie.includes('dsh-auth-') && !s.cookie.includes(COOKIE + '=')), JSON.stringify(forwarded))
    assert.ok(forwarded.some(s => s.cookie.includes('other=1')), '别的 cookie 照样带过去')
    assert.match(await t.socket(`Cookie: ${mine}\r\n`), /101[\s\S]*回声：你好/)
    const old = await t.ask('/?token=old-link', { headers: { cookie: mine } })
    assert.equal(old.status, 303)
    assert.equal(old.headers.location, '/')
    const out = await t.ask('/logout', { headers: { cookie: mine } })
    assert.equal(out.headers.location, '/login')
    assert.match(String(out.headers['set-cookie']), /Max-Age=0/)
  } finally { t.close() }
})

test('改密码、删账号：原来的登录作废；dsh 重启换了钥匙：门换一个新 cookie，用户不用重新登录', async () => {
  const t = await setup()
  try {
    t.user('add', 'root', `${PASSWORD}\n${PASSWORD}\n`)
    const mine = t.cookie(await t.login('root', PASSWORD))
    assert.equal((await t.ask('/', { headers: { cookie: mine } })).status, 200)
    t.dsh.server.generation = 2   // dsh 那边的 cookie 作废了
    t.dsh.server.token = randomBytes(24).toString('base64url')
    writeFileSync(join(t.dir, 'token'), t.dsh.server.token)
    assert.equal((await t.ask('/', { headers: { cookie: mine } })).status, 200, '门自己换了新的')
    t.user('passwd', 'root', 'brand-new-pass-1\nbrand-new-pass-1\n')
    assert.equal((await t.ask('/api/x', { headers: { cookie: mine } })).status, 401, '改了密码，旧登录作废')
    const again = t.cookie(await t.login('root', 'brand-new-pass-1'))
    t.user('remove', 'root')
    assert.equal((await t.ask('/api/x', { headers: { cookie: again } })).status, 401, '删了账号，登录作废')
  } finally { t.close() }
})

test('猜密码：同一个地址错 5 次锁 10 分钟（对的也进不去），过了 10 分钟再试', async () => {
  const t = await setup()
  try {
    t.user('add', 'root', `${PASSWORD}\n${PASSWORD}\n`)
    for (let i = 0; i < 5; i += 1) assert.equal((await t.login('root', 'guess-' + i)).status, 401)
    const locked = await t.login('root', PASSWORD)
    assert.equal(locked.status, 429)
    assert.match(locked.text, /试错太多次了，10 分钟后再试/)
    t.tick(10 * 60 * 1000 + 1)
    assert.equal((await t.login('root', PASSWORD)).status, 303)
  } finally { t.close() }
})

test('终端里输密码：粘贴时终端加的隐藏控制符、方向键不算进密码；退格删一个；回车结束', () => {
  const keys = (...chunks) => {
    const state = { value: '', escape: '', done: false, cancel: false, stars: 0, erase: 0 }
    for (const chunk of chunks) { takeKeys(state, chunk); if (state.done) break }
    return state
  }
  assert.equal(keys('\u001b[200~Abc12345\u001b[201~', '\r').value, 'Abc12345', '粘贴')
  assert.equal(keys('Abc', '\u001b[D', '123x\u007f45', '\r').value, 'Abc12345', '方向键不算、退格删一个')
  const typed = keys('Abc12345\r', 'leftover')
  assert.equal(typed.value, 'Abc12345')
  assert.equal(typed.done, true)
  assert.equal(keys('\r').value, '', '什么都没收到')
  assert.equal(keys('ab\u0003').cancel, true, 'Ctrl+C 不改了')
})


test('UT-GATE-09 登录、注册页：1＋X 宣传版、靓中文标志；开源版不带团队名单和软著证书；标志、网页图标不用登录就能取，只给这几个文件', async () => {
  const t = await setup()
  try {
    const form = await t.ask('/login')
    assert.match(form.text, /专业有深度，[\s\S]*创作无边界/)
    assert.match(form.text, /「1」专业底色[\s\S]*「X」无限可能/)
    assert.match(form.text, /<span class="team">北京语言大学 · 梁宇教授团队开源项目<\/span>/)
    assert.match(form.text, /<div class="stage" aria-hidden="true"><canvas><\/canvas><\/div>/, "1＋X 的动画（星轨）")
    assert.match(form.text, /src="\/__gate\/logo\.webp"/)
    assert.doesNotMatch(form.text, /软著|certificate|certbox/, '开源版登录页不放软著证书和说明（登记号写在 README）')
    assert.match(form.text, /用户名[\s\S]*密码[\s\S]*记住我 30 天/, '表单照旧')
    assert.match(form.text, /input\[type=password\][\s\S]*aria-label', '显示密码'[\s\S]*input\.type = show \? 'text' : 'password'/, '密码框有小眼睛')
    assert.doesNotMatch(form.text, /研发团队|class="crew"|class="face"/, '团队名单留空：整行不显示')
    assert.match(form.text, /「1」专业底色[\s\S]*<i class="op" aria-label="加">＋<\/i>[\s\S]*「X」无限可能[\s\S]*＝<\/i>[\s\S]*懂你所教[\s\S]*造你所想/, '说明卡一行读成 1＋X＝…')
    assert.notEqual((await t.ask('/__gate/certificate.webp')).status, 200, '证书图不在仓库里，也不给这个地址')
    assert.notEqual((await t.ask('/__gate/team/nobody.webp')).status, 200, '没有的照片不给')
    assert.doesNotMatch(form.text, /https?:\/\//, '不连外网：不引外部脚本、字体')
    for (const [path, type] of [[LOGO_PATH, 'image/webp'], ['/__gate/logo-light.webp', 'image/webp'], ['/__gate/icon.png', 'image/png'],
      ['/favicon.svg', 'image/svg+xml'], ['/favicon-dark.svg', 'image/svg+xml'],
      ['/manifest.webmanifest', 'application/manifest+json']]) {
      const got = await t.ask(path)
      assert.equal(got.status, 200, path)
      assert.equal(got.headers['content-type'], type, path)
      assert.equal(got.headers['x-content-type-options'], 'nosniff', path)
    }
    assert.match((await t.ask('/favicon.svg')).text, /data:image\/png;base64,/, 'dsh 的鲸鱼图标换成靓中文的')
    const manifest = JSON.parse((await t.ask('/manifest.webmanifest')).text)
    assert.equal(manifest.name, '靓中文 · 备课智能体')
    assert.doesNotMatch(JSON.stringify(manifest), /DeepSeek|DSH/)
    for (const path of ['/__gate/logo.webp/../gate.mjs', '/__gate/gate.mjs', '/__gate/logo.png', '/__gate/secret', '/__gate/../page.mjs']) {
      const other = await t.ask(path)
      assert.notEqual(other.status, 200, path)
      assert.doesNotMatch(other.text, /createGate|renderPage|scrypt/, path)
    }
    assert.equal((await t.ask(LOGO_PATH, { method: 'POST' })).status, 401, '只认 GET、HEAD')
    assert.equal(t.dsh.seen.length, 0, '取图不经过 dsh')
  } finally { t.close() }
})

test('UT-GATE-09b 部署的人自己填团队名单：有照片放照片（地址带指纹），没照片显示姓氏圆圈，lead 的排前面', () => {
  const photo = '/__gate/team/wang.webp'
  TEAM.push({ name: '赵一', note: '某某大学' , photo: 'zhao' }, { name: '王二', note: '某某大学 · 教授', photo: 'wang', lead: true })
  try {
    const html = renderPage({ inner: '', hero: true, assets: new Map([[photo, { body: Buffer.alloc(1), type: 'image/webp', tag: 'abcd1234' }]]) })
    assert.match(html, /<section class="crew" aria-label="研发团队">[\s\S]*王二[\s\S]*赵一/, 'lead 在前')
    assert.match(html, /<img class="face" src="\/__gate\/team\/wang\.webp\?v=abcd1234" alt="王二"[^>]*><b>王二<\/b><span>某某大学 · 教授/)
    assert.match(html, /<i class="face" aria-hidden="true">赵<\/i><b>赵一<\/b>/, '没有照片的显示姓氏圆圈')
  } finally { TEAM.length = 0 }
  assert.doesNotMatch(renderPage({ inner: '', hero: true }), /class="crew"/, '名单空了整行不显示')
})
