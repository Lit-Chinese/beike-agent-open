"""测试共用的夹具（docs/spec/09_单元测试计划.md 第三节）。

- LessonSandbox：临时的备课目录和运行记录，开几节课（四个子文件夹＋素材），给出这节课的环境变量；
- Mcp：起一个 chain_mcp.py 子进程，按真的 JSON-RPC 收发（MCP 接口层的用例都走它）；
- cli()：跑命令行程序（toolbox_cli、ppt_tools、print_cards、kb_preview），返回解析好的 JSON；
- WORDS、TEXT：假数据——一节“买水果”的课。
全都在临时目录里，不碰 .local/、真实数据；不连网、不用真密钥。
"""
from __future__ import annotations

import contextlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
for path in (str(SCRIPTS), str(ROOT)):
    if path not in sys.path:
        sys.path.insert(0, path)

OWNER = "t_demo"
SUBFOLDERS = ("教案", "PPT", "游戏", "资料", "素材")
# 假数据：一节“买水果”的课
WORDS = [{"hanzi": "苹果", "english": "apple"}, {"hanzi": "香蕉", "english": "banana"},
         {"hanzi": "喜欢", "english": "like"}, {"hanzi": "多少钱", "english": "how much"}]
TEXT = "A：你喜欢吃什么水果？\nB：我喜欢吃苹果，也喜欢吃香蕉。\nA：苹果多少钱一斤？\nB：五块钱一斤。"
# 进程里不该有真密钥：子进程一律用这份“干净”的环境
SECRET_HINTS = ("KEY", "SECRET", "TOKEN", "PASSWORD", "CREDENTIAL")


def clean_env(**extra) -> dict:
    env = {k: v for k, v in os.environ.items() if not any(h in k.upper() for h in SECRET_HINTS) and not k.startswith("BEIKE_")}
    env.update({k: str(v) for k, v in extra.items() if v is not None})
    return env


class LessonSandbox:
    """with LessonSandbox("l1", "l2") as box: box.env("l1") / box.folder("l1") / box.runtime("l1")"""

    def __init__(self, *lessons: str, owner: str = OWNER):
        self.owner, self.lessons = owner, lessons or ("lesson-a",)

    def __enter__(self):
        self._temp = tempfile.TemporaryDirectory(prefix="beike-test-")
        self.root = Path(self._temp.name)
        self.tasks = self.root / "tasks"
        self.task_root = self.root / "runtime"
        for lesson in self.lessons:
            for sub in SUBFOLDERS:
                (self.folder(lesson) / sub).mkdir(parents=True, exist_ok=True)
        self.task_root.mkdir()
        return self

    def __exit__(self, *exc):
        self._temp.cleanup()

    def folder(self, lesson: str) -> Path:
        return self.tasks / self.owner / lesson

    def runtime(self, lesson: str) -> Path:
        return self.task_root / self.owner / lesson

    def env(self, lesson: str | None = None, toolset: str | None = None, **extra) -> dict:
        """网页版的环境：设了 BEIKE_TASKS_DIR（按 task_id 找课）；lesson 给了就再绑定这一节（命令行用）。"""
        lesson = lesson or self.lessons[0]
        return clean_env(BEIKE_TASKS_DIR=self.tasks, BEIKE_TASK_ROOT=self.task_root, BEIKE_OWNER_ID=self.owner,
                         BEIKE_TASK_ID=lesson, BEIKE_TASK_DIR=self.folder(lesson), BEIKE_TOOLSET=toolset, **extra)

    @contextlib.contextmanager
    def bound(self, lesson: str | None = None, **extra):
        """在本进程里绑定这节课（直接 import 模块的用例用），结束后环境变量原样恢复。"""
        env = self.env(lesson, **extra)
        keys = [k for k in env if k.startswith("BEIKE_")]
        saved = {k: os.environ.get(k) for k in keys}
        os.environ.update({k: env[k] for k in keys})
        try:
            yield
        finally:
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    def lesson_store(self, lesson: str | None = None):
        import lesson_store
        return lesson_store.Lesson(self.runtime(lesson or self.lessons[0]) / "lesson")

    def materials(self, lesson: str | None = None) -> list[str]:
        """素材文件夹里的文件名（排序）。"""
        return sorted(p.name for p in (self.folder(lesson or self.lessons[0]) / "素材").rglob("*") if p.is_file())


class Mcp:
    """with Mcp(env) as mcp: mcp.names() / mcp.call("kb_search", task_id=..., query=...) -> (is_error, text)"""

    def __init__(self, env: dict):
        self.env, self._id = env, 0

    def __enter__(self):
        self.proc = subprocess.Popen([sys.executable, str(SCRIPTS / "chain_mcp.py")], cwd=ROOT, env=self.env,
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.info = self.request("initialize", {"protocolVersion": "2024-11-05", "capabilities": {},
                                                "clientInfo": {"name": "test", "version": "0"}})
        return self

    def __exit__(self, *exc):
        self.proc.stdin.close()
        try:
            self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.proc.kill()
        self.proc.stdout.close()
        self.proc.stderr.close()

    def send(self, method: str, params: dict | None = None) -> dict:
        """发一条请求，回这条的完整响应（含 error 字段时也原样回）。"""
        self._id += 1
        self.proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": self._id, "method": method, "params": params or {}},
                                         ensure_ascii=False) + "\n")
        self.proc.stdin.flush()
        while True:
            line = self.proc.stdout.readline()
            if not line:
                raise RuntimeError("chain_mcp 没有回应：" + self.proc.stderr.read()[-2000:])
            message = json.loads(line)   # 每一行都必须是合法 JSON（工具里的 print 不许弄坏协议）
            if message.get("id") == self._id:
                return message

    def request(self, method: str, params: dict | None = None) -> dict:
        message = self.send(method, params)
        if "error" in message:
            raise RuntimeError(message["error"])
        return message["result"]

    def tools(self) -> list[dict]:
        return self.request("tools/list")["tools"]

    def names(self) -> set[str]:
        return {tool["name"] for tool in self.tools()}

    def call(self, name: str, **args) -> tuple[bool, str]:
        result = self.request("tools/call", {"name": name, "arguments": args})
        return bool(result.get("isError")), "".join(part.get("text", "") for part in result["content"])

    def ok(self, name: str, **args) -> str:
        """这一次调用必须成功，回文字。"""
        error, text = self.call(name, **args)
        if error:
            raise AssertionError(f"{name} 出错：{text}")
        return text


def cli(script: str, argv: list[str], env: dict, stdin: dict | str | None = None) -> tuple[int, dict]:
    """跑 scripts/ 下的命令行程序，回（退出码，输出的 JSON）。"""
    data = stdin if isinstance(stdin, str) or stdin is None else json.dumps(stdin, ensure_ascii=False)
    proc = subprocess.run([sys.executable, str(SCRIPTS / script), *argv], input=data or "", capture_output=True,
                          text=True, env=env, cwd=ROOT, timeout=300)
    try:
        return proc.returncode, json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise AssertionError(f"{script} 没输出 JSON：{proc.stdout[-500:]} {proc.stderr[-1500:]}") from exc


def has_library() -> bool:
    current = ROOT / "data" / "kb" / "library" / "current.json"
    if not current.is_file():
        return False
    version = json.loads(current.read_text())["version"]
    return (current.parent / version / "library.sqlite3").is_file()


def dsh_repo() -> Path | None:
    for candidate in (os.environ.get("BEIKE_DSH_REPO"), str(ROOT / ".local" / "dsh"), "/opt/dsh"):
        if candidate and (Path(candidate) / "packages").is_dir():
            return Path(candidate)
    return None
