"""Schedule and publish optional application announcements.

SQLite records are shared by browser viewers. An optional app-owned player can
also deliver messages on the host, independently of any open UI.
"""

import asyncio
import logging
import sqlite3
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from pydantic import BaseModel

from pwaf_foundation.database import Database, Migration, utc_timestamp

logger = logging.getLogger(__name__)

_GRACE = timedelta(minutes=5)
_POLL_SECONDS = 15
_HISTORY_LIMIT = 50

ANNOUNCEMENT_MIGRATIONS = (
    Migration(1, (
        """CREATE TABLE foundation_announcement (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            message TEXT NOT NULL, language TEXT, created_at TEXT NOT NULL
        )""",
        """CREATE TABLE foundation_announcement_schedule (
            rule_key TEXT PRIMARY KEY, local_date TEXT NOT NULL
        )""",
    )),
)


def _wall_time(value: time) -> None:
    if value.tzinfo is not None:
        raise ValueError("Announcement times must be local wall times without a timezone")


def _validate_message(message: str, language: str | None) -> None:
    if not message.strip() or len(message) > 2000:
        raise ValueError("Announcement messages must contain 1 to 2000 characters")
    if language is not None and (not language.strip() or len(language) > 64):
        raise ValueError("Announcement language must contain 1 to 64 characters")


@dataclass(frozen=True)
class TimeWindow:
    """Local interval with an inclusive start and exclusive end, possibly overnight."""

    start: time
    end: time

    def __post_init__(self) -> None:
        _wall_time(self.start)
        _wall_time(self.end)
        if self.start == self.end:
            raise ValueError("Announcement window start and end must differ")

    def contains(self, local_time: time) -> bool:
        """Check a local wall time, including windows that span midnight."""
        if self.start < self.end:
            return self.start <= local_time < self.end
        return local_time >= self.start or local_time < self.end


@dataclass(frozen=True)
class DailyAnnouncement:
    """App-owned message and stable key for a once-per-day local schedule."""

    key: str
    at: time
    message: str
    language: str | None = None

    def __post_init__(self) -> None:
        if not self.key.strip() or len(self.key) > 128:
            raise ValueError("Announcement rule keys must contain 1 to 128 characters")
        _wall_time(self.at)
        _validate_message(self.message, self.language)


class Announcement(BaseModel):
    """A message published to every authorized viewer of this application."""

    id: int
    message: str
    language: str | None
    created_at: datetime


@dataclass(frozen=True)
class AnnounceConfig:
    """Explicit IANA timezone, daily rules, and optional async host playback."""

    timezone: str
    daily: tuple[DailyAnnouncement, ...] = ()
    host_player: Callable[[Announcement], Awaitable[None]] | None = None
    zone: ZoneInfo = field(init=False, repr=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "zone", ZoneInfo(self.timezone))
        if len({rule.key for rule in self.daily}) != len(self.daily):
            raise ValueError("Daily announcement rule keys must be unique")


class Announcer:
    """Publish events, evaluate daily rules, and read persisted announcements."""

    def __init__(self, database: Database, config: AnnounceConfig) -> None:
        self.database = database
        self.config = config

    async def emit(
        self, message: str, *, window: TimeWindow | None = None, language: str | None = None
    ) -> Announcement | None:
        """Publish now if the optional local time window allows it."""
        _validate_message(message, language)
        now = datetime.now(timezone.utc)
        if window is not None and not window.contains(now.astimezone(self.config.zone).time()):
            return None
        item = await asyncio.to_thread(self._publish, message, language, now)
        await self._play(item)
        return item

    def recent(self) -> list[Announcement]:
        """Read up to 50 messages published within the last 24 hours, newest first."""
        cutoff = utc_timestamp(datetime.now(timezone.utc) - timedelta(days=1))
        with self.database.transaction(read_only=True) as connection:
            rows = connection.execute(
                "SELECT id, message, language, created_at FROM foundation_announcement "
                "WHERE created_at >= ? ORDER BY id DESC LIMIT ?", (cutoff, _HISTORY_LIMIT),
            ).fetchall()
        return [
            Announcement(id=key, message=message, language=language, created_at=created_at)
            for key, message, language, created_at in rows
        ]

    async def run(self, stop: asyncio.Event) -> None:
        """Check schedules periodically until the app shuts down."""
        while not stop.is_set():
            try:
                await self.check_daily(datetime.now(timezone.utc), stop=stop)
            except sqlite3.Error:
                logger.exception("Could not publish scheduled announcements")
            try:
                await asyncio.wait_for(stop.wait(), timeout=_POLL_SECONDS)
            except asyncio.TimeoutError:
                continue

    async def check_daily(self, now: datetime, *, stop: asyncio.Event | None = None) -> None:
        """Publish due schedules with an explicit, timezone-aware clock reading."""
        utc_timestamp(now)  # Reject naive clock readings.
        local_date = now.astimezone(self.config.zone).date()
        now = now.astimezone(timezone.utc)
        for day in (local_date - timedelta(days=1), local_date):
            for rule in self.config.daily:
                if stop is not None and stop.is_set():
                    return
                wall = datetime.combine(day, rule.at).replace(fold=0)
                due = wall.replace(tzinfo=self.config.zone).astimezone(timezone.utc)
                # A skipped local time does not round-trip. For an overlap, use fold 0.
                if due.astimezone(self.config.zone).replace(tzinfo=None) != wall:
                    continue
                if due <= now < due + _GRACE:
                    item = await asyncio.to_thread(
                        self._publish, rule.message, rule.language, now, (rule.key, day.isoformat())
                    )
                    await self._play(item)

    def _publish(
        self, message: str, language: str | None, now: datetime,
        schedule: tuple[str, str] | None = None,
    ) -> Announcement | None:
        timestamp = utc_timestamp(now)
        with self.database.transaction() as connection:
            if schedule is not None:
                claimed = connection.execute(
                    "INSERT INTO foundation_announcement_schedule(rule_key, local_date) "
                    "VALUES (?, ?) "
                    "ON CONFLICT(rule_key) DO UPDATE SET local_date = excluded.local_date "
                    "WHERE local_date < excluded.local_date",
                    schedule,
                )
                if claimed.rowcount == 0:
                    return None
            result = connection.execute(
                "INSERT INTO foundation_announcement(message, language, created_at) "
                "VALUES (?, ?, ?)",
                (message, language, timestamp),
            )
            connection.execute(
                "DELETE FROM foundation_announcement WHERE created_at < ? OR id <= ?",
                (utc_timestamp(now - timedelta(days=1)), result.lastrowid - _HISTORY_LIMIT),
            )
            return Announcement(
                id=result.lastrowid, message=message, language=language, created_at=now,
            )

    async def _play(self, item: Announcement | None) -> None:
        player = self.config.host_player
        if item is not None and player is not None:
            try:
                await asyncio.wait_for(player(item), timeout=10)
            except Exception:
                logger.exception("Host playback failed for announcement %s", item.id)
