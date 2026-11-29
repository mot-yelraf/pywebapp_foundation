"""Exercise viewer locale negotiation and the shared template context.

Tests use partial application catalogs to verify fallback and HTML escaping.
"""

import json
import re

import pytest
from fastapi.testclient import TestClient

from app.app import create_app
from pwaf_foundation.config import RuntimeConfig
from pwaf_foundation.localization import Localization, MessageCatalog
from pwaf_foundation.ui import UIConfig


@pytest.fixture
def localization():
    return Localization(catalogs={
        "fr": MessageCatalog({"Overview": "Vue d’ensemble"}),
        "fr-CA": MessageCatalog({"Overview": "Survol"}),
        "ar": MessageCatalog({"Overview": "نظرة عامة"}, direction="rtl"),
    })


@pytest.mark.parametrize(("header", "language", "region"), [
    ("fr-CA,fr;q=0.8,en;q=0.5", "fr-ca", "fr-CA"),
    ("xx-YY,fr-FR;q=0.9,en;q=0.8", "fr", "xx-YY"),
    ("en-GB;q=0.8,fr-FR;q=0.9", "fr", "fr-FR"),
    ("ar-EG;q=0.7,fr-CA;q=0.7", "ar", "ar-EG"),
    ("*,fr;q=0,en-GB;q=0.1,ar;q=1.1", "en", "en-GB"),
    ("en_US,fr;q=nonsense,ar;q=0", "en", None),
])
def test_viewer_preferences(localization, header, language, region):
    locale = localization.resolve(header)
    assert (locale.language, locale.region) == (language, region)


def test_configured_defaults_and_overrides(localization):
    config = Localization(localization.catalogs, language="FR-ca", region="de-CH")
    locale = config.resolve("ar-EG")
    assert (locale.language, locale.region, locale.translate("Overview")) == (
        "fr-ca", "de-CH", "Survol",
    )
    assert Localization(localization.catalogs, default_language="ar").resolve("es").language == "ar"


@pytest.mark.parametrize("options", [
    {"region": "fr_CA"},
    {"language": "es"},
    {"default_language": "es"},
    {"catalogs": {"FR": MessageCatalog(), "fr": MessageCatalog()}},
])
def test_invalid_localization(options):
    with pytest.raises(ValueError):
        Localization(**options)


def test_catalog_snapshot_and_placeholders():
    messages = {"Hello {name}": "{name} bonjour {unfilled}"}
    catalog = MessageCatalog(messages)
    messages.clear()
    locale = Localization({"fr": catalog}).resolve("fr")
    assert locale.translate("Hello {name}", name="<Hi>") == "<Hi> bonjour {unfilled}"
    assert locale.translate("Untranslated {count}", count=0) == "Untranslated 0"
    with pytest.raises(ValueError, match="direction"):
        MessageCatalog(direction="invalid")
    with pytest.raises(ValueError, match="strings"):
        MessageCatalog({"Hello": 1})


def test_localized_html_and_speech_opt_in(tmp_path):
    unsafe = "</script><script>alert(1)</script>"
    ui = UIConfig(
        speech_enabled=True,
        localization=Localization({"ar": MessageCatalog({
            "Overview": "نظرة عامة",
            "Settings": "الإعدادات",
            "App Name": "اسم التطبيق",
            "Menu": unsafe,
        }, direction="rtl")}),
    )
    app = create_app(RuntimeConfig(data_dir=tmp_path), ui=ui)
    with TestClient(app, base_url="http://127.0.0.1:8191") as browser:
        html = browser.get("/", headers={"Accept-Language": "ar-EG"})
        assert html.headers["content-language"] == "ar"
        assert html.headers["vary"] == "Accept-Language"
        assert '<html lang="ar" dir="rtl"' in html.text
        assert "نظرة عامة" in html.text
        assert 'aria-label="الإعدادات"' in html.text
        assert "اسم التطبيق" in html.text
        assert unsafe not in html.text
        payload = re.search(r'id="pwaf-locale" type="application/json">(.*?)</script>', html.text)
        assert payload
        assert json.loads(payload[1])["messages"]["Menu"] == unsafe
        assert json.loads(payload[1])["region"] == "ar-EG"
        assert "/static/foundation/speech.js" in html.text
        english = browser.get("/", headers={"Accept-Language": "en-GB"})
        assert '<html lang="en" dir="ltr"' in english.text
        assert "نظرة عامة" not in english.text
        api = browser.get("/api/settings", headers={"Accept-Language": "ar-EG"})
        assert "content-language" not in api.headers
        assert "language" not in api.json()
    default = create_app(RuntimeConfig(data_dir=tmp_path))
    with TestClient(default, base_url="http://127.0.0.1:8191") as browser:
        assert "/static/foundation/speech.js" not in browser.get("/").text
