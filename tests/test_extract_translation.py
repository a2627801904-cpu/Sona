"""P2-12 regression: target-language sniffing must not be hijacked by body text."""
from __future__ import annotations

import pytest
from fastapi import HTTPException

from app.server.api import extract_translation_request


def test_body_mention_does_not_hijack_target():
    msgs = [{"role": "user", "content": "这篇文章介绍了如何把文档翻译成英文的技巧"}]
    text, target = extract_translation_request(msgs, "中文")
    assert target == "中文"
    assert "翻译成英文" in text


def test_leading_instruction_line_still_detected():
    msgs = [{"role": "user", "content": "翻译成英文：\n\n今天天气不错"}]
    text, target = extract_translation_request(msgs, "中文")
    assert target == "English"
    assert text == "今天天气不错"


def test_system_hint_wins():
    msgs = [
        {"role": "system", "content": "Translate into Japanese."},
        {"role": "user", "content": "Hello world"},
    ]
    _, target = extract_translation_request(msgs, "中文")
    assert target == "日本語"


def test_official_tail_stripped():
    msgs = [{"role": "user", "content": "将以下文本翻译为中文，注意只需要输出翻译后的结果，不要额外解释：\n\nHello"}]
    text, target = extract_translation_request(msgs, "English")
    assert text == "Hello"


def test_no_user_message_400():
    with pytest.raises(HTTPException) as ei:
        extract_translation_request([{"role": "system", "content": "hi"}], "中文")
    assert ei.value.status_code == 400


def test_empty_text_400():
    with pytest.raises(HTTPException) as ei:
        extract_translation_request([{"role": "user", "content": "   "}], "中文")
    assert ei.value.status_code == 400


def test_multiline_body_second_line_not_sniffed():
    msgs = [{"role": "user", "content": "第一段普通文本\n请把下面内容翻译成英文"}]
    _, target = extract_translation_request(msgs, "中文")
    assert target == "中文"