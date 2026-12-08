# Announcements

Enable Announce in your app's composition to share scheduled messages and
time-gated event messages. A running server evaluates schedules with or without
connected viewers. The shared layout displays recent messages as text.
Opt into browser speech separately to give viewers playback controls.

```python
from datetime import time

from app.app import create_app
from pwaf_foundation.announce import AnnounceConfig, DailyAnnouncement, TimeWindow
from pwaf_foundation.ui import UIConfig

application = create_app(
    announce=AnnounceConfig(
        timezone="America/Denver",
        daily=(DailyAnnouncement("morning", time(8), "The system is ready."),),
    ),
    ui=UIConfig(speech_enabled=True),
)


# Call this from app-owned completion logic, such as a job finalizer.
async def announce_report_ready(announcer):
    return await announcer.emit(
        "Your report is ready.",
        window=TimeWindow(time(8), time(21)),
        language="en",
    )
```

Pass `request.app.state.announcer` from a web route or inject
`application.state.announcer` into app-owned lifecycle code. Use the service
after startup has initialized the database. Omit `window` to publish at any
time. The window includes its start, excludes its end, and can cross midnight.
An event outside its window returns `None` immediately. The app calls `emit`
for each event it wants delivered and owns deduplication of event retries.
Use `language` to label independently localized messages with a BCP 47 tag.

## Daily time rules

Use an IANA time zone such as `America/Denver` or `UTC`. PWAF checks daily
schedules at server startup and approximately every 15 seconds. A scheduled
message can catch up within five minutes of its due time. Older missed schedules
are skipped. During daylight saving transitions, a skipped local time is skipped
and a repeated local time uses its first occurrence.

Keep each daily rule's key stable. PWAF claims the local date and records the
message in one SQLite transaction, preventing duplicate publication after
restarts or concurrent schedule checks against the same database. This is
separate from audio delivery, which is best effort. The Windows runtime
installs the `tzdata` package. Other platforms use the system's IANA time zone
database.

## Text and speech delivery

`GET /api/announcements` returns up to 50 messages from the past 24 hours,
newest first, with their ID, message, optional language tag, and UTC creation
time. PWAF applies its usual local/LAN access rules. Every authorized viewer
gets the same feed, so only publish text intended for all viewers. The feed
keeps the last 50 records and excludes older messages from reads. Publishing
also prunes expired records. There is no browser endpoint for publishing.

The shared layout displays the five latest messages and polls about every five
seconds while open. With speech enabled and supported, viewers can read the
latest message on demand or opt in to speaking new messages on the current
page. Existing messages are visible on load. Automatic speech starts with
new arrivals after the initial fetch and follows the browser's playback
permissions. Each opted-in browser or desktop window plays on its own device.
A replacement base template can include `announcements.html` and load
`announce.js` after `foundation.js` and optional `speech.js`.

For playback on the server with the UI closed, supply an async
`host_player(announcement)` callback in `AnnounceConfig`. The app owns its
audio output, provider installation, and resource cleanup. PWAF invokes the
callback after saving the message and allows up to 10 seconds for playback
or handoff. Callbacks should cooperate with cancellation and handle concurrent
calls if the app publishes simultaneous events. Failures are logged, and the
message stays available in the text feed. Host playback is not retried after
failure or restart.

See [localization and speech](localization-and-speech.md) for browser voice
selection, viewer language, and playing app-generated audio.
