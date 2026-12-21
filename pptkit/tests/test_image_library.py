from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import pytest

from pptkit import arasaac, image_library, openmoji


def _openmoji_asset(tmp_path: Path) -> openmoji.OpenMojiAsset:
    path = tmp_path / "apple.png"
    path.write_bytes(b"fake")
    return openmoji.OpenMojiAsset(
        path=path,
        keyword="red apple",
        emoji="🍎",
        hexcode="1F34E",
        version="17.0.0",
        source_url=openmoji.source_url("17.0.0", "1F34E"),
        image_url="https://cdn.example/1F34E.png",
        width=618,
        height=618,
    )


def test_rule_table_provider_order():
    assert image_library.provider_order("苹果卡通图", "auto") == (
        "openmoji",
        "arasaac",
    )
    # 照片先走大陆可达的 Pixabay/Pexels，Wikimedia 殿后
    # （大陆网络下 Wikimedia 整域不可达）。
    assert image_library.provider_order("长城真实照片", "auto") == (
        "pixabay",
        "pexels",
        "wikimedia",
    )
    assert image_library.provider_order("吃饭动作流程图", "auto") == (
        "arasaac",
    )
    assert image_library.provider_order("苹果", "auto") == (
        "openmoji",
        "arasaac",
        "pixabay",
        "pexels",
        "wikimedia",
    )


def test_custom_text_consistent_role_and_people_go_direct_to_generation():
    assert image_library.generation_reason("图内必须出现汉字“欢迎”")
    assert image_library.generation_reason("角色与上一页人物一致")
    assert image_library.generation_reason("画面需要老师和学生两个人物形象") == ""
    assert image_library.ppt_generation_reason("画面需要老师和学生两个人物形象")
    assert image_library.provider_order("找一张真人教师照片") == ("pixabay", "pexels", "wikimedia")


def test_image_agent_find_or_generate_wording_is_separated():
    assert image_library.should_search_library("找一张苹果卡通图") is True
    assert image_library.should_search_library("来一张苹果卡通图") is True
    assert image_library.should_search_library("生成一张苹果卡通图") is False
    assert image_library.should_search_library("修改上一张图片") is False
    assert image_library.acquisition_mode("帮我画个苹果") == "generate"
    assert image_library.acquisition_mode("原创一个课堂人物") == "generate"
    assert image_library.acquisition_mode("不要找图，画一个苹果") == "generate"
    assert image_library.acquisition_mode("帮我搜一张苹果照片") == "library"


def test_explicit_retrieval_is_narrower_than_a_library_preference() -> None:
    assert image_library.is_explicit_retrieval_request(
        "请从开源图库找一张现成教学图片，主题是公共汽车。"
    ) is True
    assert image_library.is_explicit_retrieval_request(
        "能不能帮我搜一张喝茶的真实照片？"
    ) is True
    assert image_library.is_explicit_retrieval_request(
        "图库里有没有图片？"
    ) is False
    assert image_library.is_explicit_retrieval_request(
        "不要找图，只告诉我图库的许可规则。"
    ) is False


def test_english_keywords_ignore_cefr_level_in_teacher_library_request():
    prompt = (
        "请从开源图库找一张适合A1汉语课堂词卡的红苹果图片，"
        "白色或透明背景，不要生成图片；请保留图库来源、许可和署名。"
    )

    assert image_library.english_keywords(prompt) == "apple"
    assert image_library.english_keywords("A2课堂", "A2 red apple") == (
        "red apple"
    )


@pytest.mark.parametrize(
    ("prompt", "subject", "english"),
    [
        ("搜索“水”的图片", "水", "water"),
        ("搜索水的图片", "水", "water"),
        ("找“桌子”的图片", "桌子", "table"),
        ("帮我找一张桌子图片", "桌子", "table"),
        ("检索‘雨伞’的素材", "雨伞", "umbrella"),
        ("请检索雨伞图片", "雨伞", "umbrella"),
    ],
)
def test_search_prompt_extracts_subject_and_translation(
    prompt,
    subject,
    english,
):
    assert image_library.is_find_request(prompt) is True
    assert image_library.extract_search_subject(prompt) == subject
    assert image_library.english_keywords(prompt) == english


def test_full_teacher_search_prompt_is_not_sent_to_providers(
    tmp_path,
    monkeypatch,
):
    calls: list[tuple[str, str, str]] = []

    def openmoji_empty(prompt, *, query_en, **kwargs):
        calls.append(("openmoji", prompt, query_en))
        return None

    def arasaac_empty(prompt, **kwargs):
        calls.append(("arasaac", prompt, ""))
        return None

    def wikimedia_empty(query, **kwargs):
        calls.append(("wikimedia", query, ""))
        return None

    monkeypatch.setattr(image_library.openmoji, "retrieve_icon", openmoji_empty)
    monkeypatch.setattr(
        image_library.arasaac,
        "retrieve_pictogram",
        arasaac_empty,
    )
    monkeypatch.setattr(
        image_library.wikimedia_commons,
        "retrieve_image",
        wikimedia_empty,
    )
    diagnostics: list[image_library.LibrarySearchIssue] = []

    assert image_library.find_image(
        "搜索“水”的图片",
        "",
        "auto",
        500,
        tmp_path,
        diagnostics=diagnostics,
    ) is None
    assert calls == [
        ("openmoji", "水", "water"),
        ("arasaac", "水", ""),
        ("wikimedia", "water", ""),
    ]
    assert image_library.search_failure_category(diagnostics) == "not_found"


def test_ds_flash_plans_arbitrary_search_without_static_dictionary(
    monkeypatch,
):
    captured: dict[str, object] = {}
    monkeypatch.setattr(image_library.llm, "is_configured", lambda: True)

    def fake_chat(messages, **kwargs):
        captured["messages"] = messages
        captured["kwargs"] = kwargs
        return (
            '{"subject_zh":"青花瓷茶壶","scene_zh":"茶文化课堂",'
            '"purpose_zh":"文化词汇讲解",'
            '"keywords_zh":["青花瓷茶壶","青花瓷壶"],'
            '"keywords_en":["blue and white porcelain teapot"],'
            '"exclude_keywords":["现代电热水壶"],'
            '"providers":["wikimedia","arasaac"],"style":"photo"}'
        )

    monkeypatch.setattr(image_library.llm, "chat_completion", fake_chat)
    plan = image_library.plan_image_search(
        "帮我找一张适合茶文化课的青花瓷茶壶照片，不要现代电热水壶",
        supervisor_instruction="检索青花瓷茶壶的开放许可图片",
    )

    assert plan.planned_by_model is True
    assert plan.subject_zh == "青花瓷茶壶"
    assert plan.primary_query_en == "blue and white porcelain teapot"
    assert plan.exclude_keywords == ("现代电热水壶",)
    # 模型偏好在前，规则兜底补全在后（照片兜底含
    # 大陆可达的 Pixabay/Pexels）。
    assert plan.providers == ("wikimedia", "arasaac", "pixabay", "pexels")
    assert captured["kwargs"] == {
        "temperature": 0.0,
        "max_tokens": 900,
        "json_mode": True,
        "thinking": False,
    }
    user_message = captured["messages"][1]["content"]
    assert "教师本轮原话" in user_message
    assert "Supervisor任务说明" in user_message


def test_search_planner_failure_falls_back_to_deterministic_subject(
    monkeypatch,
):
    monkeypatch.setattr(image_library.llm, "is_configured", lambda: True)
    monkeypatch.setattr(
        image_library.llm,
        "chat_completion",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            RuntimeError("temporary")
        ),
    )

    plan = image_library.plan_image_search("搜索“水”的图片")

    assert plan.planned_by_model is False
    assert plan.subject_zh == "水"
    assert plan.primary_query_en == "water"


def test_model_provider_advice_reorders_but_does_not_remove_fallbacks(
    tmp_path,
    monkeypatch,
):
    calls: list[str] = []
    monkeypatch.setattr(image_library.llm, "is_configured", lambda: True)
    monkeypatch.setattr(
        image_library.llm,
        "chat_completion",
        lambda *args, **kwargs: (
            '{"subject_zh":"水","keywords_zh":["水"],'
            '"keywords_en":["water"],"exclude_keywords":[],'
            '"providers":["arasaac"],"style":"auto"}'
        ),
    )
    monkeypatch.setattr(
        image_library.arasaac,
        "retrieve_pictogram",
        lambda *args, **kwargs: calls.append("arasaac"),
    )
    monkeypatch.setattr(
        image_library.openmoji,
        "retrieve_icon",
        lambda *args, **kwargs: calls.append("openmoji"),
    )
    monkeypatch.setattr(
        image_library.wikimedia_commons,
        "retrieve_image",
        lambda *args, **kwargs: calls.append("wikimedia"),
    )

    assert image_library.find_image(
        "搜索“水”的图片",
        "",
        "auto",
        500,
        tmp_path,
        supervisor_instruction="检索水的开放许可图片",
        use_model_plan=True,
    ) is None
    assert calls == ["arasaac", "openmoji", "wikimedia"]


def test_model_search_tries_meaningful_synonym_after_blue_sky_miss(
    tmp_path,
    monkeypatch,
):
    calls: list[str] = []
    monkeypatch.setattr(image_library.llm, "is_configured", lambda: True)
    monkeypatch.setattr(
        image_library.llm,
        "chat_completion",
        lambda *args, **kwargs: (
            '{"subject_zh":"蓝天","keywords_zh":["蓝天","卡通","天空"],'
            '"keywords_en":["blue sky cartoon"],"exclude_keywords":[],'
            '"providers":["arasaac"],"style":"cartoon"}'
        ),
    )

    def retrieve(prompt, **kwargs):
        calls.append(prompt)
        if prompt != "天空":
            return None
        path = tmp_path / "sky.png"
        path.write_bytes(b"fake")
        return arasaac.ArasaacAsset(
            pictogram_id=6978,
            path=path,
            query="天空",
            keywords=("星星", "天空"),
            source_url="https://arasaac.org/pictograms/zh/6978",
            image_url=(
                "https://static.arasaac.org/pictograms/6978/6978_2500.png"
            ),
            width=2500,
            height=2500,
        )

    monkeypatch.setattr(image_library.arasaac, "retrieve_pictogram", retrieve)

    asset = image_library.find_image(
        "请从三大开源图库找一张现成教学图片。主题：卡通 蓝天",
        "",
        "cartoon",
        500,
        tmp_path,
        use_model_plan=True,
    )

    assert asset is not None
    assert asset.provider == "ARASAAC"
    assert calls == ["蓝天", "天空"]


def test_openmoji_hit_stops_chain(tmp_path, monkeypatch):
    calls: list[str] = []

    def openmoji_hit(*args, **kwargs):
        calls.append("openmoji")
        return _openmoji_asset(tmp_path)

    monkeypatch.setattr(image_library.openmoji, "retrieve_icon", openmoji_hit)
    monkeypatch.setattr(
        image_library.arasaac,
        "retrieve_pictogram",
        lambda *args, **kwargs: calls.append("arasaac"),
    )
    monkeypatch.setattr(
        image_library.wikimedia_commons,
        "retrieve_image",
        lambda *args, **kwargs: calls.append("wikimedia"),
    )
    asset = image_library.find_image(
        "苹果卡通图",
        "apple",
        "auto",
        500,
        tmp_path,
    )
    assert asset is not None and asset.provider == "OpenMoji"
    assert calls == ["openmoji"]


def test_full_page_quality_and_duplicate_gate_skip_openmoji(
    tmp_path,
    monkeypatch,
):
    source = _openmoji_asset(tmp_path).source_url
    calls: list[str] = []
    monkeypatch.setattr(
        image_library.openmoji,
        "retrieve_icon",
        lambda *args, **kwargs: (
            calls.append("openmoji") or _openmoji_asset(tmp_path)
        ),
    )
    monkeypatch.setattr(
        image_library.arasaac,
        "retrieve_pictogram",
        lambda *args, **kwargs: calls.append("arasaac"),
    )

    assert image_library.find_image(
        "苹果卡通图",
        "apple",
        "cartoon",
        800,
        tmp_path,
    ) is None
    assert calls == ["openmoji", "arasaac"]

    calls.clear()
    assert image_library.find_image(
        "苹果卡通图",
        "apple",
        "cartoon",
        500,
        tmp_path,
        exclude_source_urls={source},
    ) is None
    assert calls == ["openmoji", "arasaac"]


def test_source_failure_falls_through_and_all_empty_returns_none(
    tmp_path,
    monkeypatch,
):
    calls: list[str] = []

    def fail_openmoji(*args, **kwargs):
        calls.append("openmoji")
        raise RuntimeError("temporary")

    def empty_arasaac(*args, **kwargs):
        calls.append("arasaac")
        return None

    def empty_wikimedia(*args, **kwargs):
        calls.append("wikimedia")
        return None

    monkeypatch.setattr(image_library.openmoji, "retrieve_icon", fail_openmoji)
    monkeypatch.setattr(
        image_library.arasaac,
        "retrieve_pictogram",
        empty_arasaac,
    )
    monkeypatch.setattr(
        image_library.wikimedia_commons,
        "retrieve_image",
        empty_wikimedia,
    )
    diagnostics: list[image_library.LibrarySearchIssue] = []
    assert image_library.find_image(
        "苹果",
        "apple",
        "auto",
        500,
        tmp_path,
        diagnostics=diagnostics,
    ) is None
    assert calls == ["openmoji", "arasaac", "wikimedia"]
    assert image_library.search_failure_category(diagnostics) == (
        "partial_unavailable"
    )


def test_all_source_failures_are_classified_as_unavailable(
    tmp_path,
    monkeypatch,
):
    def fail(*args, **kwargs):
        raise RuntimeError("provider detail must not reach teacher")

    monkeypatch.setattr(image_library.openmoji, "retrieve_icon", fail)
    monkeypatch.setattr(image_library.arasaac, "retrieve_pictogram", fail)
    monkeypatch.setattr(image_library.wikimedia_commons, "retrieve_image", fail)
    diagnostics: list[image_library.LibrarySearchIssue] = []

    assert image_library.find_image(
        "搜索雨伞图片",
        "",
        "auto",
        500,
        tmp_path,
        diagnostics=diagnostics,
    ) is None
    assert image_library.search_failure_category(diagnostics) == "unavailable"
    # 未配密钥的 Pixabay/Pexels 记 not_configured，不算故障也不算未命中。
    assert all(
        issue.category in {"source_unavailable", "not_configured"}
        for issue in diagnostics
    )


def test_library_master_switch_returns_none(tmp_path):
    assert image_library.find_image(
        "苹果",
        "apple",
        "auto",
        500,
        tmp_path,
        config=image_library.ImageLibraryConfig(enabled=False),
    ) is None
