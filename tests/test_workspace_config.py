"""工作区配置（config/dsh-beike-workspaces.patch.yml）里 !!js 段落要是合法的 JavaScript。

防这种情况：PPT 工作区的环境变量段里写了一行 YAML 式的 # 注释，dsh 读配置时报
“Invalid or unexpected token”，整个 PPT 工作区加载失败。!!js 段里的注释只能用 //。
这里借 dsh 源码里的 js-yaml 把每段 !!js 拿出来编译一遍；找不到 node 或 js-yaml 就跳过。
"""
import json
import re
import os
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PATCH = ROOT / "config/dsh-beike-workspaces.patch.yml"
DSH_REPOS = [os.environ.get("BEIKE_DSH_REPO"), str(ROOT / ".local" / "dsh"), "/opt/dsh"]

CHECK = r"""
const fs = require('node:fs')
const { createRequire } = require('node:module')
const [patchFile, ...repos] = process.argv.slice(1)
let yaml = null
for (const repo of repos) {
  try { yaml = createRequire(repo + '/package.json')('js-yaml'); break } catch {}
}
if (!yaml) { console.log(JSON.stringify({ skip: true })); process.exit(0) }
const blocks = []
const js = new yaml.Type('tag:yaml.org,2002:js', { kind: 'scalar', construct: s => { blocks.push(s); return s } })
const doc = yaml.load(fs.readFileSync(patchFile, 'utf8'), { schema: yaml.DEFAULT_SCHEMA.extend([js]) })
const ppt = []
const presets = {}
const walk = x => {
  if (Array.isArray(x)) return x.forEach(walk)
  if (!x || typeof x !== 'object') return
  if (x.config && x.config.id === 'beike-ppt') ppt.push((x.config.plugins || []).map(p => p.id))
  if (x.name === '@deepseek-ai/dsh-agent-preset' && x.config && x.config.id) {
    presets[x.config.id] = { name: x.config.name, order: x.config.order, plugins: (x.config.plugins || []).map(p => p.id) }
  }
  Object.values(x).forEach(walk)
}
walk(doc)
const bad = []
for (const b of blocks) {
  try { new Function('process', 'return (' + b + '\n)') } catch (e) { bad.push(e.message + '：' + b.slice(0, 120)) }
}
console.log(JSON.stringify({ count: blocks.length, bad, ppt, presets }))
"""


@unittest.skipUnless(shutil.which("node"), "没有 node")
class WorkspaceConfigTest(unittest.TestCase):
    def test_js_blocks_compile(self):
        repos = [r for r in DSH_REPOS if r and Path(r).is_dir()]
        out = subprocess.run(["node", "-e", CHECK, str(PATCH), *repos], capture_output=True, text=True, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr[-2000:])
        result = json.loads(out.stdout)
        if result.get("skip"):
            self.skipTest("找不到 dsh 源码里的 js-yaml")
        self.assertGreater(result["count"], 0)
        self.assertEqual(result["bad"], [])

    def test_ppt_workspace_has_only_the_template_route(self):
        """PPT 工作区不挂命令行和技能（不用 Office 技能 + python-pptx 画课件），
        做课件只能走 ppt_ 工具（页型模板）。"""
        repos = [r for r in DSH_REPOS if r and Path(r).is_dir()]
        out = subprocess.run(["node", "-e", CHECK, str(PATCH), *repos], capture_output=True, text=True, timeout=60)
        result = json.loads(out.stdout)
        if result.get("skip"):
            self.skipTest("找不到 dsh 源码里的 js-yaml")
        self.assertEqual(len(result["ppt"]), 1)
        plugins = set(result["ppt"][0])
        self.assertIn("mcp-beike-lookup", plugins)
        self.assertFalse(plugins & {"tool-bash", "tool-jobs", "skill-filesystem", "tool-skill"}, plugins)


    def test_simple_vs_complex_modes(self):
        """模式分“简单 vs 复杂”，学生自己选；复杂下面是教案、PPT、游戏。简单任务做不出大件（不挂命令行和技能）。"""
        repos = [r for r in DSH_REPOS if r and Path(r).is_dir()]
        out = subprocess.run(["node", "-e", CHECK, str(PATCH), *repos], capture_output=True, text=True, timeout=60)
        result = json.loads(out.stdout)
        if result.get("skip"):
            self.skipTest("找不到 dsh 源码里的 js-yaml")
        modes = sorted(result["presets"].values(), key=lambda p: p["order"])
        self.assertEqual([m["name"] for m in modes], ["简单任务", "教案", "PPT", "游戏"])
        patch = PATCH.read_text(encoding="utf-8")
        self.assertIn("@BEIKE_DSH@/dsh-plugins/beike-modes/lib/index.js", patch, "两级选择框插件挂上了")
        simple = set(modes[0]["plugins"])
        self.assertIn("mcp-beike-lookup", simple)
        self.assertFalse(simple & {"tool-bash", "tool-jobs", "skill-filesystem", "tool-skill"}, simple)


    def test_two_level_mode_picker(self):
        """模式选择是两级：第一级简单任务 vs 复杂任务，第二级是复杂任务下的教案、PPT、游戏（jsdom＋React；没有就跳过）。"""
        test_file = ROOT / "dsh-plugins/beike-modes/test/modes.test.mjs"
        out = subprocess.run(["node", "--test", str(test_file)], capture_output=True, text=True, timeout=120)
        self.assertEqual(out.returncode, 0, out.stdout[-2000:] + out.stderr[-2000:])

    def test_image_guard(self):
        """生图不许反复重试停不下来：一轮最多 6 张，再要先问老师；
        连着两次没画成就停。插件挂在所有模式外面（dsh 工具执行前的检查口），这里跑它的测试。"""
        patch = PATCH.read_text(encoding="utf-8")
        self.assertIn("@BEIKE_DSH@/dsh-plugins/beike-guard/lib/index.js", patch, "生图把关插件挂上了")
        test_file = ROOT / "dsh-plugins/beike-guard/test/guard.test.mjs"
        out = subprocess.run(["node", "--test", str(test_file)], capture_output=True, text=True, timeout=120)
        self.assertEqual(out.returncode, 0, out.stdout[-2000:] + out.stderr[-2000:])

    def test_toolbox(self):
        """网页上的“小工具”区：点进去就能做预设的活动。插件挂上了；跑它的接口测试和模拟老师走一遍的测试（jsdom＋React＋真的 toolbox_cli.py）。"""
        patch = PATCH.read_text(encoding="utf-8")
        self.assertIn("@BEIKE_DSH@/dsh-plugins/beike-toolbox/lib/index.js", patch, "小工具插件挂上了")
        for name in ("routes.test.mjs", "teacher-flow.test.mjs"):
            test_file = ROOT / "dsh-plugins/beike-toolbox/test" / name
            out = subprocess.run(["node", "--test", str(test_file)], capture_output=True, text=True, timeout=600)
            self.assertEqual(out.returncode, 0, name + "\n" + out.stdout[-3000:] + out.stderr[-2000:])

    def test_lessons(self):
        """每课一个课包、侧边栏有“我的备课”列表，两节课的词表不混。
        一节课就是侧边栏里的一个工作区（beike-lessons）；“添加工作区”不再浏览服务器文件夹；四个模式的人设里，
        task_id 填的是这个对话所在那节课的编号（{{beike_lesson}}），工具服务按 BEIKE_TASKS_DIR 找课。"""
        patch = PATCH.read_text(encoding="utf-8")
        self.assertIn("@BEIKE_DSH@/dsh-plugins/beike-lessons/lib/index.js", patch, "我的备课插件挂上了")
        self.assertIn("- id: directory-picker\n  disabled: true", patch, "不再能浏览服务器上的文件夹")
        self.assertNotIn("process.env.BEIKE_TASK_ID + ", patch, "人设里不再写死启动时的那一节课")
        self.assertEqual(patch.count("这节课的编号是 {{beike_lesson}}"), 4)
        self.assertEqual(patch.count("BEIKE_TASKS_DIR: process.env.BEIKE_TASKS_DIR,"), 12, "四个模式×（备课工具＋朗读插件＋看 PDF 插件）")
        # dsh 0.2 去掉了 {{cwd}}：人设里用了没登记的变量，每一轮一开头就“本轮运行失败”。
        # 人设只许用我们自己登记的变量（beike-lessons 插件）和 dsh 新旧版都有的 provider、model
        self.assertEqual(set(re.findall(r"{{(\w+)}}", patch)) - {"beike_lesson", "beike_cwd", "provider", "model"}, set())
        self.assertIn("ctx.systemPrompt.variable('beike_cwd'",
                      (ROOT / "dsh-plugins/beike-lessons/lib/index.js").read_text(encoding="utf-8"))
        launcher = (ROOT / "scripts/run_beike_web.mjs").read_text(encoding="utf-8")
        self.assertNotIn("pin-browse-picker", launcher)
        self.assertIn("BEIKE_TASKS_DIR: realpathSync(tasksDir)", launcher)
        for name in ("lessons.test.mjs", "new-lesson.test.mjs"):
            test_file = ROOT / "dsh-plugins/beike-lessons/test" / name
            out = subprocess.run(["node", "--test", str(test_file)], capture_output=True, text=True, timeout=180)
            self.assertEqual(out.returncode, 0, name + "\n" + out.stdout[-3000:] + out.stderr[-2000:])

    def test_login_gate(self):
        """用户名密码登录：服务器上用登录门 gate.mjs
        替换原样转发；侧栏底下有“退出登录”。跑登录门的测试（后面接一个假的 dsh：口令换 cookie、没 cookie 一律 401）。"""
        compose = (ROOT / "deploy/m1-web/docker-compose.yml").read_text(encoding="utf-8")
        self.assertIn("deploy/m1-web/gate.mjs 3091 3090", compose)
        self.assertIn("BEIKE_WEB_TOKEN_FILE", compose)
        self.assertIn("sidebar.footer.action", (ROOT / "dsh-plugins/chain-cards/lib/client.js").read_text(encoding="utf-8"))
        test_file = ROOT / "deploy/m1-web/test/gate.test.mjs"
        out = subprocess.run(["node", "--test", str(test_file)], capture_output=True, text=True, timeout=180)
        self.assertEqual(out.returncode, 0, out.stdout[-3000:] + out.stderr[-2000:])


    def test_brand_is_liang_chinese(self):
        """UT-BRAND-01：侧栏、首页用靓中文标志，
        网页标题改成我们的，dsh 的“预览版说明”弹窗替老师点掉；图由登录门给，几张图都在。"""
        client = (ROOT / "dsh-plugins/chain-cards/lib/client.js").read_text(encoding="utf-8")
        for needed in ("'/__gate/icon.png'", "'/__gate/logo.webp'", "'靓中文 · 备课智能体'", "'预览版说明'",
                       "ctx.effect(keepTitle", "ctx.effect(skipDshWelcome", "sidebar.brand.mark", "conversation.hero.brand.mark"):
            self.assertIn(needed, client)
        self.assertNotIn("'梁老师团队'", client, "左上角不再是旧的团队名")
        for name in ("logo.webp", "logo-light.webp", "icon.png"):
            self.assertGreater((ROOT / "deploy/m1-web/assets" / name).stat().st_size, 1000, name)


    def test_quiet_errors_and_thinking_hidden_everywhere(self):
        """UT-CC-08：防简单任务、PPT、游戏模式露出英文“思考”草稿，防做 PPT 时红字 Error 刷屏。
        思考草稿所有模式都藏；一行小字工具出错只写“没通过检查，退回重做”，原因点开看。"""
        client = (ROOT / "dsh-plugins/chain-cards/lib/client.js").read_text(encoding="utf-8")
        self.assertIn("const THINK_ANY = `${ANY} [data-chat-flow] [data-variant=\"think\"]`", client)
        self.assertIn("${THINK_ANY}:not([data-state=\"running\"]),", client)
        self.assertIn("${ANY} [data-chat-flow-kind=\"assistant-step\"][data-chat-group-part=\"reasoning\"]", client)
        self.assertIn("没通过检查，退回重做", client)
        self.assertIn("replace(/^Error:\\s*/i, '')", client)
        quiet = client[client.index("function QuietView"):client.index("function ChainToolView")]
        self.assertNotIn("bkc-err", quiet, "一行小字的工具出错不再用红字")


    def test_voice_plugin_in_every_mode(self):
        """UT-VOICE-PLUGIN：四个模式的插件清单里都挂朗读插件
        （serverName beike_voice、BEIKE_TOOLSET voice）；简单任务的备课工具里不再重复有朗读；卡片插件给它画一行小字。"""
        patch = (ROOT / "config/dsh-beike-workspaces.patch.yml").read_text(encoding="utf-8")
        presets = patch.split("    - id: preset-beike-")[1:]
        self.assertEqual(len(presets), 4)
        for block in presets:
            name = block.split("\n", 1)[0]
            with self.subTest(mode=name):
                self.assertEqual(block.count("serverName: beike_voice"), 1)
                voice = block[block.index("id: mcp-beike-voice"):]
                self.assertIn("BEIKE_TOOLSET: 'voice'", voice[:1500])
                self.assertIn("QWEN_TTS_BASE_URL: process.env.QWEN_TTS_BASE_URL", voice[:1500])
        client = (ROOT / "dsh-plugins/chain-cards/lib/client.js").read_text(encoding="utf-8")
        self.assertIn("const VOICE = 'mcp__beike_voice__'", client)
        self.assertIn("key: VOICE + 'media_voice'", client)
        lessons = (ROOT / "dsh-plugins/beike-lessons/lib/index.js").read_text(encoding="utf-8")
        self.assertIn("export const BEIKE_TOOL = /^mcp__beike_[a-z]+__/", lessons, "task_id 核对也管朗读插件")


    def test_pdf_plugin_in_every_mode(self):
        """UT-PDF-PLUGIN：四个模式都挂看 PDF 插件
        （serverName beike_pdf、BEIKE_TOOLSET pdf），把 dsh 的数据目录显式交给它（dsh 不把 DSH_* 传给 MCP 子进程），
        人设里写明调它时 task_id 填这节课；卡片插件给它画一行小字。"""
        patch = (ROOT / "config/dsh-beike-workspaces.patch.yml").read_text(encoding="utf-8")
        presets = patch.split("    - id: preset-beike-")[1:]
        self.assertEqual(len(presets), 4)
        for block in presets:
            name = block.split("\n", 1)[0]
            with self.subTest(mode=name):
                self.assertEqual(block.count("serverName: beike_pdf"), 1)
                part = block[block.index("id: mcp-beike-pdf"):][:1500]
                self.assertIn("BEIKE_TOOLSET: 'pdf'", part)
                self.assertIn("BEIKE_DSH_HOME: process.env.DSH_HOME", part)
                self.assertIn("pdf_view", block[block.index("suffix:"):][:600])
        client = (ROOT / "dsh-plugins/chain-cards/lib/client.js").read_text(encoding="utf-8")
        self.assertIn("const PDF = 'mcp__beike_pdf__'", client)
        self.assertIn("key: PDF + 'pdf_view'", client)

    def test_qwen_backup_model(self):
        """UT-QWEN-BACKUP：默认仍是 DeepSeek；dsh 底座的多家模型插件（llm-pi-ai）
        填上百炼一家、qwen3.8-flash 一个模型，能看图；地址优先用 DASHSCOPE_BASE_URL（注册账号指向密钥中转），
        密钥按 DASHSCOPE_API_KEY 取（注册账号拿到的是假密钥，由中转换真的）。"""
        base = (ROOT / "config/dsh-beike-base.patch.yml").read_text(encoding="utf-8")
        self.assertIn("provider: deepseek-official", base)
        self.assertIn("model: deepseek-flash", base)
        qwen = base[base.index("- id: llm-pi-ai"):]
        for want in ("bailian:", "api: openai-completions", "process.env.DASHSCOPE_BASE_URL ||",
                     "https://dashscope.aliyuncs.com/compatible-mode/v1", "apiKeyEnv: DASHSCOPE_API_KEY",
                     "- id: qwen3.8-flash", "input: [text, image]", "thinkingFormat: qwen", "supportsDeveloperRole: false"):
            self.assertIn(want, qwen)
        relay = (ROOT / "deploy/m1-web/relay.mjs").read_text(encoding="utf-8")
        self.assertIn("DASHSCOPE_BASE_URL: `${base}/dashscope/compatible-mode/v1`", relay, "注册账号的 Qwen 请求走密钥中转")
        lock = (ROOT / "DSH_VERSION").read_text(encoding="utf-8")
        self.assertIn("0.2.1", lock, "llm-pi-ai 在 dsh 0.2.1 的底座里挂着；换 dsh 版本要重查")


if __name__ == "__main__":
    unittest.main()
