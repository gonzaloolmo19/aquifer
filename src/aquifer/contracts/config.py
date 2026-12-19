"""Settings of the notifier: Telegram access and the schedule (``config.toml``).

The file lives in the data folder next to the plan and is optional: without it
the bot cannot start (it needs a chat), but ``aquifer notify --stdout`` works
with the defaults. The Telegram token is never stored here, only the name of the
environment variable that holds it.

Example::

    timezone = "Europe/Madrid"          # optional; default: the system's

    [telegram]
    chat_ids = [123456789]              # only these chats are answered
    language = "es"                     # "en" (default) or "es"
    # token_env = "AQUIFER_TELEGRAM_TOKEN"

    [[jobs]]                            # optional; these two are the defaults
    task = "recommend"                  # the contribution reminder, with its orders
    every = "month"                     # "day", "week" or "month"
    on = 1                              # day of month 1–28, or "mon".."sun"; default:
    at = "09:00"                        #   the plan's day_of_month, or Monday

    [[jobs]]
    task = "check"                      # speaks only if something needs attention
    every = "week"
    on = "mon"
    at = "09:00"
"""

from __future__ import annotations

import datetime as dt
from typing import Annotated, Final, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, field_validator, model_validator

from aquifer.contracts.common import Contract

__all__ = ["DEFAULT_JOBS", "WEEKDAYS", "Config", "Job", "Language", "TelegramConfig"]

Language = Literal["en", "es"]
Weekday = Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
WEEKDAYS: Final[tuple[Weekday, ...]] = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


class Job(Contract):
    """One scheduled task.

    Attributes:
        task: ``"recommend"`` sends the contribution orders; ``"check"`` refreshes
            prices and writes only when something needs attention.
        every: ``"day"``, ``"week"`` or ``"month"``.
        on: Day of the month (1–28) for a monthly job, weekday for a weekly one,
            nothing for a daily one. ``None`` means the plan's ``day_of_month`` (or
            1) for a monthly job, and Monday for a weekly one.
        at: Local time, ``"HH:MM"``.
    """

    task: Literal["recommend", "check"]
    every: Literal["day", "week", "month"]
    on: Annotated[int, Field(ge=1, le=28)] | Weekday | None = None
    at: str = "09:00"

    @field_validator("at")
    @classmethod
    def _time(cls, value: str) -> str:
        try:
            dt.time.fromisoformat(value)
        except ValueError:
            raise ValueError(f"expected a time as HH:MM; got {value!r}") from None
        return value

    @model_validator(mode="after")
    def _on_matches_every(self) -> Job:
        if self.every == "month" and isinstance(self.on, str):
            raise ValueError("a monthly job runs on a day of the month (1–28)")
        if self.every == "week" and isinstance(self.on, int):
            raise ValueError('a weekly job runs on a weekday ("mon".."sun")')
        if self.every == "day" and self.on is not None:
            raise ValueError("a daily job takes no 'on'")
        return self

    @property
    def time(self) -> dt.time:
        return dt.time.fromisoformat(self.at)

    @property
    def key(self) -> str:
        """Stable identifier, to remember when the job last ran."""
        return f"{self.task}/{self.every}/{self.on if self.on is not None else '-'}/{self.at}"


#: Used when the configuration lists no jobs.
DEFAULT_JOBS: Final = (
    Job(task="recommend", every="month"),
    Job(task="check", every="week", on="mon"),
)


class TelegramConfig(Contract):
    """Telegram access.

    Attributes:
        token_env: Environment variable that holds the bot token.
        chat_ids: Chats the bot answers and writes to; all others are ignored.
        language: Language of the bot's messages.
    """

    token_env: str = Field(default="AQUIFER_TELEGRAM_TOKEN", min_length=1)
    chat_ids: tuple[int, ...] = ()
    language: Language = "en"


class Config(Contract):
    """The whole notifier configuration.

    Attributes:
        timezone: IANA name such as ``"Europe/Madrid"``; ``None`` uses the system's.
        telegram: Telegram access.
        jobs: The schedule; ``None`` means :data:`DEFAULT_JOBS`, ``[]`` means none.
    """

    timezone: str | None = None
    telegram: TelegramConfig = Field(default_factory=TelegramConfig)
    jobs: tuple[Job, ...] | None = None

    @field_validator("timezone")
    @classmethod
    def _zone(cls, value: str | None) -> str | None:
        if value is not None:
            try:
                ZoneInfo(value)
            except (ZoneInfoNotFoundError, ValueError):
                raise ValueError(f"unknown time zone {value!r}") from None
        return value

    @property
    def schedule(self) -> tuple[Job, ...]:
        return DEFAULT_JOBS if self.jobs is None else self.jobs

    def zone(self) -> dt.tzinfo | None:
        """The configured time zone, or ``None`` for the system's local time."""
        return ZoneInfo(self.timezone) if self.timezone is not None else None

    def now(self) -> dt.datetime:
        """The current time in the configured zone (naive local time if none is set)."""
        zone = self.zone()
        return dt.datetime.now(zone) if zone is not None else dt.datetime.now()
