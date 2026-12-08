"""Verify timing, persistence, and opt-in delivery for announcements."""

import asyncio
import sqlite3
from datetime import datetime, time, timedelta, timezone
from functools import partial
from zoneinfo import ZoneInfoNotFoundError

import pytest
from fastapi.testclient import TestClient

from app.app import create_app
from pwaf_foundation import announce
from pwaf_foundation.announce import AnnounceConfig, Announcer, DailyAnnouncement, TimeWindow
from pwaf_foundation.config import RuntimeConfig
from pwaf_foundation.database import Database
from pwaf_foundation.ui import UIConfig


def test_announcement_configuration():
    window = TimeWindow(time(20), time(6))
    assert window.contains(time(20))
    assert window.contains(time(5, 59))
    assert not window.contains(time(6))
    with pytest.raises(ValueError, match="must differ"):
        TimeWindow(time(8), time(8))
    with pytest.raises(ValueError, match="wall times"):
        DailyAnnouncement("ready", time(8, tzinfo=timezone.utc), "Ready")
    with pytest.raises(ValueError, match="rule keys"):
        DailyAnnouncement("", time(8), "Ready")
    with pytest.raises(ValueError, match="messages"):
        DailyAnnouncement("ready", time(8), " " * 10)
    with pytest.raises(ValueError, match="language"):
        DailyAnnouncement("ready", time(8), "Ready", language="")
    rule = DailyAnnouncement("ready", time(8), "Ready")
    with pytest.raises(ValueError, match="unique"):
        AnnounceConfig("UTC", (rule, rule))
    with pytest.raises(ZoneInfoNotFoundError):
        AnnounceConfig("Invalid/Timezone")
    with pytest.raises(ValueError, match="namespace"):
        create_app(announce=AnnounceConfig("UTC"), migrations={"foundation_announce": ()})


def test_announce_opt_in_and_read_only_feed(tmp_path, monkeypatch):
    now = datetime(2026, 12, 8, 15, tzinfo=timezone.utc)

    class Clock(datetime):
        @classmethod
        def now(cls, tz):
            return now.astimezone(tz)

    monkeypatch.setattr(announce, "datetime", Clock)
    config = RuntimeConfig(data_dir=tmp_path)
    origin = "http://127.0.0.1:8191"
    with TestClient(create_app(config), base_url=origin) as viewer:
        assert viewer.get("/api/announcements").status_code == 404
        assert "announce.js" not in viewer.get("/").text

    played = []

    async def play(item):
        played.append(item)

    options = AnnounceConfig("America/Denver", host_player=play)
    app = create_app(config, announce=options, ui=UIConfig(speech_enabled=True))
    with TestClient(app, base_url=origin) as viewer:
        assert viewer.get("/healthz").status_code == 200
        assert "announce.js" in viewer.get("/").text
        assert "Speak new announcements" in viewer.get("/").text
        response = viewer.get("/api/announcements")
        assert response.json() == []
        assert response.headers["Cache-Control"] == "no-store"
        wrong_host = viewer.get("/api/announcements", headers={"Host": "untrusted.example"})
        assert wrong_host.status_code == 400
        emit = app.state.announcer.emit
        outside_window = partial(emit, "Too early", window=TimeWindow(time(9), time(17)))
        assert viewer.portal.call(outside_window) is None
        item = viewer.portal.call(partial(
            emit, "<b>Rapport prêt</b>", window=TimeWindow(time(8), time(17)), language="fr",
        ))
        assert played == [item]
        assert viewer.get("/api/announcements").json() == [{
            "id": item.id,
            "message": "<b>Rapport prêt</b>",
            "language": "fr",
            "created_at": "2026-12-08T15:00:00Z",
        }]
        assert viewer.post("/api/announcements").status_code != 200

    with TestClient(create_app(config, announce=options), base_url=origin) as viewer:
        assert viewer.get("/api/announcements").json()[0]["id"] == item.id
        assert "Speak new announcements" not in viewer.get("/").text
        now += timedelta(days=1, seconds=1)
        assert viewer.get("/api/announcements").json() == []


def test_schedule_catchup_dst_and_concurrent_deduplication(tmp_path):
    database = Database(tmp_path / "announce.sqlite3")
    database.migrate({"foundation_announce": announce.ANNOUNCEMENT_MIGRATIONS})
    options = AnnounceConfig("America/Denver", (
        DailyAnnouncement("overlap", time(1, 30), "Overlap"),
        DailyAnnouncement("gap", time(2, 30), "Gap"),
        DailyAnnouncement("late", time(23, 58), "Before midnight"),
    ))

    async def exercise():
        first = Announcer(database, options)
        restarted = Announcer(Database(database.path), options)
        # 02:30 does not occur on the spring-forward date.
        await first.check_daily(datetime(2026, 3, 8, 9, 30, tzinfo=timezone.utc))
        # The grace period for 23:58 crosses midnight.
        await first.check_daily(datetime(2026, 3, 9, 6, 1, tzinfo=timezone.utc))
        with database.transaction(read_only=True) as connection:
            assert connection.execute("SELECT message FROM foundation_announcement").fetchall() == [
                ("Before midnight",),
            ]
        # The first 01:30 wins even when two processes check together.
        overlap = datetime(2026, 11, 1, 7, 32, tzinfo=timezone.utc)
        await asyncio.gather(first.check_daily(overlap), restarted.check_daily(overlap))
        await restarted.check_daily(overlap + timedelta(minutes=2))
        await restarted.check_daily(overlap + timedelta(hours=1))
        with database.transaction(read_only=True) as connection:
            assert connection.execute("SELECT message FROM foundation_announcement").fetchall() == [
                ("Overlap",),
            ]
        # A daily rule can publish again on the next local date.
        await restarted.check_daily(datetime(2026, 11, 2, 8, 30, tzinfo=timezone.utc))
        # Outside the five-minute grace period.
        await first.check_daily(datetime(2026, 11, 3, 8, 35, tzinfo=timezone.utc))
        with pytest.raises(ValueError, match="explicit timezone"):
            await first.check_daily(datetime(2026, 11, 3, 8, 30))

    asyncio.run(exercise())
    with database.transaction(read_only=True) as connection:
        published = connection.execute(
            "SELECT message, created_at FROM foundation_announcement ORDER BY id"
        ).fetchall()
    # Inserting after an expired day prunes earlier feed records, but keeps the claim.
    assert published == [("Overlap", "2026-11-02T08:30:00.000000Z")]
    with database.transaction(read_only=True) as connection:
        claims = connection.execute(
            "SELECT rule_key, local_date FROM foundation_announcement_schedule ORDER BY rule_key"
        ).fetchall()
    assert claims == [("late", "2026-03-08"), ("overlap", "2026-11-02")]


def test_scheduler_publishes_without_clients_and_stops(tmp_path):
    played = asyncio.Event()

    async def play(item):
        assert item.message == "Scheduled at startup"
        played.set()

    now = datetime.now(timezone.utc).time()
    rule = DailyAnnouncement("startup", now, "Scheduled at startup")
    options = AnnounceConfig("UTC", (rule,), host_player=play)
    app = create_app(RuntimeConfig(data_dir=tmp_path), announce=options)

    async def exercise():
        async with app.router.lifespan_context(app):
            await asyncio.wait_for(played.wait(), timeout=3)
        assert len(app.state.announcer.recent()) == 1

    asyncio.run(exercise())


def test_failed_host_playback_preserves_bounded_history(tmp_path, caplog):
    database = Database(tmp_path / "announce.sqlite3")
    database.migrate({"foundation_announce": announce.ANNOUNCEMENT_MIGRATIONS})

    async def play(item):
        if item.id == 1:
            raise RuntimeError("Playback test failure")

    service = Announcer(database, AnnounceConfig("UTC", host_player=play))

    async def exercise():
        first = await service.emit("Stored before playback")
        assert service.recent() == [first]
        for _ in range(51):
            await service.emit("Next")

    asyncio.run(exercise())
    assert "Host playback failed for announcement 1" in caplog.text
    assert [item.id for item in service.recent()] == list(range(52, 2, -1))


def test_scheduler_retries_database_error(tmp_path, monkeypatch, caplog):
    service = Announcer(Database(tmp_path / "announce.sqlite3"), AnnounceConfig("UTC"))
    monkeypatch.setattr(announce, "_POLL_SECONDS", 0.001)

    async def exercise():
        stop = asyncio.Event()
        attempts = 0

        async def check_daily(now, *, stop):
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise sqlite3.OperationalError("Test lock")
            stop.set()

        monkeypatch.setattr(service, "check_daily", check_daily)
        await asyncio.wait_for(service.run(stop), timeout=1)
        assert attempts == 2

    asyncio.run(exercise())
    assert "Could not publish scheduled announcements" in caplog.text
