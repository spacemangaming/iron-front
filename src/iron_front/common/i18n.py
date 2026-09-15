"""String-table translation (Phase 4.7 scaffolding).

Ported in format from ZHA's utils/translation.py + lang/*.lng: one file
per language of `source=translation` lines, exact-match (case-insensitive
on the source), plus an optional third `substr` field meaning "replace
this fragment wherever it appears" -- that's how templated server strings
("bob, 12 o'clock, 20 meters") get their pieces translated without the
server ever learning about languages.

What's deliberately not ported:
- ZHA's Google Translate fallback (an online dependency in an offline
  game; a translation ships as table entries or not at all);
- the .lng file encryption (ZHA hid its lang files to deter tampering;
  our content pipeline is plaintext JSON with validation, and a language
  file lies about threat models it doesn't have).

Architecture is the donor's: translation happens **client-side at the
speech choke point**, so both the client's own UI strings and every
server Announce translate through one place, and the server never needs
to know a player's language. English is the identity -- anything missing
from the table simply stays English, so partial translations degrade
gracefully instead of speaking empty strings.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

SUBSTR_FLAG = "substr"


@dataclass
class LanguageTable:
    """One language's lookup. Construct with load(), or directly (an
    empty table is a valid identity translation -- that's English)."""

    lang: str = "en"
    exact: dict[str, str] = field(default_factory=dict)
    """lowercased source -> translation."""
    substrings: tuple[tuple[str, str], ...] = ()
    """Ordered fragment replacements, applied after the exact match."""
    _cache: dict[str, str] = field(default_factory=dict, repr=False)

    @classmethod
    def load(cls, path: Path, lang: str | None = None) -> tuple[LanguageTable, list[str]]:
        """Parse a .lng file. Malformed lines are reported and SKIPPED,
        not fatal and not table-disabling: ZHA aborted the whole scan on
        the first bad line, which turned one typo into a silently
        untranslated game. A missing file is not an error -- it's the
        identity table (English)."""
        lang = lang or path.stem
        table = cls(lang=lang)
        try:
            raw = Path(path).read_text(encoding="utf-8")
        except OSError:
            return table, []
        errors: list[str] = []
        substrings: list[tuple[str, str]] = []
        for line_no, raw_line in enumerate(raw.splitlines(), start=1):
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split("=", maxsplit=2)
            if len(parts) < 2 or not parts[0].strip():
                errors.append(f"{path.name}:{line_no}: expected 'source=translation'")
                continue
            source, translation = parts[0].strip(), parts[1].strip()
            if len(parts) == 3:
                flag = parts[2].strip()
                if flag != SUBSTR_FLAG:
                    errors.append(f"{path.name}:{line_no}: unknown flag '{flag}'")
                    continue
                if not source:
                    errors.append(f"{path.name}:{line_no}: empty fragment")
                    continue
                substrings.append((source, translation))
            else:
                key = source.lower()
                if key in table.exact:
                    errors.append(f"{path.name}:{line_no}: duplicate entry for '{source}'")
                table.exact[key] = translation
        table.substrings = tuple(substrings)
        return table, errors

    def translate(self, text: str) -> str:
        """English-first lookup: an exact hit wins outright; otherwise
        the fragment replacements run; otherwise the input returns
        unchanged. Hits are cached (ZHA's transcache) because the same
        announcements repeat every fight."""
        if not text:
            return text
        cached = self._cache.get(text)
        if cached is not None:
            return cached
        result = self.exact.get(text.lower(), text)
        if result is text:
            for source, replacement in self.substrings:
                if source in result:
                    result = result.replace(source, replacement)
        if result != text:
            self._cache[text] = result
        return result


IDENTITY = LanguageTable(lang="en")
"""Shared no-op table. Reading from it never fails and never translates
-- the explicit value for "no language content shipped"."""
