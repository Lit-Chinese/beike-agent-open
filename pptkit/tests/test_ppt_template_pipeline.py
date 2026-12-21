"""逐页事务管线测试：做一页存一页、部分交付、续做零重做、停止态。"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from pptkit import ppt_template_pipeline
from pptkit.ppt_outline_contract import freeze_outline_contract
from pptkit.ppt_template_engine import build_deck

FAKE_IMAGE = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUg=="
FAKE_AUDIO = "data:audio/wav;base64,UklGRiQAAABXQVZF"

COVER_SLOTS = {"title": "今天几号", "titleEn": "What's the date today?"}
WARMUP_SLOTS = {
    "imagePrompt": "教室墙上的日历特写",
    "questions": ["今天你有课吗？", "现在是几月？"],
}
WORD_SLOTS = {
    "hanzi": "请",
    "pinyin": "qǐng",
    "pos": "动",
    "meaning": "礼貌地请求、邀请",
    "gloss": "v. please; to invite",
    "imagePrompt": "主人开门做请进手势",
    "examples": [{"zh": "请进。", "pinyin": "Qǐng jìn."}],
}
SUMMARY_SLOTS = {
    "vocabLine": "生词：请",
    "grammarLine": "语法：日期的表达",
    "commLine": "交际：会问今天的日期",
    "exitLine": "今天是____月____号。",
}

LONG_DRILL_SLOTS = {
    "instruction": "听辨声调后跟读",
    "pattern1Q": "Nǐ hǎo ma?",
    "pattern1A": "Wǒ hěn hǎo.",
    "substitutions1": ["你好", "您好", "我也很好", "大家好"],
    "pattern2": "先听一遍，再读出完整声调",
    "substitutions2": [
        "nǐ hǎo（三声+三声）",
        "nín hǎo（二声+三声）",
        "lǐ lǎoshī hǎo（完整称呼）",
        "wǒ yě hěn hǎo",
        "xièxie nǐ",
        "zàijiàn lǐ lǎoshī",
    ],
}


def _contract(
    *,
    preset_all: bool = False,
    llm_pages: tuple[str, ...] = ("word-qing", "summary"),
    titles: dict[str, str] | None = None,
):
    """4 页小合同；llm_pages 里的页不带 screenContent（走逐页 LLM 填槽）。"""

    presets = {
        "cover": COVER_SLOTS,
        "warmup": WARMUP_SLOTS,
        "word-qing": WORD_SLOTS,
        "summary": SUMMARY_SLOTS,
    }
    types = {
        "cover": "cover",
        "warmup": "warmup",
        "word-qing": "vocab_word",
        "summary": "summary",
    }
    slides = []
    for key in ("cover", "warmup", "word-qing", "summary"):
        row = {
            "slideKey": key,
            "pageType": types[key],
            "title": (titles or {}).get(key, key),
            "contentBrief": f"{key} 的内容提要",
            "coverageRefs": ["vocab:请"] if key == "word-qing" else [],
        }
        if preset_all or key not in llm_pages:
            row["screenContent"] = presets[key]
        slides.append(row)
    return freeze_outline_contract(
        {
            "logicalDeckId": "v4-pipe-test",
            "title": "今天几号",
            "lessonLabel": "第1课 · 今天几号",
            "requirement": "做一份《今天几号》课件",
            "createdAt": "2026-07-30T12:00:00+08:00",
            "coverageRequirements": [{"coverageRef": "vocab:请", "status": "required"}],
            "slides": slides,
        }
    )


def _slots_model(fail_keys: set[str] | None = None, calls: list[str] | None = None):
    """按提示词里的页面标题返回对应槽位；fail_keys 中的页永远返回坏 JSON。"""

    presets = {"word-qing": WORD_SLOTS, "summary": SUMMARY_SLOTS, "warmup": WARMUP_SLOTS, "cover": COVER_SLOTS}

    def call(messages):
        user = messages[-1]["content"] if messages else ""
        source = next(
            (m["content"] for m in messages if "页面标题" in str(m.get("content") or "")),
            user,
        )
        key = next((k for k in presets if f"页面标题：{k}" in source), None)
        if calls is not None and key:
            calls.append(key)
        if key is None or (fail_keys and key in fail_keys):
            return json.dumps({"错": "坏槽位"}, ensure_ascii=False)
        return json.dumps(presets[key], ensure_ascii=False)

    return call


def _ok_image(prompt, ratio):
    return FAKE_IMAGE, "img", "m", "ok"


def _ok_tts(speech, hint):
    return FAKE_AUDIO, "tts", "m", "ok"


def _run(contract, tmp_path, **kwargs):
    kwargs.setdefault("checkpoint_dir", tmp_path / "ckpt")
    kwargs.setdefault("media_output_dir", tmp_path / "media")
    kwargs.setdefault("image_generator", _ok_image)
    kwargs.setdefault("tts_generator", _ok_tts)
    kwargs.setdefault("ppt_task_id", "pipe-task")
    return ppt_template_pipeline.run_template_generation(contract, **kwargs)


def _slide_hash(slide):
    return hashlib.sha256(
        json.dumps(
            slide,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()


def _stop_after_pages(completed_pages: int):
    checks = {"count": 0}

    def should_stop() -> bool:
        checks["count"] += 1
        return checks["count"] > completed_pages

    return should_stop


def test_complete_run_matches_build_deck_ids(tmp_path):
    contract = _contract(preset_all=True)
    result = _run(contract, tmp_path, media_enabled=False)
    assert result.status == "complete"
    assert result.completed_pages == result.planned_pages == 4
    reference = build_deck(contract, result.theme["theme_id"])
    assert [s["id"] for s in result.deck["slides"]] == [s["id"] for s in reference["slides"]]
    # 完整稿：检查点清除、无部分交付标记
    assert not Path(result.checkpoint_path).exists()
    assert "templateGeneration" not in result.deck
    assert result.deck["degraded"] is False


def test_complete_generation_skips_final_template_quality_gate(tmp_path):
    contract = _contract(preset_all=True)

    result = _run(contract, tmp_path, media_enabled=False)

    assert result.status == "complete"
    assert result.completed_pages == result.planned_pages == 4
    assert len(result.deck["slides"]) == 4
    assert result.deck["degraded"] is False
    assert "templateGeneration" not in result.deck
    assert result.quality["status"] == "not_run_by_product_policy"
    assert result.quality["issues"] == []
    saved = ppt_template_pipeline.load_checkpoint(
        tmp_path / "ckpt",
        "v4-pipe-test",
    )
    assert saved is None


def test_ten_page_deck_with_long_drill_chips_completes_all_pages(tmp_path):
    slides = [
        {
            "slideKey": f"tone-drill-{index:02d}",
            "pageType": "drill",
            "title": f"语音练习 {index}",
            "contentBrief": "长声调组合练习",
            "coverageRefs": ["phonetics:tones"],
            "screenContent": LONG_DRILL_SLOTS,
        }
        for index in range(1, 11)
    ]
    contract = freeze_outline_contract(
        {
            "logicalDeckId": "v6-ten-page-long-drill",
            "title": "第1课《你好》",
            "lessonLabel": "第1课·你好",
            "requirement": "生成10页语音操练课件",
            "createdAt": "2026-07-31T12:00:00+08:00",
            "coverageRequirements": [
                {"coverageRef": "phonetics:tones", "status": "required"}
            ],
            "slides": slides,
        }
    )

    result = _run(contract, tmp_path, media_enabled=False)

    assert result.status == "complete"
    assert result.completed_pages == result.planned_pages == 10
    assert len(result.deck["slides"]) == 10
    assert "templateGeneration" not in result.deck
    assert not Path(result.checkpoint_path).exists()


def test_invalid_page_slots_use_dynamic_fallback_and_keep_planned_page_count(
    tmp_path,
):
    contract = _contract()
    result = _run(
        contract,
        tmp_path,
        media_enabled=True,
        model_call=_slots_model(fail_keys={"word-qing"}),
    )
    assert result.status == "complete"
    assert result.completed_pages == result.planned_pages == 4
    assert result.deck["degraded"] is False
    assert "templateGeneration" not in result.deck
    fallback = result.deck["slides"][2]["content"]["template"]
    assert fallback["id"] == "dynamic"
    assert fallback["fallbackUsed"] is True
    assert fallback["requestedTemplateId"] == "vocab_word"
    assert any("通用可视版式保留该页" in w for w in result.warnings)
    # 其他页面的媒体仍照常填充，不受单页槽位回退影响。
    assert any(item["kind"] == "image" for item in result.media_catalog)
    # 计划页全部有真实页面后属于完整稿，不保留断点。
    saved = ppt_template_pipeline.load_checkpoint(tmp_path / "ckpt", "v4-pipe-test")
    assert saved is None


def test_required_image_page_degrades_loudly_instead_of_stalling_the_deck(
    tmp_path,
):
    """配图页排不出来时，如实说明并继续做完，不再拖垮整份课件。

    原约定是"宁可停下也不悄悄丢掉图片占位"，意图对：看图说话这类页
    没有图就等于废页。但代价可能是 19 页只交出 2 页，
    而且"继续生成"回来还是这一页、还是同样的槽位校验、还是失败，
    教师永远拿不到完整课件。

    现在改为：照常降级排版，把这一页的配图需求连同教学用途写进教师
    可见的告警，然后继续做完剩下的页。"不许悄悄丢"仍然成立——它由
    显式告知来兑现，而不是由整套停摆来兑现。
    """

    contract = freeze_outline_contract(
        {
            "logicalDeckId": "v4-image-page-fail-closed",
            "title": "看图任务",
            "lessonLabel": "看图任务",
            "requirement": "先封面，再做一页必须看图完成的任务",
            "createdAt": "2026-08-03T12:00:00+08:00",
            "slides": [
                {
                    "slideKey": "cover",
                    "pageType": "cover",
                    "title": "封面",
                    "contentBrief": "看图任务",
                    "screenContent": {"title": "看图任务"},
                },
                {
                    "slideKey": "visual-task",
                    "pageType": "visual_prompt",
                    "title": "看图说话",
                    "contentBrief": "观察主视觉并完成两个表达提示",
                    "needsImage": True,
                    "imageTeachingPurpose": "图片是学生完成表达任务的依据",
                    "imageCriticality": "core",
                },
            ],
        }
    )

    result = _run(
        contract,
        tmp_path,
        media_enabled=False,
        model_call=lambda _messages: json.dumps(
            {"prompts": []},
            ensure_ascii=False,
        ),
    )

    assert result.status == "complete"
    assert result.completed_pages == 2, "配图页排不出来也要把整份课件做完"
    assert result.deck["slides"][0]["content"]["template"]["id"] == "cover"
    assert result.deck["slides"][1]["content"]["template"]["id"] == "dynamic"

    disclosure = [
        warning
        for warning in result.warnings
        if "配图没有排进去" in warning
    ]
    assert len(disclosure) == 1, "缺图这件事必须让教师看得见，不能悄悄丢"
    assert "看图说话" in disclosure[0]
    assert "图片是学生完成表达任务的依据" in disclosure[0]


def test_resume_does_not_redo_finished_pages(tmp_path):
    contract = _contract()
    partial = _run(
        contract,
        tmp_path,
        media_enabled=False,
        model_call=_slots_model(),
        should_stop=_stop_after_pages(2),
    )
    assert partial.status == "stopped"
    completed_hashes = [_slide_hash(slide) for slide in partial.deck["slides"]]
    calls: list[str] = []
    result = _run(
        contract,
        tmp_path,
        media_enabled=False,
        model_call=_slots_model(calls=calls),
    )
    assert result.status == "complete"
    assert result.resumed_pages == len(completed_hashes) == 2
    assert [
        _slide_hash(slide)
        for slide in result.deck["slides"][: result.resumed_pages]
    ] == completed_hashes
    # 只为失败页及其后面的 LLM 页调用过模型；cover/warmup 零重做
    assert set(calls) == {"word-qing", "summary"}
    reference = build_deck(_contract(preset_all=True), result.theme["theme_id"])
    assert [s["id"] for s in result.deck["slides"]] == [s["id"] for s in reference["slides"]]
    assert not Path(result.checkpoint_path).exists()


def test_each_page_and_inflight_stage_are_durable_before_the_next_model_call(
    tmp_path,
):
    """下一页模型开始前，上一页和当前页阶段都必须已经原子落盘。

    这不是只测最终 partial：服务若在模型调用中被杀掉，重启进程必须能
    从磁盘知道前面哪些页已完成、当前正在做哪一页。
    """

    contract = _contract(
        llm_pages=("cover", "warmup", "word-qing", "summary")
    )
    checkpoint_dir = tmp_path / "ckpt"
    observed: list[tuple[str, int, int, str]] = []
    delegate = _slots_model()

    def inspect_before_model(messages):
        user = messages[-1]["content"] if messages else ""
        source = next(
            (
                message["content"]
                for message in messages
                if "页面标题" in str(message.get("content") or "")
            ),
            user,
        )
        key = next(
            (
                candidate
                for candidate in ("cover", "warmup", "word-qing", "summary")
                if f"页面标题：{candidate}" in source
            ),
            "",
        )
        checkpoint = ppt_template_pipeline.load_checkpoint(
            checkpoint_dir,
            contract["logicalDeckId"],
        )
        assert checkpoint is not None
        inflight = checkpoint.get("inFlightPage") or {}
        observed.append(
            (
                key,
                len(checkpoint.get("pages") or []),
                int(inflight.get("order") or 0),
                str(inflight.get("stage") or ""),
            )
        )
        return delegate(messages)

    result = _run(
        contract,
        tmp_path,
        checkpoint_dir=checkpoint_dir,
        media_enabled=False,
        model_call=inspect_before_model,
    )

    assert result.status == "complete"
    assert observed == [
        # started 只有大纲、尚无页面内容；教师可见快照至少包含此前
        # 已完成页。真正拿到 slots_ready 后另有半页外化测试。
        ("cover", 0, 1, "started"),
        ("warmup", 1, 2, "started"),
        ("word-qing", 2, 3, "started"),
        ("summary", 3, 4, "started"),
    ]


def test_build_failure_after_slots_delivers_visible_partial_page_and_checkpoint(
    tmp_path,
    monkeypatch,
):
    """当前页已有槽位时，排版异常也要把“半张”变成可见临时页交付。"""

    contract = _contract(
        llm_pages=("cover", "warmup", "word-qing", "summary")
    )
    original_build_slide = ppt_template_pipeline.build_slide

    def fail_third_page(*args, **kwargs):
        order = int(kwargs.get("order") or 0)
        if order == 3:
            raise RuntimeError("模拟第3页排版服务中断")
        return original_build_slide(*args, **kwargs)

    monkeypatch.setattr(
        ppt_template_pipeline,
        "build_slide",
        fail_third_page,
    )
    progress: list[dict] = []

    result = _run(
        contract,
        tmp_path,
        media_enabled=False,
        model_call=_slots_model(),
        on_progress=progress.append,
    )

    assert result.status == "partial"
    assert result.completed_pages == 2
    # 第3页虽然只完成槽位，也必须在教师拿到的未完成稿里可见。
    assert len(result.deck["slides"]) == 3
    generation = result.deck["templateGeneration"]
    assert generation["status"] == "partial"
    assert generation["plannedPages"] == 4
    assert generation["completedPages"] == 2
    assert generation["visiblePages"] == 3
    assert generation["inFlightStage"] == "slots_ready"

    checkpoint = ppt_template_pipeline.load_checkpoint(
        tmp_path / "ckpt",
        contract["logicalDeckId"],
    )
    assert checkpoint is not None
    assert len(checkpoint["pages"]) == 2
    inflight = checkpoint["inFlightPage"]
    assert inflight["order"] == 3
    assert inflight["slideKey"] == "word-qing"
    assert inflight["stage"] == "slots_ready"
    assert inflight["slots"] == WORD_SLOTS
    assert "slide" not in inflight
    assert max(int(item.get("percent") or 0) for item in progress) < 100
    assert all("100%" not in str(item.get("message") or "") for item in progress)


def test_resume_from_slots_ready_does_not_call_slot_model_again(
    tmp_path,
    monkeypatch,
):
    """半页续做从 build/media 接上；同一槽位不能再次花模型重写。"""

    contract = _contract(
        llm_pages=("cover", "warmup", "word-qing", "summary")
    )
    original_build_slide = ppt_template_pipeline.build_slide
    fail_build = {"active": True}

    def fail_third_page_once(*args, **kwargs):
        if fail_build["active"] and int(kwargs.get("order") or 0) == 3:
            raise RuntimeError("模拟第3页排版服务中断")
        return original_build_slide(*args, **kwargs)

    monkeypatch.setattr(
        ppt_template_pipeline,
        "build_slide",
        fail_third_page_once,
    )
    calls: list[str] = []
    first = _run(
        contract,
        tmp_path,
        theme_id="daishan",
        media_enabled=False,
        model_call=_slots_model(calls=calls),
    )
    assert first.status == "partial"
    assert calls == ["cover", "warmup", "word-qing"]
    stable_hashes = [_slide_hash(slide) for slide in first.deck["slides"][:2]]

    fail_build["active"] = False
    resumed = _run(
        contract,
        tmp_path,
        # 后一轮文本即使漂移出另一主题，也必须服从断点主题锁。
        theme_id="dunhuang",
        media_enabled=False,
        model_call=_slots_model(calls=calls),
    )

    assert resumed.status == "complete"
    assert resumed.theme["theme_id"] == "daishan"
    assert resumed.deck["outlineContractSha256"] == contract["contractSha256"]
    assert [
        _slide_hash(slide) for slide in resumed.deck["slides"][:2]
    ] == stable_hashes
    # 第3页复用已保存槽位，续做轮次只为第4页调用模型。
    assert calls == ["cover", "warmup", "word-qing", "summary"]
    assert not Path(resumed.checkpoint_path).exists()


def test_hard_crash_after_slide_ready_recovers_without_refilling_slots(
    tmp_path,
    monkeypatch,
):
    """模拟进程被杀：slide_ready 必须先落盘，重启后只续媒体阶段。"""

    contract = _contract(
        llm_pages=("cover", "warmup", "word-qing", "summary")
    )
    original_fill_media = ppt_template_pipeline.ppt_media_filler.fill_slide_media
    calls: list[str] = []

    def hard_crash_on_third_page(slide, *, slide_number, **kwargs):
        if slide_number == 3:
            raise SystemExit("模拟容器在媒体填充前退出")
        return original_fill_media(
            slide,
            slide_number=slide_number,
            **kwargs,
        )

    with monkeypatch.context() as crash_phase:
        crash_phase.setattr(
            ppt_template_pipeline.ppt_media_filler,
            "fill_slide_media",
            hard_crash_on_third_page,
        )
        with pytest.raises(SystemExit, match="媒体填充前退出"):
            _run(
                contract,
                tmp_path,
                media_enabled=True,
                model_call=_slots_model(calls=calls),
            )

    checkpoint = ppt_template_pipeline.load_checkpoint(
        tmp_path / "ckpt",
        contract["logicalDeckId"],
    )
    assert checkpoint is not None
    assert len(checkpoint["pages"]) == 2
    inflight = checkpoint["inFlightPage"]
    assert inflight["order"] == 3
    assert inflight["stage"] == "slide_ready"
    assert inflight["slots"] == WORD_SLOTS
    assert isinstance(inflight.get("slide"), dict)
    stable_hashes = [
        _slide_hash(page["slide"])
        for page in checkpoint["pages"]
    ]

    resumed = _run(
        contract,
        tmp_path,
        media_enabled=True,
        model_call=_slots_model(calls=calls),
    )

    assert resumed.status == "complete"
    assert [
        _slide_hash(slide) for slide in resumed.deck["slides"][:2]
    ] == stable_hashes
    # 第3页已有 slide_ready，不得重新调用槽位模型；只新增第4页调用。
    assert calls == ["cover", "warmup", "word-qing", "summary"]
    assert not Path(resumed.checkpoint_path).exists()


def test_resume_keeps_checkpoint_theme_lock_even_if_later_text_drifts(tmp_path):
    contract = _contract()
    partial = _run(
        contract,
        tmp_path,
        theme_id="daishan",
        media_enabled=False,
        model_call=_slots_model(),
        should_stop=_stop_after_pages(2),
    )
    assert partial.status == "stopped"
    assert partial.theme["theme_id"] == "daishan"

    resumed = _run(
        contract,
        tmp_path,
        # 续做轮次即使被历史文字重新抽取成另一套，
        # 检查点主题锁也必须优先，不让已完成页与新页串色。
        theme_id="dunhuang",
        media_enabled=False,
        model_call=_slots_model(),
    )
    assert resumed.status == "complete"
    assert resumed.theme["theme_id"] == "daishan"


def test_find_resumable_contract_rules(tmp_path):
    contract = _contract()
    partial = _run(
        contract,
        tmp_path,
        media_enabled=False,
        model_call=_slots_model(),
        should_stop=_stop_after_pages(2),
    )
    assert partial.status == "stopped"
    ckpt = tmp_path / "ckpt"
    same = ppt_template_pipeline.find_resumable_contract(
        ckpt, "v4-pipe-test", requirement="做一份《今天几号》课件"
    )
    assert same and same["contractSha256"] == contract["contractSha256"]
    marker = ppt_template_pipeline.find_resumable_contract(
        ckpt, "v4-pipe-test", requirement="另一个要求", instruction="继续做完"
    )
    assert marker and marker["contractSha256"] == contract["contractSha256"]
    fresh = ppt_template_pipeline.find_resumable_contract(
        ckpt, "v4-pipe-test", requirement="换一课，做《你好》"
    )
    assert fresh is None
    for instruction in (
        "继续",
        "继续生成",
        "接着生成",
        "从第3页继续",
        "继续做剩下2页",
    ):
        resumed = ppt_template_pipeline.find_resumable_contract_for_deck(
            ckpt,
            "v4-pipe-test",
            current_deck=partial.deck,
            requirement="另一个要求",
            instruction=instruction,
        )
        assert resumed and resumed["contractSha256"] == contract["contractSha256"]

    assert not ppt_template_pipeline.is_resume_generation_instruction("别继续生成")
    assert not ppt_template_pipeline.is_resume_generation_instruction("继续修改第3页")
    mismatched = json.loads(json.dumps(partial.deck, ensure_ascii=False))
    mismatched["outlineContractSha256"] = "0" * 64
    assert (
        ppt_template_pipeline.find_resumable_contract_for_deck(
            ckpt,
            "v4-pipe-test",
            current_deck=mismatched,
            requirement="另一个要求",
            instruction="继续",
        )
        is None
    )


def test_published_partial_recovers_checkpoint_overwritten_by_another_contract(
    tmp_path,
):
    original = _contract()
    partial = _run(
        original,
        tmp_path,
        media_enabled=False,
        model_call=_slots_model(),
        should_stop=_stop_after_pages(2),
    )
    assert partial.status == "stopped"
    assert partial.completed_pages == 2

    wrong = json.loads(json.dumps(original, ensure_ascii=False))
    wrong["title"] = "错误的新任务"
    wrong["requirement"] = "错误的47页新合同"
    wrong["contractSha256"] = "0" * 64
    checkpoint_path = ppt_template_pipeline.checkpoint_path_for(
        tmp_path / "ckpt",
        original["logicalDeckId"],
    )
    checkpoint_path.write_text(
        json.dumps(
            {
                "schemaVersion": "beike-ppt-template-checkpoint/1.0",
                "logicalDeckId": original["logicalDeckId"],
                "contractSha256": wrong["contractSha256"],
                "contract": wrong,
                "requirement": wrong["requirement"],
                "theme": partial.theme,
                "status": "generating",
                "plannedPages": 47,
                "pages": [{"order": index, "slide": {}} for index in range(1, 8)],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    recovered = ppt_template_pipeline.find_resumable_contract_for_deck(
        tmp_path / "ckpt",
        original["logicalDeckId"],
        current_deck=partial.deck,
        requirement="错误的新要求",
        instruction="继续生成",
    )

    assert recovered
    assert recovered["contractSha256"] == original["contractSha256"]
    checkpoint = ppt_template_pipeline.load_checkpoint(
        tmp_path / "ckpt",
        original["logicalDeckId"],
    )
    assert checkpoint
    assert checkpoint["recoveredFromPublishedPartial"] is True
    assert checkpoint["plannedPages"] == 4
    assert len(checkpoint["pages"]) == 2
    assert [page["slide"] for page in checkpoint["pages"]] == partial.deck["slides"]


def test_teacher_stop_delivers_draft(tmp_path):
    contract = _contract(preset_all=True)
    checks = {"count": 0}

    def stop_after_first_page() -> bool:
        checks["count"] += 1
        return checks["count"] > 1

    result = _run(
        contract,
        tmp_path,
        media_enabled=False,
        should_stop=stop_after_first_page,
    )
    assert result.status == "stopped"
    assert result.completed_pages == 1
    assert result.deck["degraded"] is True
    assert result.deck["templateGeneration"]["status"] == "stopped"
    assert any("不能记为教师认可的正式成品" in w for w in result.warnings)


def test_all_page_slot_failures_still_create_dynamic_pages(tmp_path):
    contract = _contract(llm_pages=("cover", "warmup", "word-qing", "summary"))
    result = _run(
        contract,
        tmp_path,
        media_enabled=False,
        model_call=_slots_model(
            fail_keys={"cover", "warmup", "word-qing", "summary"}
        ),
    )

    assert result.status == "complete"
    assert result.completed_pages == result.planned_pages == 4
    assert all(
        slide["content"]["template"]["id"] == "dynamic"
        for slide in result.deck["slides"]
    )
    assert len(
        [warning for warning in result.warnings if "通用可视版式保留该页" in warning]
    ) == 4


def test_disabled_media_is_reported_instead_of_silently_shipping(tmp_path):
    """模板留了槽位却一个都没填，必须如实说，不能静默交付哑巴课件。

    要防的退化：生成的 10 页课件里 0 音频、
    0 配图，而验收全绿、教师侧显示"课件服务 已正常使用"。原因是
    "该填 0 个、填了 0 个"被算成完美通过——功能被关掉时，分母也一起
    没了，于是没有任何一条告警会触发。
    """

    contract = _contract(preset_all=True)

    result = _run(contract, tmp_path, media_enabled=False)

    assert result.status == "complete"
    audio_slots, image_frames = ppt_template_pipeline._declared_media_slot_counts(
        result.deck["slides"]
    )
    assert audio_slots or image_frames, "这份合同本应声明过配图或朗读槽位"
    disclosure = [
        warning
        for warning in result.warnings
        if "配图与朗读功能当前是关闭的" in warning
    ]
    assert len(disclosure) == 1
    if image_frames:
        assert f"{image_frames} 处配图" in disclosure[0]
    if audio_slots:
        assert f"{audio_slots} 处朗读" in disclosure[0]


def test_enabled_media_does_not_emit_disabled_disclosure(tmp_path):
    """媒体开着并且真的填上了，就不该再说"功能是关闭的"。"""

    contract = _contract(preset_all=True)

    result = _run(contract, tmp_path, media_enabled=True)

    assert result.status == "complete"
    assert not [
        warning
        for warning in result.warnings
        if "配图与朗读功能当前是关闭的" in warning
    ]


def test_declared_media_slot_counts_ignores_malformed_slides():
    """脏数据不能让统计炸掉——它只是用来说实话的，不是发布门。"""

    assert ppt_template_pipeline._declared_media_slot_counts([]) == (0, 0)
    assert ppt_template_pipeline._declared_media_slot_counts(
        [{"content": None}, {}, {"content": {"canvas": {"elements": [None]}}}]
    ) == (0, 0)


def test_export_falls_back_to_media_free_pptx(monkeypatch, tmp_path):
    """带媒体导不出来时，宁可先给一份没有媒体的 PPTX，也不能整份消失。

    教师的杀手锏是"产出多少给多少"。媒体是加分项，绝不能因为
    小喇叭没塞进去，就让整节课的课件都下载不了。
    """

    from pptkit import deck_export  # 导出和降级在 pptkit/deck_export.py

    deck = {
        "schemaVersion": "openmaic-teacher-deck/1.0",
        "title": "你是哪国人",
        "slides": [
            {
                "id": "s1",
                "title": "生词：是",
                "content": {
                    "canvas": {
                        "viewportSize": 1000,
                        "elements": [
                            {"id": "e1", "type": "text", "content": "是 shì"},
                            {"id": "e2", "type": "audio", "src": "data:audio/wav;base64,AA"},
                            {"id": "e3", "type": "image", "src": "data:image/png;base64,AA"},
                        ],
                    }
                },
            }
        ],
        "media": [{"kind": "audio"}],
    }

    attempts: list[int] = []

    def _flaky_export(payload, path):
        elements = payload["slides"][0]["content"]["canvas"]["elements"]
        attempts.append(len(elements))
        if any(item.get("type") == "audio" for item in elements):
            raise ValueError("OpenMAIC PPTX 导出失败：媒体太大")
        Path(path).write_bytes(b"PK\x03\x04stub")

    monkeypatch.setattr(deck_export, "export_scene_pptx", _flaky_export)

    output = tmp_path / "deck.pptx"
    warnings = deck_export.export_pptx(deck, output)

    assert output.is_file(), "降级后必须仍然产出可下载的 PPTX"
    assert attempts == [3, 1], "先带媒体试一次，失败后只去掉媒体元素重试"
    assert len(warnings) == 1
    assert "2 处配图或朗读" in warnings[0]
    # 原始 deck 不能被就地改坏：在线预览还要靠它显示小喇叭。
    assert len(deck["slides"][0]["content"]["canvas"]["elements"]) == 3


def test_export_without_media_reraises_original_failure(monkeypatch, tmp_path):
    """本来就没有媒体还导不出来，那是真故障，必须如实抛出。"""

    from pptkit import deck_export  # 导出和降级在 pptkit/deck_export.py

    deck = {
        "schemaVersion": "openmaic-teacher-deck/1.0",
        "title": "纯文字",
        "slides": [
            {
                "id": "s1",
                "content": {
                    "canvas": {"elements": [{"id": "e1", "type": "text"}]}
                },
            }
        ],
    }

    def _always_fail(payload, path):
        raise ValueError("导出器真的坏了")

    monkeypatch.setattr(deck_export, "export_scene_pptx", _always_fail)

    with pytest.raises(ValueError, match="导出器真的坏了"):
        deck_export.export_pptx(deck, tmp_path / "deck.pptx")


def test_fallback_page_keeps_its_reading_audio(tmp_path):
    """降级只降版式，不降教学功能。

    要防的退化：第 6 页“生词：哪”掉进通用可视版式，
    小喇叭跟着一起没了；教师只收到一句“已用通用可视版式保留该页”，
    完全不知道这一页的朗读也丢了。生词页的朗读是教学内容，不是装饰，
    而且朗读文本来自冻结大纲，跟模型这次有没有填对槽位无关。
    """

    contract = _contract(
        llm_pages=("word-qing",),
        titles={"word-qing": "生词：请"},
    )

    result = _run(
        contract,
        tmp_path,
        media_enabled=True,
        model_call=_slots_model(fail_keys={"word-qing"}),
    )

    assert result.status == "complete"
    fallback = next(
        slide
        for slide in result.deck["slides"]
        if slide["content"]["template"]["id"] == "dynamic"
    )
    assert fallback["content"]["template"]["requestedTemplateId"] == "vocab_word"

    audio_elements = [
        element
        for element in fallback["content"]["canvas"]["elements"]
        if element.get("type") == "audio"
    ]
    assert audio_elements, "从生词页降级来的兜底页必须保住朗读"


def test_fallback_audio_speech_only_for_reading_page_types():
    """只有本来就带朗读的页型才保留小喇叭，别的页型不许凭空加。"""

    row = {"title": "生词：哪", "contentBrief": "展示'哪'的汉字与例句"}

    assert ppt_template_pipeline._fallback_audio_speech(row, "vocab_word") == "哪"
    assert ppt_template_pipeline._fallback_audio_speech(row, "summary") == ""
    assert ppt_template_pipeline._fallback_audio_speech(row, "cover") == ""


def test_fallback_audio_speech_refuses_unusable_text():
    """取不到可靠中文就不朗读，宁可没有，也不合成莫名其妙的语音。"""

    assert ppt_template_pipeline._fallback_audio_speech(
        {"title": "Lesson 2", "contentBrief": ""}, "vocab_word"
    ) == ""
    assert ppt_template_pipeline._fallback_audio_speech(
        {"title": "生词：", "contentBrief": ""}, "vocab_word"
    ) == ""
