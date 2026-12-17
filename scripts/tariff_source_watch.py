"""Tariff source watch: compare supplier pages with the tariff catalogue.

Stdlib only and deliberately outside ``custom_components`` (the integration must
never open a network connection). It fetches the official source pages named in
``registry.json``, extracts the published EUR amounts and reports every
difference as an ``unconfirmed_change``. It never writes the registry.

Exit code: 0 nothing to report, 1 at least one finding. A page that cannot be
fetched, or that does not state an expected amount, is ``unreadable``: a value is
never guessed.
"""

from __future__ import annotations

import html as html_lib
import json
import re
import sys
import time
import urllib.request
from collections.abc import Callable
from pathlib import Path

REGISTRY_PATH = Path(
    "custom_components/alpha_ems_manager/ems/tariffs/data/registry.json"
)
SUPPLIERS = ("frank-energie", "zonneplan", "tibber", "anwb-energie", "nextenergy")

UNCONFIRMED_CHANGE = "unconfirmed_change"
UNREADABLE = "unreadable"

#: Tolerance when comparing: pages round (0.01815 is shown as 0.0182).
TOLERANCE = {"eur_per_kwh": 0.0001, "eur": 0.005}

_AMOUNT = r"€\s*(\d{1,3}(?:[.,]\d{1,5})?|\d+)"
_WINDOW = 80  # characters after a label in which its amount must appear

#: kind -> label regexes (lower-case text). Shared defaults, then per supplier.
_DEFAULT_LABELS: dict[str, tuple[str, ...]] = {
    "purchase_markup": (r"inkoopvergoeding", r"inkoopkosten", r"opslag"),
    "feed_in_markup": (r"terugleververgoeding",),
    "fixed_monthly": (
        r"vaste (?:leverings)?kosten",
        r"vaste vergoeding",
        r"vast bedrag",
    ),
    "feed_in_fee_per_kwh": (r"terugleverkosten", r"terugleverkosten"),
}
_SUPPLIER_LABELS: dict[str, dict[str, tuple[str, ...]]] = {
    "frank-energie": {
        "feed_in_markup": (
            r"terugleververgoeding",
            r"marktprijs plus een inkoopvergoeding",
        )
    },
    "zonneplan": {
        "feed_in_markup": (r"terugleververgoeding", r"terugleveren", r"opslag"),
        "purchase_markup": (r"inkoopvergoeding", r"opslag"),
    },
    "tibber": {"purchase_markup": (r"inkoopvergoeding", r"opslag", r"inkoopkosten")},
    "anwb-energie": {
        "purchase_markup": (r"inkoopvergoeding", r"opslag", r"inkoopkosten")
    },
    "nextenergy": {
        "purchase_markup": (r"inkoopvergoeding", r"opslag", r"inkoopkosten")
    },
}


def _labels(supplier_id: str) -> dict[str, tuple[str, ...]]:
    return {**_DEFAULT_LABELS, **_SUPPLIER_LABELS.get(supplier_id, {})}


def _text(html: str) -> str:
    no_script = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", html)
    plain = html_lib.unescape(re.sub(r"(?s)<[^>]+>", " ", no_script))
    return re.sub(r"\s+", " ", plain).lower()


def _to_float(raw: str) -> float:
    return float(raw.replace(",", "."))


def extract_amounts(html: str, supplier_id: str) -> dict[str, float]:
    """Return kind -> published EUR amount for every label found with an amount."""
    text = _text(html or "")
    found: dict[str, float] = {}
    for kind, labels in _labels(supplier_id).items():
        for label in labels:
            for match in re.finditer(label, text):
                window = text[match.end() : match.end() + _WINDOW]
                amount = re.search(_AMOUNT, window)
                if amount:
                    found[kind] = _to_float(amount.group(1))
                    break
            if kind in found:
                break
    return found


def _finding(profile, component, status, found, url, reason=None) -> dict:
    out = {
        "supplier_id": profile["supplier_id"],
        "contract_id": profile.get("contract_id"),
        "kind": component["kind"],
        "catalogue_value": component["value"],
        "found_value": found,
        "status": status,
        "source_url": url,
    }
    if reason:
        out["reason"] = reason
    return out


def compare(
    profile: dict, amounts: dict[str, float], url: str | None = None
) -> list[dict]:
    """Findings for one profile's EUR components against the extracted amounts."""
    findings = []
    for comp in profile.get("components", []):
        unit = comp.get("unit")
        if comp.get("value") is None or unit not in TOLERANCE:
            continue
        if (
            comp.get("source_url") or profile["source"]["url"]
        ) != url and url is not None:
            continue
        found = amounts.get(comp["kind"])
        if found is None:
            findings.append(
                _finding(profile, comp, UNREADABLE, None, url, "amount not found")
            )
        elif abs(found - comp["value"]) > TOLERANCE[unit]:
            findings.append(_finding(profile, comp, UNCONFIRMED_CHANGE, found, url))
    return findings


def fetch(url: str, timeout: float = 20.0, retries: int = 2) -> str:
    """GET a page; raises the last error after ``retries`` extra attempts."""
    last: Exception | None = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(
                url, headers={"User-Agent": "tariff-source-watch"}
            )
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read().decode("utf-8", errors="replace")
        except Exception as err:
            last = err
            time.sleep(min(2**attempt, 5))
    raise last  # type: ignore[misc]


def source_urls(registry: dict) -> dict[str, list[str]]:
    """supplier_id -> sorted unique source URLs (profile and component level)."""
    out: dict[str, set[str]] = {}
    for p in registry.get("profiles", []):
        urls = out.setdefault(p["supplier_id"], set())
        urls.add(p["source"]["url"])
        for c in p.get("components", []):
            if c.get("source_url"):
                urls.add(c["source_url"])
    return {k: sorted(v) for k, v in out.items()}


def watch(registry: dict, fetcher: Callable[[str], str] = fetch) -> dict:
    """Run the watch over a loaded registry; the registry is never modified."""
    urls = source_urls(registry)
    pages: dict[str, str | None] = {}
    findings: list[dict] = []
    for supplier, supplier_urls in urls.items():
        for url in supplier_urls:
            try:
                pages[url] = fetcher(url)
            except Exception as err:
                pages[url] = None
                findings.append(
                    {
                        "supplier_id": supplier,
                        "status": UNREADABLE,
                        "source_url": url,
                        "reason": f"fetch failed: {type(err).__name__}",
                    }
                )
    for p in registry.get("profiles", []):
        supplier = p["supplier_id"]
        for url in {
            c.get("source_url") or p["source"]["url"] for c in p.get("components", [])
        }:
            page = pages.get(url)
            if page is None:
                continue  # already reported as a failed fetch
            findings.extend(compare(p, extract_amounts(page, supplier), url))
    return {"sources": urls, "findings": findings}


def main(argv: list[str] | None = None, fetcher: Callable[[str], str] = fetch) -> int:
    args = sys.argv[1:] if argv is None else argv
    path = Path(args[0]) if args else REGISTRY_PATH
    report = watch(json.loads(path.read_text(encoding="utf-8")), fetcher)
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 1 if report["findings"] else 0


if __name__ == "__main__":
    sys.exit(main())
