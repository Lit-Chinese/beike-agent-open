// 登录门的页面：登录、注册页（1＋X 宣传版）和准备中、排队这些小页；还有不用登录就能取的几张图。
// 设计：浅底；画面就是“1＋X”三个字——大大的“1”（光从上往下扫、旁边写着三层底子）、金色的“＋”、
//   两圈交叉轨道拼成的“X”（交点是“你的一句话”，八项沿轨道转，离中心越远越大越金），外圈虚线写“无限灵感”。
//   网页图标、应用清单用靓中文自己的（门在 /favicon.svg 这些地址上给自己的，不用 dsh 的）。
// 全部自带：不连外网、不用外部字体和脚本库。
import { createHash } from 'node:crypto'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'

export const LOGO_PATH = '/__gate/logo.webp'
const LOGO_LIGHT = '/__gate/logo-light.webp'
const ICON = '/__gate/icon.png'
export const BRAND = '靓中文 · 备课智能体'

// 不用登录就能取的文件：只认这几个地址，别的一律不给
const FILES = {
  [LOGO_PATH]: ['logo.webp', 'image/webp'],
  [LOGO_LIGHT]: ['logo-light.webp', 'image/webp'],
  [ICON]: ['icon.png', 'image/png'],
}
// 研发团队一行（登录、注册页最末）。开源版不带名单和照片，留空就整行不显示；
// 部署的人想显示自己的团队，照下面的格式填，照片放 assets/team/<photo>.webp（200×200 方图），没有照片的显示姓氏圆圈。
//   { name: '姓名', note: '单位', photo: '文件名', lead: true },   // lead: true 的排在前面
export const TEAM = []
for (const m of TEAM) FILES[`/__gate/team/${m.photo}.webp`] = [`team/${m.photo}.webp`, 'image/webp']

/**
 * 读 assets 目录里的图，再配上替换 dsh 图标和应用清单用的两个小文件。缺哪张图就不给哪张（页面只少一张图）。
 * @returns Map<地址, {body, type}>
 */
export function loadAssets(dir) {
  const out = new Map()
  for (const [path, [file, type]] of Object.entries(FILES)) {
    try {
      const body = readFileSync(join(dir, file))
      // 地址后面带上内容的短指纹：换了照片，浏览器不会还拿缓存里的旧图
      out.set(path, { body, type, tag: createHash('sha1').update(body).digest('hex').slice(0, 8) })
    } catch { /* 没有这张图 */ }
  }
  const icon = out.get(ICON)
  if (icon) {
    // dsh 的网页图标写的是 SVG：给一个包着靓中文小图标的 SVG，亮色、暗色两个地址都给这个
    const svg = Buffer.from(`<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" width="128" height="128" viewBox="0 0 128 128"><image width="128" height="128" xlink:href="data:image/png;base64,${icon.body.toString('base64')}"/></svg>`)
    out.set('/favicon.svg', { body: svg, type: 'image/svg+xml' })
    out.set('/favicon-dark.svg', { body: svg, type: 'image/svg+xml' })
    out.set('/manifest.webmanifest', { type: 'application/manifest+json', body: Buffer.from(JSON.stringify({
      name: BRAND, short_name: '靓中文', start_url: './', scope: './', display: 'standalone',
      background_color: '#0B1A33', theme_color: '#0B1A33', icons: [{ src: ICON, sizes: '128x128', type: 'image/png' }],
    })) })
  }
  return out
}

const STYLE = `
*{box-sizing:border-box}
html,body{margin:0;min-height:100%}
body{min-height:100vh;color:#1B2740;background:#F8F5EF;overflow-x:hidden;
 font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei","Noto Sans CJK SC",sans-serif;-webkit-font-smoothing:antialiased}
body::before{content:"";position:fixed;inset:0;z-index:0;pointer-events:none;
 background:radial-gradient(900px 620px at 24% 78%,rgba(120,160,230,.16),transparent 62%),radial-gradient(760px 520px at 88% 8%,rgba(214,176,114,.20),transparent 60%),
 radial-gradient(700px 500px at 55% 40%,rgba(255,255,255,.9),transparent 70%)}
a{color:#1B3A6B}
.card{position:relative;z-index:2;border-radius:24px;padding:36px 34px 30px;background:rgba(255,255,255,.78);
 border:1px solid rgba(27,58,107,.08);backdrop-filter:blur(16px);-webkit-backdrop-filter:blur(16px);
 box-shadow:0 30px 70px rgba(27,58,107,.13),0 2px 6px rgba(27,58,107,.05)}
.card::before{content:"";position:absolute;left:30px;right:30px;top:-1px;height:2px;border-radius:2px;background:linear-gradient(90deg,transparent,#C9A15A,transparent)}
.card h2{margin:0;font-size:24px;font-weight:600;letter-spacing:2px;color:#1B3A6B}
.motto{margin:6px 0 10px;font-size:13px;letter-spacing:6px;color:#B0843A}
form{display:flex;flex-direction:column;gap:15px}
label{display:flex;flex-direction:column;gap:7px;font-size:13px;color:#4A5468;letter-spacing:1px}
input[name=username],input[type=password],.pw input{font:inherit;font-size:15px;color:#1B2740;padding:12px 14px;border-radius:12px;
 background:#FBFAF7;border:1px solid #E3DED3;transition:border-color .25s,box-shadow .25s,background .25s}
input[name=username]:focus,input[type=password]:focus,.pw input:focus{outline:none;border-color:#1B3A6B;background:#fff;box-shadow:0 0 0 4px rgba(27,58,107,.10)}
.keep{flex-direction:row;align-items:center;gap:9px;font-size:13px;color:#7A8296;letter-spacing:0}
.keep input{accent-color:#1B3A6B;width:15px;height:15px}
button[type=submit]{position:relative;overflow:hidden;font:inherit;font-size:16px;font-weight:600;letter-spacing:6px;padding:13px;margin-top:4px;
 border:0;border-radius:12px;cursor:pointer;color:#fff;background:linear-gradient(135deg,#2C5596,#1B3A6B 55%,#132A50);
 box-shadow:0 10px 26px rgba(27,58,107,.28);transition:transform .2s,box-shadow .2s}
button[type=submit]::after{content:"";position:absolute;top:0;bottom:0;width:40%;left:-60%;transform:skewX(-20deg);
 background:linear-gradient(90deg,transparent,rgba(255,236,190,.55),transparent);transition:left .6s}
button[type=submit]:hover{transform:translateY(-1px);box-shadow:0 14px 32px rgba(27,58,107,.36)}
button[type=submit]:hover::after{left:120%}
.err{margin:0;padding:9px 12px;border-radius:10px;background:#FDECEA;border:1px solid #F3C2BB;color:#A8281A;font-size:13.5px}
.tip{color:#7A8296;font-size:13.5px;margin:0;line-height:1.7}
.tip a{text-decoration:none;border-bottom:1px solid rgba(27,58,107,.35)}
/* 小页（准备中、排队） */
.solo{position:relative;z-index:1;min-height:100vh;display:flex;align-items:center;justify-content:center;padding:16px}
.solo .card{width:min(420px,100%);display:flex;flex-direction:column;gap:12px}
.solo .logo{display:block;width:170px;margin:0 auto 8px}
.solo .tip b{color:#1B3A6B}
/* 登录、注册页 */
.top{position:relative;z-index:2;display:flex;align-items:center;gap:16px;padding:22px max(28px,5vw) 0}
.top .logo{height:66px;width:auto}
.top .team{font-size:13px;letter-spacing:4px;color:#5A6478;padding-left:16px;border-left:1px solid #D8D2C5}
.hero{position:relative;z-index:1;display:grid;grid-template-columns:minmax(0,1fr) 400px;grid-template-areas:"pitch card" "stage card";
 column-gap:56px;align-items:start;padding:2vh max(28px,5vw) 0;max-width:1440px;margin:0 auto}
.pitch{grid-area:pitch;max-width:680px}.stage{grid-area:stage;height:clamp(250px,40vh,400px);margin-top:8px}
.hero .card{grid-area:card;align-self:center;animation:rise 1s .2s cubic-bezier(.2,.7,.2,1) both}
.eyebrow{display:inline-flex;align-items:center;gap:10px;margin:0 0 16px;padding:6px 14px;border-radius:99px;font-size:13px;letter-spacing:3px;
 color:#8A6428;background:rgba(214,176,114,.12);border:1px solid rgba(201,161,90,.35)}
.eyebrow i{width:7px;height:7px;border-radius:50%;background:#C9A15A;animation:ping 2.4s infinite}
.title{margin:0;font-weight:700;line-height:1.14;font-size:clamp(36px,4.2vw,60px);letter-spacing:.06em}
.title .w{display:inline-block;animation:rise .9s cubic-bezier(.2,.7,.2,1) both}
.title .a{color:#1B3A6B}
.title .b{background:linear-gradient(100deg,#9C7230 0%,#D9B26A 30%,#B98A3E 50%,#E8C887 62%,#9C7230 100%);background-size:220% 100%;
 -webkit-background-clip:text;background-clip:text;color:transparent;animation:rise .9s .15s cubic-bezier(.2,.7,.2,1) both,shine 6s 1.2s linear infinite}
.rotator{margin:16px 0 0;font-size:clamp(16px,1.4vw,19px);color:#5A6478;letter-spacing:1px;min-height:1.8em;animation:rise .9s .3s both}
.sw{display:inline-block;padding:0 .35em;font-weight:600;transition:opacity .35s,transform .35s,filter .35s}
.sw.small{color:#2C5596}.sw.big{color:#A8792F}
.sw.out{opacity:0;transform:translateY(-.5em);filter:blur(4px)}
.legend{display:flex;gap:12px;margin-top:20px;max-width:680px;animation:rise .9s .45s both}
.key{all:unset;box-sizing:border-box;flex:1;display:flex;gap:14px;align-items:center;padding:12px 16px;border-radius:16px;cursor:default;
 background:rgba(255,255,255,.6);border:1px solid rgba(27,58,107,.08);transition:background .3s,border-color .3s,transform .3s,box-shadow .3s}
.key:hover,.key:focus-visible{background:#fff;transform:translateY(-2px);box-shadow:0 10px 24px rgba(27,58,107,.10)}
.k1:hover,.k1:focus-visible{border-color:rgba(44,85,150,.4)}.kx:hover,.kx:focus-visible{border-color:rgba(201,161,90,.55)}
.glyph{flex:none;width:46px;height:46px;border-radius:13px;display:grid;place-items:center;font:700 28px/1 Didot,"Bodoni 72","Times New Roman",serif}
.k1 .glyph{color:#fff;background:linear-gradient(160deg,#3A66AA,#1B3A6B)}
.kx .glyph{color:#fff;background:linear-gradient(160deg,#E2BE7A,#B0843A)}
.key b{display:block;font-size:15px;letter-spacing:2px;color:#1B2740;margin-bottom:4px}
.key em{display:block;font-style:normal;font-size:12.5px;color:#7A8296;letter-spacing:1px}
.crew{position:relative;z-index:2;display:flex;align-items:flex-start;justify-content:center;flex-wrap:wrap;gap:6px 18px;
 padding:22px max(28px,5vw) 4px;margin-top:18px;border-top:1px solid rgba(27,58,107,.08)}
.crew .label{align-self:center;font-size:12px;letter-spacing:4px;color:#B0843A;margin-right:6px;writing-mode:horizontal-tb}
.crew .sub{align-self:stretch;width:1px;margin:4px 6px 18px;background:rgba(27,58,107,.12)}
.crew .grp{display:flex;flex-direction:column;align-items:center;gap:4px}.crew .row{display:flex;flex-wrap:wrap;justify-content:center;gap:6px 18px}
.crew .order{font-size:10.5px;color:#A3A8B4;letter-spacing:2px}
.formula{position:absolute;left:0;right:0;bottom:-34px;margin:0;display:flex;align-items:baseline;justify-content:center;gap:10px;font-size:15px;letter-spacing:2px;color:#3A4458;white-space:nowrap}
.formula b{font:700 28px/1 Didot,"Bodoni 72","Times New Roman",serif}.formula .f1{color:#1B3A6B}.formula .fx{color:#B0843A}
.formula i{font-style:normal;font-size:20px;color:#C9A15A;margin:0 4px}.formula em{font-style:normal;color:#A3A8B4;margin:0 2px}.formula .fz{color:#8A6428}
.crew .m{display:flex;flex-direction:column;align-items:center;gap:4px;width:86px;text-align:center}
.crew .face{width:46px;height:46px;border-radius:50%;object-fit:cover;box-shadow:0 0 0 2px #fff,0 0 0 3px rgba(27,58,107,.12),0 4px 10px rgba(27,58,107,.12);
 display:grid;place-items:center;font-size:17px;font-weight:600;color:#fff;background:linear-gradient(160deg,#8FA9D3,#5B7DB5)}
.crew .m.lead{width:118px}
.crew .lead .face{box-shadow:0 0 0 2px #fff,0 0 0 3px rgba(201,161,90,.6),0 4px 10px rgba(176,132,58,.18)}
.crew b{font-size:12.5px;font-weight:600;color:#1B2740;letter-spacing:1px}
.crew span{font-size:10.5px;color:#8A90A0;line-height:1.3}
.foot{position:relative;z-index:2;display:flex;align-items:center;justify-content:space-between;gap:18px;padding:14px max(28px,5vw) 20px;
 font-size:12px;color:#8A90A0;letter-spacing:1px}
.foot .slogan{letter-spacing:4px;color:#5A6478}.foot .slogan b{color:#B0843A;font-weight:600}
body{background-color:#F8F5EF;background-image:radial-gradient(rgba(27,58,107,.10) 1px,transparent 1.2px);background-size:26px 26px}
.stage{position:relative}.stage canvas{position:absolute;inset:0;display:block}
/* 标题居中横跨上方，下面左画右卡，左右对称 */
.hero{grid-template-areas:"pitch pitch" "stage card";row-gap:22px;column-gap:48px;padding-top:1vh}
.pitch{justify-self:center;text-align:center;max-width:none}.legend{justify-content:center;align-items:center;margin:18px auto 0;max-width:1080px}
.legend .key{flex:0 0 auto}.legend .key b,.legend .key em{white-space:nowrap}.legend .op{font-style:normal;font-size:30px;font-weight:300;color:#C9A15A;padding:0 4px}
.legend .sum{flex:none;white-space:nowrap;display:flex;flex-direction:column;gap:2px;text-align:left;font-size:17px;letter-spacing:4px;color:#8A6428;padding-left:2px}
.legend .sum b{font-weight:600}
.title br{display:none}.title .w.a{margin-right:.2em}.stage{min-height:clamp(300px,44vh,420px);height:auto;align-self:stretch;margin:0}.hero .card{align-self:center}
@media (max-width:960px){.hero{grid-template-areas:"pitch" "stage" "card"}.title br{display:inline}}
/* 密码框右边的小眼睛：点一下看见自己输的密码，再点一下藏起来 */
.pw{position:relative;display:block}.pw input{width:100%;padding-right:46px!important}
.eye{position:absolute;right:6px;top:50%;transform:translateY(-50%);width:34px;height:34px;border:0;border-radius:8px;background:none;
 cursor:pointer;color:#8A90A0;display:grid;place-items:center;padding:0}.eye:hover{color:#1B3A6B;background:rgba(27,58,107,.06)}
.eye svg{width:20px;height:20px}.eye .off{display:none}.eye[aria-pressed="true"] .on{display:none}.eye[aria-pressed="true"] .off{display:block}
@keyframes rise{from{opacity:0;transform:translateY(18px)}to{opacity:1;transform:none}}
@keyframes shine{to{background-position:-220% 0}}
@keyframes ping{0%{box-shadow:0 0 0 0 rgba(201,161,90,.55)}80%,100%{box-shadow:0 0 0 10px rgba(201,161,90,0)}}
@media (max-width:960px){
 .top{justify-content:center;flex-direction:column;gap:8px;padding-top:18px}.top .team{border:0;padding:0}
 .hero{grid-template-columns:1fr;grid-template-areas:"stage" "card" "pitch";row-gap:20px}
 .stage{height:240px;margin:0}.pitch{text-align:center;margin:0 auto}.legend{flex-direction:column;text-align:left}.legend .op{padding:0}.legend .sum{text-align:center}
 .foot{flex-direction:column;text-align:center}
}
@media (prefers-reduced-motion:reduce){*{animation:none!important;transition:none!important}}`

// 1＋X 的动画（星轨；“1”用立体浮雕、底座加宽）：画在 .stage 里自己的画布上，什么都不会跑出这一块。
// 左边立体的衬线“1”和 01 02 03 三层底子，中间金色四角星当“＋”，右边两圈交叉轨道拼成“X”：八项沿轨道转，离中心越远越大越金；
// 规划表里的小例子只在外圈虚线以内一闪一闪地换；指到哪项停下来亮，点一下换进上面那句话。
// 小眼睛：页面上每个密码框都加一个，按钮在框里右边；不写进表单本身，表单的样子和提交照旧
const EYE = `
(() => {
  const on = '<svg class="on" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/></svg>'
  const off = '<svg class="off" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M3 3l18 18"/><path d="M10.6 5.1A9.9 9.9 0 0 1 12 5c6.4 0 10 7 10 7a17 17 0 0 1-3.2 4.1M6.6 6.6C3.9 8.3 2 12 2 12s3.6 7 10 7a9.6 9.6 0 0 0 5.4-1.6"/><path d="M9.9 9.9a3 3 0 0 0 4.2 4.2"/></svg>'
  for (const input of document.querySelectorAll('input[type=password]')) {
    const box = document.createElement('span'); box.className = 'pw'
    input.parentNode.insertBefore(box, input); box.appendChild(input)
    const eye = document.createElement('button'); eye.type = 'button'; eye.className = 'eye'
    eye.setAttribute('aria-label', '显示密码'); eye.setAttribute('aria-pressed', 'false'); eye.innerHTML = on + off
    eye.addEventListener('click', e => {
      e.preventDefault()
      const show = input.type === 'password'
      input.type = show ? 'text' : 'password'
      eye.setAttribute('aria-pressed', String(show)); eye.setAttribute('aria-label', show ? '隐藏密码' : '显示密码')
      input.focus()
    })
    box.appendChild(eye)
  }
})();`

const COSMOS = `
const SMALL=["分级阅读", "交际剧本", "文化课设计", "易错点预测", "例句与搭配", "批作业", "作文批改", "随堂测验", "成绩与评语", "汉字拆解", "文化画册", "生词闪卡", "描红字帖", "学案任务卡", "绘本", "藏头诗", "交互课件", "笔顺白板", "语法可视化", "近义词辨析", "课文闯关", "点名抽签", "计时积分", "词汇游戏", "课文配音", "儿歌 MV", "情景短剧", "AI 角色对话", "跟读测评", "答疑助教", "口语题卡", "课堂破冰", "图片词汇表"];const FLAG=["注拼音", "查等级", "配朗读", "绘插图", "教案", "PPT 课件", "360° VR 课件", "互动游戏"];
(()=>{
const st=document.querySelector('.stage'),cv=st.querySelector('canvas'),g=cv.getContext('2d');let W=0,H=0;
function size(){const r=st.getBoundingClientRect(),d=Math.min(2,devicePixelRatio||1);W=r.width;H=r.height;cv.width=W*d;cv.height=H*d;cv.style.width=W+'px';cv.style.height=H+'px';g.setTransform(d,0,0,d,0,0)}
size();addEventListener('resize',size);if(document.fonts)document.fonts.ready.then(size);if(window.ResizeObserver)new ResizeObserver(size).observe(st);
let focus=null;window.__cosmosFocus=f=>{focus=f};
const E=p=>1-Math.pow(1-Math.min(1,Math.max(0,p)),3);
function rr(x,y,w,h,r){g.beginPath();if(g.roundRect)g.roundRect(x,y,w,h,r);else g.rect(x,y,w,h)}
function star4(x,y,s,rot,fill){g.save();g.translate(x,y);g.rotate(rot||0);g.beginPath();g.moveTo(0,-s);g.quadraticCurveTo(s*.12,-s*.12,s,0);g.quadraticCurveTo(s*.12,s*.12,0,s);g.quadraticCurveTo(-s*.12,s*.12,-s,0);g.quadraticCurveTo(-s*.12,-s*.12,0,-s);g.closePath();g.fillStyle=fill;g.fill();g.restore()}
function goldGrad(x,y,s){const gr=g.createLinearGradient(x-s,y-s,x+s,y+s);gr.addColorStop(0,'#F3DDA8');gr.addColorStop(.5,'#D2A85C');gr.addColorStop(1,'#A47630');return gr}
function chip(label,x,y,fs,gold,alpha,hot){g.font=(gold?'600 ':'500 ')+fs+'px -apple-system,"PingFang SC","Microsoft YaHei",sans-serif';
 const w=g.measureText(label).width+fs*1.5,h=fs*2.05;g.globalAlpha=alpha;g.shadowColor='rgba(27,58,107,.16)';g.shadowBlur=10+14*(hot||0);g.shadowOffsetY=3;rr(x-w/2,y-h/2,w,h,h/2);
 if(gold){const gr=g.createLinearGradient(x-w/2,y-h/2,x+w/2,y+h/2);gr.addColorStop(0,'#EBCB8C');gr.addColorStop(1,'#B0843A');g.fillStyle=gr;g.fill();g.shadowBlur=0;g.shadowOffsetY=0;g.fillStyle='#fff'}
 else{g.fillStyle='rgba(255,255,255,.95)';g.fill();g.shadowBlur=0;g.shadowOffsetY=0;g.strokeStyle='rgba(185,138,62,'+(.35+.4*(hot||0))+')';g.lineWidth=1;g.stroke();g.fillStyle='#1B3A6B'}
 g.textAlign='center';g.textBaseline='middle';g.fillText(label,x,y+.5);g.globalAlpha=1;return [x-w/2,y-h/2,x+w/2,y+h/2]}
function pillar(px,top,bot,pw,k){ // 几何的“1”：一根玻璃质感的柱子，左上一笔斜出
 g.save();g.globalAlpha=k;g.shadowColor='rgba(27,58,107,.28)';g.shadowBlur=34;g.shadowOffsetY=16;
 const gr=g.createLinearGradient(px-pw*.8,0,px+pw,0);gr.addColorStop(0,'#2A5597');gr.addColorStop(.42,'#5684CC');gr.addColorStop(.5,'#22498A');gr.addColorStop(1,'#10295A');g.fillStyle=gr;
 g.beginPath();g.moveTo(px+pw*.1,top+pw*.25);g.lineTo(px-pw*.62,top+pw*.88);g.arcTo(px-pw*.78,top+pw*1.02,px-pw*.6,top+pw*1.16,pw*.2);g.lineTo(px+pw*.2,top+pw*.88);g.closePath();g.fill();
 rr(px,top,pw,bot-top,pw*.5);g.fill();g.restore();
 g.save();g.globalAlpha=k;rr(px,top,pw,bot-top,pw*.5);const vg=g.createLinearGradient(0,top,0,bot);vg.addColorStop(0,'rgba(255,255,255,.22)');vg.addColorStop(.6,'rgba(255,255,255,0)');vg.addColorStop(1,'rgba(0,0,30,.22)');g.fillStyle=vg;g.fill();
 rr(px+pw*.2,top+pw*.55,pw*.13,bot-top-pw*1.1,pw*.07);g.fillStyle='rgba(255,255,255,.30)';g.fill();g.restore()}

const STR=['百本专业书库','权威等级标准','专家备课思维'];const ORB=[[FLAG[0],FLAG[4],FLAG[2],FLAG[6]],[FLAG[1],FLAG[5],FLAG[3],FLAG[7]]];
const nodes=[];ORB.forEach((a,o)=>a.forEach((label,k)=>nodes.push({o,label,a0:k/a.length*6.283+o*.8,hot:0})));
let tx=0,ty=0,mx=0,my=0,hover=null;const tw=[];let deck=[];const t0=performance.now();let last=t0,spin=0;const sink=[];
st.addEventListener('pointermove',e=>{const r=st.getBoundingClientRect(),x=e.clientX-r.left,y=e.clientY-r.top;tx=x/W*2-1;ty=y/H*2-1;hover=nodes.find(n=>n.box&&x>n.box[0]&&x<n.box[2]&&y>n.box[1]&&y<n.box[3])||null;st.style.cursor=hover?'pointer':''});
st.addEventListener('pointerleave',()=>{tx=ty=0;hover=null});st.addEventListener('click',()=>{if(hover)dispatchEvent(new CustomEvent('x-pick',{detail:hover}))});

const SERIF=new Path2D('M.40 0L.52 0L.52 .875Q.52 .925 .60 .934L.76 .946L.76 1L.06 1L.06 .946L.22 .934Q.30 .925 .30 .875L.30 .17Q.20 .225 .06 .255L.04 .205Q.25 .135 .40 0Z');
function oneMark(x,top,h,k){const w=h*.68,depth=Math.max(6,h*.035),n=10;g.save();g.globalAlpha=k;
 const at=(dx,dy,fill,stroke,lw)=>{g.save();g.translate(x+dx,top+dy);g.scale(w,h);if(fill){g.fillStyle=fill==='navy'?(()=>{const gr=g.createLinearGradient(0,0,.7,1);gr.addColorStop(0,'#5A88D0');gr.addColorStop(.45,'#22498A');gr.addColorStop(1,'#0E2550');return gr})():fill;g.fill(SERIF)}
  if(stroke){g.lineWidth=lw/w;g.strokeStyle=stroke;g.lineJoin='round';g.stroke(SERIF)}g.restore()};
 g.save();g.shadowColor='rgba(27,58,107,.25)';g.shadowBlur=30;g.shadowOffsetY=16;at(depth,depth,'#0E2550');g.restore();
 for(let i=n;i>0;i--)at(depth*i/n,depth*i/n,'#0E2550');at(0,0,'navy');
 g.save();g.translate(x,top);g.scale(w,h);g.clip(SERIF);g.setTransform(1,0,0,1,0,0);const d=cv.width/W;g.scale(d,d);
 const hg=g.createLinearGradient(0,top,0,top+h);hg.addColorStop(0,'rgba(255,255,255,.45)');hg.addColorStop(.32,'rgba(255,255,255,0)');g.fillStyle=hg;g.fillRect(x,top,w,h);g.restore();
 at(0,0,null,'rgba(255,255,255,.55)',1);g.restore();return w*.76+depth}
function frame(now){const dt=Math.min(50,now-last);last=now;const b=(now-t0)/1000;mx+=(tx-mx)*.05;my+=(ty-my)*.05;spin+=dt/1000*(hover?.06:.3);g.clearRect(0,0,W,H);
 const oneK=focus==='x'?.35:1,xK=focus==='one'?.35:1;
 const oh=Math.min(H*.88,420),top=(H-oh)/2,bot=top+oh,rise=E(b/.9),oneR=oneMark(6,top+(1-rise)*24,oh,oneK*rise),px=6,pw=0;
 
 const lx=6+oneR+20;g.textBaseline='middle';g.textAlign='left';
 STR.forEach((l,i)=>{const y=top+(bot-top)*(.34+i*.24);g.globalAlpha=E((b-.6-i*.2)/.6)*oneK;  g.font='600 11px "Helvetica Neue",sans-serif';g.fillStyle='#B0843A';g.fillText('0'+(i+1),lx,y);g.font='500 14px -apple-system,"PingFang SC","Microsoft YaHei",sans-serif';g.fillStyle='rgba(27,58,107,'+(.62+i*.17)+')';g.fillText(l,lx+24,y)});g.globalAlpha=1;
 const sx=lx+142,sy=H*.5,ss=Math.min(26,H*.07);g.globalAlpha=E((b-.5)/.6);star4(sx,sy,ss*(1+.06*Math.sin(now/700)),now/6000,goldGrad(sx,sy,ss));g.globalAlpha=1;
 const x0=sx+ss+22,rx=(W-x0-70)/2,cx=x0+rx+28,cy=H*.5,ry=rx*.27,orx=rx+8,ory=Math.min(H*.47,rx*.62),d=E((b-.8)/1.1),tilt=mx*.05;
 g.save();g.globalAlpha=d*.7*xK;g.setLineDash([2,8]);g.lineDashOffset=-now/80;g.strokeStyle='rgba(185,138,62,.55)';g.lineWidth=1.2;g.beginPath();g.ellipse(cx,cy,orx,ory,tilt,0,7);g.stroke();g.restore();
 g.globalAlpha=d*xK;g.font='600 12.5px -apple-system,"PingFang SC",sans-serif';const lw=g.measureText('∞  无限灵感').width+22;rr(cx-lw/2,cy-ory-11,lw,22,11);g.fillStyle='#FBF8F2';g.fill();g.fillStyle='#A8792F';g.textAlign='center';g.fillText('∞  无限灵感',cx,cy-ory);g.globalAlpha=1;
 ORB.forEach((_,o)=>{const og=g.createLinearGradient(cx-rx,0,cx+rx,0);og.addColorStop(0,'rgba(185,138,62,.12)');og.addColorStop(.5,'rgba(185,138,62,.9)');og.addColorStop(1,'rgba(185,138,62,.12)');g.globalAlpha=xK;g.strokeStyle=og;g.lineWidth=2;g.beginPath();g.ellipse(cx,cy,rx,ry*(1+my*.05),(o?.6:-.6)+tilt,0,6.283*d);g.stroke();g.globalAlpha=1});
 const gl=E((b-1)/.8),pu=1+.1*Math.sin(now/600),cg=g.createRadialGradient(cx,cy,0,cx,cy,44*pu);cg.addColorStop(0,'rgba(255,240,205,'+gl+')');cg.addColorStop(.35,'rgba(232,200,135,'+.5*gl+')');cg.addColorStop(1,'rgba(232,200,135,0)');g.fillStyle=cg;g.beginPath();g.arc(cx,cy,44*pu,0,7);g.fill();
 g.globalAlpha=gl;g.font='600 12px -apple-system,"PingFang SC",sans-serif';g.fillStyle='#8A6428';g.fillText('你的一句话',cx,cy+28);g.globalAlpha=1;
 // 小例子：只在外圈虚线以内亮起，整条字都在画框里
 if(b>1.6&&tw.length<11&&Math.random()<.07){if(!deck.length)deck=SMALL.slice().sort(()=>Math.random()-.5);const label=deck.pop();g.font='500 12px -apple-system,"PingFang SC",sans-serif';const w=g.measureText(label).width+14;
  for(let t=0;t<10;t++){const a=Math.random()*6.283,r=.42+Math.random()*.5,x=cx+Math.cos(a)*orx*r,y=cy+Math.sin(a)*ory*r;
   if(x-w/2<x0||x+w/2>W-4||y<12||y>H-12)continue;if(((x-cx)/orx)**2+((y-cy)/ory)**2>.86)continue;if(tw.some(q=>Math.abs(q.x-x)<w/2+q.w/2+8&&Math.abs(q.y-y)<22))continue;if(nodes.some(n=>n.x&&Math.abs(n.x-x)<70&&Math.abs(n.y-y)<26))continue;
   tw.push({label,x,y,w,t:0,gold:Math.random()<.35});break}}
 g.textAlign='center';g.textBaseline='middle';for(let i=tw.length-1;i>=0;i--){const q=tw[i];q.t+=dt;const l=q.t/1000,a=l<1.2?l/1.2:l<6.5?1:1-(l-6.5)/1.4;if(a<=0){tw.splice(i,1);continue}
  g.globalAlpha=a*.85*xK;g.font='500 12px -apple-system,"PingFang SC",sans-serif';g.fillStyle=q.gold?'#A8792F':'#3A5A8C';g.fillText(q.label,q.x,q.y)}g.globalAlpha=1;
 nodes.forEach(n=>{const a=n.a0+spin*(n.o?-.5:.5),rot=(n.o?.6:-.6)+tilt,X0=Math.cos(a)*rx,Y0=Math.sin(a)*ry,c=Math.cos(rot),s=Math.sin(rot);n.x=cx+X0*c-Y0*s;n.y=cy+X0*s+Y0*c;n.depth=Math.sin(a);n.far=Math.abs(Math.cos(a));n.hot+=((n===hover?1:0)-n.hot)*.15});
 nodes.slice().sort((p,q)=>p.depth-q.depth).forEach(n=>{n.box=chip(n.label,n.x,n.y,12*(.85+.5*n.far)*(1+.15*n.hot),n.far>.6||n.hot>.5,(.45+.55*(n.depth+1)/2)*E((b-1.3)/.7)*xK,n.hot)});
 requestAnimationFrame(frame)}
requestAnimationFrame(frame)})();
(() => {
  // 小到……大到……：两头一起换，说的是“需求可大可小”
  const pairs = [['注一个拼音', '一份完整教案'], ['配一段朗读', '一套 PPT 课件'], ['画一张插图', '一个 360° VR 场景课件'], ['查一个词的等级', '一整套课堂游戏']]
  const small = document.querySelector('.sw.small'), big = document.querySelector('.sw.big'); if (!small || !big) return
  let i = 0
  const show = (s, b) => { small.classList.add('out'); big.classList.add('out'); setTimeout(() => { small.textContent = s; big.textContent = b; small.classList.remove('out'); big.classList.remove('out') }, 350) }
  let timer = setInterval(() => { i = (i + 1) % pairs.length; show(...pairs[i]) }, 2800)
  addEventListener('x-pick', e => {
    const n = e.detail, small1 = ['注拼音', '查等级', '配朗读', '绘插图'].includes(n.label); clearInterval(timer)
    if (small1) show(n.label, big.textContent); else show(small.textContent, n.label)
    timer = setInterval(() => { i = (i + 1) % pairs.length; show(...pairs[i]) }, 4200)
  })
  for (const key of document.querySelectorAll('.key')) {
    const on = () => window.__cosmosFocus && window.__cosmosFocus(key.dataset.focus), off = () => window.__cosmosFocus && window.__cosmosFocus(null)
    key.addEventListener('pointerenter', on); key.addEventListener('focus', on); key.addEventListener('pointerleave', off); key.addEventListener('blur', off)
  }
})();`

function crew(has, tag) {
  if (!TEAM.length) return ''
  const one = m => {
    const src = `/__gate/team/${m.photo}.webp`
    const face = has(src) ? `<img class="face" src="${src}?v=${tag(src)}" alt="${m.name}" loading="lazy">` : `<i class="face" aria-hidden="true">${m.name[0]}</i>`
    return `<div class="m${m.lead ? ' lead' : ''}">${face}<b>${m.name}</b><span>${m.note}</span></div>`
  }
  const leads = TEAM.filter(m => m.lead), rest = TEAM.filter(m => !m.lead)
  return `<section class="crew" aria-label="研发团队"><span class="label">研发团队</span>${leads.map(one).join('')}`
    + `<i class="sub" aria-hidden="true"></i><div class="grp"><div class="row">${rest.map(one).join('')}</div>`
    + `<span class="order">成员按姓氏拼音排序</span></div></section>`
}

/**
 * 拼一页。hero=true 是登录、注册页（介绍＋表单），否则是一张小卡片（准备中、排队）。
 * @param {{inner: string, title?: string, hero?: boolean, assets?: Map}} options
 */
export function renderPage({ inner, title = '登录', hero = false, assets = new Map() }) {
  const has = path => assets.has(path)
  const head = `<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="theme-color" content="#F8F5EF"><title>${title} · ${BRAND}</title>${has(ICON) ? `<link rel="icon" href="${ICON}">` : ''}<style>${STYLE}</style></head><body>`
  if (!hero) {
    return `${head}<div class="solo"><main class="card">${has(LOGO_PATH) ? `<img class="logo" src="${LOGO_PATH}" alt="靓中文">` : ''}${inner}</main></div></body></html>`
  }
  return `${head}<header class="top">${has(LOGO_PATH) ? `<img class="logo" src="${LOGO_PATH}" alt="靓中文 Lit Chinese">` : ''}<span class="team">北京语言大学 · 梁宇教授团队开源项目</span></header>
<div class="hero">
<section class="pitch">
  <p class="eyebrow"><i></i>专为国际中文教师打造的备课智能体</p>
  <h1 class="title"><span class="w a">专业有深度，</span><br><span class="w b">创作无边界</span></h1>
  <p class="rotator">小到<span class="sw small">注一个拼音</span>，大到<span class="sw big">一份完整教案</span></p>
  <div class="legend">
    <button type="button" class="key k1" data-focus="one"><span class="glyph">1</span><span><b>「1」专业底色 · 垂直而深</b><em>百本书库 · 等级标准 · 专家思维</em></span></button>
    <i class="op" aria-label="加">＋</i>
    <button type="button" class="key kx" data-focus="x"><span class="glyph">X</span><span><b>「X」无限可能 · 破界而行</b><em>微末之处 · 鸿篇之作 · 万千变化</em></span></button>
    <i class="op" aria-label="等于">＝</i>
    <span class="sum"><b>懂你所教</b><b>造你所想</b></span>
  </div>
</section>
<div class="stage" aria-hidden="true"><canvas></canvas></div>
<main class="card">${inner}</main>
</div>
${crew(has, path => assets.get(path).tag)}
<footer class="foot"><span class="slogan"><b>1＋X</b>｜因你而变，收放自如</span></footer>
<script>${COSMOS}${EYE}</script></body></html>`
}
