"""Tests for scripts/tariff_source_watch.py (synthetic fixtures, no network)."""

from __future__ import annotations

import copy
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = Path(__file__).parent / "fixtures" / "tariff_watch"
REAL_REGISTRY = (
    ROOT / "custom_components/alpha_ems_manager/ems/tariffs/data/registry.json"
)

spec = importlib.util.spec_from_file_location(
    "tariff_source_watch", ROOT / "scripts/tariff_source_watch.py"
)
watch_mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(watch_mod)

SUPPLIERS = ("frank-energie", "zonneplan", "tibber", "anwb-energie", "nextenergy")


def _url(s: str) -> str:
    return f"https://example.invalid/{s}"


def _registry() -> dict:
    """Invented catalogue matching the fixtures exactly."""
    return {
        "profiles": [
            {
                "supplier_id": s,
                "contract_id": "dynamic",
                "source": {"url": _url(s)},
                "components": [
                    {"kind": "purchase_markup", "value": 0.02, "unit": "eur_per_kwh"},
                    {"kind": "feed_in_markup", "value": 0.03, "unit": "eur_per_kwh"},
                    {"kind": "fixed_monthly", "value": 5.0, "unit": "eur"},
                    {"kind": "feed_in_bonus", "value": 0.1, "unit": "fraction"},
                    {"kind": "purchase_markup", "value": None, "unit": "eur_per_kwh"},
                ],
            }
            for s in SUPPLIERS
        ]
    }


def _pages(overrides: dict | None = None):
    pages = {_url(s): (FIXTURES / f"{s}.html").read_text() for s in SUPPLIERS}
    pages.update(overrides or {})

    def fetcher(url):
        page = pages[url]
        if isinstance(page, Exception):
            raise page
        return page

    return fetcher


def test_unchanged_pages_give_no_findings():
    report = watch_mod.watch(_registry(), _pages())
    assert report["findings"] == []


@pytest.mark.parametrize("supplier", SUPPLIERS)
def test_extract_amounts_ignores_script_and_reads_labels(supplier):
    amounts = watch_mod.extract_amounts(
        (FIXTURES / f"{supplier}.html").read_text(), supplier
    )
    assert amounts == {
        "purchase_markup": 0.02,
        "feed_in_markup": 0.03,
        "fixed_monthly": 5.0,
    }


@pytest.mark.parametrize("supplier", SUPPLIERS)
def test_changed_amount_is_unconfirmed_change_and_registry_untouched(supplier):
    registry = _registry()
    before = copy.deepcopy(registry)
    page = (FIXTURES / f"{supplier}.html").read_text().replace("€5,00", "€6,50")
    report = watch_mod.watch(registry, _pages({_url(supplier): page}))
    assert [
        (
            f["supplier_id"],
            f["kind"],
            f["status"],
            f["catalogue_value"],
            f["found_value"],
        )
        for f in report["findings"]
    ] == [(supplier, "fixed_monthly", "unconfirmed_change", 5.0, 6.5)]
    assert registry == before


@pytest.mark.parametrize("supplier", SUPPLIERS)
def test_unfetchable_page_is_unreadable(supplier):
    report = watch_mod.watch(_registry(), _pages({_url(supplier): OSError("down")}))
    assert [(f["supplier_id"], f["status"]) for f in report["findings"]] == [
        (supplier, "unreadable")
    ]
    assert "found_value" not in report["findings"][0]


@pytest.mark.parametrize("supplier", SUPPLIERS)
def test_page_without_amounts_is_unreadable_not_guessed(supplier):
    report = watch_mod.watch(
        _registry(), _pages({_url(supplier): "<html><body>Geen prijzen</body></html>"})
    )
    findings = report["findings"]
    assert {f["kind"] for f in findings} == {
        "purchase_markup",
        "feed_in_markup",
        "fixed_monthly",
    }
    assert all(
        f["status"] == "unreadable" and f["found_value"] is None for f in findings
    )


@pytest.mark.parametrize("supplier", SUPPLIERS)
def test_missing_single_amount_is_unreadable_only_for_that_kind(supplier):
    page = (
        (FIXTURES / f"{supplier}.html")
        .read_text()
        .replace("Terugleververgoeding", "Iets anders")
    )
    findings = watch_mod.watch(_registry(), _pages({_url(supplier): page}))["findings"]
    assert [(f["kind"], f["status"]) for f in findings] == [
        ("feed_in_markup", "unreadable")
    ]


def test_rounded_page_amount_is_not_a_change():
    profile = {
        "supplier_id": "x",
        "source": {"url": "u"},
        "components": [
            {"kind": "purchase_markup", "value": 0.01815, "unit": "eur_per_kwh"}
        ],
    }
    assert watch_mod.compare(profile, {"purchase_markup": 0.0182}, "u") == []


def test_real_registry_lists_all_five_suppliers_and_is_not_modified(tmp_path):
    registry = json.loads(REAL_REGISTRY.read_text())
    urls = watch_mod.source_urls(registry)
    assert set(urls) == set(SUPPLIERS)
    assert all(u.startswith("https://") for v in urls.values() for u in v)
    raw = REAL_REGISTRY.read_bytes()
    rc = watch_mod.main([str(REAL_REGISTRY)], lambda url: "<html></html>")
    assert rc == 1
    assert REAL_REGISTRY.read_bytes() == raw


def test_main_exit_zero_without_findings(tmp_path, capsys):
    path = tmp_path / "registry.json"
    path.write_text(json.dumps(_registry()))
    assert watch_mod.main([str(path)], _pages()) == 0
    assert json.loads(capsys.readouterr().out)["findings"] == []


def test_integration_has_no_http_client():
    for py in (ROOT / "custom_components").rglob("*.py"):
        text = py.read_text()
        assert "urllib.request" not in text and "import requests" not in text, py
