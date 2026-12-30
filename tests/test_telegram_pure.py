"""Tests for the pure helpers in src.telegram."""
from __future__ import annotations

import pytest

from src.config import TelegramConfig
from src.telegram import (
    InboundMessage,
    chunk_message,
    is_authorized,
    markdown_to_telegram_html,
    parse_update,
)


# --- parse_update ----------------------------------------------------

def _msg(text: str = "hi", user_id: int = 99999999, chat_id: int = 99999999) -> dict:
    return {
        "update_id": 100,
        "message": {
            "message_id": 1,
            "date": 0,
            "chat": {"id": chat_id, "type": "private"},
            "from": {"id": user_id, "is_bot": False, "first_name": "Test"},
            "text": text,
        },
    }


def test_parse_update_extracts_text() -> None:
    msg = parse_update(_msg(text="hello kimi"))
    assert msg == InboundMessage(
        update_id=100, chat_id=99999999, user_id=99999999, text="hello kimi"
    )


def test_parse_update_returns_none_when_no_message() -> None:
    assert parse_update({"update_id": 100}) is None


def test_parse_update_returns_message_for_photo() -> None:
    upd = _msg()
    del upd["message"]["text"]
    upd["message"]["photo"] = [{"file_id": "abc"}]
    result = parse_update(upd)
    assert result is not None
    assert result.photo == [{"file_id": "abc"}]


def test_parse_update_returns_none_for_edited_message() -> None:
    upd = _msg()
    upd["edited_message"] = upd.pop("message")
    assert parse_update(upd) is None


# --- is_authorized ---------------------------------------------------

def _cfg(user_ids: list[int], chat_ids: list[int] | None = None) -> TelegramConfig:
    return TelegramConfig(
        bot_token="x",
        allowed_user_ids=user_ids,
        allowed_chat_ids=chat_ids or [],
    )


def test_is_authorized_allows_listed_user() -> None:
    msg = InboundMessage(update_id=1, chat_id=10, user_id=42, text="hi")
    assert is_authorized(msg, _cfg([42])) is True


def test_is_authorized_blocks_unlisted_user() -> None:
    msg = InboundMessage(update_id=1, chat_id=10, user_id=999, text="hi")
    assert is_authorized(msg, _cfg([42])) is False


def test_is_authorized_with_chat_whitelist_blocks_other_chats() -> None:
    msg = InboundMessage(update_id=1, chat_id=20, user_id=42, text="hi")
    assert is_authorized(msg, _cfg([42], chat_ids=[10])) is False


def test_is_authorized_with_chat_whitelist_allows_listed_chat() -> None:
    msg = InboundMessage(update_id=1, chat_id=10, user_id=42, text="hi")
    assert is_authorized(msg, _cfg([42], chat_ids=[10])) is True


# --- chunk_message ---------------------------------------------------

def test_chunk_short_message_returned_as_single_chunk() -> None:
    assert chunk_message("hello", max_len=4096) == ["hello"]


def test_chunk_empty_message_returned_as_empty_list() -> None:
    assert chunk_message("", max_len=4096) == []


def test_chunk_long_message_splits_on_newlines() -> None:
    body = ("line\n" * 1000).rstrip("\n")
    chunks = chunk_message(body, max_len=100)
    assert all(len(c) <= 100 for c in chunks)
    assert "".join(c if c.endswith("\n") else c + "\n" for c in chunks).rstrip("\n") == body


def test_chunk_long_unbroken_text_hard_splits() -> None:
    body = "a" * 9000
    chunks = chunk_message(body, max_len=4096)
    assert all(len(c) <= 4096 for c in chunks)
    assert "".join(chunks) == body


def test_chunk_default_max_is_4096() -> None:
    body = "x" * 5000
    chunks = chunk_message(body)
    assert all(len(c) <= 4096 for c in chunks)


# --- markdown_to_telegram_html ---------------------------------------

def test_markdown_bold_italic_strike() -> None:
    assert markdown_to_telegram_html("**bold** *italic* _em_ ~~old~~ ***both***") == (
        "<b>bold</b> <i>italic</i> <i>em</i> <s>old</s> <b><i>both</i></b>"
    )


def test_markdown_preserves_snake_case_and_bullets() -> None:
    src = "- foo_bar_baz\n* item_one\n2 * 3 * 4"
    assert markdown_to_telegram_html(src) == "- foo_bar_baz\n* item_one\n2 * 3 * 4"


def test_markdown_escapes_html_and_protects_code() -> None:
    src = "Use `a < b && **x**` and <b>raw</b>"
    assert markdown_to_telegram_html(src) == (
        "Use <code>a &lt; b &amp;&amp; **x**</code> and &lt;b&gt;raw&lt;/b&gt;"
    )


def test_markdown_fenced_code_block() -> None:
    src = "```python\nif x < 1:\n    print('**hi**')\n```"
    assert markdown_to_telegram_html(src) == (
        '<pre><code class="language-python">if x &lt; 1:\n    print(\'**hi**\')</code></pre>'
    )


def test_markdown_links_http_and_file() -> None:
    src = "See [docs](https://example.com) and [.bashrc](file:///home/luis/.bashrc#L1)"
    assert markdown_to_telegram_html(src) == (
        'See <a href="https://example.com">docs</a> and <code>.bashrc</code>'
    )


def test_markdown_headings_and_blockquotes() -> None:
    src = "## Title\n> line 1\n> line 2"
    assert markdown_to_telegram_html(src) == (
        "<b>Title</b>\n<blockquote>line 1\nline 2</blockquote>"
    )


@pytest.mark.parametrize(
    ("src", "expected"),
    [
        (
            "[init](https://e.com/pkg/__init__.py)",
            '<a href="https://e.com/pkg/__init__.py">init</a>',
        ),
        ("[x](https://e.com/a/_draft_/b)", '<a href="https://e.com/a/_draft_/b">x</a>'),
        ("[**x**](https://e.com/~~a~~)", '<a href="https://e.com/~~a~~"><b>x</b></a>'),
        ("[__init__.py](file:///a/__init__.py)", "<code>__init__.py</code>"),
        ("[`a_b`](file:///a_b)", "<code>a_b</code>"),
        ("https://e.com/a/__init__.py ok", "https://e.com/a/__init__.py ok"),
        ("**https://e.com/x**, ok", "<b>https://e.com/x</b>, ok"),
        ("[https://e.com/_a_/](https://e.com/_a_/)", '<a href="https://e.com/_a_/">https://e.com/_a_/</a>'),
        ("[x](src/__init__.py)", "[x](src/__init__.py)"),
    ],
)
def test_markdown_leaves_urls_and_file_names_intact(src: str, expected: str) -> None:
    assert markdown_to_telegram_html(src) == expected


def test_markdown_keeps_fence_inside_inline_code() -> None:
    out = markdown_to_telegram_html("`see ```x=1``` now`")
    assert "x=1" in out
    assert "\x00" not in out
