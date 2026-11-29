# Localization and speech output

PWAF resolves the interface language and regional formatting for each viewer.
The shared templates and browser scripts use application-provided message
catalogs. Speech output is an independent opt-in for applications that want
to read visible content or play spoken announcements.

## Configure language and region

Pass a `Localization` to `UIConfig` in the app's composition. This example
provides a partial French catalog so it can be run without additional assets.

```python
from app.app import create_app
from pwaf_foundation.localization import Localization, MessageCatalog
from pwaf_foundation.ui import UIConfig

application = create_app(ui=UIConfig(
    localization=Localization({
        "fr": MessageCatalog({
            "Overview": "Vue d’ensemble",
            "Settings": "Paramètres",
            "Welcome, {name}": "Bienvenue, {name}",
            "Read aloud": "Lire à voix haute",
            "Stop reading": "Arrêter la lecture",
            "Speech playback failed.": "La lecture audio a échoué.",
        }),
    }),
    speech_enabled=True,
))
```

- PWAF checks browser `Accept-Language` preferences in descending quality order.
  It tries the full tag first, then progressively shorter tags. For example,
  `fr-CA` can match a `fr-CA` catalog or fall back to `fr`. Equal weights follow
  header order. The default language is English.
- The highest-ranked browser tag supplies the regional formatting preference.
  A German formatting preference can coexist with English interface text.
  Without a formatting preference, browser formatters use their own locale.
- `Localization(language="fr", region="fr-CA", ...)` pins wording and formatting
  independently. `default_language` selects the fallback for viewers without
  a matching language. These are application composition options.
- `MessageCatalog(direction="rtl")` marks a right-to-left catalog. The shared
  base template sets the document language and direction, and
  `render_page` sends `Content-Language` and `Vary: Accept-Language`.

Use source phrases as catalog keys. Missing entries fall back to the source.
Supply translations for shared labels and status messages as well as the
app's own UI. Catalogs are supplied as mappings, so an application can load
UTF-8 JSON at startup and pass it to `MessageCatalog`. Catalogs are copied
on construction and delivered to the browser with the page.

In Jinja, `render_page` supplies `locale` and `tr`. Import shared macros
`with context` when you want their internal labels translated.

```jinja
<p id="welcome">{{ tr('Welcome, {name}', name=viewer_name) }}</p>
```

Browser scripts loaded after `foundation.js` can use the same message keys.

```javascript
PWAF.tr('Welcome, {name}', {name: viewerName});
PWAF.formatNumber(1234.5, {maximumFractionDigits: 1});
PWAF.formatDate(new Date(), {dateStyle: 'long'});
```

Use named placeholders for values whose order can change between languages.
Write translations and substituted values to the page as text. Use
`PWAF.formatDate` with a Date or a timestamp in milliseconds, and pass
`timeZone` explicitly when the application requires a fixed time zone.
Formatting is for display. Keep API parameters, numeric inputs, and
stored values in their established formats. JSON API error codes and payloads
are unchanged. The shared browser API helper can translate a returned message
using the active catalog.

A replacement base template can load the same browser helpers by including
`<script id="pwaf-locale" type="application/json">{{ locale.client_data | tojson }}</script>`
before the deferred shared scripts. Preserve Jinja's JSON encoding and HTML
autoescaping for catalog content.

## Add speech output

Set `UIConfig(speech_enabled=True)`. In templates extending the shared base,
this exposes `PWAF.speech`. Speech begins when the app calls the API, typically
from a button that the viewer activates by mouse, touch, or keyboard. Keep the
spoken content available as text and give the viewer a way to stop playback.

```jinja
<p id="welcome">{{ tr('Welcome, {name}', name=viewer_name) }}</p>
<button type="button" id="read-welcome">{{ tr('Read aloud') }}</button>
<button type="button" id="stop-reading">{{ tr('Stop reading') }}</button>
<p id="speech-status" role="status"></p>
```

Load a deferred application script after the base scripts.

```javascript
const speechStatus = document.getElementById('speech-status');
document.getElementById('read-welcome').addEventListener('click', async () => {
  PWAF.status(speechStatus, '');
  try {
    await PWAF.speech.speak(document.getElementById('welcome').textContent);
  } catch (error) {
    PWAF.status(speechStatus, error.message, true);
  }
});
document.getElementById('stop-reading').addEventListener('click', PWAF.speech.stop);
```

- `speak(text, {language, voiceURI, volume} = {})` uses the viewer's browser
  speech synthesis. The default follows interface language and uses the
  formatting locale for dialect when its language and writing system match.
  `language` can specify the language of independently localized content.
  `voiceURI` selects a voice from `voices()`. Volume ranges from 0 to 1.
- `available` reports browser API support. `voices()` reads the current browser
  list, which may populate after page load. Voice pickers can listen for
  `voiceschanged` on `window.speechSynthesis`. The browser may supply voices
  that use a remote speech service.
  [Web Speech API specification](https://webaudio.github.io/web-speech-api/#speechsynthesisvoice).
- `playAudio(url, {volume} = {})` plays a browser-supported audio URL. An app
  can supply a recording or serve audio generated by its own host-side speech
  provider. The app owns provider installation, language and voice mapping,
  synthesis, and any access control for its audio route.
- Each call returns a promise that resolves to `true` on completion or
  `false` after `stop()`, replacement, or page exit. Playback errors reject.
  Calls share one active output per page. Use this helper as the page's speech
  controller because browser synthesis cancellation clears the browser queue
  for that page.

The browser and desktop webview both use this browser interface. Available
voices and user-activation requirements depend on the viewing browser and OS.
A headless host can serve both playback paths to a separate viewing device.
