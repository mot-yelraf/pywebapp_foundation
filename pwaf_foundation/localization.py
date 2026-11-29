"""Resolve the language and formatting locale for a web viewer.

Applications supply message catalogs. Wording and formatting are negotiated
separately so an interface can fall back without losing the viewer's region.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType

_TAG = r"[a-z]{2,8}(?:-[a-z0-9]{1,8})*"
_PREFERENCE = re.compile(
    rf"({_TAG})(?:\s*;\s*q=(0(?:\.\d{{0,3}})?|1(?:\.0{{0,3}})?))?",
    re.ASCII | re.IGNORECASE,
)
_TAG_PATTERN = re.compile(_TAG, re.ASCII | re.IGNORECASE)
_PLACEHOLDER = re.compile(r"\{([a-zA-Z0-9_]+)\}")


@dataclass(frozen=True)
class MessageCatalog:
    """Map source phrases to localized wording and specify reading direction."""

    messages: Mapping[str, str] = field(default_factory=dict)
    direction: str = "ltr"

    def __post_init__(self) -> None:
        if self.direction not in {"ltr", "rtl"}:
            raise ValueError("Catalog direction must be ltr or rtl")
        if any(not isinstance(key, str) or not isinstance(value, str)
               for key, value in self.messages.items()):
            raise ValueError("Catalog keys and messages must be strings")
        object.__setattr__(self, "messages", MappingProxyType(dict(self.messages)))


@dataclass(frozen=True)
class DisplayLocale:
    """Resolved interface language, catalog, and regional formatting tag."""

    language: str
    region: str | None
    catalog: MessageCatalog

    def translate(self, message: str, **values: object) -> str:
        """Translate a source phrase and substitute named placeholders."""
        translated = self.catalog.messages.get(message, message)
        return _PLACEHOLDER.sub(lambda match: str(values.get(match[1], match[0])), translated)

    @property
    def client_data(self) -> dict:
        """Return the data used by the browser translation and formatting helpers."""
        return {
            "language": self.language,
            "region": self.region,
            "messages": dict(self.catalog.messages),
        }


@dataclass(frozen=True)
class Localization:
    """Configure viewer negotiation or pin language and region independently."""

    catalogs: Mapping[str, MessageCatalog] = field(default_factory=dict)
    language: str | None = None
    region: str | None = None
    default_language: str = "en"

    def __post_init__(self) -> None:
        tags = (*self.catalogs, self.default_language, self.language, self.region)
        if any(tag is not None and not _TAG_PATTERN.fullmatch(tag) for tag in tags):
            raise ValueError("Locales must be hyphenated language tags")
        catalogs = {tag.lower(): catalog for tag, catalog in self.catalogs.items()}
        if len(catalogs) != len(self.catalogs):
            raise ValueError("Catalog language tags must be unique")
        catalogs.setdefault("en", MessageCatalog())
        if self.default_language.lower() not in catalogs or (
            self.language is not None and self.language.lower() not in catalogs
        ):
            raise ValueError("The configured interface languages must have catalogs")
        object.__setattr__(self, "catalogs", MappingProxyType(catalogs))

    def resolve(self, accept_language: str = "") -> DisplayLocale:
        """Resolve weighted browser preferences with progressively shorter tag matches."""
        preferences = []
        for item in accept_language.split(","):
            match = _PREFERENCE.fullmatch(item.strip())
            if match and (quality := float(match[2] or 1)) > 0:
                preferences.append((quality, match[1]))
        preferences.sort(key=lambda preference: preference[0], reverse=True)
        region = self.region or (preferences[0][1] if preferences else None)
        if self.language is not None:
            return self._display(self.language, region)
        for _, tag in preferences:
            candidate = tag.lower()
            while candidate:
                if candidate in self.catalogs:
                    return self._display(candidate, region)
                candidate = candidate.rpartition("-")[0]
        return self._display(self.default_language, region)

    def _display(self, language: str, region: str | None) -> DisplayLocale:
        tag = language.lower()
        return DisplayLocale(tag, region, self.catalogs[tag])
