"""When each scheduled job is due. Pure functions over an explicit clock.

A job has *slots*: the moments it should run (09:00 every Monday, ...). The
caller keeps, per job, the last slot that was handled. A job is due when its
latest slot at or before *now* is newer than that.

* **Catch-up.** If the machine was off at a slot, the job runs at the next
  check. Only the latest missed slot runs: a bot that was off for three weeks
  sends one weekly check, not three.
* **First start.** A job never seen before is due only if its latest slot is
  today. Otherwise installing the bot on the 19th would send that month's
  reminder at once.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable, Mapping
from typing import Final

from aquifer.contracts.config import WEEKDAYS, Job

__all__ = ["due_jobs", "last_slot"]

#: Day of the month used by a monthly job without one, when the plan has none.
DEFAULT_DAY: Final = 1


def last_slot(job: Job, now: dt.datetime, plan_day: int | None = None) -> dt.datetime:
    """The latest moment at or before ``now`` when ``job`` should run (same tzinfo as ``now``)."""
    at = job.time
    today = now.date()

    def at_day(day: dt.date) -> dt.datetime:
        return dt.datetime.combine(day, at, tzinfo=now.tzinfo)

    if job.every == "day":
        slot = at_day(today)
        return slot if slot <= now else at_day(today - dt.timedelta(days=1))
    if job.every == "week":
        weekday = WEEKDAYS.index(job.on) if isinstance(job.on, str) else 0
        back = (today.weekday() - weekday) % 7
        slot = at_day(today - dt.timedelta(days=back))
        return slot if slot <= now else slot - dt.timedelta(days=7)
    day = job.on if isinstance(job.on, int) else (plan_day or DEFAULT_DAY)
    slot = at_day(today.replace(day=day))
    if slot <= now:
        return slot
    previous = today.replace(day=1) - dt.timedelta(days=1)
    return at_day(previous.replace(day=day))


def due_jobs(
    jobs: Iterable[Job],
    done: Mapping[str, str],
    now: dt.datetime,
    plan_day: int | None = None,
) -> list[tuple[Job, dt.datetime]]:
    """Jobs to run now, each with the slot it covers.

    Args:
        jobs: The schedule.
        done: Per :attr:`Job.key`, the ISO text of the last slot handled.
        now: The current time, with the zone the schedule is read in.
        plan_day: The plan's contribution day, for monthly jobs without one.
    """
    out: list[tuple[Job, dt.datetime]] = []
    for job in jobs:
        slot = last_slot(job, now, plan_day)
        seen = done.get(job.key)
        if seen is None:
            if slot.date() == now.date():
                out.append((job, slot))
        else:
            last = dt.datetime.fromisoformat(seen)
            if (last.tzinfo is None) != (slot.tzinfo is None):  # the time zone setting changed
                last = last.replace(tzinfo=slot.tzinfo)
            if last < slot:
                out.append((job, slot))
    return out
