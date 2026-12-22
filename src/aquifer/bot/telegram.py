"""A minimal client of the Telegram Bot API (https://core.telegram.org/bots/api).

Standard library only. The transport is injectable, so tests use a fake
Telegram and the bot logic never touches the network itself.

The token is part of every URL; it is never logged or shown in an error.
"""

from __future__ import annotations

import http.client
import json
import urllib.error
import urllib.request
from collections.abc import Callable, Sequence
from typing import Any, Final

__all__ = ["API", "Button", "Post", "Telegram", "TelegramError", "http_post"]

API: Final = "https://api.telegram.org"

#: Sends ``payload`` as JSON to ``url`` and returns the decoded answer; may raise OSError
#: or HTTPException.
Post = Callable[[str, dict[str, Any], float], dict[str, Any]]

#: An inline button: its label and the data sent back when it is pressed (≤ 64 bytes).
Button = tuple[str, str]

#: Telegram refuses longer messages.
MAX_TEXT: Final = 4096


class TelegramError(RuntimeError):
    """Telegram answered with an error, or could not be reached.

    ``retry`` is true when trying again later may work: no connection, a server
    error, or too many requests. It is false for a refusal such as a bad request
    or a chat that blocked the bot.
    """

    def __init__(self, message: str, retry: bool = True) -> None:
        super().__init__(message)
        self.retry = retry


def http_post(url: str, payload: dict[str, Any], timeout: float) -> dict[str, Any]:
    """POST JSON with urllib; Telegram's error answers are returned, not raised."""
    request = urllib.request.Request(
        url, data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
            body = response.read()
    except urllib.error.HTTPError as err:
        body = err.read()
    data = json.loads(body)
    if not isinstance(data, dict):
        raise TelegramError("unexpected answer from Telegram")
    return data


class Telegram:
    """The few API methods the bot needs."""

    def __init__(self, token: str, post: Post = http_post) -> None:
        self._token = token
        self._post = post

    def call(self, method: str, params: dict[str, Any], wait: float = 30.0) -> Any:
        """Call ``method`` with ``params``; wait up to ``wait`` seconds; return its ``result``.

        Raises:
            TelegramError: Network failure or an error answer (the token is hidden).
        """
        url = f"{API}/bot{self._token}/{method}"
        payload = {k: v for k, v in params.items() if v is not None}
        try:
            answer = self._post(url, payload, wait)
        except (OSError, ValueError, http.client.HTTPException) as err:
            raise TelegramError(f"{method}: {self._hide(str(err))}") from None
        if not answer.get("ok"):
            code = answer.get("error_code")
            retry = not isinstance(code, int) or code == 429 or code >= 500
            raise TelegramError(
                f"{method}: {self._hide(str(answer.get('description', answer)))}", retry=retry
            )
        return answer.get("result")

    def _hide(self, text: str) -> str:
        return text.replace(self._token, "<token>") if self._token else text

    def get_updates(self, offset: int | None, timeout: int) -> list[dict[str, Any]]:
        """Long polling: wait up to ``timeout`` seconds for new updates."""
        result = self.call("getUpdates", {"offset": offset, "timeout": timeout,
                                          "allowed_updates": ["message", "callback_query"]},
                           wait=timeout + 10.0)
        return list(result or [])

    def send(self, chat_id: int, text: str, buttons: Sequence[Button] = ()) -> int:
        """Send a message, with optional inline buttons; return its id."""
        result = self.call("sendMessage", {"chat_id": chat_id, "text": text[:MAX_TEXT],
                                           "reply_markup": _keyboard(buttons)})
        return int(result["message_id"])

    def edit(self, chat_id: int, message_id: int, text: str) -> None:
        """Replace a message's text and remove its buttons."""
        self.call("editMessageText",
                  {"chat_id": chat_id, "message_id": message_id, "text": text[:MAX_TEXT]})

    def answer(self, callback_id: str, text: str | None = None) -> None:
        """Acknowledge a button press (stops the client's spinner)."""
        self.call("answerCallbackQuery", {"callback_query_id": callback_id, "text": text})

    def set_commands(self, commands: Sequence[tuple[str, str]]) -> None:
        """The command list shown by the client's menu."""
        self.call("setMyCommands",
                  {"commands": [{"command": c, "description": d} for c, d in commands]})


def _keyboard(buttons: Sequence[Button]) -> dict[str, Any] | None:
    """Up to two buttons side by side; more, one per row so the labels fit."""
    if not buttons:
        return None
    keys = [{"text": label, "callback_data": data} for label, data in buttons]
    return {"inline_keyboard": [keys] if len(keys) <= 2 else [[k] for k in keys]}
