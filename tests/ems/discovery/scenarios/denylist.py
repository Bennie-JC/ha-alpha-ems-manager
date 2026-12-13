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
)

_PATTERNS = tuple((t, re.compile(t, re.IGNORECASE)) for t in DENYLIST_TOKENS)


def find_denied(text: str) -> list[str]:
    """Return the deny-list tokens that match ``text`` (empty when clean)."""
    return [token for token, rx in _PATTERNS if rx.search(text)]
