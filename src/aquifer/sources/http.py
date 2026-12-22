"""The only network code: a GET with a timeout, a polite pause and a few retries.

Sources receive a :data:`Getter` instead of calling this directly, so that the
parsers and the update logic are tested offline with canned responses.
"""

from __future__ import annotations

import http.client
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Final

__all__ = ["Getter", "SourceError", "http_get"]

#: URL → response body. Raises :class:`SourceError` on failure.
Getter = Callable[[str], bytes]

#: Generic browser-like agent: the sites refuse unknown clients. No personal data.
USER_AGENT: Final = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0 Safari/537.36"
)
TIMEOUT: Final = 20.0
#: Waits before each retry of a 429 (too many requests) or 5xx answer, in seconds.
RETRY_WAITS: Final = (2.0, 6.0)


class SourceError(Exception):
    """A price could not be obtained: network failure, or a page that cannot be read."""


def http_get(url: str) -> bytes:
    """GET ``url`` and return the body, retrying briefly on 429 and 5xx answers."""
    request = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, "Accept-Language": "en"}
    )
    for attempt in range(len(RETRY_WAITS) + 1):
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
                body: bytes = response.read()
                return body
        except urllib.error.HTTPError as err:
            if (err.code == 429 or err.code >= 500) and attempt < len(RETRY_WAITS):
                time.sleep(RETRY_WAITS[attempt])
                continue
            raise SourceError(f"HTTP {err.code} from {url}") from None
        except (http.client.HTTPException, OSError) as err:  # URLError, timeouts, cut answers
            if attempt < len(RETRY_WAITS):
                time.sleep(RETRY_WAITS[attempt])
                continue
            raise SourceError(f"cannot reach {url}: {err}") from None
    raise SourceError(f"no answer from {url}")  # pragma: no cover - loop always returns
