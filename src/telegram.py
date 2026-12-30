"""Telegram glue: pure helpers + async HTTP client with media + webhook support."""
from __future__ import annotations

from dataclasses import dataclass
import html
import re
from typing import Any

from src.config import TelegramConfig


@dataclass(frozen=True)
class InboundMessage:
    update_id: int
    chat_id: int
    user_id: int
    text: str
    photo: list[dict[str, Any]] | None = None
    document: dict[str, Any] | None = None
    voice: dict[str, Any] | None = None
    audio: dict[str, Any] | None = None


@dataclass(frozen=True)
class CallbackQuery:
    update_id: int
    callback_query_id: str
    chat_id: int
    user_id: int
    message_id: int
    data: str


# Telegram inline keyboards are nested lists of dicts: list[list[Button]].
InlineKeyboard = list[list[dict[str, Any]]]


def parse_update(update: dict[str, Any]) -> InboundMessage | None:
    msg = update.get("message")
    if not isinstance(msg, dict):
        return None
    text = msg.get("text") or msg.get("caption") or ""
    photo = msg.get("photo")
    doc = msg.get("document")
    voice = msg.get("voice")
    audio = msg.get("audio")
    if not text and photo is None and doc is None and voice is None and audio is None:
        return None
    chat = msg.get("chat") or {}
    sender = msg.get("from") or {}
    cid = chat.get("id")
    uid = sender.get("id")
    uid_n = update.get("update_id")
    if not isinstance(cid, int) or not isinstance(uid, int) or not isinstance(uid_n, int):
        return None
    return InboundMessage(
        update_id=uid_n,
        chat_id=cid,
        user_id=uid,
        text=text,
        photo=list(photo) if isinstance(photo, list) else None,
        document=doc if isinstance(doc, dict) else None,
        voice=voice if isinstance(voice, dict) else None,
        audio=audio if isinstance(audio, dict) else None,
    )


def parse_callback_query(update: dict[str, Any]) -> CallbackQuery | None:
    cq = update.get("callback_query")
    if not isinstance(cq, dict):
        return None
    cq_id = cq.get("id")
    sender = cq.get("from") or {}
    user_id = sender.get("id")
    inner_msg = cq.get("message") or {}
    chat = inner_msg.get("chat") or {}
    chat_id = chat.get("id")
    message_id = inner_msg.get("message_id")
    data = cq.get("data")
    update_id = update.get("update_id")
    if (
        not isinstance(cq_id, str)
        or not isinstance(user_id, int)
        or not isinstance(chat_id, int)
        or not isinstance(message_id, int)
        or not isinstance(data, str)
        or not isinstance(update_id, int)
    ):
        return None
    return CallbackQuery(
        update_id=update_id,
        callback_query_id=cq_id,
        chat_id=chat_id,
        user_id=user_id,
        message_id=message_id,
        data=data,
    )


def is_authorized_user(user_id: int, cfg: TelegramConfig) -> bool:
    return user_id in cfg.allowed_user_ids


def is_authorized_chat(chat_id: int, cfg: TelegramConfig) -> bool:
    return not cfg.allowed_chat_ids or chat_id in cfg.allowed_chat_ids


def is_authorized(msg: InboundMessage, cfg: TelegramConfig) -> bool:
    if not is_authorized_user(msg.user_id, cfg):
        return False
    return is_authorized_chat(msg.chat_id, cfg)


def chunk_message(text: str, max_len: int = 4096) -> list[str]:
    if not text:
        return []
    if len(text) <= max_len:
        return [text]
    chunks: list[str] = []
    remaining = text
    while remaining:
        if len(remaining) <= max_len:
            chunks.append(remaining)
            break
        cut = remaining.rfind("\n", 0, max_len)
        if cut == -1:
            cut = max_len
        chunks.append(remaining[:cut])
        if cut < len(remaining) and remaining[cut:cut + 1] == "\n":
            remaining = remaining[cut + 1:]
        else:
            remaining = remaining[cut:]
    return chunks


_FENCED_CODE_RE = re.compile(r"```(?:([a-zA-Z0-9_+-]+)\n|\n)?(.*?)```", re.DOTALL)
_INLINE_CODE_RE = re.compile(r"`([^`\n]+)`")
_LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)\s]+)\)")
_BARE_URL_RE = re.compile(r"https?://[^\s\x00<*]*[^\s\x00<*_~]")
_HEADING_RE = re.compile(r"^#{1,6}\s+(.+?)\s*#*\s*$", re.MULTILINE)
_HR_RE = re.compile(r"^(?:[-*_]\s*){3,}$", re.MULTILINE)
_BOLD_ITALIC_RE = re.compile(r"\*\*\*(?=\S)(.+?)(?<=\S)\*\*\*")
_BOLD_STAR_RE = re.compile(r"\*\*(?=\S)(.+?)(?<=\S)\*\*")
_BOLD_UNDER_RE = re.compile(r"(?<!\w)__(?=\S)(.+?)(?<=\S)__(?!\w)")
_STRIKE_RE = re.compile(r"~~(?=\S)(.+?)(?<=\S)~~")
_ITALIC_STAR_RE = re.compile(r"(?<!\*)\*(?=\S)([^*\n]+?)(?<=\S)\*(?!\*)")
_ITALIC_UNDER_RE = re.compile(r"(?<!\w)_(?=\S)([^_\n]+?)(?<=\S)_(?!\w)")


def markdown_to_telegram_html(text: str) -> str:
    """Convert common Markdown to Telegram-supported HTML."""
    if not text:
        return ""

    placeholders: list[str] = []

    def _stash(rendered: str) -> str:
        idx = len(placeholders)
        placeholders.append(rendered)
        return f"\x00TGPH{idx}\x00"

    def _sub_fenced(m: re.Match[str]) -> str:
        lang = m.group(1) or ""
        body = m.group(2)
        if body.endswith("\n"):
            body = body[:-1]
        escaped = html.escape(body, quote=False)
        if lang:
            return _stash(f'<pre><code class="language-{lang}">{escaped}</code></pre>')
        return _stash(f"<pre>{escaped}</pre>")

    def _sub_inline_code(m: re.Match[str]) -> str:
        return _stash(f"<code>{html.escape(m.group(1), quote=False)}</code>")

    out = _FENCED_CODE_RE.sub(_sub_fenced, text)
    out = _INLINE_CODE_RE.sub(_sub_inline_code, out)
    out = html.escape(out, quote=False)

    def _sub_link(m: re.Match[str]) -> str:
        label, url = m.group(1), m.group(2)
        if url.startswith(("http://", "https://", "tg://")):
            safe_url = url.replace('"', "&quot;")
            # Stash the tag so the emphasis rules below cannot edit the URL.
            return _stash(f'<a href="{safe_url}">') + label + "</a>"
        if url.startswith("file://"):
            if "\x00" in label:  # already rendered as code
                return label
            return _stash(f"<code>{label}</code>")
        return f"[{label}]" + _stash(f"({url})")

    out = _LINK_RE.sub(_sub_link, out)
    out = _BARE_URL_RE.sub(lambda m: _stash(m.group(0)), out)
    out = _HEADING_RE.sub(r"<b>\1</b>", out)
    out = _HR_RE.sub("───", out)

    lines = out.split("\n")
    rendered_lines: list[str] = []
    quote_buf: list[str] = []
    for line in lines:
        qm = re.match(r"^&gt;\s?(.*)$", line)
        if qm:
            quote_buf.append(qm.group(1))
        else:
            if quote_buf:
                rendered_lines.append("<blockquote>" + "\n".join(quote_buf) + "</blockquote>")
                quote_buf.clear()
            rendered_lines.append(line)
    if quote_buf:
        rendered_lines.append("<blockquote>" + "\n".join(quote_buf) + "</blockquote>")
    out = "\n".join(rendered_lines)

    out = _BOLD_ITALIC_RE.sub(r"<b><i>\1</i></b>", out)
    out = _BOLD_STAR_RE.sub(r"<b>\1</b>", out)
    out = _BOLD_UNDER_RE.sub(r"<b>\1</b>", out)
    out = _STRIKE_RE.sub(r"<s>\1</s>", out)
    out = _ITALIC_STAR_RE.sub(r"<i>\1</i>", out)
    out = _ITALIC_UNDER_RE.sub(r"<i>\1</i>", out)

    # Newest first: a stashed item can contain an older placeholder.
    for idx in range(len(placeholders) - 1, -1, -1):
        out = out.replace(f"\x00TGPH{idx}\x00", placeholders[idx])

    return out


# Room for the fence lines that chunk_markdown adds around a split code block.
_FENCE_MARGIN = 96


def chunk_markdown(text: str, max_len: int = 4096) -> list[str]:
    """Like chunk_message, but a code block split across chunks stays fenced in each."""
    if len(text) <= max_len:
        return chunk_message(text, max_len)
    chunks: list[str] = []
    fence = ""  # opening line of the block still open, "" outside a block
    for chunk in chunk_message(text, max_len - _FENCE_MARGIN):
        prefix = f"{fence}\n" if fence else ""
        for line in chunk.split("\n"):
            if line.startswith("```") and line.count("```") % 2:
                lang = re.match(r"```([a-zA-Z0-9_+-]{0,40})", line)
                fence = "" if fence else f"```{lang.group(1) if lang else ''}"
        chunks.append(prefix + chunk + ("\n```" if fence else ""))
    return chunks


import httpx


class TelegramClient:
    """Thin async wrapper around the Telegram bot HTTP API."""

    def __init__(self, bot_token: str, *, base_url: str = "https://api.telegram.org") -> None:
        self._base = f"{base_url}/bot{bot_token}"
        self._bot_token = bot_token
        self._client: httpx.AsyncClient | None = None

    async def __aenter__(self) -> "TelegramClient":
        self._client = httpx.AsyncClient(timeout=httpx.Timeout(35.0))
        return self

    async def __aexit__(self, *exc: object) -> None:
        assert self._client is not None
        await self._client.aclose()
        self._client = None

    async def get_me(self) -> dict[str, Any]:
        assert self._client is not None
        r = await self._client.get(f"{self._base}/getMe")
        data = r.json()
        if not data.get("ok"):
            raise RuntimeError(f"telegram getMe failed: {data.get('description')}")
        return dict(data.get("result") or {})

    async def get_updates(self, offset: int, timeout: int = 30) -> list[dict[str, Any]]:
        assert self._client is not None
        r = await self._client.get(f"{self._base}/getUpdates", params={
            "offset": offset,
            "timeout": timeout,
            "allowed_updates": '["message","callback_query"]',
        })
        data = r.json()
        if not data.get("ok"):
            raise RuntimeError(f"telegram getUpdates failed: {data.get('description')}")
        return list(data.get("result") or [])

    async def send_message(
        self,
        chat_id: int,
        text: str,
        *,
        keyboard: InlineKeyboard | None = None,
        markdown: bool = False,
    ) -> int | None:
        """Send text, split to Telegram's limit. markdown=True renders it as HTML."""
        assert self._client is not None
        first_message_id: int | None = None
        chunks = chunk_markdown(text) if markdown else chunk_message(text)
        for i, chunk in enumerate(chunks):
            payload: dict[str, Any] = {"chat_id": chat_id, "text": chunk}
            if markdown:
                # Telegram applies its length limit after parsing, so tags are free.
                payload["text"] = markdown_to_telegram_html(chunk)
                payload["parse_mode"] = "HTML"
            if i == 0 and keyboard is not None:
                payload["reply_markup"] = {"inline_keyboard": keyboard}
            r = await self._client.post(f"{self._base}/sendMessage", json=payload)
            data = r.json()
            # 400 covers every way Telegram can reject the formatting. Rate limits
            # (429) and blocked bots (403) would fail again, so they are not retried.
            if not data.get("ok") and markdown and r.status_code == 400:
                fallback = {k: v for k, v in payload.items() if k != "parse_mode"}
                fallback["text"] = chunk
                r = await self._client.post(f"{self._base}/sendMessage", json=fallback)
                data = r.json()
            if not data.get("ok"):
                raise RuntimeError(f"sendMessage failed: {data.get('description')}")
            if i == 0:
                result = data.get("result") or {}
                mid = result.get("message_id")
                if isinstance(mid, int):
                    first_message_id = mid
        return first_message_id

    async def edit_message_text(
        self,
        chat_id: int,
        message_id: int,
        text: str,
        *,
        keyboard: InlineKeyboard | None = None,
    ) -> None:
        assert self._client is not None
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "message_id": message_id,
            "text": text,
        }
        if keyboard is not None:
            payload["reply_markup"] = {"inline_keyboard": keyboard}
        else:
            payload["reply_markup"] = {"inline_keyboard": []}
        r = await self._client.post(f"{self._base}/editMessageText", json=payload)
        data = r.json()
        if not data.get("ok"):
            desc = str(data.get("description", "")).lower()
            if "not modified" in desc:
                return
            raise RuntimeError(f"editMessageText failed: {data.get('description')}")

    async def answer_callback_query(
        self,
        callback_query_id: str,
        *,
        text: str = "",
    ) -> None:
        assert self._client is not None
        payload: dict[str, Any] = {"callback_query_id": callback_query_id}
        if text:
            payload["text"] = text
        r = await self._client.post(f"{self._base}/answerCallbackQuery", json=payload)
        data = r.json()
        if not data.get("ok"):
            return

    async def send_chat_action(self, chat_id: int, action: str = "typing") -> None:
        assert self._client is not None
        r = await self._client.post(
            f"{self._base}/sendChatAction",
            json={"chat_id": chat_id, "action": action},
        )
        data = r.json()
        if not data.get("ok"):
            raise RuntimeError(f"sendChatAction failed: {data.get('description')}")

    async def get_file(self, file_id: str) -> bytes:
        assert self._client is not None
        r = await self._client.get(f"{self._base}/getFile", params={"file_id": file_id})
        data = r.json()
        if not data.get("ok"):
            raise RuntimeError(f"getFile failed: {data.get('description')}")
        file_path = data["result"]["file_path"]
        r2 = await self._client.get(
            f"https://api.telegram.org/file/bot{self._bot_token}/{file_path}")
        return r2.content

    async def set_webhook(self, url: str, secret_token: str = "") -> dict[str, Any]:
        assert self._client is not None
        params: dict[str, Any] = {"url": url}
        if secret_token:
            params["secret_token"] = secret_token
        r = await self._client.get(f"{self._base}/setWebhook", params=params)
        return r.json()

    async def delete_webhook(self) -> dict[str, Any]:
        assert self._client is not None
        r = await self._client.get(f"{self._base}/deleteWebhook")
        return r.json()
