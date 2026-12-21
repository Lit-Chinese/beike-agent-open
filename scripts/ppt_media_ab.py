"""课件配图、朗读的新旧模型对照：同一句提示词、同一尺寸出图，同一段课文配音，放在一起看、听。

  python3 scripts/ppt_media_ab.py 输出目录 [--images 3] [--voices 4]

旧 = 旧版在用的 qwen-image-2.0、qwen3-tts-flash（不带朗读指令）；
新 = 新版方案的 qwen-image-2.0-pro-2026-06-22、qwen3-tts-instruct-flash（带课堂朗读指令）。
提示词和课文取自样张《今天几号》，走课件链路同一套代码（ppt_media_filler、image_agent、audio_agent）。
要百炼密钥（环境变量或 beike-dsh/.env），会真的花钱：默认 6 张图、8 段音频。输出目录里有 index.html，用浏览器打开对照。
每段音频再用 qwen3-asr-flash 转写一遍，对照页上写出“实际读出来的是什么”（新配音拿到拼音会乱编）。
只重做一类时用 --images 0 或 --voices 0，另一类沿用上次的结果。
"""
from __future__ import annotations

import argparse
import base64
import html
import json
import shutil
import sys
import time
import urllib.request
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from pptkit import audio_agent, image_agent, ppt_media_filler  # noqa: E402
from pptkit.ppt_template_engine import build_deck  # noqa: E402
from pptkit.sample_jintianjihao import OUTLINE_CONTRACT  # noqa: E402

IMAGE_MODELS = {"旧": "qwen-image-2.0", "新": "qwen-image-2.0-pro-2026-06-22"}
TTS_MODELS = {"旧": "qwen3-tts-flash", "新": "qwen3-tts-instruct-flash"}


def sample_media(images: int, voices: int) -> tuple[list[str], list[tuple[str, str]]]:
    """从样张里取出课件链路实际会发出去的配图提示词和朗读文本（每种读法取一段）。"""
    prompts, speeches = [], {}
    deck = build_deck(OUTLINE_CONTRACT, "daishan")
    for number, slide in enumerate(deck["slides"], 1):
        def record_image(prompt, ratio):
            prompts.append(prompt)
            return "", "none", "none", "只取提示词"

        def record_tts(speech, hint):
            speeches.setdefault(hint, speech)
            return "", "none", "none", "只取文本"

        ppt_media_filler.fill_slide_media(json.loads(json.dumps(slide)), slide_number=number, deck_title="今天几号",
                                          generate_image=record_image, generate_tts=record_tts)
    return list(dict.fromkeys(prompts))[:images], list(speeches.items())[:voices]


def transcribe(path: Path, cfg: audio_agent.QwenTTSConfig) -> str:
    """用百炼的语音识别听一遍，看实际读的是什么。"""
    audio = "data:audio/wav;base64," + base64.b64encode(path.read_bytes()).decode()
    body = {"model": "qwen3-asr-flash",
            "input": {"messages": [{"role": "system", "content": [{"text": ""}]}, {"role": "user", "content": [{"audio": audio}]}]},
            "parameters": {"asr_options": {"language": "zh", "enable_itn": False}}}
    request = urllib.request.Request(f"{cfg.base_url}/services/aigc/multimodal-generation/generation", data=json.dumps(body).encode(),
                                     headers={"Authorization": f"Bearer {cfg.api_key}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return json.load(response)["output"]["choices"][0]["message"]["content"][0]["text"]
    except Exception as exc:   # 转写只是辅助，失败不影响对照
        return f"（没转写成：{type(exc).__name__}）"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("out")
    parser.add_argument("--images", type=int, default=3)
    parser.add_argument("--voices", type=int, default=4)
    opts = parser.parse_args()
    out = Path(opts.out)
    out.mkdir(parents=True, exist_ok=True)
    prompts, speeches = sample_media(opts.images, opts.voices)
    image_cfg, tts_cfg = image_agent.load_image_config(), audio_agent.load_tts_config()
    previous = json.loads((out / "对照.json").read_text(encoding="utf-8")) if (out / "对照.json").is_file() else []
    rows = [r for r in previous if (r["kind"] == "image" and not prompts) or (r["kind"] == "audio" and not speeches)]

    for i, prompt in enumerate(prompts, 1):
        row = {"kind": "image", "prompt": prompt, "files": {}}
        for side, model in IMAGE_MODELS.items():
            work = out / "_work" / f"img{i}-{side}"
            start = time.monotonic()
            result = image_agent.generate_image(
                image_agent.ImageGenerationRequest(prompt=prompt, output_dir=work, aspect_ratio="16:9",
                                                   style=ppt_media_filler._IMAGE_STYLE_DIRECTIVE),
                config=replace(image_cfg, model=model), use_prompt_planner=False)
            spent = time.monotonic() - start
            if result.status == "ready" and result.path:
                name = f"图{i}_{side}_{model}{Path(result.path).suffix}"
                shutil.copy2(result.path, out / name)
                row["files"][side] = {"file": name, "model": model, "seconds": round(spent, 1),
                                      "size": f"{result.width}×{result.height}"}
            else:
                row["files"][side] = {"error": result.message, "model": model}
            print(f"图{i} {side} {model}：{row['files'][side].get('file') or row['files'][side]['error']}（{spent:.1f} 秒）", flush=True)
        rows.append(row)

    for i, (hint, speech) in enumerate(speeches, 1):
        instructions = ppt_media_filler.reading_instructions(hint)
        row = {"kind": "audio", "hint": hint, "speech": speech, "instructions": instructions, "files": {}}
        for side, model in TTS_MODELS.items():
            work = out / "_work" / f"voice{i}-{side}"
            start = time.monotonic()
            result = audio_agent.generate_audio(
                audio_agent.AudioGenerationRequest(prompt=speech, output_dir=work, exact_text=True,
                                                   instructions=instructions),
                config=replace(tts_cfg, model=model))
            spent = time.monotonic() - start
            if result.status == "ready" and result.audio_path:
                name = f"读{i}_{hint}_{side}_{model}{Path(result.audio_path).suffix}"
                shutil.copy2(result.audio_path, out / name)
                row["files"][side] = {"file": name, "model": model, "seconds": round(spent, 1),
                                      "instructions": bool(result.metadata.get("instructions")),
                                      "heard": transcribe(out / name, tts_cfg)}
            else:
                row["files"][side] = {"error": result.message, "model": model}
            print(f"读{i}（{hint}）{side} {model}：{row['files'][side].get('file') or row['files'][side]['error']}（{spent:.1f} 秒）"
                  f"听写：{row['files'][side].get('heard', '')}", flush=True)
        rows.append(row)

    rows.sort(key=lambda r: r["kind"] != "image")
    shutil.rmtree(out / "_work", ignore_errors=True)
    (out / "对照.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    (out / "index.html").write_text(render(rows), encoding="utf-8")
    print("对照页：", out / "index.html")
    return 0


def render(rows: list[dict]) -> str:
    e = html.escape
    cells = []
    for row in rows:
        def cell(side):
            f = row["files"].get(side) or {}
            if "error" in f:
                return f"<td><b>{side}</b> {e(f['model'])}<br><span class=err>没生成：{e(f['error'])}</span></td>"
            media = (f"<img src='{e(f['file'])}'>" if row["kind"] == "image"
                     else f"<audio controls preload=none src='{e(f['file'])}'></audio>")
            extra = f"，{e(f['size'])}" if row["kind"] == "image" else ("，带朗读指令" if f.get("instructions") else "，不带指令")
            heard = f"<br><small>语音识别听到的：{e(f['heard'])}</small>" if f.get("heard") else ""
            return f"<td><b>{side}</b> {e(f['model'])}（{f['seconds']} 秒{extra}）<br>{media}{heard}</td>"
        head = (f"<p class=q>提示词：{e(row['prompt'])}</p>" if row["kind"] == "image"
                else f"<p class=q>朗读（{e(row['hint'])}）：{e(row['speech'])}<br><small>新版朗读指令：{e(row['instructions'])}</small></p>")
        cells.append(f"<section>{head}<table><tr>{cell('旧')}{cell('新')}</tr></table></section>")
    return ("<!doctype html><meta charset=utf-8><title>课件配图、朗读新旧对照</title><style>"
            "body{font-family:sans-serif;max-width:1400px;margin:20px auto;padding:0 16px}td{vertical-align:top;width:50%;padding:8px}"
            "img{width:100%;border:1px solid #ccc}audio{width:100%;margin-top:6px}.q{background:#f4f4f4;padding:8px}.err{color:#b00}"
            "section{margin-bottom:28px}</style><h1>课件配图、朗读：新旧模型对照（同提示词、同尺寸、同课文）</h1>"
            + "".join(cells))


if __name__ == "__main__":
    sys.exit(main())
