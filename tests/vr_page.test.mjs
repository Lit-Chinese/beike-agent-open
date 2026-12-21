// VR 场景课件网页里的互动积木（scripts/vr_scene_template.html）：在 jsdom 里把每一块点一遍。
// 网页用 scripts/vr_scene.py 现做一份（画图、找位置用假的）；jsdom 没有 WebGL，所以把嵌进去的 three.js 换成一个小替身，
// 只验互动：弹窗、加星、购物篮算钱、对话一句句往下走、做完出完成证书。用例编号见 docs/spec/09_单元测试计划.md 4.17。
import test from 'node:test'
import assert from 'node:assert/strict'
import { createRequire } from 'node:module'
import { execFileSync } from 'node:child_process'
import { mkdtempSync, readFileSync, rmSync, existsSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const here = dirname(fileURLToPath(import.meta.url))
const ROOT = join(here, '..')
let JSDOM = null
for (const root of [process.env.BEIKE_DSH_REPO, join(ROOT, '.local', 'dsh'), '/opt/dsh'].filter(Boolean)) {
  try { if (existsSync(join(root, 'package.json'))) { JSDOM = createRequire(join(root, 'package.json'))('jsdom').JSDOM; break } } catch { /* 下一个 */ }
}

const ACTIVITIES = [
  { type: 'observe' },
  { type: 'dialogue', at: '老板', student: '顾客', lines: [{ who: '老板', text: '欢迎光临！' }, { who: '顾客', text: '苹果多少钱一斤？' }, { who: '老板', text: '三块五一斤。' }] },
  { type: 'quiz', questions: [{ at: '苹果', ask: '这是什么？', options: ['苹果', '香蕉'], answer: '苹果' }, { ask: '苹果多少钱一斤？', options: ['三块五', '五块'], answer: '三块五' }] },
  { type: 'order', sentences: ['我/要/两斤/苹果'] },
  { type: 'fill', items: [{ text: '苹果多少钱一（）？', answer: '斤', choices: ['斤', '个'] }] },
  { type: 'shopping', budget: 20, list: [{ at: '苹果', qty: 2, measure: '斤', price: 3.5 }, { at: '西瓜', qty: 1, measure: '个', price: 8 }] },
  { type: 'challenge', count: 3 },
]

const BUILD = `
import io, json, sys, tempfile
from pathlib import Path
sys.path.insert(0, ${JSON.stringify(join(ROOT, 'scripts'))})
import vr_scene as V
from PIL import Image
half = len(sys.argv) > 3 and sys.argv[3] == "half"
def paint(prompt):   # 一色的图本来就接得上（一整圈）；"half"：左右颜色不同、补也补不上（半圈）
    b = io.BytesIO(); im = Image.new("RGB", (400, 200), (180, 120, 60))
    if half: im.paste((20, 60, 200), (200, 0, 400, 200))
    im.save(b, "PNG"); return b.getvalue()
def broken(image, mask, prompt): raise RuntimeError("没补上")
def depth(image):   # 假深度图：上黑（远）下白（近）
    b = io.BytesIO(); Image.linear_gradient("L").resize((720, 360)).convert("RGB").save(b, "PNG"); return b.getvalue()
where = {"苹果": (30, 70), "香蕉": (8, 60), "西瓜": (80, 68), "老板": (50, 55)}
items = [{"hanzi": "苹果", "english": "apple", "sentences": ["我要两斤苹果。"]}, {"hanzi": "香蕉"}, {"hanzi": "西瓜"}, {"hanzi": "老板"}]
settings = {"timer": True, **({"effects": False} if len(sys.argv) > 3 and sys.argv[3] == "calm" else {})}
style = "三次元" if len(sys.argv) > 3 and sys.argv[3] == "photo" else "二次元"
out = V.make_vr_scene(Path(sys.argv[1]), Path(sys.argv[1]) / "work", {"title": "买水果", "scene": "水果市场", "items": items,
                      "activities": json.loads(sys.argv[2]), "settings": settings, "style": style},
                      generate=paint, mend=broken, depth=depth, locate=lambda img, its: {i["hanzi"]: where.get(i["hanzi"]) for i in its})
print(Path(sys.argv[1]) / out["path"])
`

// jsdom 里没有 WebGL：给网页一个只记账、不画图的 three.js 替身
const THREE_STUB = `<script>
(() => {
  class Vector3 { constructor(x = 0, y = 0, z = 0) { this.x = x; this.y = y; this.z = z } clone() { return new Vector3(this.x, this.y, this.z) }
    copy(v) { this.x = v.x; this.y = v.y; this.z = v.z; return this } normalize() { const l = Math.hypot(this.x, this.y, this.z) || 1; this.x /= l; this.y /= l; this.z /= l; return this }
    project() { this.x = 0; this.y = 0; this.z = 0.5; return this } set(x, y, z) { this.x = x; this.y = y; this.z = z; return this }
    add(v) { this.x += v.x; this.y += v.y; this.z += v.z; return this } multiplyScalar(k) { this.x *= k; this.y *= k; this.z *= k; return this }
    lerp(v, k) { this.x += (v.x - this.x) * k; this.y += (v.y - this.y) * k; this.z += (v.z - this.z) * k; return this } toArray() { return [this.x, this.y, this.z] } }
  window.THREE = {
    Vector3, Scene: class { add() {} remove() {} }, Mesh: class { constructor(g, m) { this.scale = { x: 1 }; this.geometry = g; this.material = m; this.userData = {} } }, SphereGeometry: class {}, MeshBasicMaterial: class {},
    BufferGeometry: class { setAttribute(k, v) { (this.attributes ||= {})[k] = v } setIndex(i) { this.index = i } dispose() {} }, Float32BufferAttribute: class { constructor(a) { this.array = a } }, BufferAttribute: class { constructor(a) { this.array = a } },
    MeshStandardMaterial: class {}, PointsMaterial: class {}, Points: class { constructor(g) { this.geometry = g; this.visible = true } },
    CanvasTexture: class { constructor() { this.offset = { x: 0 } } }, RepeatWrapping: 1, Color: class { constructor() { this.r = this.g = this.b = 1 } convertSRGBToLinear() { return this } },
    HemisphereLight: class {}, DirectionalLight: class { constructor() { this.position = { set() {} } } },
    TextureLoader: class { load() { return {} } }, Raycaster: class { setFromCamera() {} intersectObject() { return [] } },
    PerspectiveCamera: class { constructor(fov, aspect) { this.fov = fov; this.aspect = aspect; this.position = new Vector3() } updateProjectionMatrix() {} lookAt() {} },
    WebGLRenderer: class { constructor() { this.domElement = document.createElement('canvas'); window.__renderers = (window.__renderers || 0) + 1 } setPixelRatio() {} setSize() {} render() {} setAnimationLoop(fn) { window.__frame = fn } },
    MathUtils: { degToRad: d => d * Math.PI / 180, radToDeg: r => r * 180 / Math.PI, clamp: (v, a, b) => Math.min(b, Math.max(a, v)) },
    SRGBColorSpace: 'srgb', BackSide: 1,
  }
})()
</script>`

function open(mode = 'full', activities = ACTIVITIES) {
  const dir = mkdtempSync(join(tmpdir(), 'beike-vr-page-'))
  const path = execFileSync('python3', ['-c', BUILD, dir, JSON.stringify(activities), mode], { encoding: 'utf8' }).trim()
  let html = readFileSync(path, 'utf8')
  const start = html.indexOf('<script>'), end = html.indexOf('</script>', start) + '</script>'.length   // 第一段脚本就是嵌进去的 three.js
  html = html.slice(0, start) + THREE_STUB + html.slice(end)
  const dom = new JSDOM(html, { runScripts: 'dangerously', pretendToBeVisual: true, url: 'http://localhost/' })
  const w = dom.window
  const vr = w.__vr
  const q = s => w.document.querySelector(s)
  const qa = s => [...w.document.querySelectorAll(s)]
  const click = node => node.dispatchEvent(new w.MouseEvent('click', { bubbles: true }))
  const spot = hz => vr.spotOf(hz)
  const buttonText = t => qa('button').find(b => b.textContent.includes(t))
  const next = () => click(buttonText('下一步'))
  return { w, vr, q, qa, click, spot, buttonText, next, close: () => { w.close(); rmSync(dir, { recursive: true, force: true }) } }
}

const skip = JSDOM ? false : '没有 jsdom（scripts/setup_dsh.sh 装好 dsh 才有）'

test('UT-VR-15 观察：点齐圆点、词卡带拼音英文；做完出“下一步”', { skip }, () => {
  const t = open()
  try {
    assert.equal(t.qa('#steps button').length, 7, '七步都在步骤条上')
    assert.match(t.q('#task .t').textContent, /（0\/4）/)
    t.click(t.spot('苹果').el)
    assert.equal(t.q('#card .hz span').textContent, '苹果')
    assert.equal(t.q('#card .py').textContent, 'píng guǒ')
    assert.equal(t.q('#card .en').textContent, 'apple')
    for (const hz of ['香蕉', '西瓜', '老板']) t.click(t.spot(hz).el)
    assert.match(t.q('#task .t').textContent, /（4\/4）/)
    assert.ok(t.buttonText('下一步：对话'), '做完出“下一步”')
  } finally { t.close() }
})

test('UT-VR-16 对话：点老板弹出对话，一句句往下，学生演的那句有录音、回放；说完加 2 颗星', { skip }, () => {
  const t = open()
  try {
    t.vr.goStep(1)
    assert.ok(t.spot('老板').el.classList.contains('guide'), '引导箭头指着老板')
    t.click(t.spot('香蕉').el)
    assert.ok(!t.q('#modal').classList.contains('open'), '点别的圆点不弹对话，只看词卡')
    t.click(t.spot('老板').el)
    assert.ok(t.q('#modal').classList.contains('open'))
    assert.equal(t.qa('.bubble').length, 1)
    t.click(t.buttonText('下一句'))
    assert.ok(t.q('.bubble.me'), '轮到学生：这句是“你来说”')
    assert.ok(t.buttonText('录音') && t.buttonText('回放') && t.buttonText('听示范'))
    assert.equal(t.vr.state.stars, 0)
    t.click(t.buttonText('我说完了'))
    t.click(t.buttonText('下一句'))
    assert.ok(t.buttonText('对话完成'))
    assert.equal(t.vr.state.stars, 2)
    assert.ok(t.vr.done.has(1))
  } finally { t.close() }
})

test('UT-VR-17 小测：挂在圆点上的题点圆点才弹；答错不加星、给提示，答对加星；按顺序弹的题用按钮开', { skip }, () => {
  const t = open()
  try {
    t.vr.goStep(2)
    t.click(t.spot('苹果').el)
    const wrong = t.qa('.choice').find(c => c.dataset.option === '香蕉')
    t.click(wrong)
    assert.ok(wrong.classList.contains('wrong'))
    assert.equal(t.vr.state.stars, 0)
    t.click(t.qa('.choice').find(c => c.dataset.option === '苹果'))
    assert.equal(t.vr.state.stars, 0, '错过一次再答对不加星')
    t.click(t.buttonText('继续'))
    t.click(t.buttonText('答下一题'))
    t.click(t.qa('.choice').find(c => c.dataset.option === '三块五'))
    assert.equal(t.vr.state.stars, 1, '一次答对加 1 颗星')
    assert.ok(t.vr.done.has(2))
  } finally { t.close() }
})

test('UT-VR-18 连词成句、选词填空：顺序错了不过，对了加星', { skip }, () => {
  const t = open()
  try {
    t.vr.goStep(3)
    t.click(t.buttonText('开始'))
    const pick = word => t.click(t.qa('.chips:not(.slot) .chip').find(c => c.dataset.text === word && !c.classList.contains('used')))
    for (const w of ['苹果', '我', '要', '两斤']) pick(w)
    t.click(t.buttonText('检查'))
    assert.equal(t.vr.state.stars, 0, '顺序错了')
    for (const c of t.qa('.chips.slot .chip')) t.click(c)   // 全放回去
    for (const w of ['我', '要', '两斤', '苹果']) pick(w)
    t.click(t.buttonText('检查'))
    assert.equal(t.vr.state.stars, 1)
    assert.ok(t.vr.done.has(3))
    t.vr.goStep(4)
    t.click(t.buttonText('开始'))
    t.click(t.qa('.chip').find(c => c.dataset.text === '个'))
    assert.equal(t.vr.state.stars, 1, '选错不加星')
    t.click(t.qa('.chip').find(c => c.dataset.text === '斤'))
    assert.equal(t.vr.state.stars, 2)
  } finally { t.close() }
})

test('UT-VR-19 购物：清单上没有的不能买；买的数量不对不能结账；篮子自动算钱；说对一共多少钱才算完', { skip }, () => {
  const t = open()
  try {
    t.vr.goStep(5)
    assert.equal(t.q('#basket').style.display, 'block')
    t.click(t.spot('香蕉').el)
    assert.match(t.q('#toast').textContent, /清单上没有“香蕉”/)
    const buy = (hz, n) => { t.click(t.spot(hz).el); for (let i = 0; i < n; i++) t.click(t.q('.stepper .plus')); t.click(t.q('.btn.put')) }
    buy('苹果', 1)
    t.click(t.buttonText('结账'))
    assert.match(t.q('#toast').textContent, /还没买齐/)
    buy('苹果', 1)   // 再加 1 斤，一共 2 斤
    buy('西瓜', 1)
    assert.match(t.q('#basket').textContent, /篮子里一共15 块/)
    t.click(t.buttonText('结账'))
    t.q('.money').value = '14'
    t.click(t.q('.btn.pay'))
    assert.ok(!t.vr.done.has(5), '算错了不算完')
    t.q('.money').value = '15'
    t.click(t.q('.btn.pay'))
    assert.ok(t.vr.done.has(5))
    assert.match(t.q('#toast').textContent, /一共 15块，找你 5块/)
    assert.equal(t.vr.state.stars, 2)
    t.vr.goStep(6)
    assert.equal(t.q('#basket').style.display, 'none', '离开购物这一步，篮子收起来')
  } finally { t.close() }
})

test('UT-VR-20 挑战藏名字；全部做完出完成证书（星星、计时）；老师开关拼音、英文、大字', { skip }, () => {
  const t = open()
  try {
    t.vr.goStep(6)
    assert.ok(t.vr.spots.every(s => s.el.classList.contains('target')), '挑战时圆点名字藏起来')
    for (let i = 0; i < 3; i++) t.click(t.vr.state.act[6].order[i].el)
    assert.equal(t.vr.state.stars, 3)
    for (const i of [0, 1, 2, 3, 4, 5]) t.vr.done.add(i)
    t.vr.goStep(6)   // 回到最后一步再做一遍，触发完成
    for (let i = 0; i < 3; i++) t.click(t.vr.state.act[6].order[i].el)
    return new Promise(resolve => setTimeout(() => {
      assert.match(t.q('#modal h3').textContent, /完成/)
      assert.match(t.q('#modal .cert').textContent, /★ 6/)
      assert.match(t.q('#modal .cert').textContent, /用时/, '设置里开了计时')
      t.click(t.q('#tpy'))
      t.vr.goStep(0); t.click(t.spot('苹果').el)
      assert.equal(t.q('#card .py'), null, '关了拼音就不显示')
      t.click(t.q('#tbig'))
      assert.ok(t.w.document.body.classList.contains('big'))
      t.close(); resolve()
    }, 700))
  } catch (error) { t.close(); throw error }
})

test('UT-VR-25 转动：一整圈的图能一直转、走近路；开场转一圈，动一下就停；松手有惯性；缩放平滑有上下限；指南针点一下回正前方；半圈的图转不过边', { skip }, () => {
  const t = open('full', [{ type: 'observe' }])
  const frames = n => { for (let i = 0; i < n; i++) t.w.__frame() }
  const press = (type, x, y, target = t.q('#stage')) => target.dispatchEvent(new t.w.MouseEvent(type, { bubbles: true, clientX: x, clientY: y }))
  try {
    let v = t.vr.view()
    assert.equal(v.wrap, true)
    assert.ok(v.intro, '开场转一圈')
    assert.match(t.q('#hint').textContent, /转一整圈/)
    assert.equal(t.qa('#compass .d').length, t.vr.spots.length, '指南针上一样东西一个点')
    press('pointerdown', 500, 300)
    assert.equal(t.vr.view().intro, false, '学生一动手，开场动画就停')
    for (let x = 500; x >= -3500; x -= 50) press('pointermove', x, 300, t.w)
    v = t.vr.view()
    assert.ok(Math.abs(v.yaw) <= Math.PI + 1e-9, '一直往一边拖也不会卡住：角度绕回来')
    press('pointerup', -3500, 300, t.w)
    assert.ok(t.vr.view().spin, '松手时还在动：接着转')
    frames(400)
    assert.equal(t.vr.view().spin, null, '惯性慢慢停下')
    t.click(t.q('#zin'))
    assert.equal(t.vr.view().fovGoal, 80)
    assert.equal(t.vr.view().fov, 90, '缩放不是一下跳过去')
    frames(60)
    assert.ok(Math.abs(t.vr.view().fov - 80) < 0.1, '慢慢放大到位')
    for (let i = 0; i < 20; i++) t.click(t.q('#zin'))
    assert.equal(t.vr.view().fovGoal, 40, '放大有上限')
    t.click(t.q('#compass'))
    frames(200)
    v = t.vr.view()
    assert.ok(Math.abs(v.yaw) < 0.01 && v.glide === null, '点指南针转回正前方')
    press('pointerdown', 500, 300); press('pointermove', 1500, 300, t.w); press('pointermove', 1520, 300, t.w)
    t.w.__frame(); press('pointerup', 1520, 300, t.w)   // 慢慢拖到身后偏左（不带惯性）
    frames(5)
    const from = t.vr.view().yaw
    assert.ok(from < -2, `拖到了身后偏左（${from}）`)
    t.vr.focus('西瓜')   // x=80：在右后方，从左后方走近路是继续往左、穿过正后方
    frames(1)
    const y1 = t.vr.view().yaw
    assert.ok(y1 < from || y1 > 2, '往近的那边转')
    frames(300)
    assert.ok(Math.abs(t.vr.view().yaw - 0.6 * Math.PI) < 0.02, '转到西瓜那边')
    t.click(t.vr.spotOf('苹果').el); frames(1)
    assert.ok(t.q('#compass .d.seen'), '看过的东西在指南针上变白')
  } finally { t.close() }
  const h = open('half', [{ type: 'observe' }])
  try {
    assert.equal(h.vr.view().wrap, false, '补不上的图按半圈放')
    assert.match(h.q('#hint').textContent, /环顾四周/)
    h.q('#stage').dispatchEvent(new h.w.MouseEvent('pointerdown', { bubbles: true, clientX: 500, clientY: 300 }))
    for (let x = 500; x >= -3500; x -= 50) h.w.dispatchEvent(new h.w.MouseEvent('pointermove', { bubbles: true, clientX: x, clientY: 300 }))
    const v = h.vr.view()
    assert.ok(v.yaw > 0 && v.yaw < Math.PI / 2, '半圈的图拖到边就停住，不会转到没有图的地方')
  } finally { h.close() }
})

test('UT-VR-26 词卡里的三维物体：素材库里有的词点开能转着看，没有的不放；两张卡共用一个小画布，关了就停', { skip }, () => {
  const t = open('full', [{ type: 'observe' }])
  try {
    const before = t.w.__renderers
    t.click(t.spot('苹果').el)
    assert.ok(t.q('#card .m3d canvas'), '苹果有三维模型：卡里有画布')
    assert.equal(t.vr.card3d(), 'apple')
    assert.match(t.q('#card .m3d .tip').textContent, /拖动/)
    t.click(t.spot('西瓜').el)
    assert.equal(t.vr.card3d(), 'watermelon', '换一张卡换模型')
    assert.equal(t.w.__renderers, before + 1, '只建了一个小画布')
    t.click(t.spot('老板').el)
    assert.equal(t.q('#card .m3d'), null, '素材库里没有“老板”：不放三维')
    assert.equal(t.vr.card3d(), null)
    t.click(t.spot('香蕉').el); t.click(t.q('#card .close'))
    assert.equal(t.vr.card3d(), null, '关了词卡就停')
  } finally { t.close() }
})

test('UT-VR-30 动效：镜头跟着鼠标轻轻晃（光点、纵深就有远近）；✨ 关掉就不晃、光点藏起来；老师设置里关了一打开就是关的', { skip }, () => {
  const t = open('full', [{ type: 'observe' }])
  try {
    const frames = n => { for (let i = 0; i < n; i++) t.w.__frame() }
    t.click(t.q('#stage'))
    t.q('#stage').dispatchEvent(new t.w.MouseEvent('pointerdown', { bubbles: true, clientX: 10, clientY: 10 }))   // 停掉开场动画
    t.w.dispatchEvent(new t.w.MouseEvent('pointerup', { bubbles: true }))
    t.w.dispatchEvent(new t.w.MouseEvent('pointermove', { bubbles: true, clientX: 0, clientY: 384 }))
    frames(120)
    const [x] = t.vr.view().cam
    assert.ok(Math.abs(x) > 0.02 && Math.abs(x) <= 0.15 + 1e-9, `镜头往旁边挪了一点、不过头（${x}）`)
    assert.ok(t.vr.fx.motes.pts.visible, '光点在')
    t.click(t.q('#tfx'))
    frames(2)
    assert.deepEqual(Array.from(t.vr.view().cam), [0, 0, 0], '关了动效：镜头回到正中间、不晃')
    assert.equal(t.vr.fx.motes.pts.visible, false, '光点藏起来')
    assert.equal(t.vr.view().effects, false)
  } finally { t.close() }
})

test('UT-VR-31 老师在设置里关了动效：打开就不晃、没有光点', { skip }, () => {
  const t = open('calm', [{ type: 'observe' }])
  try {
    for (let i = 0; i < 60; i++) t.w.__frame()
    assert.equal(t.vr.view().effects, false)
    assert.deepEqual(Array.from(t.vr.view().cam), [0, 0, 0])
    assert.equal(t.vr.fx.motes.pts.visible, false)
    assert.ok(!t.q('#tfx').classList.contains('on'), '✨ 按钮是灭的')
  } finally { t.close() }
})

test('UT-VR-34 三次元（写实照片）：光点少一些、淡一些；二次元照旧', { skip }, () => {
  const photo = open('photo', [{ type: 'observe' }])
  const cartoon = open('full', [{ type: 'observe' }])
  try {
    assert.equal(photo.vr.view().photo, true)
    assert.equal(cartoon.vr.view().photo, false)
    assert.ok(photo.vr.view().motes < cartoon.vr.view().motes, '照片里光点少')
  } finally { photo.close(); cartoon.close() }
})
