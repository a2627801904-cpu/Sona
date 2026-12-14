"""P2-11 regression: ASCII glossary terms use word boundaries; CJK stays substring."""
from __future__ import annotations

from app.services.mt_service import filter_glossary

FPS = [("buff", "加强"), ("camp", "蹲点"), ("push", "推进"), ("rotate", "轮换")]


def test_buff_does_not_match_buffer():
    assert filter_glossary("Check the buffer size first.", FPS, "中文") == []


def test_buff_matches_standalone_word():
    assert ("buff", "加强") in filter_glossary("They buff the hero.", FPS, "中文")


def test_camp_does_not_match_campaign():
    assert filter_glossary("Start the campaign mode.", FPS, "中文") == []


def test_case_insensitive_match():
    assert ("buff", "加强") in filter_glossary("BUFF the carry!", FPS, "中文")


def test_push_matches_pushing_boundary():
    # 'push' inside 'pushing' must NOT match with word boundaries
    assert filter_glossary("Keep pushing mid.", FPS, "中文") == []


def test_cjk_substring_still_works():
    glossary = [("実況", "实况"), ("配信", "直播")]
    matched = filter_glossary("今日の配信では実況をします", glossary, "中文")
    assert ("実況", "实况") in matched and ("配信", "直播") in matched


def test_chinese_target_terms_filtered_for_english_target():
    glossary = [("rotate", "轮换"), ("clutch", "残局翻盘")]
    matched = filter_glossary("rotate and clutch", glossary, "English")
    assert matched == []  # Chinese targets must not inject into EN requests


def test_no_glossary_safe():
    assert filter_glossary("anything", None, "中文") == []
    assert filter_glossary("anything", [], "") == []


def test_multi_word_ascii_term():
    glossary = [("hold the flank", "守住侧翼")]
    assert ("hold the flank", "守住侧翼") in filter_glossary(
        "We hold the flank here.", glossary, "中文"
    )
    assert filter_glossary("We hold the flanker here.", glossary, "中文") == []