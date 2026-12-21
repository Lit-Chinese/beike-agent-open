"""PPT 工作区课件工具的冒烟检查：像 dsh 那样起 chain_mcp.py（stdio、BEIKE_TOOLSET=ppt），
把样张《今天几号》从拟大纲走到导出。部署后在容器里跑：

  docker exec <容器名> python3 <仓库位置>/scripts/ppt_smoke.py [--pages 30] [--out 目录]

- 用临时任务（不碰真任务），状态和成品都在临时目录里，跑完删掉；--out 把导出的 PPTX 另存一份。
- 确认大纲走网页卡片用的同一条命令（ppt_tools.py confirm），顺带核对两边找的是同一个任务目录。
- 环境里有百炼密钥就真的配图、配朗读（要花钱），没有就只检查“配不上只提醒、页面照样做”。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from pptkit.sample_jintianjihao import OUTLINE_CONTRACT  # noqa: E402

PPT_TOOLS = {"ppt_catalog", "ppt_outline", "ppt_page", "ppt_export", "ppt_status"}
TASK = "ppt-smoke"


class Mcp:
    def __init__(self, env: dict, log: Path):
        self.log = log.open("w", encoding="utf-8")
        self.proc = subprocess.Popen([sys.executable, str(ROOT / "scripts/chain_mcp.py")], cwd=ROOT, env=env, text=True,
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.log)
        self.next_id = 0

    def call(self, method: str, params: dict | None = None) -> dict:
        self.next_id += 1
        self.proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": self.next_id, "method": method, "params": params or {}},
                                         ensure_ascii=False) + "\n")
        self.proc.stdin.flush()
        line = self.proc.stdout.readline()
        if not line:
            raise SystemExit(f"chain_mcp.py 退出了，见 {self.log.name}")
        return json.loads(line)

    def tool(self, name: str, args: dict | None = None) -> tuple[bool, object]:
        # 每个工具都要带绑定的任务编号（工作区设定里告诉模型的就是这个）
        arguments = {**(args or {}), "task_id": TASK}
        result = self.call("tools/call", {"name": name, "arguments": arguments})["result"]
        text = result["content"][0]["text"]
        return (True, text) if result.get("isError") else (False, json.loads(text))

    def close(self) -> None:
        self.proc.stdin.close()
        self.proc.wait(timeout=30)
        self.log.close()


def sample_pages(limit: int) -> list[tuple[dict, dict]]:
    pages = []
    for s in OUTLINE_CONTRACT["slides"][:limit]:
        outline = {"page_type": s["pageType"], "title": s.get("title", ""), "teaching_purpose": s.get("teachingPurpose", ""),
                   "content_brief": s.get("contentBrief", ""), "needs_image": bool(s.get("needsImage")),
                   "image_purpose": s.get("imageTeachingPurpose", "")}
        pages.append((outline, s.get("screenContent") or s.get("slots")))
    return pages


def _media_model(kind: str, env: dict) -> str:
    """按 pptkit 自己的读法（环境变量，再看 beike-dsh/.env）说清楚这次会不会真的调百炼、用哪个模型。"""
    from pptkit import audio_agent, image_agent
    from pptkit.media_common import MediaGenerationError
    try:
        config = (image_agent.load_image_config(environ=env) if kind == "image"
                  else audio_agent.load_tts_config(environ=env))
    except MediaGenerationError:
        return "没配置百炼密钥（只能从图库找，配不上应当只提醒）" if kind == "image" else "没配置百炼密钥（应当只提醒）"
    return f"百炼 {config.model}（真调，要花钱）"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--pages", type=int, default=30, help="做样张的前几页（最多 30）")
    parser.add_argument("--theme", default="黛山")
    parser.add_argument("--out", help="导出的 PPTX 另存到这个目录")
    opts = parser.parse_args()

    failures: list[str] = []
    def check(ok: bool, what: str) -> None:
        print(("  ✓ " if ok else "  ✗ ") + what, flush=True)
        if not ok:
            failures.append(what)

    temp = Path(tempfile.mkdtemp(prefix="ppt-smoke-"))
    env = {**os.environ, "BEIKE_TOOLSET": "ppt", "BEIKE_OWNER_ID": "smoke", "BEIKE_TASK_ID": TASK,
           "BEIKE_TASK_ROOT": str(temp / "runtime"), "BEIKE_TASK_DIR": str(temp / "任务")}
    # 配图、朗读的设置和工具、网页按钮用的同一处（ppt_tools.MEDIA_PROFILE），这里只为开头那行显示
    sys.path.insert(0, str(ROOT / "scripts"))
    from ppt_tools import MEDIA_PROFILE
    shown = {**MEDIA_PROFILE, **env}
    (temp / "任务").mkdir()
    print(f"临时任务：{temp}\n配图：{_media_model('image', shown)}；朗读：{_media_model('tts', shown)}")
    mcp = Mcp(env, temp / "chain_mcp.stderr.log")
    try:
        init = mcp.call("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "ppt-smoke"}})
        check("课件工具" in init["result"].get("instructions", ""), "起得来，说明里有课件工具")
        names = {t["name"] for t in mcp.call("tools/list")["result"]["tools"]}
        check(PPT_TOOLS <= names, f"五个课件工具都在（共 {len(names)} 个工具）")

        err, catalog = mcp.tool("ppt_catalog")
        check(not err and len(catalog["page_types"]) == 24 and len(catalog["themes"]) == 3, "页型 24 种、主题 3 套")

        pages = sample_pages(opts.pages)
        err, outline = mcp.tool("ppt_outline", {"title": "今天几号", "lesson_label": "第1课 · 今天几号", "theme": opts.theme,
                                                "pages": [p for p, _ in pages]})
        check(not err and outline["status"] == "awaiting_confirmation", f"大纲存为草稿（{len(pages)} 页，主题 {opts.theme}）")
        if err:
            print("   ", outline)
            return 1

        err, text = mcp.tool("ppt_page", {"page": 1, "slots": pages[0][1]})
        check(err and "确认大纲" in text, "没确认不让做页")

        done = subprocess.run([sys.executable, str(ROOT / "scripts/ppt_tools.py"), "confirm", outline["outline_id"], outline["sha256"]],
                              cwd=ROOT, env=env, capture_output=True, text=True, timeout=60)
        confirmed = json.loads(done.stdout or "{}")
        check(confirmed.get("status") == "confirmed", "网页卡片那条确认命令能确认（和工具找的是同一个任务）")

        print("逐页做：")
        media = {"images": [0, 0], "audio": [0, 0]}
        slow = []
        for n, (row, slots) in enumerate(pages, 1):
            start = time.monotonic()
            err, page = mcp.tool("ppt_page", {"page": n, "slots": slots})
            spent = time.monotonic() - start
            if err:
                check(False, f"第 {n} 页 {row['page_type']}：{page}")
                continue
            for key in media:
                got, total = map(int, page[key].split("/"))
                media[key][0] += got
                media[key][1] += total
            note = f"配图 {page['images']}，朗读 {page['audio']}，{spent:.1f} 秒"
            if page["warnings"]:
                note += "；提醒：" + "；".join(page["warnings"])[:160]
            print(f"  · 第 {n} 页 {page['label']}：{note}", flush=True)
            if spent > 120:
                slow.append(n)
        check(not slow, "每页两分钟内做完" + (f"（慢的：{slow}）" if slow else ""))
        print(f"  配图共 {media['images'][0]}/{media['images'][1]}，朗读共 {media['audio'][0]}/{media['audio'][1]}")

        start = time.monotonic()
        err, exported = mcp.tool("ppt_export")
        check(not err, f"导出并过交付验收（{time.monotonic() - start:.1f} 秒）")
        if err:
            print("   ", exported)
            return 1
        path = temp / "任务" / exported["path"]
        with zipfile.ZipFile(path) as z:
            slides = [n for n in z.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)]
            pictures = [n for n in z.namelist() if n.startswith("ppt/media/") and not n.endswith((".wav", ".mp3", ".m4a"))]
            sounds = [n for n in z.namelist() if n.startswith("ppt/media/") and n.endswith((".wav", ".mp3", ".m4a"))]
        check(len(slides) == len(pages), f"{exported['name']}：{len(slides)} 页，{path.stat().st_size // 1024} KB，"
                                         f"图片文件 {len(pictures)} 个，音频文件 {len(sounds)} 个")
        for w in exported["warnings"][:8]:
            print("   提醒：", w)

        err, st = mcp.tool("ppt_status")
        check(not err and not st["remaining"] and st["exports"][-1]["complete"], "状态：全部做完、导出过一版")
        if opts.out:
            Path(opts.out).mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, Path(opts.out) / path.name)
            print("PPTX 另存到", Path(opts.out) / path.name)
    finally:
        mcp.close()
        shutil.rmtree(temp, ignore_errors=True)
    print("全部通过" if not failures else f"没通过 {len(failures)} 项")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
