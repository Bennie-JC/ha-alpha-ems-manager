"""Shared brand deny-list for source-grep tests (public repo: no real brands).

Tokens are lower-case, generic real brand/vendor names and hostname/address
patterns. Fixtures and classifier sources must never contain them.
"""

from __future__ import annotations

import re

DENYLIST_TOKENS: tuple[str, ...] = (
    "victron",
    "solaredge",
    "enphase",
    "fronius",
    "huawei",
    "sma solar",
    "growatt",
    "goodwe",
    "sungrow",
    "tesla",
    "powerwall",
    "zendure",
    "sessy",
    "easee",
    "zappi",
    "daikin",
    "mitsubishi",
    "toshiba",
    "homewizard",
    "tibber",
    "frank energie",
    "nibe",
    "vaillant",
    r"\bapc\b",
    "eaton",
    "p1meter",
    r"\.local\b",
    r"\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b",
    r"\bhttps?://",
    r"[\w.+-]+@[\w-]+\.[a-z]{2,}",
    # Real-looking identifiers: inverter serials, MAC addresses, coordinates,
    # postcodes and street names must never enter a fixture.
    r"(?<![a-z0-9])al\d{8,}",
    r"\b[0-9a-f]{2}(?:[:-][0-9a-f]{2}){5}\b",
    r"\b\d{1,3}\.\d{4,}\b",
    r"\b[1-9]\d{3}\s?[a-z]{2}\b",
    r"\b\w*(?:straat|laan|steeg|gracht|street|avenue)\b",
)

_PATTERNS = tuple((t, re.compile(t, re.IGNORECASE)) for t in DENYLIST_TOKENS)


def find_denied(text: str) -> list[str]:
    """Return the deny-list tokens that match ``text`` (empty when clean)."""
    return [token for token, rx in _PATTERNS if rx.search(text)]


def find_denied_in_json(doc: object) -> list[tuple[str, str]]:
    """``(string, token)`` pairs for every denied token in a decoded JSON document.

    Keys and values are scanned, so JSON register fixtures are held to the
    same deny-list as the Python scenario catalog.
    """
    hits: list[tuple[str, str]] = []
    stack = [doc]
    while stack:
        item = stack.pop()
        if isinstance(item, str):
            hits.extend((item, t) for t in find_denied(item))
        elif isinstance(item, dict):
            for key, value in item.items():
                stack.append(str(key))
                stack.append(value)
        elif isinstance(item, (list, tuple)):
            stack.extend(item)
    return hits
