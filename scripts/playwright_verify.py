"""Verify the example in bundled headless Chromium at desktop and mobile widths.

A temporary local server and data directory are always cleaned up. The same script
runs on the host and in CI; screenshots are optional via --output-dir.
"""

import argparse
import io
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import wave
from pathlib import Path

from playwright.sync_api import Browser, expect, sync_playwright


def verify(origin: str, output_dir: Path | None) -> None:
    """Exercise settings, focus, mobile layout, jobs, history, and unsafe text rendering."""
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page(viewport={"width": 1440, "height": 1000})
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.add_init_script("""document.addEventListener('settings-loaded', event => {
                window.loadedSettings = event.detail;
            });""")
            page.goto(origin)
            expect(
                page.get_by_role("heading", name="A home for your Python tools.")
            ).to_be_visible()
            page.get_by_role("button", name="Graph", exact=True).click()
            expect(page.get_by_role("dialog", name="Graphum")).to_be_visible()
            expect(page.locator(".graph-empty")).to_have_text("No graph data available yet.")
            page.evaluate("""() => PWAF.graph.setSeries(Array.from({length: 5}, (_, i) => ({
                id: `metric${i}`, label: i === 0 ? '<script>unsafe</script>' : `Metric ${i}`,
                unit: 'ms', points: [{x: Date.now() - 60000, y: 0},
                                    {x: Date.now() - 30000, y: null}, {x: Date.now(), y: i + 1}]
            })))""")
            expect(page.locator(".graph-plot svg")).to_have_count(1)
            expect(page.locator(".graph-plot h4")).to_have_text("<script>unsafe</script> (ms)")
            assert page.locator("#graph-dialog script").count() == 0
            for index in range(1, 5):
                page.get_by_role("checkbox", name=f"Metric {index}").click()
            expect(page.locator(".graph-plot svg")).to_have_count(4)
            expect(page.locator("#graph-status")).to_have_text("Select at most four metrics.")
            page.get_by_role("button", name="1min", exact=True).click()
            expect(page.locator("#graph-range-title")).to_have_text("Last 1 minute")
            page.get_by_role("button", name="1hr", exact=True).click()
            expect(page.locator("#graph-range-title")).to_have_text("Last 1 hour")
            expect(page.get_by_role("button", name="1hr", exact=True)).to_have_attribute(
                "aria-pressed", "true"
            )
            expect(page.get_by_role("button", name="24hr", exact=True)).to_have_attribute(
                "aria-pressed", "false"
            )
            # Updates must preserve keyboard focus and scroll at desktop/mobile widths.
            for width in (1440, 390, 320):
                page.set_viewport_size({"width": width, "height": 700})
                page.get_by_role("checkbox", name="Metric 1").focus()
                page.evaluate("""() => {
                    const scroller = document.querySelector(innerWidth <= 760
                        ? '.graph-workspace' : '.graph-stage');
                    scroller.scrollTop = 100;
                    const before = scroller.scrollTop;
                    for (let n = 0; n < 3; n++) PWAF.graph.setSeries(
                        Array.from({length:5}, (_,i) => ({id:`metric${i}`,
                            label:i===0?'<script>unsafe</script>':`Metric ${i}`,unit:'ms',
                            points:[{x:Date.now()-30000,y:0},{x:Date.now(),y:i+1}]})));
                    if (Math.abs(scroller.scrollTop-before)>2) throw Error('Scroll moved');
                }""")
                expect(page.get_by_role("checkbox", name="Metric 1")).to_be_focused()
            page.set_viewport_size({"width": 1440, "height": 1000})
            if output_dir:
                output_dir.mkdir(parents=True, exist_ok=True)
                page.screenshot(path=str(output_dir / "graphum-desktop.png"))
            page.keyboard.press("Escape")
            expect(page.get_by_role("button", name="Graph", exact=True)).to_be_focused()
            page.get_by_role("button", name="Settings", exact=True).click()
            expect(page.get_by_label("App Name")).to_be_enabled()
            page.wait_for_function("window.loadedSettings?.app_name !== undefined")
            page.get_by_label("App Name").fill("<script>alert('unsafe')</script>")
            page.get_by_role("button", name="Save general").click()
            expect(page.locator("#pane-general .form-status")).to_have_text("Saved.")
            page.get_by_role("tab", name="Performance", exact=True).click()
            page.get_by_label("Default iterations").fill("1")
            page.get_by_role("button", name="Save performance").click()
            expect(page.locator("#pane-performance .form-status")).to_have_text("Saved.")
            page.get_by_role("tab", name="General", exact=True).click()
            page.get_by_label("Theme").select_option("dark")
            expect(page.locator("html")).to_have_attribute("data-theme", "dark")
            page.keyboard.press("Escape")
            expect(page.get_by_role("dialog")).not_to_be_visible()
            expect(page.locator("html")).to_have_attribute("data-theme", "light")
            expect(page.get_by_role("button", name="Settings", exact=True)).to_be_focused()
            page.reload()
            expect(page.locator("[data-app-name]")).to_have_text("<script>alert('unsafe')</script>")
            assert page.locator('script:not([src]):not([type="application/json"])').count() == 0
            page.get_by_role("button", name="Settings", exact=True).click()
            expect(page.get_by_label("App Name")).to_be_enabled()
            page.get_by_label("App Name").fill("Performance Lab")
            page.get_by_role("button", name="Save general").click()
            expect(page.locator("#pane-general .form-status")).to_have_text("Saved.")
            # Failed save remains visible and leaves the user's input intact.
            page.route(
                "**/api/settings/panes/general",
                lambda route: route.fulfill(
                    status=500,
                    content_type="application/json",
                    body=json.dumps({"error": {"message": "Storage unavailable."}}),
                ),
            )
            page.get_by_label("App Name").fill("Unsaved")
            page.get_by_role("button", name="Save general").click()
            expect(page.locator("#pane-general .form-status")).to_have_text("Storage unavailable.")
            expect(page.get_by_label("App Name")).to_have_value("Unsaved")
            page.unroute("**/api/settings/panes/general")
            general = page.get_by_role("tab", name="General", exact=True)
            general.focus()
            page.keyboard.press("ArrowDown")
            expect(page.get_by_role("tab", name="Performance", exact=True)).to_be_focused()
            expect(page.locator("#pane-performance")).to_be_visible()
            page.get_by_role("button", name="Close settings").click()
            page.get_by_role("link", name="Performance", exact=True).click()
            about = page.get_by_role("button", name="About this benchmark", exact=True)
            about.click()
            expect(page.get_by_role("dialog", name="About this benchmark")).to_be_visible()
            page.get_by_role("button", name="Close About this benchmark").click()
            expect(about).to_be_focused()
            expect(page.get_by_label("Iterations", exact=True)).to_have_value("1")
            expect(page.locator("#saved-count")).to_have_text("0")
            page.get_by_role("button", name="Run benchmark").click()
            expect(page.locator("#job-heading")).to_have_text("Run complete.", timeout=15000)
            expect(page.locator("#saved-count")).to_have_text("1")
            expect(page.locator("#history-rows tr")).to_have_count(1)
            # Reload resumes no finished job; successful results are still present.
            page.reload()
            expect(page.locator("#saved-count")).to_have_text("1")
            page.get_by_label("Iterations", exact=True).fill("5000000")
            page.get_by_role("button", name="Run benchmark").click()
            expect(page.get_by_role("button", name="Cancel", exact=True)).to_be_enabled()
            page.get_by_role("button", name="Cancel", exact=True).click()
            expect(page.locator("#job-heading")).to_have_text("Run cancelled.", timeout=15000)
            expect(page.locator("#saved-count")).to_have_text("1")
            page.get_by_label("Iterations", exact=True).fill("100000")
            if output_dir:
                page.screenshot(path=str(output_dir / "performance-desktop.png"), full_page=True)
            # A saved zero measurement and tool text must render literally, not as markup.
            page.route(
                "**/api/results?*",
                lambda route: route.fulfill(
                    content_type="application/json",
                    body=json.dumps(
                        {
                            "items": [
                                {
                                    "recorded_at": "2026-09-21T12:00:00.000000Z",
                                    "iterations": 1,
                                    "elapsed_ms": 0,
                                    "checksum": "<img onerror=alert(1)>",
                                }
                            ],
                            "total": 11,
                            "offset": 0,
                            "limit": 10,
                        }
                    ),
                ),
            )
            page.get_by_role("button", name="Refresh", exact=True).click()
            expect(page.locator("#latest-duration")).to_have_text("0 ms")
            expect(page.locator("#history-rows img")).to_have_count(0)
            expect(page.locator("#history-rows .checksum")).to_have_text("<img onerror")
            page.get_by_role("button", name="Next", exact=True).click()
            expect(page.locator("#page-label")).to_have_text("Page 2")
            page.get_by_role("button", name="Previous", exact=True).click()
            expect(page.locator("#page-label")).to_have_text("Page 1")
            page.unroute("**/api/results?*")
            # A stale job from a previous process must not appear to keep running.
            page.evaluate("sessionStorage.setItem('pwaf-job', 'expired')")
            page.reload()
            expect(page.locator("#job-heading")).to_have_text("Run status unavailable.")
            for width, height in ((390, 844), (320, 700)):
                page.set_viewport_size({"width": width, "height": height})
                expect(page.get_by_role("navigation")).not_to_be_visible()
                page.get_by_role("button", name="Menu", exact=True).click()
                expect(page.get_by_role("navigation")).to_be_visible()
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                page.evaluate("""() => PWAF.graph.setSeries([{id: 'sample',
                    label: 'Execution time', unit: 'ms', points: [
                        {x: Date.now() - 3600000, y: 0}, {x: Date.now(), y: 12}]}])""")
                page.get_by_role("button", name="Graph", exact=True).click()
                expect(page.get_by_role("dialog", name="Graphum")).to_be_visible()
                assert page.locator("#graph-dialog").evaluate(
                    "el => el.scrollWidth <= el.clientWidth"
                )
                if output_dir:
                    page.screenshot(path=str(output_dir / f"graphum-{width}.png"))
                page.get_by_role("button", name="Close Graphum").click()
                expect(page.get_by_role("button", name="Graph", exact=True)).to_be_focused()
                page.get_by_role("button", name="Settings", exact=True).click()
                expect(page.get_by_label("App Name")).to_be_enabled()
                expect(page.get_by_label("App Name")).to_have_value("Performance Lab")
                assert page.locator("#settings-dialog").evaluate(
                    "el => el.scrollWidth <= el.clientWidth"
                )
                page.keyboard.press("Escape")
                page.get_by_role("button", name="Menu", exact=True).click()
                if output_dir and width == 390:
                    page.screenshot(path=str(output_dir / "performance-mobile.png"), full_page=True)
            # An application may omit navigation and shared settings entirely.
            page.route("**/", lambda route: route.fulfill(content_type="text/html", body=
                '<html><head><script defer src="/static/foundation/foundation.js"></script>'
                '</head><body><main>Minimal application</main></body></html>'))
            page.goto(origin + '/')
            expect(page.locator('main')).to_have_text('Minimal application')
            assert not errors, errors
            page.close()
            verify_localization_and_speech(browser, origin)
            verify_announcements(browser, origin)
            print(
                "Playwright passed: desktop/mobile, settings, focus, theme, "
                "jobs, history, safe text, viewer locale, speech lifecycle, announcements."
            )
        finally:
            browser.close()


def verify_localization_and_speech(browser: Browser, origin: str) -> None:
    """Exercise regional formatting, right-to-left controls, and speech events."""
    mobile = browser.new_page(viewport={"width": 320, "height": 700}, locale="ar-EG")
    mobile.goto(origin)
    expect(mobile.locator("html")).to_have_attribute("dir", "rtl")
    mobile.get_by_role("button", name="Menu", exact=True).click()
    expect(mobile.get_by_role("link", name="نظرة عامة")).to_be_visible()
    assert mobile.evaluate("document.documentElement.scrollWidth <= innerWidth")
    settings = mobile.get_by_role("button", name="الإعدادات", exact=True)
    settings.focus()
    mobile.keyboard.press("Enter")
    expect(mobile.get_by_role("dialog", name="System settings")).to_be_visible()
    mobile.keyboard.press("Escape")
    expect(settings).to_be_focused()
    assert mobile.evaluate(
        "PWAF.formatNumber(1234) === new Intl.NumberFormat('ar-EG').format(1234)"
    )
    mobile.close()

    page = browser.new_page(locale="fr-CA")
    page.add_init_script("""(() => {
        const voices = [{lang: 'fr-FR', voiceURI: 'france', default: true},
                        {lang: 'fr-CA', voiceURI: 'canada'}];
        window.SpeechSynthesisUtterance = class extends EventTarget {
            constructor(text) { super(); this.text = text; }
        };
        Object.defineProperty(window, 'speechSynthesis', {value: {
            getVoices: () => voices,
            speak: utterance => { window.utterance = utterance; },
            cancel: () => { window.utterance.dispatchEvent(new Event('error')); },
        }});
        window.Audio = class extends window.Audio {
            constructor() { super(); window.player = this; }
        };
    })()""")
    wav = io.BytesIO()
    with wave.open(wav, "wb") as audio:
        audio.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
        audio.writeframes(bytes(1600))
    page.route("**/announcement.wav", lambda route: route.fulfill(
        body=wav.getvalue(), content_type="audio/wav"
    ))
    response = page.goto(origin)
    assert response is not None and response.headers["content-language"] == "fr"
    expect(page.get_by_role("link", name="Vue d’ensemble")).to_be_visible()
    assert page.evaluate("""() => {
        const date = Date.UTC(2026, 0, 2);
        return PWAF.formatDate(date, {timeZone: 'UTC', month: 'long'});
    }""") == "janvier"
    assert page.evaluate("""async () => {
        const {speech, tr} = PWAF;
        if (!speech.available || speech.voices().length !== 2) throw Error('Missing mock voices');
        const first = speech.speak(tr('Hello {name}', {name: 'Camille'}));
        const stale = window.utterance;
        if (stale.text !== 'Bonjour Camille' || stale.voice.voiceURI !== 'canada') {
            throw Error(`Unexpected utterance: ${stale.text} / ${stale.lang}` +
                        ` / ${stale.voice?.voiceURI}`);
        }
        const second = speech.speak('Bonjour', {language: 'fr-FR'});
        if (window.utterance.voice.voiceURI !== 'france') throw Error('Unexpected voice');
        stale.dispatchEvent(new Event('end'));
        window.utterance.dispatchEvent(new Event('end'));
        return [await first, await second];
    }""") == [False, True]
    page.evaluate("""() => {
        const button = document.createElement('button');
        button.textContent = 'Play test audio';
        button.addEventListener('click', () => {
            window.playback = PWAF.speech.playAudio('/announcement.wav', {volume: 0.5});
        });
        document.querySelector('main').prepend(button);
    }""")
    page.get_by_role("button", name="Play test audio").click()
    assert page.evaluate("window.playback")
    assert page.evaluate("player.paused && !player.hasAttribute('src') && player.volume === 0.5")
    assert page.evaluate("""() => PWAF.speech.playAudio('/missing.wav')
        .then(() => false, error => error.message === 'Speech playback failed.')""")
    page.close()


def verify_announcements(browser: Browser, origin: str) -> None:
    """Check the mobile feed, keyboard opt-in, and ordered speech using mock voices."""
    page = browser.new_page(viewport={"width": 320, "height": 700})
    real_feed = page.request.get(origin + "/api/announcements")
    assert real_feed.ok and real_feed.json() == []
    page.add_init_script("""(() => {
        window.spoken = [];
        window.SpeechSynthesisUtterance = class extends EventTarget {
            constructor(text) { super(); this.text = text; }
        };
        Object.defineProperty(window, 'speechSynthesis', {value: {
            getVoices: () => [],
            speak: utterance => {
                window.spoken.push([utterance.text, utterance.lang]);
                if (!window.holdSpeech) {
                    queueMicrotask(() => utterance.dispatchEvent(new Event('end')));
                }
            },
            cancel: () => { window.speechStopped = true; },
        }});
    })()""")
    older = '<img src=x onerror="alert(1)">' + 'x' * 160
    items = [{"id": 1, "message": older, "language": None}]
    page.route("**/api/announcements", lambda route: route.fulfill(json=items))
    page.goto(origin)
    feed = page.get_by_role("log", name="Announcements")
    expect(feed.get_by_role("listitem")).to_have_text([older])
    assert feed.locator("img").count() == 0
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert page.evaluate("spoken") == []

    toggle = page.get_by_role("checkbox", name="Speak new announcements")
    expect(toggle).not_to_be_checked()
    toggle.focus()
    page.keyboard.press("Space")
    expect(toggle).to_be_checked()
    items[:0] = [
        {"id": 3, "message": "Rapport prêt", "language": "fr"},
        {"id": 2, "message": "Job completed", "language": "en"},
    ]
    expect(feed.get_by_role("listitem")).to_have_text(
        ["Rapport prêt", "Job completed", older], timeout=8000,
    )
    expect(toggle).to_be_focused()
    page.wait_for_function("spoken.length === 2")
    assert page.evaluate("spoken") == [["Job completed", "en"], ["Rapport prêt", "fr"]]

    page.evaluate("window.holdSpeech = true")
    page.get_by_role("button", name="Read latest").click()
    page.wait_for_function("spoken.length === 3")
    page.get_by_role("button", name="Stop speech").click()
    expect(page.get_by_role("button", name="Stop speech")).to_be_disabled()
    assert page.evaluate("speechStopped")
    page.close()


def main() -> None:
    """Start an isolated server, verify it, and stop it on every exit path."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-dir", type=Path)
    args = parser.parse_args()
    if args.output_dir:
        args.output_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="pwaf-browser-") as directory:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        origin = f"http://127.0.0.1:{port}"
        env = {
            **os.environ,
            "PWAF_HTTP_HOST": "127.0.0.1",
            "PWAF_HTTP_PORT": str(port),
            "PWAF_DATA_DIR": directory,
            "PWAF_LOG_LEVEL": "WARNING",
        }
        # A file avoids filling a PIPE while the browser exercises many requests.
        with tempfile.TemporaryFile(mode="w+") as log:
            process = subprocess.Popen(
                [sys.executable, "-c", """
from dataclasses import replace
import uvicorn
from app.app import create_app
from app.example import example_options
from pwaf_foundation.announce import AnnounceConfig
from pwaf_foundation.config import RuntimeConfig
from pwaf_foundation.localization import Localization, MessageCatalog
config = RuntimeConfig.from_env()
options = example_options()
options['ui'] = replace(
    options['ui'], graph_enabled=True, speech_enabled=True,
    graph_ranges=((1/60, '1min'), *options['ui'].graph_ranges),
    localization=Localization({
        'ar': MessageCatalog({'Overview': 'نظرة عامة', 'Settings': 'الإعدادات',
                              'Loading settings…': 'جارٍ التحميل…'}, direction='rtl'),
        'fr': MessageCatalog({'Overview': 'Vue d’ensemble', 'Hello {name}': 'Bonjour {name}'}),
    }),
)
uvicorn.run(create_app(config, announce=AnnounceConfig('UTC'), **options),
            host=config.host, port=config.port,
            log_level=config.log_level.lower(), proxy_headers=False)
"""],
                env=env,
                cwd=Path(__file__).resolve().parents[1],
                stdout=log,
                stderr=subprocess.STDOUT,
            )
            try:
                for _ in range(100):
                    try:
                        with urllib.request.urlopen(origin + "/healthz", timeout=1) as response:
                            if response.status == 200:
                                break
                    except urllib.error.URLError:
                        if process.poll() is not None:
                            log.seek(0)
                            raise RuntimeError(log.read()) from None
                        time.sleep(0.1)
                else:
                    raise RuntimeError("Server readiness timed out")
                verify(origin, args.output_dir)
            finally:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()


if __name__ == "__main__":
    main()
