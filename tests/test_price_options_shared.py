"""The optimizer wrapper and the shared window price-options function agree."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.ems_runtime import (
    price_options,
    registry_notice,
)
from custom_components.alpha_ems_manager.ems_runtime.price_options import (
    resolve_price_options,
)

TZ = ZoneInfo("Europe/Amsterdam")


def _terms(margin: float) -> SimpleNamespace:
    return SimpleNamespace(
        purchase_margin=margin,
        feed_in_compensation=0.002,
        feed_in_fee_per_kwh=0.003,
        feed_in_fee_fixed_month_eur=1.5,
        feed_in_floor_fraction=0.4,
        missing=(),
    )


def _starts(first: datetime, n: int = 8) -> list[datetime]:
    return [first + timedelta(minutes=15 * i) for i in range(n)]


def _patch(monkeypatch, profiles, terms) -> None:
    """Resolve each quarter to the profile whose valid_from is the latest <= date."""

    def timeline(cfg, tz):
        def resolutions(starts):
            out = []
            for s in starts:
                d = s.astimezone(tz).date()
                valid = [p for p in profiles if p.valid_from <= d]
                out.append(SimpleNamespace(profile=valid[-1] if valid else None))
            return out

        return SimpleNamespace(
            resolutions=resolutions, local_date=lambda s: s.astimezone(tz).date()
        )

    monkeypatch.setattr(registry_notice, "resolve_timeline", timeline)
    monkeypatch.setattr(
        registry_notice, "profile_terms_excl_vat", lambda p: terms[p.valid_from]
    )


P1 = SimpleNamespace(valid_from=date(2026, 1, 1))
P2 = SimpleNamespace(valid_from=date(2027, 1, 1))


def test_plain_window_equals_shared() -> None:
    cfg = SimpleNamespace(tariff_rules_from="", supplier_id="")
    starts = _starts(datetime(2026, 6, 1, 10, tzinfo=UTC))
    assert ems_runner._tariff_options(cfg, TZ, starts) == resolve_price_options(
        cfg, starts, TZ
    )
    assert resolve_price_options(cfg, starts, TZ).profile_terms == ()


def test_single_profile_window_equals_shared(monkeypatch) -> None:
    _patch(monkeypatch, [P1], {P1.valid_from: _terms(0.011)})
    cfg = SimpleNamespace(tariff_rules_from="", supplier_id="acme")
    starts = _starts(datetime(2026, 6, 1, 10, tzinfo=UTC))
    opts = ems_runner._tariff_options(cfg, TZ, starts)
    assert opts == resolve_price_options(cfg, starts, TZ)
    assert len(opts.profile_terms) == 1
    assert opts.profile_terms[0][1] == 0.011


def test_year_crossing_window_equals_shared(monkeypatch) -> None:
    _patch(
        monkeypatch,
        [P1, P2],
        {P1.valid_from: _terms(0.011), P2.valid_from: _terms(0.02)},
    )
    cfg = SimpleNamespace(tariff_rules_from="", supplier_id="acme")
    starts = _starts(datetime(2026, 12, 31, 22, 30, tzinfo=UTC))
    opts = ems_runner._tariff_options(cfg, TZ, starts)
    assert opts == resolve_price_options(cfg, starts, TZ)
    assert [row[0] for row in opts.profile_terms] == [P1.valid_from, P2.valid_from]


def test_missing_profile_and_missing_component_are_unresolved(monkeypatch) -> None:
    bad = SimpleNamespace(**{**vars(_terms(0.01)), "missing": ("margin",)})
    _patch(monkeypatch, [P2], {P2.valid_from: bad})
    cfg = SimpleNamespace(tariff_rules_from="", supplier_id="acme")
    starts = _starts(datetime(2026, 12, 31, 22, 30, tzinfo=UTC))
    opts = ems_runner._tariff_options(cfg, TZ, starts)
    assert opts == resolve_price_options(cfg, starts, TZ)
    assert opts.profile_terms == ()
    assert opts.unresolved_profile_dates == (date(2026, 12, 31), date(2027, 1, 1))


def test_wrapper_delegates_with_swapped_argument_order(monkeypatch) -> None:
    seen = {}

    def fake(cfg, starts=None, tz=None):
        seen.update(cfg=cfg, starts=starts, tz=tz)
        return "sentinel"

    monkeypatch.setattr(price_options, "resolve_price_options", fake)
    starts = _starts(datetime(2026, 6, 1, tzinfo=UTC), 2)
    assert ems_runner._tariff_options("cfg", TZ, starts) == "sentinel"
    assert seen == {"cfg": "cfg", "starts": starts, "tz": TZ}


@pytest.mark.parametrize("starts", [None, []])
def test_no_window_uses_the_current_instant(monkeypatch, starts) -> None:
    _patch(monkeypatch, [P1], {P1.valid_from: _terms(0.011)})
    monkeypatch.setattr(
        price_options.dt_util, "now", lambda: datetime(2026, 6, 1, 10, tzinfo=UTC)
    )
    cfg = SimpleNamespace(tariff_rules_from="", supplier_id="acme")
    assert len(resolve_price_options(cfg, starts, TZ).profile_terms) == 1
