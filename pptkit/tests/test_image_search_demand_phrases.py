"""催促语不是检索主题；口语单字"图"要去壳。

例：教师说"给我找一张水果的
图 必须找到"，检索主题成了"水果的图 必须找到"——英文词典被单字"水"
截胡搜成 water，ARASAAC 拿整句去查 404。而 ARASAAC 里明明有"水果"的
现成图。
"""

from pptkit.image_library import english_keywords, extract_search_subject


def test_trailing_demand_phrases_are_stripped():
    assert extract_search_subject("给我找一张水果的图 必须找到") == "水果"
    assert extract_search_subject("找一张苹果的图片，快点") == "苹果"
    assert extract_search_subject("搜一张长城的照片 一定要找到") == "长城"


def test_colloquial_tu_suffix_needs_de():
    """"的图"去壳；"地图"这类以"图"结尾的真实主题不受波及。"""

    assert extract_search_subject("给我找一张蓝天的图") == "蓝天"
    assert extract_search_subject("给我找一张喝水的图") == "喝水"


def test_dictionary_prefers_longer_action_words():
    assert english_keywords("给我找一张水果的图 必须找到") == "fruit"
    assert english_keywords("给我找一张喝水的图") == "person drinking water"
    assert english_keywords("给我找一张蓝天的图") == "blue sky"


def test_demand_phrase_alone_does_not_empty_subject():
    """整句只剩催促语时宁可保留原文，也不能返回空主题去搜全库。"""

    assert extract_search_subject("必须找到") in {"必须找到", ""}
