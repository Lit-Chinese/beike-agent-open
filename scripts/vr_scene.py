"""VR 场景课件（游戏模式里的功能）。

一句话说清场景和要学的词，出一个网页：一张画出来的课堂场景铺成能转一整圈的球（补不上接缝的老图是 180° 半球），
按住拖动环顾，场景里有可点的圆点，
点开是汉字、拼音、英文和朗读；三步任务：观察（点齐所有圆点）→ 探索（听每样东西挂的句子）→ 挑战（听读音找东西）。

做法：
1. 画场景：百炼万相 wan2.7-image 出一张 2880×1440（2:1）的全景图，不许有字（要较便宜、最快、不太糊的：
   它画的是真正的 360° 全景、左右天然接得上，约 29 秒、约 0.2 元；qwen-image 系列画成普通街景、要补缝；
   wan2.7-image-pro 能出 4096×2048 但要一分多钟、0.5 元）；
1½. 补成一整圈：AI 画的图左右两边接不上，只能转半圈。把图左右对调，接缝挪到正中间，
   用万相“局部重绘”只重画缝那一竖条（qwen-image 改图会把整张重画，不行；万相 11 秒、改动只在涂白的那条），
   再只把这一条贴回原图、对调回来；头顶、脚下那一窄条慢慢化成平均颜色（一整圈的图在正上方、正下方会挤成一点）。
   补不上（网络、额度）就照旧半圈，课件照出，回话里说明；
1¾. 深度图（转动视角时近处的东西移动得比远处快，有纵深感）：让 wan2.7-image 把这张全景改画成灰度深度图
   （近白远黑，约 8 秒、和原图边对边对得上；qwen-image 画不出来）。和找位置同时跑，几乎不多等。网页按它把球面
   “推近拉远”，镜头随转动、鼠标轻轻晃，近处的摊位就比远处的挪得多；天空（最黑的地方）上飘云。没做出来就照旧平的；
2. 找位置：视觉模型（qwen3-vl-plus）看图，给出每样东西中心在图上的位置；找不到的列出来，老师可以直接给位置
   （网页右上角 📍 打开后鼠标处显示“x, y”，0—100），或者换个说法再找；
3. 拼音一律走 pinyin_std（《等级标准》词表，一个音节一个空格；这节课词表里确认过的读音优先），不让模型写；
4. 出一个文件：图片、three.js（third_party/three）、内容都嵌进去，双击就能在电脑浏览器里打开，也能在 dsh 的预览里玩；
   放在这节课的“游戏”文件夹，文件名带“第N版”，从不覆盖；登记进课包（种类“VR场景”），接着改、按新词表重做都照它。
同一张图存在运行目录的 vr/ 下：接着改（换词、挪圆点、加句子）不重画，要换场景才重画。

真正的 VR 头显（WebXR）要 https，现在的站是 http，这里只做电脑、手机浏览器里的“环顾”。
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import re
import unicodedata
from pathlib import Path

import model_lib as ML
import pinyin_std
import simple_tools as S
import vr_activities as A

HERE = Path(__file__).resolve().parent
TEMPLATE = HERE / "vr_scene_template.html"
THREE = HERE.parent / "third_party" / "three" / "three.min.js"
GAME_DIR = "游戏"
KIND = "VR场景"
SIZE = (2880, 1440)   # wan2.7-image 文生图最多约 420 万像素，2:1 最大就是这个
SEAM, FEATHER, POLE = SIZE[0] // 16, SIZE[0] // 64, 0.12
DEPTH_SIZE = (1024, 512)   # 深度图存这么大就够（网页里还要再模糊一下，免得边上撕开）   # 接缝两边各重画 1/16 宽、边上 1/64 宽渐变着贴回；上下各 12% 化开
MIN_ITEMS, MAX_ITEMS, MAX_SENTENCES, MAX_LINE = 3, 8, 4, 40
# 两个模式：二次元＝卡通插画（原来的水彩、卡通），三次元＝写实照片
# （wan2.7-image 画得出像真照片的 360° 全景，速度、价钱和二次元一样）。旧课包里记的“水彩/卡通/写实”照样认
STYLES = {"二次元": "明亮细腻的卡通插画风格，线条干净，色彩鲜艳",
          "三次元": "写实摄影风格，像用全景相机在现场真实拍摄的 360 度照片，自然光，细节清楚"}
STYLE_ALIASES = {"水彩": "二次元", "卡通": "二次元", "插画": "二次元", "动漫": "二次元",
                 "写实": "三次元", "照片": "三次元", "真实": "三次元", "实景": "三次元"}


def read_style(raw) -> str:
    style = str(raw or "二次元").strip()
    style = STYLE_ALIASES.get(style, style)
    if style not in STYLES:
        raise VrSceneError("画风只有两种：二次元（卡通插画）、三次元（写实照片）。")
    return style


class VrSceneError(ValueError):
    """给老师、给智能体看的：说清楚哪里不对、怎么改。"""


def _text(value, limit: int, what: str) -> str:
    text = re.sub(r"\s+", " ", unicodedata.normalize("NFC", str(value or ""))).strip()
    if len(text) > limit:
        raise VrSceneError(f"{what}太长了（{len(text)} 个字），最多 {limit} 个字。")
    return text


# ── 要放进场景的东西 ─────────────────────────────────────────────────
def read_items(args: dict, lesson=None) -> list[dict]:
    """items：[{hanzi, english, find（画面里它长什么样，找位置用）, sentences：[一句, 一句]}]；
    或 word_ids：从本课词表里选（汉字、英文照词表）。两种可以一起给，词表里的排在前面。"""
    items = []
    if args.get("word_ids"):
        words = {w["id"]: w for w in (lesson.words() if lesson is not None else [])}
        for wid in args["word_ids"]:
            if wid not in words:
                raise VrSceneError(f"词表里没有 {wid} 这一项，先用 lesson_get 看看词的编号。")
            items.append({"hanzi": words[wid]["hanzi"], "english": words[wid].get("english", ""), "word_id": wid})
    raw = args.get("items") or []
    if not isinstance(raw, list):
        raise VrSceneError("items 要写成一样样东西：[{hanzi, english, find, sentences}]。")
    for n, item in enumerate(raw, 1):
        item = item if isinstance(item, dict) else {"hanzi": item}
        items.append({k: v for k, v in item.items() if k in ("hanzi", "english", "find", "sentences")})
    seen, out = set(), []
    for n, item in enumerate(items, 1):
        hanzi = _text(item.get("hanzi"), 8, f"第 {n} 样东西的名字")
        if not pinyin_std.HANZI.search(hanzi):
            raise VrSceneError(f"第 {n} 样东西要写汉字名字（如“苹果”）。")
        if hanzi in seen:
            continue
        seen.add(hanzi)
        sentences = item.get("sentences") or []
        sentences = [sentences] if isinstance(sentences, str) else sentences
        sentences = [_text(s, MAX_LINE, f"“{hanzi}”的句子") for s in sentences if str(s or "").strip()]
        if len(sentences) > MAX_SENTENCES:
            raise VrSceneError(f"“{hanzi}”挂了 {len(sentences)} 句，一样东西最多 {MAX_SENTENCES} 句。")
        out.append({"hanzi": hanzi, "english": _text(item.get("english"), 40, f"“{hanzi}”的英文"),
                    "find": _text(item.get("find"), 40, f"“{hanzi}”的样子") or hanzi,
                    "sentences": sentences, **({"word_id": item["word_id"]} if item.get("word_id") else {})})
    if not MIN_ITEMS <= len(out) <= MAX_ITEMS:
        raise VrSceneError(f"场景里要放 {MIN_ITEMS}—{MAX_ITEMS} 样东西，现在是 {len(out)} 样。")
    return out


def read_positions(raw) -> dict[str, tuple[float, float]]:
    """老师直接给的位置：[{hanzi, x, y}]，x 从左到右、y 从上到下，0—100（网页上 📍 显示的数）。"""
    out = {}
    for n, item in enumerate(raw or [], 1):
        try:
            x, y = float(item["x"]), float(item["y"])
        except (KeyError, TypeError, ValueError):
            raise VrSceneError(f"positions 第 {n} 项要写 {{hanzi, x, y}}，x、y 是 0—100 的数。") from None
        if not (0 <= x <= 100 and 0 <= y <= 100):
            raise VrSceneError(f"“{item.get('hanzi')}”的位置要在 0—100 之间（现在是 {x:g}, {y:g}）。")
        out[_text(item.get("hanzi"), 8, "位置里的名字")] = (x, y)
    return out


# ── 画场景、找位置（都能换成假的，测试不花钱、不联网）──────────────────────
def scene_prompt(scene: str, style: str, items: list[dict]) -> str:
    things = "、".join(item["find"] if item["find"] != item["hanzi"] else item["hanzi"] for item in items)
    return (f"一张 360 度全景图（等距柱状投影，2:1），像站在场景正中间环顾一圈：{scene}。画面里要清楚地画出这些东西，"
            f"彼此分开、不要被挡住：{things}。{STYLES[read_style(style)]}，光线明亮，适合国际中文课堂。"
            "上方是天空或天花板，下方是地面，画面左右两边要能接上。画面里不要出现任何文字、字母、数字、招牌上的字和水印。")


def mend_prompt(scene: str, style: str) -> str:
    return f"{scene}，{STYLES[read_style(style)]}，画面自然连成一片，看不出接缝，没有文字"


def default_generate(prompt: str) -> bytes:
    """百炼出 2880×1440 的全景图（模型 VR_SCENE_MODEL，默认 wan2.7-image；注册账号走登录门的密钥中转：QWEN_IMAGE_BASE_URL 指过去）。"""
    import time
    import urllib.request
    import media_profile
    media_profile.apply_media_profile()
    from pptkit.image_agent import load_image_config
    cfg = load_image_config()
    body = {"model": os.environ.get("VR_SCENE_MODEL") or "wan2.7-image", "input": {"messages": [{"role": "user", "content": [{"text": prompt}]}]},
            "parameters": {"size": f"{SIZE[0]}*{SIZE[1]}", "prompt_extend": False, "watermark": False,
                           "negative_prompt": "文字，字母，数字，水印，招牌文字"}}
    for attempt in (1, 2):   # wan2.7-image 偶尔回 400、同样的请求再发就好了：自动再试一次
        request = urllib.request.Request(f"{cfg.base_url}/api/v1/services/aigc/multimodal-generation/generation",
                                         data=json.dumps(body).encode(), method="POST",
                                         headers={"Authorization": f"Bearer {cfg.api_key}", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=cfg.timeout) as response:
                data = json.load(response)
            content = data["output"]["choices"][0]["message"]["content"]
            url = next(part["image"] for part in content if part.get("image"))
            with urllib.request.urlopen(url, timeout=cfg.timeout) as response:
                return response.read()
        except Exception as exc:   # 网络、额度、内容安全：都说成“没画出来”，原因带上（百炼回的说明也带上，智能体好改说法）
            if attempt == 1:
                time.sleep(1)
                continue
            detail = ""
            if hasattr(exc, "read"):
                try:
                    detail = json.loads(exc.read()).get("message", "")
                except Exception:
                    pass
            raise VrSceneError(f"场景图没画出来：{str(exc)[:120]}{'（' + detail[:160] + '）' if detail else ''}") from None


def default_mend(image: bytes, mask: bytes, prompt: str) -> bytes:
    """百炼万相“局部重绘”：只重画 mask 里白色的那一条。异步：先交任务，隔两秒问一次，最多等 90 秒。
    注册账号也走密钥中转（QWEN_IMAGE_BASE_URL 指过去，中转对百炼的路径都放行）。"""
    import time
    import urllib.request
    import media_profile
    media_profile.apply_media_profile()
    from pptkit.image_agent import load_image_config
    cfg = load_image_config()

    def call(path: str, body: dict | None = None) -> dict:
        headers = {"Authorization": f"Bearer {cfg.api_key}", "Content-Type": "application/json"}
        if body is not None:
            headers["X-DashScope-Async"] = "enable"
        request = urllib.request.Request(f"{cfg.base_url}{path}", data=json.dumps(body).encode() if body is not None else None,
                                         method="POST" if body is not None else "GET", headers=headers)
        with urllib.request.urlopen(request, timeout=60) as response:
            return json.load(response)

    def uri(raw: bytes, kind: str) -> str:
        return f"data:image/{kind};base64," + base64.b64encode(raw).decode("ascii")

    task = call("/api/v1/services/aigc/image2image/image-synthesis", {
        "model": os.environ.get("VR_MEND_MODEL") or "wanx2.1-imageedit",
        "input": {"function": "description_edit_with_mask", "prompt": prompt,
                  "base_image_url": uri(image, "jpeg"), "mask_image_url": uri(mask, "png")},
        "parameters": {"n": 1}})
    task_id = task["output"]["task_id"]
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        time.sleep(2)
        out = call(f"/api/v1/tasks/{task_id}")["output"]
        status = out.get("task_status")
        if status == "SUCCEEDED":
            with urllib.request.urlopen(out["results"][0]["url"], timeout=60) as response:
                return response.read()
        if status in ("FAILED", "CANCELED", "UNKNOWN"):
            raise RuntimeError(out.get("message") or status)
    raise TimeoutError("等了 90 秒还没补好")


DEPTH_PROMPT = ("把这张 360 度全景图转换成灰度深度图：离镜头越近越白，越远越黑，天空纯黑。保持和原图完全一样的构图、位置和轮廓，"
                "每个物体的边缘要和原图对齐。只输出深度图，不要颜色，不要文字。")


def default_depth(image: bytes) -> bytes:
    """百炼 wan2.7-image 改图：把全景画成深度图（VR_DEPTH_MODEL，默认 wan2.7-image；注册账号走密钥中转）。"""
    import urllib.request
    import media_profile
    media_profile.apply_media_profile()
    from pptkit.image_agent import load_image_config
    cfg = load_image_config()
    from PIL import Image
    with Image.open(io.BytesIO(image)) as im:
        size = f"{im.width}*{im.height}"
    body = {"model": os.environ.get("VR_DEPTH_MODEL") or "wan2.7-image",
            "input": {"messages": [{"role": "user", "content": [
                {"image": "data:image/jpeg;base64," + base64.b64encode(image).decode("ascii")}, {"text": DEPTH_PROMPT}]}]},
            "parameters": {"size": size, "prompt_extend": False, "watermark": False, "n": 1}}
    request = urllib.request.Request(f"{cfg.base_url}/api/v1/services/aigc/multimodal-generation/generation",
                                     data=json.dumps(body).encode(), method="POST",
                                     headers={"Authorization": f"Bearer {cfg.api_key}", "Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=cfg.timeout) as response:
        data = json.load(response)
    url = next(part["image"] for part in data["output"]["choices"][0]["message"]["content"] if part.get("image"))
    with urllib.request.urlopen(url, timeout=cfg.timeout) as response:
        return response.read()


def read_depth(raw: bytes):
    """模型画回来的深度图：转灰度、缩到 DEPTH_SIZE；不像深度图（彩色的、一片平的、上面比下面还近）就不用，回 None。"""
    from PIL import Image, ImageFilter, ImageStat
    try:
        with Image.open(io.BytesIO(raw)) as im:
            rgb = im.convert("RGB").resize(DEPTH_SIZE)
    except Exception:
        return None
    hsv = rgb.convert("HSV")
    if ImageStat.Stat(hsv.getchannel("S")).mean[0] > 40:   # 彩色的：模型没照做，画成了别的
        return None
    gray = rgb.convert("L").filter(ImageFilter.GaussianBlur(2))
    w, h = gray.size
    top = ImageStat.Stat(gray.crop((0, 0, w, h // 8))).mean[0]
    bottom = ImageStat.Stat(gray.crop((0, h - h // 8, w, h))).mean[0]
    if ImageStat.Stat(gray).stddev[0] < 12 or bottom <= top:   # 一片平的，或者头顶比脚下还近
        return None
    return gray


def _depth_for(work: Path, key: str, image: bytes, depth) -> tuple[bytes | None, str]:
    """这张图的深度图：存过就用存的（接着改不再花钱），没有就做一张。回（JPEG 字节或 None, 没做成的原因）。"""
    path = work / "store" / f"{key}.depth.jpg"
    if path.is_file():
        return path.read_bytes(), ""
    try:
        gray = read_depth(depth(image))
    except Exception as exc:
        return None, f"纵深效果没做出来（{str(exc)[:100]}），这一版是平的；再做一版会再试"
    if gray is None:
        return None, "纵深效果没做出来（深度图不像样），这一版是平的；再做一版会再试"
    buffer = io.BytesIO()
    gray.save(buffer, "JPEG", quality=90)
    path.write_bytes(buffer.getvalue())
    return buffer.getvalue(), ""


def default_locate(image: Path, items: list[dict]) -> dict[str, tuple[float, float] | None]:
    """视觉模型看图找每样东西的中心，回 {汉字: (x, y)}，0—100；找不到的是 None。"""
    import media_profile
    media_profile.apply_media_profile()
    from pptkit import llm
    names = [f"{item['hanzi']}（{item['find']}）" if item["find"] != item["hanzi"] else item["hanzi"] for item in items]
    prompt = ("这是一张课堂用的场景图。请找出下面每样东西在图中最显眼的那一处，给出它中心点的位置。"
              "坐标用 0—1000 的相对值：x 从图的左边到右边，y 从图的上边到下边。图里没有的写 found:false，不要猜。"
              "只输出 JSON：{\"items\":[{\"name\":名称, \"found\":true/false, \"x\":整数, \"y\":整数}]}，顺序和下面一样。\n要找的："
              + "；".join(names))
    try:
        reply = llm.parse_json_object(llm.complete_vision(prompt, [image], json_mode=True))
    except Exception as exc:
        raise VrSceneError(f"看图找位置没成功：{str(exc)[:200]}") from None
    found = reply.get("items") if isinstance(reply.get("items"), list) else []
    out = {}
    for item, got in zip(items, found + [None] * len(items)):
        ok = isinstance(got, dict) and got.get("found") and all(isinstance(got.get(k), (int, float)) for k in ("x", "y"))
        out[item["hanzi"]] = (got["x"] / 10, got["y"] / 10) if ok and 0 <= got["x"] <= 1000 and 0 <= got["y"] <= 1000 else None
    return out


# ── 补成一整圈 ──────────────────────────────────────────────────────
def open_scene(data: bytes):
    """画出来的图统一成 2048×1024 的 RGB。"""
    from PIL import Image
    try:
        with Image.open(io.BytesIO(data)) as im:
            im = im.convert("RGB")
            return im.resize(SIZE) if im.size != SIZE else im.copy()
    except Exception:
        raise VrSceneError("画出来的不是一张能打开的图片，再做一次。") from None


def _encode(im, kind: str = "JPEG") -> bytes:
    buffer = io.BytesIO()
    im.save(buffer, kind, **({"quality": 92} if kind == "JPEG" else {}))
    return buffer.getvalue()


def joins(im) -> bool:
    """左右两边接不接得上：最左一列和最右一列的差，不比图里相邻两列的差大多少就算接上
    （参考值：没补的 57，补好的 7，图里相邻两列 4 左右）。"""
    from PIL import ImageChops, ImageStat
    w, h = im.size

    def gap(a: int, b: int) -> float:
        return sum(ImageStat.Stat(ImageChops.difference(im.crop((a, 0, a + 1, h)), im.crop((b, 0, b + 1, h)))).mean) / 3
    inner = sum(gap(x, x + 1) for x in (w // 4, w // 2, 3 * w // 4)) / 3
    return gap(0, w - 1) <= max(12.0, 3 * inner)


def _roll(im):
    """左右两半对调（宽是偶数，对调两次回到原样）。"""
    from PIL import Image
    w, h = im.size
    out = Image.new("RGB", im.size)
    out.paste(im.crop((w // 2, 0, w, h)), (0, 0))
    out.paste(im.crop((0, 0, w // 2, h)), (w - w // 2, 0))
    return out


def _fade_poles(im):
    """一整圈的图在正上方、正下方会挤成一点，挤出放射状的纹路：上下各一窄条慢慢化成那一边的平均颜色。"""
    from PIL import Image, ImageStat
    w, h = im.size
    band, edge = int(h * POLE), max(2, h // 50)
    ramp = Image.linear_gradient("L").resize((w, band)).point(lambda v: v * v // 255)   # 越靠边化得越多
    out = im.copy()
    for box, sample, mask in (((0, 0, w, band), (0, 0, w, edge), ramp.transpose(Image.Transpose.FLIP_TOP_BOTTOM)),
                              ((0, h - band, w, h), (0, h - edge, w, h), ramp)):
        color = tuple(int(c) for c in ImageStat.Stat(im.crop(sample)).mean)
        out.paste(Image.composite(Image.new("RGB", (w, band), color), out.crop(box), mask), box)
    return out


def make_round(im, prompt: str, mend) -> tuple[object, str]:
    """把 2:1 的场景图补成左右接得上的一整圈。回（图, 说明）：补不上时图原样、说明写原因，网页按半圈放。"""
    from PIL import Image, ImageDraw
    if joins(im):
        return _fade_poles(im), ""
    w, h = im.size
    rolled = _roll(im)
    mask = Image.new("RGB", im.size, (0, 0, 0))
    ImageDraw.Draw(mask).rectangle((w // 2 - SEAM, 0, w // 2 + SEAM - 1, h - 1), fill=(255, 255, 255))
    try:
        fixed = open_scene(mend(_encode(rolled), _encode(mask, "PNG"), prompt))   # 万相回的图小一些（1440×720），放大回来
    except Exception as exc:
        return im, f"左右两边的接缝没补上（{str(exc)[:120]}），这一版只能左右转半圈；再做一版（regenerate）会重新补"
    soft = Image.new("L", im.size, 0)   # 只贴回重画的那一条，两边 FEATHER 像素渐变，看不出贴的边
    draw = ImageDraw.Draw(soft)
    draw.rectangle((w // 2 - SEAM + FEATHER, 0, w // 2 + SEAM - 1 - FEATHER, h - 1), fill=255)
    for i in range(FEATHER):
        level = round(255 * (i + 1) / (FEATHER + 1))
        draw.line((w // 2 - SEAM + i, 0, w // 2 - SEAM + i, h - 1), fill=level)
        draw.line((w // 2 + SEAM - 1 - i, 0, w // 2 + SEAM - 1 - i, h - 1), fill=level)
    merged = _roll(Image.composite(fixed, rolled, soft))
    if not joins(merged):
        return im, "左右两边的接缝补了还是看得出来，这一版只能左右转半圈；再做一版（regenerate）会重新补"
    return _fade_poles(merged), ""


# ── 出网页 ──────────────────────────────────────────────────────────
def _store_image(work: Path, im) -> str:
    """场景图存进运行目录（同一张图只存一份），回它的编号。"""
    jpeg = _encode(im)
    key = hashlib.sha256(jpeg).hexdigest()[:24]
    store = work / "store"
    store.mkdir(parents=True, exist_ok=True)
    path = store / f"{key}.jpg"
    if not path.exists():
        path.write_bytes(jpeg)
    return key


def build_html(data: dict, image: bytes, depth: bytes | None = None) -> str:
    """data：{title, items[{hz, pinyin, english, x, y, sentences}], activities, settings, pinyin{中文: 拼音}}；depth：深度图 JPEG。"""
    title = data["title"]
    text = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    page = TEMPLATE.read_text(encoding="utf8")
    for mark, value in (("__TITLE__", _escape(title)), ("/*DATA*/", text),
                        ("/*IMAGE*/", "data:image/jpeg;base64," + base64.b64encode(image).decode("ascii")),
                        ("/*DEPTH*/", "data:image/jpeg;base64," + base64.b64encode(depth).decode("ascii") if depth else ""),
                        ("/*THREE*/", THREE.read_text(encoding="utf8"))):
        if page.count(mark) != 1:
            raise RuntimeError(f"网页模板里的 {mark} 不是正好一处")
        page = page.replace(mark, value)
    return page


def _escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def verify(page: str, want: dict) -> list[str]:
    """做出来的网页读回来核对：东西、拼音、位置、句子、每个活动和它每句中文的拼音、图片、three.js 都在。"""
    items = want["items"]
    problems = []
    match = re.search(r'<script id="data" type="application/json">(.*?)</script>', page, re.S)
    try:
        data = json.loads(match.group(1)) if match else None
    except json.JSONDecodeError:
        data = None
    if not data:
        problems.append("网页里的内容读不出来")
        return problems
    by_hz = {d["hz"]: d for d in data["items"]}
    for item in items:
        got = by_hz.get(item["hz"])
        if not got:
            problems.append(f"“{item['hz']}”没进网页")
            continue
        if got["pinyin"] != item["pinyin"] or not got["pinyin"]:
            problems.append(f"“{item['hz']}”的拼音不对")
        if item["x"] is not None and not (0 <= got["x"] <= 100 and 0 <= got["y"] <= 100):
            problems.append(f"“{item['hz']}”的位置不在图里")
        model = item.get("model")
        if model and item["x"] is not None and not ((data.get("models") or {}).get(model) or {}).get("i"):
            problems.append(f"“{item['hz']}”的三维模型没嵌进网页")
        if [s["text"] for s in got["sentences"]] != [s["text"] for s in item["sentences"]]:
            problems.append(f"“{item['hz']}”的句子没原样放进去")
    acts = data.get("activities") or []
    if [a.get("type") for a in acts] != [a["type"] for a in want["activities"]]:
        problems.append("活动没按顺序放进网页")
    places = {d["hz"] for d in data["items"] if d.get("x") is not None}
    for a in acts:
        for ref in [a.get("at")] + [q.get("at") for q in a.get("questions", [])] + [w.get("at") for w in a.get("list", [])]:
            if ref and ref not in places:
                problems.append(f"“{a.get('title')}”挂的“{ref}”在网页里没有圆点")
    missing = [t for t in A.chinese_texts(want["activities"]) if not (data.get("pinyin") or {}).get(t)]
    if missing:
        problems.append("这些字没标上拼音：" + "、".join(missing[:5]))
    if not re.search(r'window\.SCENE_IMAGE = "data:image/jpeg;base64,[A-Za-z0-9+/=]{1000,}"', page):
        problems.append("场景图没嵌进网页")
    if want.get("depth") and not re.search(r'window\.SCENE_DEPTH = "data:image/jpeg;base64,[A-Za-z0-9+/=]{1000,}"', page):
        problems.append("深度图没嵌进网页")
    if "THREE.WebGLRenderer" not in page or "/*THREE*/" in page:
        problems.append("three.js 没嵌进网页")
    return problems


def _reserve(folder: Path, name_part: str) -> tuple[Path, int]:
    directory = folder / GAME_DIR
    directory.mkdir(parents=True, exist_ok=True)
    stem = f"VR场景_{name_part}"
    versions = [int(m.group(1)) for p in directory.glob(f"{stem}_第*版.html") if (m := re.search(r"_第(\d+)版\.html$", p.name))]
    version = max(versions, default=0) + 1
    while True:
        target = directory / f"{stem}_第{version}版.html"
        try:
            os.close(os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            return target, version
        except FileExistsError:
            version += 1


def make_vr_scene(folder: Path | None, work: Path, args: dict, *, lesson=None, generate=None, locate=None, mend=None, depth=None) -> dict:
    """做一份 VR 场景课件。args：title、scene（什么场景）、style（二次元/三次元）、items 或 word_ids、
    positions（老师给的位置）、regenerate（重画一张图）、image（运行目录里已有的图的编号，接着改时程序带上）。"""
    if not folder:
        raise VrSceneError("服务端没有绑定任务文件夹，存不了课件。")
    folder, work = Path(folder), Path(work)
    items = read_items(args, lesson)
    positions = read_positions(args.get("positions"))
    names = {item["hanzi"] for item in items}
    ignored = [name for name in positions if name not in names]   # 接着改时换掉的词，原来的位置用不上了
    positions = {name: xy for name, xy in positions.items() if name in names}
    style = read_style(args.get("style"))
    scene = _text(args.get("scene"), 300, "场景描述")
    title = S.plain_title(args.get("title"), "VR场景", "VR 场景") or scene[:12] or items[0]["hanzi"]
    image_key = "" if args.get("regenerate") else str(args.get("image") or "")
    if image_key and not re.fullmatch(r"[0-9a-f]{24}", image_key):
        image_key = ""
    stored = work / "store" / f"{image_key}.jpg" if image_key else None
    drawn, mend_note = False, ""
    if not stored or not stored.is_file():
        if not scene:
            raise VrSceneError("要写清楚是什么场景（scene），比如“热闹的露天水果市场，站在摊位中间”。")
        wording = S.text_request(scene) or next((S.text_request(i["find"]) for i in items if S.text_request(i["find"])), "")
        if wording:
            raise VrSceneError(f"场景描述里要求画出字（“{wording}”）。生图模型写不对汉字，场景里不画字；"
                               "要学的字放在圆点的卡片上，把这句要求去掉再做。")
        picture = open_scene((generate or default_generate)(scene_prompt(scene, style, items)))
        picture, mend_note = make_round(picture, mend_prompt(scene, style), mend or default_mend)
        image_key = _store_image(work, picture)
        stored = work / "store" / f"{image_key}.jpg"
        drawn = True
    need = [item for item in items if item["hanzi"] not in positions]
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(2) as pool:   # 找位置和做深度图同时跑
        depth_job = pool.submit(_depth_for, work, image_key, stored.read_bytes(), depth or default_depth)
        found = (locate or default_locate)(stored, need) if need else {}
        depth_jpeg, depth_note = depth_job.result()
    overrides = {w["hanzi"]: w["pinyin"] for w in (lesson.words() if lesson is not None else []) if w.get("pinyin")}
    check, placed, table3d = [], [], ML.catalog()
    for item in items:
        word = pinyin_std.standard_pinyin(item["hanzi"], overrides)
        check += [f"{p}（{item['hanzi']}）" for p in word.get("polyphones", [])]
        sentences = []
        for line in item["sentences"]:
            said = pinyin_std.standard_pinyin(line, overrides)
            check += [f"{p}（{line}）" for p in said.get("polyphones", [])]
            sentences.append({"text": line, "pinyin": said["pinyin"]})
        x, y = positions.get(item["hanzi"]) or found.get(item["hanzi"]) or (None, None)
        model = ML.model_for(item["hanzi"], table3d)   # 素材库里有这个词：词卡里能转着看三维的
        placed.append({"hz": item["hanzi"], "pinyin": word["pinyin"], "english": item["english"] or (table3d[item["hanzi"]]["en"] if model else ""),
                       "x": None if x is None else round(x, 1), "y": None if y is None else round(y, 1), "sentences": sentences,
                       **({"model": model} if model else {})})
    shown = [p for p in placed if p["x"] is not None]
    if len(shown) < MIN_ITEMS:
        missing = "、".join(p["hz"] for p in placed if p["x"] is None)
        # 智能体会把“讲、故事、轻松、痛快”当成东西去找，退回后绕一圈才改对——提示里直接说清哪些画不出来
        raise VrSceneError(f"图里只找到 {len(shown)} 样东西（没找到：{missing}），放不满 {MIN_ITEMS} 个圆点。"
                           "圆点只能放画面里看得见的东西：人、物，或一个动作场面（如“讲故事的学生”“举杯的人”）；"
                           "“轻松、痛快”这类形容词、“讲、结束”这类单个动词画不出来，放进 sentences 或活动（对话、选词填空、连词成句）里练。"
                           "看得见的东西没找到，就换个说法写它的样子（find），或者 regenerate 重画一张，或者用 positions 直接给位置。")
    try:
        activities = A.read_activities(args.get("activities"), placed)
    except A.ActivityError as exc:
        raise VrSceneError(str(exc)) from None
    settings = A.read_settings(args.get("settings"))
    table, act_check = A.pinyin_map(A.chinese_texts(activities), overrides)
    check += act_check
    name_part = S._name_part(re.sub(r"[—–\-·]+", "_", title), 24).strip("_") or "场景"   # 文件名里不要长破折号
    image = stored.read_bytes()
    wrap = joins(open_scene(image))   # 接得上就转一整圈；以前画的、没补上的照旧半圈
    models = {p["model"]: {k: v for k, v in ML.load(p["model"]).items() if k in ("p", "c", "v", "i")}
              for p in placed if p.get("model") and p["x"] is not None}
    data = {"title": title, "style": style, "wrap": wrap, "depth": bool(depth_jpeg), "items": placed, "activities": activities, "settings": settings,
            "pinyin": table, "models": models}
    page = build_html(data, image, depth_jpeg)
    problems = verify(page, data)
    if problems:
        raise VrSceneError("网页做出来了，但核对没通过，所以没交：" + "；".join(problems[:5]))
    target, version = _reserve(folder, name_part)
    draft = target.with_name(f".{target.stem}.{os.getpid()}.part.html")
    try:
        draft.write_text(page, encoding="utf8")
        os.replace(draft, target)
    except BaseException:
        draft.unlink(missing_ok=True)
        target.unlink(missing_ok=True)
        raise
    out = {
        "path": str(target.relative_to(folder)), "name": target.name, "title": title, "version": version,
        "drew_new_image": drawn, "image": image_key, "full_circle": wrap, "depth": bool(depth_jpeg),
        **({"note": "；".join(n for n in (mend_note, depth_note) if n)} if mend_note or depth_note else {}),
        "items": [{"hanzi": p["hz"], "pinyin": p["pinyin"], "placed": p["x"] is not None, "x": p["x"], "y": p["y"],
                   "sentences": len(p["sentences"]), "model3d": bool(p.get("model"))} for p in placed],
        "unplaced": [p["hz"] for p in placed if p["x"] is None],
        "activities": [f"{a['title']}（{A.NAMES[a['type']]}）" if a["title"] != A.NAMES[a["type"]] else a["title"] for a in activities],
        **({"ignored_positions": ignored} if ignored else {}),
        **({"to_check": list(dict.fromkeys(check))} if check else {}),
        "check": f"程序核对通过：{len(shown)} 个圆点和 {len(activities)} 个活动的字、拼音、位置、句子都原样进了网页，"
                 "场景图和 three.js 嵌在文件里，双击就能打开。" + ("能左右转一整圈。" if wrap else "这张图只能左右转半圈。"),
        "how_to_adjust": "圆点位置不对：网页右上角点 📍，鼠标处会显示 x, y（0—100），用 positions 给出那样东西的位置再做一版；"
                         "不重画图。要换场景加 regenerate。",
    }
    if lesson is not None:
        used = [w["id"] for w in lesson.words() if any(w["hanzi"] == p["hz"] for p in placed)]
        material = lesson.record(
            f"{KIND}:{name_part}", KIND, title, [out["path"]], used,
            {"title": args.get("title") or title, "scene": scene, "style": style, "image": image_key,
             # 从词表选的记编号（重做时照现在的词表取汉字、英文），直接写的记原样
             "word_ids": [i["word_id"] for i in items if i.get("word_id")],
             "items": [{k: v for k, v in i.items() if k != "word_id"} for i in items if not i.get("word_id")],
             "positions": [{"hanzi": p["hz"], "x": p["x"], "y": p["y"]} for p in placed if p["x"] is not None],
             "activities": args.get("activities") or [], "settings": args.get("settings") or {}},
            fields=("hanzi", "pinyin", "english"))
        out["material"] = {"id": material["id"], "v": material["v"]}
    return out
