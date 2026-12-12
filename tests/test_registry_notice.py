"""Supplier profile in the runner and its repair issue (notification only)."""

from __future__ import annotations

import copy
import json
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.const import DOMAIN
from custom_components.alpha_ems_manager.ems.tariffs.registry import load_registry
from custom_components.alpha_ems_manager.ems_runtime import registry_notice
from custom_components.alpha_ems_manager.ems_runtime.registry_notice import (
    ISSUE_ID,
    profile_terms_excl_vat,
    resolve_supplier,
    sync_registry_issue,
)

BUNDLED = (
    Path(ems_runner.__file__).parent / "ems" / "tariffs" / "data" / "registry.json"
)


def _registry(v2: bool = False, confirmed: bool = True):
    doc = json.loads(BUNDLED.read_text(encoding="utf-8"))
    base = next(
        p
        for p in doc["profiles"]
        if p["supplier_id"] == "zonneplan" and p["valid_to"] is None
    )
    first = copy.deepcopy(base)
    first["valid_from"] = "2027-01-01"
    first["valid_to"] = "2027-06-01" if v2 else None
    for comp in first["components"]:
        comp["confirmed"] = confirmed
    profiles = [first]
    if v2:
        second = copy.deepcopy(first)
        second["version"] = 2
        second["valid_from"] = "2027-06-01"
        second["valid_to"] = None
        profiles.append(second)
    doc["profiles"] = profiles
    return load_registry(doc)


def _cfg(**kw):
    base = {
        "tariff_rules_from": "2027-01-01",
        "energy_tax_eur_kwh": 0.1,
        "supplier_id": "zonneplan",
        "contract_id": "dynamic",
        "user_terms": {
            "confirmed_profile_version": 1,
            "confirmed_conditions": ["daytime_positive_price"],
        },
    }
    return SimpleNamespace(**{**base, **kw})


@pytest.fixture
def at():
    def _at(day: date, registry):
        stack.enter_context(
            patch.object(
                registry_notice.dt_util,
                "now",
                lambda: datetime.combine(day, datetime.min.time()),
            )
        )
        stack.enter_context(
            patch.object(registry_notice, "_registry", lambda: registry)
        )

    from contextlib import ExitStack

    with ExitStack() as stack:
        yield _at


@pytest.fixture
def spies():
    with (
        patch.object(registry_notice.ir, "async_create_issue") as create,
        patch.object(registry_notice.ir, "async_delete_issue") as delete,
    ):
        yield create, delete


def _coord(cfg):
    return SimpleNamespace(
        hass=MagicMock(data={}), entry=SimpleNamespace(entry_id="e1"), config=cfg
    )


def test_no_supplier_leaves_options_unchanged():
    cfg = _cfg(supplier_id="", contract_id="")
    opts = ems_runner._tariff_options(cfg)
    assert opts is not None
    assert opts.purchase_margin_eur_kwh is None
    assert opts.export_adjustment_eur_kwh is None


def test_resolved_profile_sets_margin_and_adjustment(at):
    at(date(2027, 2, 1), _registry())
    opts = ems_runner._tariff_options(_cfg())
    assert opts.purchase_margin_eur_kwh == 0.0
    # 0.1 bonus minus the 0.02 per-kWh fee; the energy tax stays the user's.
    assert opts.export_adjustment_eur_kwh == pytest.approx(0.08)
    assert opts.energy_tax_eur_kwh == 0.1


def test_a_bonus_without_a_confirmed_condition_never_counts(at):
    at(date(2027, 2, 1), _registry())
    cfg = _cfg(user_terms={"confirmed_profile_version": 1})
    assert ems_runner._tariff_options(cfg).export_adjustment_eur_kwh == (
        pytest.approx(-0.02)
    )


def test_tax_and_vat_applied_once(at):
    from zoneinfo import ZoneInfo

    from custom_components.alpha_ems_manager.ems.tariffs.from_options import (
        prices_for_quarters,
    )

    at(date(2027, 2, 1), _registry())
    opts = ems_runner._tariff_options(_cfg())
    start = datetime(2027, 2, 1, 12, tzinfo=ZoneInfo("UTC"))
    imp, exp = prices_for_quarters([0.10], [start], opts, ZoneInfo("Europe/Amsterdam"))
    assert imp == [pytest.approx((0.10 + 0.0 + 0.1) * 1.21)]
    assert exp == [pytest.approx(0.10 + 0.08)]


def test_unresolved_profile_keeps_the_plain_path(at):
    at(date(2027, 2, 1), _registry())
    opts = ems_runner._tariff_options(_cfg(contract_id="unknown"))
    assert opts.purchase_margin_eur_kwh is None


def test_unconfirmed_components_are_not_priced():
    profile = _registry(confirmed=False).profiles[0]
    assert profile_terms_excl_vat(profile) == (0.0, 0.0)


def test_changed_version_keeps_old_profile_and_raises_one_issue(at, spies):
    create, delete = spies
    at(date(2027, 7, 1), _registry(v2=True))
    cfg = _cfg()
    res = resolve_supplier(cfg)
    assert res.needs_confirmation and res.profile.version == 1
    assert ems_runner._tariff_options(cfg).export_adjustment_eur_kwh == pytest.approx(
        0.08
    )
    coord = _coord(cfg)
    sync_registry_issue(coord)
    sync_registry_issue(coord)
    assert create.call_count == 1
    args, kwargs = create.call_args
    assert args[1:] == (DOMAIN, ISSUE_ID)
    assert kwargs["translation_key"] == "supplier_profile"
    delete.assert_not_called()


def test_confirming_deletes_the_issue(at, spies):
    create, delete = spies
    at(date(2027, 7, 1), _registry(v2=True))
    coord = _coord(_cfg())
    sync_registry_issue(coord)
    coord.config = _cfg(user_terms={"confirmed_profile_version": 2})
    sync_registry_issue(coord)
    sync_registry_issue(coord)
    assert create.call_count == 1
    assert delete.call_count == 1


def test_removing_the_supplier_deletes_the_issue(at, spies):
    _, delete = spies
    at(date(2027, 7, 1), _registry(v2=True))
    coord = _coord(_cfg())
    sync_registry_issue(coord)
    coord.config = _cfg(supplier_id="", contract_id="")
    sync_registry_issue(coord)
    assert delete.call_count == 1


def test_no_supplier_touches_nothing(spies):
    create, delete = spies
    coord = _coord(_cfg(supplier_id="", contract_id=""))
    sync_registry_issue(coord)
    create.assert_not_called()
    delete.assert_not_called()
    assert coord.hass.data == {registry_notice._LAST_KEY: {}} or coord.hass.data == {}


def test_a_bare_coordinator_is_a_noop(spies):
    create, delete = spies
    sync_registry_issue(SimpleNamespace())
    create.assert_not_called()
    delete.assert_not_called()


def test_malformed_terms_fall_back_to_the_plain_path(at):
    at(date(2027, 2, 1), _registry())
    assert resolve_supplier(_cfg(user_terms={"overrides": "x"})) is None


async def test_bundled_registry_is_never_read_inside_the_event_loop(monkeypatch):
    """Priming loads off the loop; afterwards resolving reads only the cache."""
    import threading
    from pathlib import Path

    loop_thread = threading.get_ident()
    real = Path.read_text
    reads: list[int] = []

    def spy(self, *a, **kw):
        if self.name == "registry.json":
            reads.append(threading.get_ident())
        return real(self, *a, **kw)

    class _Hass:
        async def async_add_executor_job(self, func, *args):
            import asyncio

            return await asyncio.to_thread(func, *args)

    monkeypatch.setattr(registry_notice, "_BUNDLED", None)
    monkeypatch.setattr(Path, "read_text", spy)
    with pytest.raises(OSError, match="not loaded"):
        registry_notice._registry()  # unprimed: no disk read in the loop
    assert reads == []
    await registry_notice.async_prime_registry(_Hass())
    assert len(reads) == 1 and reads[0] != loop_thread
    registry_notice._registry()
    await registry_notice.async_prime_registry(_Hass())
    assert len(reads) == 1  # cached
