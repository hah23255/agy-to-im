"""Unit tests for src.commands — bridge command handlers."""
from __future__ import annotations

import json
import sqlite3

import pytest

from src.commands import handle_callback, handle_text_command, render_status
from src.config import AgyConfig, Config, TelegramConfig
from src.state import ChatState
from src.telegram import CallbackQuery


def _cfg(model: str = "", mode: str = "code") -> Config:
    return Config(
        telegram=TelegramConfig(bot_token="t", allowed_user_ids=[42]),
        agy=AgyConfig(default_workdir="/tmp", model=model, mode=mode),
    )


def _state() -> ChatState:
    return ChatState(chat_dir="/tmp/chat")


class _FakeMsg:
    def __init__(self, text: str, chat_id: int = 42, user_id: int = 42) -> None:
        self.text = text
        self.chat_id = chat_id
        self.user_id = user_id


async def test_start_command() -> None:
    reply = await handle_text_command(_FakeMsg("/start"), _state(), _cfg())
    assert reply is not None
    assert "Welcome" in reply.text


async def test_help_command() -> None:
    reply = await handle_text_command(_FakeMsg("/help"), _state(), _cfg())
    assert reply is not None
    assert "Commands" in reply.text


async def test_info_shows_default_model() -> None:
    reply = await handle_text_command(_FakeMsg("/info"), _state(), _cfg(model="gemini-2.5-pro"))
    assert reply is not None
    assert "gemini-2.5-pro" in reply.text


async def test_info_no_session() -> None:
    reply = await handle_text_command(_FakeMsg("/info"), _state(), _cfg())
    assert reply is not None
    assert "fresh" in reply.text.lower()


async def test_thinking_not_available() -> None:
    reply = await handle_text_command(_FakeMsg("/thinking on"), _state(), _cfg())
    assert reply is not None
    assert "not available" in reply.text.lower()


async def test_model_picker() -> None:
    reply = await handle_text_command(_FakeMsg("/model"), _state(), _cfg(model="gemini-2.5-pro"))
    assert reply is not None
    assert reply.keyboard is not None


async def test_model_set() -> None:
    cs = _state()
    reply = await handle_text_command(_FakeMsg("/model gemini-2.5-pro"), cs, _cfg())
    assert reply is not None
    assert cs.model == "gemini-2.5-pro"


async def test_reset_clears_session() -> None:
    cs = _state()
    cs.has_session = True
    reply = await handle_text_command(_FakeMsg("/reset"), cs, _cfg())
    assert reply is not None
    assert cs.has_session is False


async def test_unknown_returns_none() -> None:
    reply = await handle_text_command(_FakeMsg("hello world"), _state(), _cfg())
    assert reply is None


async def test_callback_nav_settings() -> None:
    cq = CallbackQuery(update_id=1, callback_query_id="q", chat_id=42, user_id=42, message_id=1, data="nav:settings")
    reply = handle_callback(cq, _state(), _cfg())
    assert reply.keyboard is not None


async def test_callback_model_choice() -> None:
    cs = _state()
    cq = CallbackQuery(update_id=1, callback_query_id="q", chat_id=42, user_id=42, message_id=1, data="m:gemini-2.5-pro")
    reply = handle_callback(cq, cs, _cfg())
    assert cs.model == "gemini-2.5-pro"
    assert "gemini-2.5-pro" in reply.toast


async def test_callback_reset() -> None:
    cs = _state()
    cs.has_session = True
    cq = CallbackQuery(update_id=1, callback_query_id="q", chat_id=42, user_id=42, message_id=1, data="R")
    reply = handle_callback(cq, cs, _cfg())
    assert cs.has_session is False
    assert "reset" in reply.toast.lower()


async def test_callback_mode_choice() -> None:
    cs = _state()
    cq = CallbackQuery(update_id=1, callback_query_id="q", chat_id=42, user_id=42, message_id=1, data="M:plan")
    reply = handle_callback(cq, cs, _cfg())
    assert cs.mode == "plan"
    assert "plan" in reply.toast.lower()


def test_read_context_usage_from_db_and_transcript(tmp_path) -> None:
    from src.commands import _read_context_usage

    db = tmp_path / "conversation_summaries.db"
    con = sqlite3.connect(db)
    con.execute(
        "CREATE TABLE conversation_summaries "
        "(conversation_id TEXT, workspace_uris TEXT, last_modified_time TEXT)"
    )
    con.execute(
        "INSERT INTO conversation_summaries VALUES (?, ?, ?)",
        ("conv-1", '["file:///tmp/chat-42"]', "2026-12-19 08:00:00"),
    )
    con.commit()
    con.close()

    logs = tmp_path / "brain" / "conv-1" / ".system_generated" / "logs"
    logs.mkdir(parents=True)
    (logs / "transcript.jsonl").write_text(
        json.dumps({"model": "gemini-4-neon-medium", "input_tokens": 2000, "cache_read_tokens": 75000, "output_tokens": 500})
        + "\n"
    )

    assert _read_context_usage("/tmp/chat-42", agy_data_dir=tmp_path) == (77500, 1_000_000)
    assert _read_context_usage("/tmp/other", agy_data_dir=tmp_path) is None


# --- /status with unreadable agy usage data ----------------------------

def _write_transcript(home, chat_dir: str, lines: list[str], conv_id: object = "conv-1") -> None:
    """Create the agy database and transcript that /status reads under home."""
    base = home / ".gemini" / "antigravity-cli"
    logs = base / "brain" / str(conv_id) / ".system_generated" / "logs"
    logs.mkdir(parents=True)
    (logs / "transcript.jsonl").write_text("\n".join(lines) + "\n")
    con = sqlite3.connect(base / "conversation_summaries.db")
    con.execute(
        "CREATE TABLE conversation_summaries "
        "(conversation_id, workspace_uris TEXT, last_modified_time TEXT)"
    )
    con.execute(
        "INSERT INTO conversation_summaries VALUES (?, ?, ?)",
        (conv_id, json.dumps([f"file://{chat_dir}"]), "2026-12-19 08:00:00"),
    )
    con.commit()
    con.close()


_GOOD_LINE = json.dumps({"model": "gemini-x", "input_tokens": 2000, "cache_read_tokens": 75000, "output_tokens": 500})


@pytest.mark.parametrize(
    "line",
    [
        '{"input_tokens": "n/a"}',
        '{"input_tokens": {"n": 1}}',
        '{"input_tokens": Infinity}',
        '{"input_tokens": ' + "9" * 5000 + "}",
        '{"input_tokens": ' + "[" * 200_000 + "}",
    ],
    ids=["text", "object", "infinity", "huge-number", "deep-nesting"],
)
def test_status_shows_na_for_unreadable_usage(tmp_path, monkeypatch, line) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    _write_transcript(tmp_path, "/tmp/chat", [line])
    cs = _state()
    cs.has_session = True
    assert "Context:  n/a" in render_status(cs, _cfg())


def test_status_shows_na_for_null_conversation_id(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    _write_transcript(tmp_path, "/tmp/chat", [_GOOD_LINE], conv_id=None)
    cs = _state()
    cs.has_session = True
    assert "Context:  n/a" in render_status(cs, _cfg())


@pytest.mark.parametrize("line", ['["input_tokens"]', '"input_tokens"'], ids=["list", "string"])
def test_status_skips_lines_that_are_not_objects(tmp_path, monkeypatch, line) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    _write_transcript(tmp_path, "/tmp/chat", [_GOOD_LINE, line])
    cs = _state()
    cs.has_session = True
    assert "Context:  77.5k / 1M (7.8%)" in render_status(cs, _cfg())
