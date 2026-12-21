"""“简单任务”模式的小工具：生成一张图、读一段话、给一段话标拼音。

模式分“简单 vs 复杂”，由学生自己选；复杂下面是教案、PPT、游戏三个主力，简单任务就是一句话能办的事
（查资料、生成图片或语音、标拼音……）。不做自动转交、不加意图识别层。

- 图片、朗读放进任务文件夹的“素材”目录，文件名带内容，重名就往后编号，不覆盖；复杂模式以后可以直接拿来用
  （比如 PPT 里“把刚才那张图放到第 3 页”）。
- 配图、朗读用的模型和设置跟课件共用一处（media_profile.py）：生图 qwen-image-2.0、出 1024 宽的图，配音带课堂朗读指令。
- 懂国际中文教学靠工具：配图按课堂用途画，朗读按课堂读法；只有拼音没有汉字的不配音（配音读不准声调）。
- 图里不放字：生图模型写不准字——要它把“你好 nǐ hǎo Hello”写进图，
  会声调写错、漏字、写成别的字，智能体看图挑错也挑不全。所以描述里要求在图里写字的一律不画，
  每次生图都带“不要文字”的反向要求；带字的词卡交给打印素材工具（print_cards.py），字由程序排。
- 拼音先查《等级标准》词汇表（pinyin_std.py）：读音、轻声照表（程序注音会把“对不起”注成 duì bù qǐ），一个音节一个空格。
"""
from __future__ import annotations

import re
import shutil
import sys
import tempfile
import unicodedata
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]           # beike-dsh
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))

from media_profile import apply_media_profile  # noqa: E402

MATERIAL_DIR = "素材"
IMAGE_STYLES = {
    "照片": "真实生活照片质感，构图简洁明亮，主体清晰居中，暖色调，画面里不出现文字、字母、数字、Logo、水印。",
    "卡通": "扁平卡通插画，色彩明快，线条简洁，主体清晰，适合课堂投屏，画面里不出现文字、字母、数字、Logo、水印。",
    "简笔画": "黑白简笔画，线条清楚、干净，适合课堂板书和学生临摹，画面里不出现文字、字母、数字。",
}
RATIOS = ("16:9", "4:3", "1:1", "3:4", "9:16")
MAX_VOICE_CHARS = 600
SLOW_PAUSE_MS = 800
MAX_PAUSE_MS = 3000
SLOW_WORDS = re.compile(r"慢|停顿|停一停|停一下|一句一句|初级|零基础")
_HANZI = re.compile(r"[一-鿿]")
# 反向要求：画面里不要任何字（生图接口的 negative_prompt）
NO_TEXT_NEGATIVE = ("文字、汉字、拼音、英文字母、数字、标签、标题、字幕、对话气泡里的字、招牌上的字、"
                    "水印、Logo、乱码、模糊主体、过度装饰")
# 要求在图里写字的几种说法（按真实的生图描述归纳：要字的都落在这几种里，不要字的不沾）
_TONED = re.compile(r"[āáǎàēéěèīíǐìōóǒòūúǔùǖǘǚǜ]")
_TEXT_SPEC = re.compile(r"(汉字|中文|拼音|英文|英语|文字|大字|小字|单词|词语|标题|字母|字样)[是为写作：:\s]{0,2}[“「『\"'‘]")
_TEXT_LAYOUT = re.compile(r"文字区|文字栏|文字部分|[一二两三四五六几多]行(文)?字|印刷体|手写体|写着|写有|写上|印着|印有|印上|"
                          r"标着|标有|标上|标注着|配上?文字|配文|题字|字幕")
_NEGATION = re.compile(r"(不要|不能|不许|不允许|别|无|没有|禁止|避免|去掉|除)[^，。；,;]{0,8}$")


class SimpleToolError(ValueError):
    """给智能体看的错误：说清楚哪里不对、怎么改。"""


def text_request(description: str) -> str:
    """描述里是不是要求在图里写字；是的话返回那一小段原话，不是返回空串。
    “画面表达‘对不起’的意思”这种只是借引号说意思的不算；“不要出现任何文字”这种否定的不算。"""
    text = str(description or "")
    toned = _TONED.search(text)
    if toned:
        start = max(0, toned.start() - 6)
        return text[start:toned.end() + 8]
    for pattern in (_TEXT_SPEC, _TEXT_LAYOUT):
        for match in pattern.finditer(text):
            if _NEGATION.search(text[max(0, match.start() - 10):match.start()]):
                continue
            return text[max(0, match.start() - 4):match.end() + 10]
    return ""


def text_refusal(snippet: str) -> str:
    return (f"图里不放字：描述里要求在图里写字（“{snippet.strip()}”）。生图模型写不准字（声调写错、"
            "漏字、写成别的字），所以不画。要做带汉字、拼音、英文的词卡，用 print_cards：字由程序按字体排，排完逐字核对；"
            "只要插图的话，把要写的字从描述里去掉再画。")


def safety_hint(message: str) -> str:
    """内容审核拦下时补一句常见原因，免得换个说法又画同样的东西。"""
    if "内容安全" not in (message or ""):
        return message
    return (message + "常见原因：画面里有国旗、国徽、地图、真实的政治人物或品牌标志。"
            "换一种不含这些的画法（比如用不同服饰、不同肤色的人表示“不同国家”）。")


def generate_picture(prompt: str, ratio: str, style: str, work: Path) -> tuple[Path, str]:
    """真的去生一张图：图里不放字（带反向要求）；失败抛 SimpleToolError（原因说清楚）。"""
    apply_media_profile()
    from pptkit import image_agent
    result = image_agent.generate_image(
        image_agent.ImageGenerationRequest(prompt=prompt, output_dir=Path(work), aspect_ratio=ratio,
                                           style=style, negative_prompt=NO_TEXT_NEGATIVE),
        use_prompt_planner=False)
    if result.status != "ready" or not result.path:
        raise SimpleToolError(f"图没生成出来：{safety_hint(result.message)}")
    return Path(result.path), result.model


def _name_part(text: str, limit: int = 16) -> str:
    return re.sub(r'[\\/:*?"<>|\s，。！？、；：“”‘’（）()《》]+', "", text)[:limit] or "素材"


def plain_title(raw, *kinds: str) -> str:
    """成品的标题：去掉末尾自己带的种类名（“买水果（部首卡）”→“买水果”），文件名、课包里的名字会再加上，不重复。"""
    title = re.sub(r"\s+", " ", unicodedata.normalize("NFC", str(raw or ""))).strip()[:40]
    for kind in kinds:
        title = re.sub(rf"\s*[（(]?{re.escape(kind)}[）)]?$", "", title).strip()
    return title


def _target(folder: Path, stem: str, suffix: str) -> Path:
    directory = folder / MATERIAL_DIR
    directory.mkdir(parents=True, exist_ok=True)
    path, n = directory / f"{stem}{suffix}", 2
    while path.exists():
        path, n = directory / f"{stem}_{n}{suffix}", n + 1
    return path


def _folder(folder: Path | None) -> Path:
    if not folder:
        raise SimpleToolError("服务端没有绑定任务文件夹，存不了素材。")
    return Path(folder)


def make_image(folder: Path | None, description: str, style: str = "照片", ratio: str = "16:9", *, generate=None) -> dict:
    """生成一张课堂用的图，存进“素材”目录。generate 只给测试用：(提示词, 比例, 画风说明, 输出目录) → 图片文件路径。"""
    folder = _folder(folder)
    description = str(description or "").strip()
    if not description:
        raise SimpleToolError("要写清楚画什么。")
    description = description[:300]
    snippet = text_request(description)
    if snippet:
        raise SimpleToolError(text_refusal(snippet))
    style = style if style in IMAGE_STYLES else "照片"
    ratio = ratio if ratio in RATIOS else "16:9"
    prompt = f"国际中文课堂教学配图：{description}。"
    with tempfile.TemporaryDirectory() as work:
        if generate is not None:
            produced, model = Path(generate(prompt, ratio, IMAGE_STYLES[style], Path(work))), "test"
        else:
            produced, model = generate_picture(prompt, ratio, IMAGE_STYLES[style], Path(work))
        target = _target(folder, f"图片_{_name_part(description)}", produced.suffix or ".png")
        shutil.copyfile(produced, target)
    return {"path": str(target.relative_to(folder)), "name": target.name, "style": style, "ratio": ratio, "model": model}


def _voice_segments(text: str, sentences) -> list[tuple[str, int | None]]:
    """要读的句子：智能体自己切好的一句一句（sentences，可带每句后停多久），或者一整段（text，程序按句切）。
    只有标点、没有字的一段不读（课文对话的后引号被单独切出来时，百炼回 400，整段朗读失败）。"""
    from pptkit.audio_agent import _SPEAKABLE, _tts_chunks
    if sentences:
        if not isinstance(sentences, list):
            raise SimpleToolError("sentences 要是一句一句的列表。")
        out = []
        for item in sentences:
            if isinstance(item, dict):
                words, pause = str(item.get("text") or "").strip(), item.get("pause_ms")
            else:
                words, pause = str(item or "").strip(), None
            if pause is not None:
                try:
                    pause = max(0, min(MAX_PAUSE_MS, int(pause)))
                except (TypeError, ValueError):
                    raise SimpleToolError("pause_ms 要是毫秒数（0—3000），比如 800。") from None
            out.append((words, pause))
    else:
        out = [(chunk, None) for chunk in _tts_chunks(str(text or ""), exact_text=True)]
    return [(words, pause) for words, pause in out if words and _SPEAKABLE.search(words)]


def _join_voice(parts: list[tuple[bytes, int]]) -> bytes:
    """几段 WAV 接成一个，每段后面按要求留静音（最后一段不留）。"""
    import io
    import wave
    from pptkit.audio_agent import finalize_streaming_wav
    out, params, frames = io.BytesIO(), None, []
    for index, (data, pause) in enumerate(parts):
        with wave.open(io.BytesIO(finalize_streaming_wav(data)), "rb") as source:
            here = (source.getnchannels(), source.getsampwidth(), source.getframerate())
            if params is None:
                params = here
            elif here != params:
                raise SimpleToolError("几句的音频格式不一样，没法接在一起，请再读一次。")
            frames.append(source.readframes(source.getnframes()))
        if pause and index < len(parts) - 1:
            frames.append(b"\x00" * (round(params[2] * pause / 1000) * params[0] * params[1]))
    with wave.open(out, "wb") as target:
        target.setnchannels(params[0])
        target.setsampwidth(params[1])
        target.setframerate(params[2])
        target.writeframes(b"".join(frames))
    return out.getvalue()


def make_voice(folder: Path | None, text: str = "", reading_style: str = "", *, sentences=None, generate=None) -> dict:
    """读中文，存进“素材”目录。可以给一整段（text），也可以给智能体自己切好的一句一句（sentences，每句可带停顿毫秒）。
    怎么读由大模型决定——怎么切句、数字符号英文怎么说成中文，交给智能体；
    工具保证的是：只有标点的句子不送去读；哪一句读不了就点名是哪一句、为什么，让智能体只改这一句再读，不再整段失败。
    generate 只给测试用：(一句, 朗读指令, 输出目录) → 音频文件路径。"""
    folder = _folder(folder)
    segments = _voice_segments(text, sentences)
    if not segments:
        raise SimpleToolError("要给出读什么（有汉字的句子）。")
    total = sum(len(words) for words, _ in segments)
    if total > MAX_VOICE_CHARS:
        raise SimpleToolError(f"一次最多读 {MAX_VOICE_CHARS} 个字，这次 {total} 个，长的请分几次读。")
    for index, (words, _) in enumerate(segments, 1):
        if not _HANZI.search(words):
            raise SimpleToolError(f"第 {index} 句「{words[:40]}」没有汉字，配音读不准：数字、符号、英文请写成中文说法"
                                  f"（比如“26-1”写成“二十六之一”），拼音请写成汉字。只改这一句再读，别的句子不用改。")
    from pptkit.ppt_media_filler import reading_instructions
    instructions = reading_instructions("reading", str(reading_style or "").strip()[:200])
    # qwen3-tts-flash 不认语速（rate 0.6 和 1.0 读出来差不到 0.3 秒），也不认朗读指令。
    # 老师说“慢一点、停顿、给初级学生听”时，能做到的是句子之间停一停：每句后面留 0.8 秒（某句自己写了 pause_ms 就照它）
    slow = bool(SLOW_WORDS.search(str(reading_style or "")))
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        model = "test"
        if generate is None:
            apply_media_profile()
            from pptkit import audio_agent

        def one(index: int, words: str) -> tuple[bytes, str]:
            here = root / f"s{index}"
            here.mkdir()
            if generate is not None:
                return Path(generate(words, instructions, here)).read_bytes(), "test"
            result = audio_agent.generate_audio(audio_agent.AudioGenerationRequest(
                prompt=words, output_dir=here, exact_text=True, instructions=instructions))
            if result.status != "ready" or not result.audio_path:
                raise SimpleToolError(f"第 {index} 句「{words[:40]}」配音服务读不出来（{str(result.message)[:160]}）。"
                                      "请把这一句改写成能读的中文（去掉特殊符号，数字、英文写成中文说法）再读，别的句子不用改。")
            return Path(result.audio_path).read_bytes(), result.model

        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=4) as pool:
            done = list(pool.map(lambda job: one(*job), [(i, w) for i, (w, _) in enumerate(segments, 1)]))
        model = done[0][1]
        pauses = [pause if pause is not None else (SLOW_PAUSE_MS if slow else 0) for _, pause in segments]
        audio = done[0][0] if len(done) == 1 else _join_voice([(data, pause) for (data, _), pause in zip(done, pauses)])
        spoken = "".join(words for words, _ in segments)
        target = _target(folder, f"朗读_{_name_part(spoken, 12)}", ".wav")
        target.write_bytes(audio)
    out = {"path": str(target.relative_to(folder)), "name": target.name, "chars": total, "sentences": len(segments), "model": model}
    if generate is None:
        from pptkit.audio_agent import supports_instructions
        if not supports_instructions(model):
            out["reading_style"] = ("默认读法（这个配音模型不认朗读要求，没有按“" + str(reading_style).strip()[:60] + "”读）"
                                    if str(reading_style or "").strip() else "默认读法（这个配音模型不认“稍慢、句间停顿”这类要求）")
    if any(pauses[:-1]):
        out["reading_style"] = ("每句之间停 0.8 秒，听起来慢一些（配音模型本身的语速改不了）" if slow
                                else "按给的停顿在句子之间留了空（配音模型本身的语速改不了）")
        out["pause_ms"] = max(pauses[:-1])
    return out


def to_pinyin(text: str) -> dict:
    """给一段中文标拼音：词的读音先查《等级标准》词汇表（读音、轻声照表，一个音节一个空格），表里没有的字程序逐字注；
    一个词在表里有几种读音的、程序注的多音字，都列在 polyphones 里要按意思核对
    （例：“当过”的“过”会注成 guò、“很长”的“长”会注成 zhǎng）。"""
    text = str(text or "").strip()
    if not text:
        raise SimpleToolError("要给出标拼音的文字。")
    import pinyin_std
    out = pinyin_std.standard_pinyin(text)
    by_source = {}
    for word in out["words"]:
        by_source.setdefault(word["source"], []).append(word["text"])
    return {"text": out["text"], "pinyin": out["pinyin"], "polyphones": out["polyphones"],
            "sources": {source: "、".join(items) for source, items in by_source.items()},
            "note": "词的读音取自《国际中文教育中文水平等级标准》词汇表（读音、轻声照表），一个音节一个空格；"
                    "表里没有的字是程序逐字注的。polyphones 里的要按这句话的意思核对。"}
