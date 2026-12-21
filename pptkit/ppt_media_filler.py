# 朗读按页型带课堂朗读指令（READING_INSTRUCTIONS），这一页另有要求时加在后面；
# 指令只发给 Instruct 系列配音模型（audio_agent.supports_instructions），其他模型照原样读。
# 要读的只有拼音、没有汉字时不配音，只提醒（不带指令的配音读错声调，Instruct 配音乱编内容）。
# 为了生图快：配图描述不带《课名》（关掉改写时会被画成大字）；PPT_IMAGE_PLANNER=off 时
# 生图前不用 DeepSeek 整理提示词，交给百炼自带的改写。
"""模板课件媒体填充器：把 AI 配图填进虚线框、把 TTS 变成页角小喇叭。

原则（与模板系统一致）：
- 模板定格子，媒体只往格子里填：图片元素完全继承占位框的几何位置，
  音频元素落在模板声明的 audioSlots 坐标上；
- 元素 ID 确定性：图片 ID 从占位框 ID 派生，音频 ID 在模板阶段就已
  用 uuid5 预留（audioSlots[].elementId）——精确修改与版本链不断；
- 逐页事务：fill_slide_media 按单页工作，供逐页管线"做一页、验一页、
  存一页"调用；fill_deck_media 只是整份循环的便捷包装；
- 失败如实报告：没有密钥或生成失败时保留虚线占位框并写清原因，
  绝不放假图假按钮；全部配图完成后 qualityStage 才从 template 翻 final。
"""

from __future__ import annotations

import base64
import copy
import html
import os
import re
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Sequence

from PIL import Image, UnidentifiedImageError

from pptkit import (
    arasaac,
    audio_agent,
    image_agent,
    image_library,
    openmoji,
    wikimedia_commons,
)
from pptkit.ppt_template_engine import _semantic_map  # noqa: PLC2701

# 与 openmaic-runtime normalizeMedia 的单条上限对齐，超限媒体如实拒绝。
MAX_DATA_URI_BYTES = 8_000_000

_IMAGE_STYLE_DIRECTIVE = (
    "真实生活照片质感，构图简洁明亮，主体清晰居中，暖色调，"
    "画面里绝对不出现文字、字母、数字、Logo、水印、投影幕布或屏幕边框。"
)

# (data_uri, provider, model, message[, metadata]) —— data_uri 为空表示失败/未配置
ImageGenerator = Callable[[str, str], Sequence[Any]]
TtsGenerator = Callable[[str, str], tuple[str, str, str, str]]


@dataclass
class SlideMediaReport:
    images_total: int = 0
    images_filled: int = 0
    images_degraded: int = 0
    audios_total: int = 0
    audios_filled: int = 0
    warnings: list[str] = field(default_factory=list)
    catalog: list[dict[str, Any]] = field(default_factory=list)
    providers: dict[str, Any] = field(default_factory=dict)


@dataclass
class MediaFillReport:
    images_total: int = 0
    images_filled: int = 0
    images_degraded: int = 0
    audios_total: int = 0
    audios_filled: int = 0
    warnings: list[str] = field(default_factory=list)
    catalog: list[dict[str, Any]] = field(default_factory=list)
    providers: dict[str, Any] = field(default_factory=dict)

    @property
    def all_images_filled(self) -> bool:
        return self.images_filled == self.images_total

    def absorb(self, page: SlideMediaReport) -> None:
        self.images_total += page.images_total
        self.images_filled += page.images_filled
        self.images_degraded += page.images_degraded
        self.audios_total += page.audios_total
        self.audios_filled += page.audios_filled
        self.warnings.extend(page.warnings)
        self.catalog.extend(page.catalog)
        for key, value in page.providers.items():
            self.providers.setdefault(key, value)


def _nearest_ratio(width: float, height: float) -> str:
    target = width / max(height, 1.0)
    candidates = {key: w / h for key, (w, h) in image_agent.SUPPORTED_RATIOS.items()}
    return min(candidates, key=lambda key: abs(candidates[key] - target))


def _file_data_uri(path: Path, mime: str) -> str:
    data = path.read_bytes()
    encoded = base64.b64encode(data).decode("ascii")
    uri = f"data:{mime};base64,{encoded}"
    if len(uri) > MAX_DATA_URI_BYTES:
        raise ValueError(
            f"媒体文件 {path.name} 编码后 {len(uri) // 1024}KB，超过单条 8MB 上限"
        )
    return uri


def _image_mime(path: Path) -> str:
    return {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".webp": "image/webp",
    }.get(path.suffix.casefold(), "image/png")


def _verified_image_data_uri(path: Path) -> str:
    """图库命中和生图都必须是真实可解码图片。"""

    resolved = Path(path)
    if not resolved.is_file() or resolved.stat().st_size <= 0:
        raise ValueError("图片文件不存在或为空。")
    try:
        with Image.open(resolved) as image:
            image.verify()
    except (OSError, UnidentifiedImageError) as exc:
        raise ValueError("图片文件无法解码。") from exc
    return _file_data_uri(resolved, _image_mime(resolved))


def _library_asset_is_deliverable(asset: image_library.LibraryAsset) -> bool:
    """只检查可交付性与许可底线，不做主观语义/美学评分。"""

    return all(
        str(value or "").strip()
        for value in (
            asset.provider,
            asset.license,
            asset.attribution,
            asset.source_url,
        )
    )


def _unpack_image_result(
    value: Sequence[Any],
) -> tuple[str, str, str, str, dict[str, Any]]:
    items = list(value)
    if len(items) not in {4, 5}:
        raise ValueError("图片服务返回的结果结构不正确。")
    metadata = dict(items[4]) if len(items) == 5 and isinstance(items[4], dict) else {}
    return (
        str(items[0] or ""),
        str(items[1] or ""),
        str(items[2] or ""),
        str(items[3] or ""),
        metadata,
    )


def _planner_wanted() -> bool | None:
    """生图前要不要先用 DeepSeek 整理提示词（约 2—3 秒）。PPT_IMAGE_PLANNER=off 时不整理，
    交给百炼自带的改写（prompt_extend，约 2 秒）；两样都做只是多等。不设就由调用方决定。"""
    return False if os.environ.get("PPT_IMAGE_PLANNER", "").strip().lower() in {"off", "0", "false", "no"} else None


def _default_image_generator(output_dir: Path) -> ImageGenerator:
    used_sources: set[str] = set()

    def generate(prompt: str, aspect_ratio: str) -> Sequence[Any]:
        large_image = "【整页大图】" in prompt
        query_zh = prompt.replace("【整页大图】", "")
        # PPT 链路的产品合同是“图库优先”：人物、文字或
        # 连续角色需求也必须先真实调用图库，不允许规则或模型
        # 因“可能不够合适”提前绕过。命中后只做文件和许可
        # 底线检查，不再调用视觉模型/DS 评审。
        library_asset: image_library.LibraryAsset | None = None
        rejected_sources: set[str] = set()
        library_data_uri = ""
        for _attempt in range(3):
            candidate = image_library.find_image(
                query_zh=query_zh,
                query_en=image_library.english_keywords(query_zh),
                style="auto",
                min_width=800 if large_image else 500,
                output_dir=output_dir,
                version=len(used_sources) + 1,
                exclude_source_urls=used_sources | rejected_sources,
                search_before_generation=True,
            )
            if candidate is None:
                break
            if not _library_asset_is_deliverable(candidate):
                rejected_sources.add(candidate.source_url)
                continue
            try:
                library_data_uri = _verified_image_data_uri(candidate.path)
            except ValueError:
                rejected_sources.add(candidate.source_url)
                continue
            library_asset = candidate
            break
        if library_asset is not None and library_data_uri:
            used_sources.add(library_asset.source_url)
            return (
                library_data_uri,
                library_asset.provider.casefold().replace(" ", "_"),
                library_asset.model,
                f"已从 {library_asset.provider} 匹配并插入现成素材。",
                library_asset.metadata,
            )
        result = image_agent.generate_image(
            image_agent.ImageGenerationRequest(
                prompt=query_zh,
                output_dir=output_dir,
                aspect_ratio=aspect_ratio,
                style=_IMAGE_STYLE_DIRECTIVE,
            ),
            **({} if _planner_wanted() is None else {"use_prompt_planner": False}),
        )
        if result.status != "ready" or not result.path:
            return "", result.provider, result.model, result.message
        try:
            generated_data_uri = _verified_image_data_uri(Path(result.path))
        except ValueError:
            return (
                "",
                result.provider,
                result.model,
                "生图服务返回的图片无法解码，本页没有伪造成功。",
                result.metadata,
            )
        return (
            generated_data_uri,
            result.provider,
            result.model,
            result.message,
            result.metadata,
        )

    return generate


_HANZI = re.compile(r"[\u4e00-\u9fff]")

# 课堂朗读指令：按模板登记的 voiceHint（ppt_template_engine.audio_slot）给默认读法。
# 百炼文档建议写具体的声音特征（语速、停顿、声调），不写“好听”“正常”这类空话。
READING_BASE = "标准普通话女声，发音清楚，给学汉语的外国学生做课堂示范朗读。"
READING_INSTRUCTIONS = {
    "word": "读一个生词：语速放慢，每个音节读完整，声调饱满到位，不拖腔，不加语气。",
    "examples": "读几个例句：语速稍慢、平稳，吐字清楚，每句之间停顿约一秒，方便学生跟读。",
    "dialogue": "读一段课文对话：自然的口语语气，语速稍慢，每句之间停顿约一秒，问句读出疑问语调。",
    "pronunciation": "语音示范：一个词一个词地读，速度慢，声调和轻声读准，词与词之间停顿明显。",
    "pronunciation-contrast": "辨音示范：每组两个词对照着读，速度慢，把两个词的差别读清楚，组与组之间停顿明显。",
    "reading": "读一段课文：语速稍慢、平稳，吐字清楚，句间自然停顿，适合学生跟读。",
}


def reading_instructions(voice_hint: str, page_style: str = "") -> str:
    base = READING_BASE + READING_INSTRUCTIONS.get(voice_hint, READING_INSTRUCTIONS["reading"])
    page_style = str(page_style or "").strip()
    return f"{base}这一页另有要求（优先照这个读）：{page_style}" if page_style else base


def _default_tts_generator(output_dir: Path, reading_style: str = "") -> TtsGenerator:
    def generate(speech: str, voice_hint: str) -> tuple[str, str, str, str]:
        result = audio_agent.generate_audio(
            audio_agent.AudioGenerationRequest(
                prompt=speech,
                output_dir=output_dir,
                exact_text=True,
                instructions=reading_instructions(voice_hint, reading_style),
            )
        )
        if result.status != "ready" or not result.audio_path:
            return "", result.provider, result.model, result.message
        return (
            _file_data_uri(Path(result.audio_path), "audio/wav"),
            result.provider,
            result.model,
            result.message,
        )

    return generate


def _image_prompt(
    caption: str,
    deck_title: str,
    *,
    large_image: bool = False,
) -> str:
    subject = caption.replace("AI配图位", "").strip(" ·，,")
    marker = "【整页大图】" if large_image else ""
    # 描述里带《课名》的话，关掉改写时模型会把“今天几号”几个大字画进图里；课名对画面没有帮助，去掉
    return f"{marker}国际中文课堂教学配图：{subject}。"


def _image_element_from_frame(
    frame: dict[str, Any],
    data_uri: str,
    *,
    provider: str = "",
) -> dict[str, Any]:
    slot_base = str(frame.get("templateSlot") or "img.frame").rsplit(".frame", 1)[0]
    image_id = f"elm_{uuid.uuid5(uuid.NAMESPACE_URL, str(frame['id']) + '|image')}"
    return {
        "id": image_id,
        "type": "image",
        "left": frame["left"],
        "top": frame["top"],
        "width": frame["width"],
        "height": frame["height"],
        "rotate": 0,
        "src": data_uri,
        "fixedRatio": False,
        "fit": (
            "contain"
            if provider.casefold() in {"arasaac", "openmoji"}
            else "cover"
        ),
        "semanticRole": "visual.image",
        "templateSlot": f"{slot_base}.image",
        "name": str(frame.get("name") or "课堂配图"),
    }


def _audio_element_from_spec(spec: dict[str, Any], data_uri: str) -> dict[str, Any]:
    return {
        "id": str(spec["elementId"]),
        "type": "audio",
        "left": spec["left"],
        "top": spec["top"],
        "width": spec["width"],
        "height": spec["height"],
        "rotate": 0,
        "src": data_uri,
        "semanticRole": "media.audio",
        "templateSlot": str(spec["slot"]),
        "name": str(spec.get("label") or "课堂朗读"),
    }


def fill_slide_media(
    slide: dict[str, Any],
    *,
    slide_number: int,
    deck_title: str,
    generate_image: ImageGenerator,
    generate_tts: TtsGenerator,
    require_media: bool = False,
    on_progress: Callable[[dict[str, Any]], None] | None = None,
) -> tuple[dict[str, Any], SlideMediaReport]:
    """为单页填充配图与朗读，返回 (新页面, 单页报告)。逐页事务的原子单位。"""

    page = copy.deepcopy(slide)
    report = SlideMediaReport()
    canvas = ((page.get("content") or {}).get("canvas") or {})
    elements = list(canvas.get("elements") or [])
    template_meta = (page.get("content") or {}).get("template") or {}
    image_requirement = template_meta.get("imageRequirement")
    image_requirement = (
        image_requirement
        if isinstance(image_requirement, dict)
        else {}
    )

    frames = [
        element
        for element in elements
        if isinstance(element.get("placeholder"), dict)
        and str(element["placeholder"].get("kind")) == "image"
        and str(element["placeholder"].get("status")) == "unresolved"
    ]
    report.images_total = len(frames)
    viewport = float(canvas.get("viewportSize") or 1000)

    def handle_image_failure(
        frame: dict[str, Any],
        caption_slot: str,
        reason: str,
    ) -> None:
        nonlocal elements
        placeholder = frame.get("placeholder")
        placeholder = placeholder if isinstance(placeholder, dict) else {}
        criticality = str(
            placeholder.get("criticality")
            or image_requirement.get("criticality")
            or "supporting"
        ).casefold()
        if require_media:
            # 严格模式（V4_PPT_REQUIRE_MEDIA=1）由部署方显式开启，保持抛错。
            raise ValueError(reason)
        if criticality == "core":
            # 核心配图不能悄悄消失——但代价不该是把同一页的朗读也一起干掉。
            # 例：第 3 页要画“各国人物”，被图片服务的内容安全层
            # 拒绝，异常抛出后整页媒体步骤中断；这一页若还有朗读，也会一并丢失。
            # 改为保留未解析的占位框并如实记账，然后继续本页其余媒体子任务。
            # 意图仍然兑现：教师看得到这里缺一张什么用途的图，不会被假装成
            # 已经配好图。
            report.warnings.append(
                f"第 {slide_number} 页的配图没有完成（用途："
                f"{placeholder.get('teachingPurpose') or '教学插图'}）：{reason}"
            )
            return
        # Supporting media may honestly degrade only when the page still makes
        # pedagogical sense without it. Remove both unresolved frame and fake
        # caption so the deliverable never pretends an image was embedded.
        spec_slot = caption_slot.rsplit(".caption", 1)[0] + ".spec"
        elements = [
            item
            for item in elements
            if item is not frame
            and str(item.get("templateSlot") or "") not in {caption_slot, spec_slot}
        ]   # “建议比例”规格说明也要撤：框没了它不能还悬在页面上
        report.images_degraded += 1
        report.warnings.append(
            reason
            + "；该图属于辅助媒体，已在模板允许范围内无图降级，"
            "页面没有标记为已嵌入图片。"
        )
        image_requirement["status"] = "degraded_unavailable"
        image_requirement["failureReason"] = reason

    for frame in frames:
        caption_slot = str(frame.get("templateSlot") or "").rsplit(".frame", 1)[0] + ".caption"
        caption_element = next(
            (item for item in elements if item.get("templateSlot") == caption_slot),
            None,
        )
        caption_text = str(frame.get("name") or "")
        if caption_element is not None:
            # 说明文字是“图片占位”＋换行＋配图描述：去标签时不能连换行一起吞掉，
            # 不然搜图和生图拿到的是“图片占位主人打开门……”，图库几乎都查不到。这里只取描述本身。
            raw = re.sub(r"<br\s*/?>", "\n", str(caption_element.get("content") or ""), flags=re.IGNORECASE)
            caption_text = html.unescape(re.sub(r"<[^>]+>", "", raw))
            caption_text = re.sub(r"^\s*图片占位\s*", "", caption_text).strip()
        if not caption_text or caption_text == "配图框":
            caption_text = str((frame.get("placeholder") or {}).get("teachingPurpose") or caption_text)
        if on_progress:
            on_progress(
                {
                    "step": "template:media:image",
                    "percent": 0,
                    "message": f"正在生成第 {slide_number} 页配图",
                }
            )
        try:
            result = generate_image(
                _image_prompt(
                    caption_text,
                    deck_title,
                    large_image=float(frame["width"]) >= viewport * 0.72,
                ),
                _nearest_ratio(float(frame["width"]), float(frame["height"])),
            )
            data_uri, provider, model, message, image_metadata = (
                _unpack_image_result(result)
            )
        except Exception as exc:  # 生成器内部异常同样按未完成处理
            data_uri, provider, model, message, image_metadata = (
                "",
                "error",
                "",
                str(exc),
                {},
            )
        if not data_uri:
            reason = f"第 {slide_number} 页配图未完成：{message or '图片服务未配置'}"
            handle_image_failure(frame, caption_slot, reason)
            continue
        provider_key = provider.casefold().replace(" ", "_")
        is_arasaac = provider_key == "arasaac"
        is_openmoji = provider_key == "openmoji"
        is_wikimedia = provider_key in {
            "wikimedia",
            "wikimedia_commons",
        }
        is_library = (
            image_metadata.get("origin") == "licensed_external"
            or is_arasaac
            or is_openmoji
            or is_wikimedia
        )
        if is_wikimedia and not all(
            str(image_metadata.get(key) or "").strip()
            for key in ("license", "attribution", "source_url")
        ):
            reason = (
                f"第 {slide_number} 页图库照片未使用："
                "缺少作者、许可或来源页，无法完成合法署名。"
            )
            handle_image_failure(frame, caption_slot, reason)
            continue
        openmoji_model, _, openmoji_hexcode = model.partition(":")
        openmoji_version = openmoji_model.removeprefix("openmoji-")
        image_element = _image_element_from_frame(
            frame,
            data_uri,
            provider=provider,
        )
        replaced: list[dict[str, Any]] = []
        spec_slot = caption_slot.rsplit(".caption", 1)[0] + ".spec"
        for element in elements:
            if element is frame:
                replaced.append(image_element)
                continue
            if element.get("templateSlot") == spec_slot:
                continue   # 配上图后撤掉“建议比例……”规格说明，不然压在图片上

            if element.get("templateSlot") == caption_slot:
                if is_library:
                    credit = copy.deepcopy(element)
                    credit["top"] = float(frame["top"]) + float(frame["height"]) - 20
                    credit["height"] = 20
                    fallback_credit = (
                        openmoji.PPT_ATTRIBUTION
                        if is_openmoji
                        else (
                            arasaac.PPT_ATTRIBUTION
                            if is_arasaac
                            else wikimedia_commons.PPT_ATTRIBUTION_PREFIX
                        )
                    )
                    credit_text = str(
                        image_metadata.get("ppt_attribution")
                        or fallback_credit
                    )
                    credit["content"] = (
                        '<p style="font-size:12pt;text-align:right;color:#666666">'
                        f"{credit_text}</p>"
                    )
                    credit["fontSizePt"] = 12
                    credit_provider = str(
                        image_metadata.get("provider")
                        or (
                            "OpenMoji"
                            if is_openmoji
                            else (
                                "ARASAAC"
                                if is_arasaac
                                else "Wikimedia Commons"
                            )
                        )
                    )
                    credit["name"] = f"{credit_provider}图片署名"
                    credit["semanticRole"] = "citation.image"
                    replaced.append(credit)
                continue
            replaced.append(element)
        elements = replaced
        report.images_filled += 1
        image_requirement["status"] = "resolved"
        image_requirement.pop("failureReason", None)
        report.providers.setdefault("image", {"provider": provider, "model": model})
        catalog_metadata: dict[str, Any] = {}
        if is_library:
            fallback_provider = (
                "OpenMoji"
                if is_openmoji
                else (
                    "ARASAAC"
                    if is_arasaac
                    else "Wikimedia Commons"
                )
            )
            fallback_license = (
                openmoji.LICENSE
                if is_openmoji
                else (arasaac.LICENSE if is_arasaac else "")
            )
            fallback_attribution = (
                openmoji.ATTRIBUTION
                if is_openmoji
                else (
                    arasaac.ATTRIBUTION
                    if is_arasaac
                    else ""
                )
            )
            fallback_source = (
                openmoji.source_url(
                    openmoji_version or openmoji.VERSION,
                    openmoji_hexcode,
                )
                if is_openmoji
                else ""
            )
            catalog_metadata = {
                "provider": str(
                    image_metadata.get("provider") or fallback_provider
                ),
                "license": str(
                    image_metadata.get("license") or fallback_license
                ),
                "attribution": str(
                    image_metadata.get("attribution")
                    or fallback_attribution
                ),
                "sourceUrl": str(
                    image_metadata.get("source_url") or fallback_source
                ),
                "noncommercialOnly": bool(
                    image_metadata.get(
                        "noncommercial_only",
                        is_arasaac,
                    )
                ),
                "shareAlike": bool(
                    image_metadata.get(
                        "share_alike",
                        is_arasaac or is_openmoji,
                    )
                ),
            }
        report.catalog.append(
            {
                "kind": "image",
                "src": data_uri,
                "name": (
                    f"{catalog_metadata.get('provider')}课堂素材-"
                    f"{image_element['id'][-10:]}"
                    if is_library
                    else f"AI课堂配图-{image_element['id'][-10:]}"
                ),
                "mimeType": (
                    "image/jpeg"
                    if data_uri.startswith("data:image/jpeg")
                    else "image/png"
                ),
                "teachingPurpose": str(
                    image_requirement.get("teachingPurpose") or ""
                ),
                "criticality": str(
                    image_requirement.get("criticality") or "supporting"
                ),
                **catalog_metadata,
            }
        )

    specs = [
        spec
        for spec in template_meta.get("audioSlots") or []
        if isinstance(spec, dict) and str(spec.get("status")) == "unresolved"
    ]
    report.audios_total = len(specs)
    for spec in specs:
        if on_progress:
            on_progress(
                {
                    "step": "template:media:audio",
                    "percent": 0,
                    "message": f"正在合成第 {slide_number} 页朗读音频",
                }
            )
        speech = str(spec["speech"])
        if not _HANZI.search(speech):
            # 只有拼音时，不带指令的配音读错声调，Instruct 配音乱编内容。宁可不配，也不给错的示范音。
            data_uri, provider, model, message = "", "skipped", "", (
                f"要读的只有拼音、没有汉字（“{speech[:30]}”），配音读不准声调，所以没配。"
                "把汉字写进去再做这一页（辨音对比在提示里写成“买 / 卖”这样）。"
            )
        else:
            try:
                data_uri, provider, model, message = generate_tts(
                    speech, str(spec.get("voiceHint") or "reading")
                )
            except Exception as exc:
                data_uri, provider, model, message = "", "error", "", str(exc)
        if not data_uri:
            reason = f"第 {slide_number} 页朗读音频未完成：{message or '语音服务未配置'}"
            if require_media:
                raise ValueError(reason)
            report.warnings.append(reason)
            continue
        elements = [*elements, _audio_element_from_spec(spec, data_uri)]
        spec["status"] = "resolved"
        report.audios_filled += 1
        report.providers.setdefault("tts", {"provider": provider, "model": model})
        report.catalog.append(
            {
                "kind": "audio",
                "src": data_uri,
                "name": f"AI课堂朗读-{str(spec['elementId'])[-10:]}.wav",
                "mimeType": "audio/wav",
            }
        )

    canvas["elements"] = elements
    canvas["semanticMap"] = {"byRole": _semantic_map(elements)}
    return page, report


def fill_deck_media(
    deck: dict[str, Any],
    *,
    output_dir: str | Path,
    image_generator: ImageGenerator | None = None,
    tts_generator: TtsGenerator | None = None,
    on_progress: Callable[[dict[str, Any]], None] | None = None,
    require_media: bool = False,
) -> tuple[dict[str, Any], MediaFillReport]:
    """整份填充（逐页调用 fill_slide_media 的便捷包装）。"""

    media_dir = Path(output_dir)
    media_dir.mkdir(parents=True, exist_ok=True)
    generate_image = image_generator or _default_image_generator(media_dir)
    generate_tts = tts_generator or _default_tts_generator(media_dir)
    filled = copy.deepcopy(deck)
    report = MediaFillReport()
    deck_title = str(filled.get("title") or "综合课")
    slides = [slide for slide in filled.get("slides") or [] if isinstance(slide, dict)]
    for index, slide in enumerate(slides):
        page, page_report = fill_slide_media(
            slide,
            slide_number=index + 1,
            deck_title=deck_title,
            generate_image=generate_image,
            generate_tts=generate_tts,
            require_media=require_media,
            on_progress=on_progress,
        )
        slides[index].clear()
        slides[index].update(page)
        report.absorb(page_report)

    existing_media = [item for item in filled.get("media") or [] if isinstance(item, dict)]
    filled["media"] = [*existing_media, *report.catalog]
    unresolved_images = any(
        isinstance(element.get("placeholder"), dict)
        and str(element["placeholder"].get("kind")) == "image"
        and str(element["placeholder"].get("status")) == "unresolved"
        for slide in filled.get("slides") or []
        for element in (
            ((slide.get("content") or {}).get("canvas") or {}).get(
                "elements"
            )
            or []
        )
        if isinstance(element, dict)
    )
    if not unresolved_images:
        # Zero-image decks and honest supporting-media degradation are also
        # finished states; "final" means no fake unresolved image remains.
        filled["qualityStage"] = "final"
    if report.audios_total and report.audios_filled < report.audios_total:
        report.warnings.append(
            f"朗读音频完成 {report.audios_filled}/{report.audios_total}，"
            "未完成的页面暂不显示喇叭按钮。"
        )
    return filled, report


__all__ = [
    "MediaFillReport",
    "SlideMediaReport",
    "fill_deck_media",
    "fill_slide_media",
]
