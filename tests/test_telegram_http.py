"""Tests for the async TelegramClient HTTP wrapper."""
from __future__ import annotations

import json

import pytest
from pytest_httpx import HTTPXMock

from src.telegram import TelegramClient


pytestmark = pytest.mark.asyncio


async def test_get_updates_long_polls_with_offset_and_timeout(
    httpx_mock: HTTPXMock,
) -> None:
    httpx_mock.add_response(
        url="https://api.telegram.org/botTOKEN/getUpdates?offset=42&timeout=30&allowed_updates=%5B%22message%22%2C%22callback_query%22%5D",
        method="GET",
        json={"ok": True, "result": [{"update_id": 50}]},
    )
    async with TelegramClient("TOKEN") as tg:
        updates = await tg.get_updates(offset=42, timeout=30)
    assert updates == [{"update_id": 50}]


async def test_get_updates_raises_on_telegram_error(httpx_mock: HTTPXMock) -> None:
    httpx_mock.add_response(
        url="https://api.telegram.org/botTOKEN/getUpdates?offset=1&timeout=30&allowed_updates=%5B%22message%22%2C%22callback_query%22%5D",
        method="GET",
        json={"ok": False, "description": "Unauthorized"},
        status_code=401,
    )
    async with TelegramClient("TOKEN") as tg:
        with pytest.raises(RuntimeError, match="Unauthorized"):
            await tg.get_updates(offset=1)


async def test_send_message_splits_long_text(httpx_mock: HTTPXMock) -> None:
    body = "x" * 9000
    for _ in range(3):
        httpx_mock.add_response(
            url="https://api.telegram.org/botTOKEN/sendMessage",
            method="POST",
            json={"ok": True, "result": {}},
        )
    async with TelegramClient("TOKEN") as tg:
        await tg.send_message(chat_id=10, text=body)
    requests = httpx_mock.get_requests()
    assert len(requests) == 3
    for r in requests:
        assert r.method == "POST"
        assert r.url.path == "/botTOKEN/sendMessage"


async def test_send_message_skips_empty_text(httpx_mock: HTTPXMock) -> None:
    async with TelegramClient("TOKEN") as tg:
        await tg.send_message(chat_id=10, text="")
    assert httpx_mock.get_requests() == []


async def test_send_chat_action_posts_typing(httpx_mock: HTTPXMock) -> None:
    httpx_mock.add_response(
        url="https://api.telegram.org/botTOKEN/sendChatAction",
        method="POST",
        json={"ok": True, "result": True},
    )
    async with TelegramClient("TOKEN") as tg:
        await tg.send_chat_action(chat_id=10, action="typing")
    req = httpx_mock.get_requests()[0]
    assert req.method == "POST"
    body = req.read().decode()
    assert "typing" in body
    assert "10" in body


async def test_send_message_formats_markdown_as_html(httpx_mock: HTTPXMock) -> None:
    httpx_mock.add_response(
        url="https://api.telegram.org/botTOKEN/sendMessage",
        method="POST",
        json={"ok": True, "result": {"message_id": 7}},
    )
    async with TelegramClient("TOKEN") as tg:
        mid = await tg.send_message(chat_id=10, text="Hola **Luis** con `git`", markdown=True)
    assert mid == 7
    payload = httpx_mock.get_requests()[0].read().decode()
    assert '"parse_mode":"HTML"' in payload or '"parse_mode": "HTML"' in payload
    assert "<b>Luis</b>" in payload
    assert "<code>git</code>" in payload


async def test_send_message_falls_back_to_plain_text_on_html_error(
    httpx_mock: HTTPXMock,
) -> None:
    httpx_mock.add_response(
        url="https://api.telegram.org/botTOKEN/sendMessage",
        method="POST",
        json={"ok": False, "description": "Bad Request: can't parse entities"},
        status_code=400,
    )
    httpx_mock.add_response(
        url="https://api.telegram.org/botTOKEN/sendMessage",
        method="POST",
        json={"ok": True, "result": {"message_id": 8}},
    )
    async with TelegramClient("TOKEN") as tg:
        mid = await tg.send_message(chat_id=10, text="Hello **world**", markdown=True)
    assert mid == 8
    reqs = httpx_mock.get_requests()
    assert len(reqs) == 2
    assert "parse_mode" not in reqs[1].read().decode()
    assert "Hello **world**" in reqs[1].read().decode()


_SEND_URL = "https://api.telegram.org/botTOKEN/sendMessage"


async def test_send_message_is_plain_text_by_default(httpx_mock: HTTPXMock) -> None:
    httpx_mock.add_response(url=_SEND_URL, json={"ok": True, "result": {"message_id": 1}})
    async with TelegramClient("TOKEN") as tg:
        await tg.send_message(chat_id=10, text="_draft_.pdf saved")
    payload = json.loads(httpx_mock.get_requests()[0].read())
    assert payload == {"chat_id": 10, "text": "_draft_.pdf saved"}


async def test_edit_message_is_plain_text(httpx_mock: HTTPXMock) -> None:
    httpx_mock.add_response(
        url="https://api.telegram.org/botTOKEN/editMessageText", json={"ok": True, "result": {}}
    )
    async with TelegramClient("TOKEN") as tg:
        await tg.edit_message_text(chat_id=10, message_id=1, text="Workdir: /a/_b_/c")
    payload = json.loads(httpx_mock.get_requests()[0].read())
    assert payload["text"] == "Workdir: /a/_b_/c"
    assert "parse_mode" not in payload


@pytest.mark.parametrize(
    ("status", "description"),
    [(429, "Too Many Requests: retry after 5"), (403, "Forbidden: bot was blocked by the user")],
)
async def test_send_message_does_not_retry_when_formatting_is_not_the_cause(
    httpx_mock: HTTPXMock, status: int, description: str
) -> None:
    httpx_mock.add_response(
        url=_SEND_URL, status_code=status, json={"ok": False, "description": description},
        is_reusable=True,
    )
    async with TelegramClient("TOKEN") as tg:
        with pytest.raises(RuntimeError, match=description[:9]):
            await tg.send_message(chat_id=10, text="**hi**", markdown=True)
    assert len(httpx_mock.get_requests()) == 1


async def test_send_message_keeps_formatting_when_only_tags_exceed_limit(
    httpx_mock: HTTPXMock,
) -> None:
    httpx_mock.add_response(url=_SEND_URL, json={"ok": True, "result": {"message_id": 1}})
    async with TelegramClient("TOKEN") as tg:
        await tg.send_message(chat_id=10, text=("**b** <x> " * 390).strip(), markdown=True)
    payload = json.loads(httpx_mock.get_requests()[0].read())
    assert len(payload["text"]) > 4096
    assert payload["parse_mode"] == "HTML"


async def test_send_message_keeps_long_code_block_as_code(httpx_mock: HTTPXMock) -> None:
    httpx_mock.add_response(
        url=_SEND_URL, json={"ok": True, "result": {"message_id": 1}}, is_reusable=True
    )
    text = "intro\n```python\n" + "import __init__  # **k**\n" * 300 + "```\ntail **b**"
    async with TelegramClient("TOKEN") as tg:
        await tg.send_message(chat_id=10, text=text, markdown=True)
    sent = [json.loads(r.read())["text"] for r in httpx_mock.get_requests()]
    assert len(sent) == 2
    assert all(t.count('<pre><code class="language-python">') == 1 for t in sent)
    assert "".join(sent).count("import __init__  # **k**") == 300
    assert sent[-1].endswith("tail <b>b</b>")
    assert not any("```" in t for t in sent)
