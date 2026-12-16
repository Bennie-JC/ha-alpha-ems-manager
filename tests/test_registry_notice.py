"""Supplier profile in the runner and its repair issue (notification only)."""

from __future__ import annotations

import copy
import dataclasses
import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import ClassVar
from unittest.mock import MagicMock, patch

import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.const import DOMAIN
from custom_components.alpha_ems_manager.ems.tariffs.registry import (
    load_registry,
    profile_at,
)
from custom_components.alpha_ems_manager.ems_runtime import registry_notice
from custom_components.alpha_ems_manager.ems_runtime.registry_notice import (
    ISSUE_ID,
    ProfileTerms,
    profile_terms_excl_vat,
    resolve_supplier,
    resolve_timeline,
    sync_registry_issue,
)

BUNDLED = (
    Path(ems_runner.__file__).parent / "ems" / "tariffs" / "data" / "registry.json"
)


def _markup_component() -> dict:
    """A confirmed mandatory import margin of 0.0 (keeps expected prices)."""
    return {
        "kind": "purchase_markup",
        "value": 0.0,
        "unit": "eur_per_kwh",
        "incl_vat": False,
        "condition": None,
        "confirmed": True,
        "source_url": "https://example.invalid/proof",
        "source_date": "2026-11-01",
    }


def _registry(v2: bool = False, confirmed: bool = True, with_markup: bool = True):
    doc = json.loads(BUNDLED.read_text(encoding="utf-8"))
    base = next(
        p
        for p in doc["profiles"]
        if p["supplier_id"] == "zonneplan" and p["valid_to"] is None
    )
    first = copy.deepcopy(base)
    first["version"] = 1
    first["valid_from"] = "2027-01-01"
    first["valid_to"] = "2027-06-01" if v2 else None
    # The bundled purchase fee is replaced by a test margin of 0.0 (or none),
    # which keeps the expected prices below independent of registry data.
    first["components"] = [
        c for c in first["components"] if c["kind"] != "purchase_markup"
    ]
    if with_markup:
        first["components"].append(_markup_component())
    for comp in first["components"]:
        comp["confirmed"] = confirmed
        comp.pop("status", None)  # derived from ``confirmed`` again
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
            "confirmations": [
                {
                    "version": 1,
                    "valid_from": "2027-01-01",
                    "components": [],
                    "conditions": ["daytime_positive_price"],
                }
            ]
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
    assert opts.unresolved_profile_dates == ()
    _, margin, compensation, fee, fixed, _ = opts.profile_terms[0]
    assert margin == 0.0
    # The 0.1 bonus is a fraction, not a flat amount: nothing added; the 0.02
    # purchase compensation is paid out; the energy tax stays the user's.
    assert compensation == pytest.approx(0.02)
    assert fee == pytest.approx(0.0)
    assert fixed == 0.0
    assert opts.energy_tax_eur_kwh == 0.1


def test_a_bonus_without_a_confirmed_condition_never_counts(at):
    at(date(2027, 2, 1), _registry())
    cfg = _cfg(user_terms={"confirmed_profile_version": 1})
    opts = ems_runner._tariff_options(cfg)
    assert opts.profile_terms[0][2] == pytest.approx(0.02)
    assert opts.profile_terms[0][3] == pytest.approx(0.0)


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
    assert exp == [pytest.approx(0.10 + 0.02)]


def test_unresolved_profile_keeps_the_plain_path(at):
    at(date(2027, 2, 1), _registry())
    opts = ems_runner._tariff_options(_cfg(contract_id="unknown"))
    assert opts.profile_terms == ()
    assert opts.unresolved_profile_dates == (date(2027, 2, 1),)


def test_unconfirmed_components_are_not_priced():
    profile = _registry(confirmed=False).profiles[0]
    terms = profile_terms_excl_vat(profile)
    assert dataclasses.replace(
        terms, unconfirmed=(), unconfirmed_non_blocking=()
    ) == ProfileTerms(None, 0.0, 0.0, 0.0, missing=("purchase_markup",))


def test_fixed_monthly_fee_is_separate_and_never_per_kwh(at):
    from dataclasses import replace
    from zoneinfo import ZoneInfo

    from custom_components.alpha_ems_manager.ems.tariffs.from_options import (
        prices_for_quarters,
    )

    reg = _registry()
    prof = reg.profiles[0]
    fixed = replace(prof.components[0], kind="feed_in_fee_fixed_month", value=1.5)
    prof = replace(prof, components=(*prof.components, fixed))
    terms = profile_terms_excl_vat(prof)
    assert terms.feed_in_fee_fixed_month_eur == pytest.approx(1.5)
    assert terms.feed_in_fee_per_kwh == pytest.approx(0.0)
    assert terms.feed_in_compensation == pytest.approx(0.02)
    start = datetime(2027, 2, 1, 12, tzinfo=ZoneInfo("UTC"))
    tz = ZoneInfo("Europe/Amsterdam")
    base = ems_runner.options_from_config(_cfg())
    with_fixed = replace(base, feed_in_fee_fixed_month_eur=1.5)
    assert prices_for_quarters([0.1], [start], with_fixed, tz) == prices_for_quarters(
        [0.1], [start], base, tz
    )


def test_resolution_exposes_the_fixed_monthly_fee(at):
    at(date(2027, 2, 1), _registry())
    assert resolve_supplier(_cfg()).feed_in_fee_fixed_month_eur == 0.0


def test_bundled_profiles_price_like_the_folded_adjustment():
    from zoneinfo import ZoneInfo

    from custom_components.alpha_ems_manager.ems.tariffs.from_options import (
        TariffOptions,
        prices_for_quarters,
    )

    doc = json.loads(BUNDLED.read_text(encoding="utf-8"))
    reg = load_registry(doc)
    market = [-0.05, 0.0, 0.1, 0.3]
    tz = ZoneInfo("Europe/Amsterdam")
    starts = [datetime(2027, 2, 1, 12, 15 * i, tzinfo=tz) for i in range(4)]
    for prof in reg.profiles:
        t = profile_terms_excl_vat(prof)
        for user_fee, floor in ((0.0, None), (0.01, None), (0.01, 0.0)):
            common = {
                "rules_from": date(2027, 1, 1),
                "energy_tax_eur_kwh": 0.1,
                "export_floor_eur_kwh": floor,
                "feed_in_fee_eur_kwh": user_fee,
                "purchase_margin_eur_kwh": t.purchase_margin,
            }
            new = TariffOptions(
                **common,
                export_adjustment_eur_kwh=t.feed_in_compensation,
                feed_in_fee_profile_eur_kwh=t.feed_in_fee_per_kwh,
            )
            old = TariffOptions(
                **common,
                export_adjustment_eur_kwh=t.feed_in_compensation
                - t.feed_in_fee_per_kwh,
            )
            ni, ne = prices_for_quarters(market, starts, new, tz)
            oi, oe = prices_for_quarters(market, starts, old, tz)
            assert ni == oi
            assert ne == pytest.approx(oe, abs=1e-12)


def test_changed_version_keeps_old_profile_and_raises_one_issue(at, spies):
    create, delete = spies
    at(date(2027, 7, 1), _registry(v2=True))
    cfg = _cfg()
    res = resolve_supplier(cfg)
    assert res.needs_confirmation and res.profile.version == 1
    assert ems_runner._tariff_options(cfg).profile_terms[0][2] == 0.02
    coord = _coord(cfg)
    sync_registry_issue(coord)
    sync_registry_issue(coord)
    assert create.call_count == 1
    args, kwargs = create.call_args
    assert args[1:] == (DOMAIN, ISSUE_ID)
    assert kwargs["translation_key"] == "supplier_profile"
    ph = kwargs["translation_placeholders"]
    assert {"compensation", "costs", "conditional_bonus"} <= set(ph)
    assert "feed_in_markup" in ph["compensation"] or ph["compensation"] == "-"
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


def test_resolve_timeline_follows_config_and_degrades_to_empty(at):
    from datetime import UTC, datetime
    from zoneinfo import ZoneInfo

    tz = ZoneInfo("Europe/Amsterdam")
    start = datetime(2027, 7, 1, 10, 0, tzinfo=UTC)
    at(date(2027, 7, 1), _registry())
    assert resolve_timeline(_cfg(), tz).at(start).profile is not None
    bad = resolve_timeline(_cfg(user_terms={"overrides": "x"}), tz)
    assert bad.at(start).profile is None
    none = resolve_timeline(_cfg(supplier_id="", contract_id=""), tz)
    assert none.at(start).profile is None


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
        config = SimpleNamespace(path=lambda *parts: str(Path("/nonexistent", *parts)))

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


class _ThreadHass:
    """Hass double that runs executor jobs in a thread and records the path."""

    def __init__(self, override: Path) -> None:
        self.override = override
        self.config = SimpleNamespace(path=self._path)

    def _path(self, *parts: str) -> str:
        assert parts == ("alpha_ems_manager", "registry_override.json")
        return str(self.override)

    async def async_add_executor_job(self, func, *args):
        import asyncio

        return await asyncio.to_thread(func, *args)


def _override_doc() -> dict:
    doc = json.loads(BUNDLED.read_text(encoding="utf-8"))
    doc["data_version"] = 987654
    return doc


def _reset(monkeypatch) -> None:
    monkeypatch.setattr(registry_notice, "_BUNDLED", None)
    monkeypatch.setattr(
        registry_notice, "_STATE", registry_notice.RegistryState("none", "x")
    )


async def test_valid_override_replaces_bundled_and_is_read_off_the_loop(
    monkeypatch, tmp_path
):
    import threading

    path = tmp_path / "registry_override.json"
    path.write_text(json.dumps(_override_doc()), encoding="utf-8")
    before = path.read_bytes()
    loop_thread = threading.get_ident()
    real = Path.read_text
    reads: list[int] = []

    def spy(self, *a, **kw):
        if self.name == "registry_override.json":
            reads.append(threading.get_ident())
        return real(self, *a, **kw)

    _reset(monkeypatch)
    monkeypatch.setattr(Path, "read_text", spy)
    hass = _ThreadHass(path)
    registry = await registry_notice.async_load_registry(hass)
    assert registry.data_version == 987654
    assert registry_notice.registry_state() == registry_notice.RegistryState(
        "override", None
    )
    assert len(reads) == 1 and reads[0] != loop_thread
    assert path.read_bytes() == before  # only read, never written


@pytest.mark.parametrize(
    ("content", "reason"),
    [
        (None, "override_missing"),
        ("{not json", "override_invalid"),
        (b"\xff\xfe", "override_invalid"),
        (json.dumps({"schema_version": 1}), "override_invalid"),
        ("DIR", "override_unreadable"),
    ],
)
async def test_bad_override_falls_back_to_bundled_with_a_reason(
    monkeypatch, tmp_path, content, reason
):
    path = tmp_path / "registry_override.json"
    if content == "DIR":
        path.mkdir()
    elif isinstance(content, bytes):
        path.write_bytes(content)
    elif content is not None:
        path.write_text(content, encoding="utf-8")
    _reset(monkeypatch)
    registry = await registry_notice.async_load_registry(_ThreadHass(path))
    assert registry.data_version != 987654
    assert registry == load_registry(json.loads(BUNDLED.read_text(encoding="utf-8")))
    assert registry_notice.registry_state() == registry_notice.RegistryState(
        "bundled", reason
    )


@pytest.mark.parametrize(
    ("content", "reason", "level"),
    [
        (None, "override_missing", "DEBUG"),
        ("{not json", "override_invalid", "WARNING"),
        ("DIR", "override_unreadable", "WARNING"),
    ],
)
async def test_override_ignored_log_level_depends_on_reason(
    monkeypatch, tmp_path, caplog, content, reason, level
):
    path = tmp_path / "registry_override.json"
    if content == "DIR":
        path.mkdir()
    elif content is not None:
        path.write_text(content, encoding="utf-8")
    _reset(monkeypatch)
    caplog.set_level("DEBUG", logger=registry_notice.__name__)
    await registry_notice.async_load_registry(_ThreadHass(path))
    records = [r for r in caplog.records if "Registry override ignored" in r.message]
    assert [r.levelname for r in records] == [level]
    assert reason in records[0].message
    assert registry_notice.registry_state().reason == reason


async def test_schema_invalid_override_is_not_relaxed(monkeypatch, tmp_path):
    doc = _override_doc()
    doc["profiles"][0]["valid_from"] = "not-a-date"
    path = tmp_path / "registry_override.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    _reset(monkeypatch)
    registry = await registry_notice.async_load_registry(_ThreadHass(path))
    assert registry.data_version != 987654
    assert registry_notice.registry_state().reason == "override_invalid"


async def test_corrupt_bundled_does_not_raise_and_resolves_none(
    monkeypatch, tmp_path, caplog
):
    bad = tmp_path / "bundled.json"
    bad.write_text("{broken", encoding="utf-8")
    monkeypatch.setattr(
        "custom_components.alpha_ems_manager.ems.tariffs.registry.BUNDLED_PATH", bad
    )
    _reset(monkeypatch)
    hass = _ThreadHass(tmp_path / "absent.json")
    await registry_notice.async_prime_registry(hass)  # must not raise
    assert registry_notice.registry_state() == registry_notice.RegistryState(
        "none", "bundled_unreadable"
    )
    assert resolve_supplier(_cfg(supplier_id="zonneplan", contract_id="x")) is None
    with pytest.raises(OSError, match="not loaded"):
        await registry_notice.async_load_registry(hass)
    assert "unreadable" in caplog.text


def _hass_without_config() -> SimpleNamespace:
    """No ``config`` and no ``data``: only the executor of a bare runner double."""

    async def run_job(func, *args):
        return func(*args)

    return SimpleNamespace(async_add_executor_job=run_job)


@pytest.mark.parametrize("with_config", [True, False])
async def test_prime_without_storage_keeps_bundled_and_never_raises(
    monkeypatch, tmp_path, caplog, with_config
):
    """A hass without ``data`` (no ``Store`` possible) uses the real
    ``RegistryCache``: the prime skips the cache, keeps the bundled registry and
    does not mark the entry checked, so a later real prime still reads it."""
    _reset(monkeypatch)
    monkeypatch.setattr(registry_notice, "_CACHE_CHECKED", set())
    monkeypatch.setattr(registry_notice, "_NO_STORE_LOGGED", False)
    hass = _ThreadHass(tmp_path / "absent.json") if with_config else None
    hass = hass or _hass_without_config()
    assert not hasattr(hass, "data")
    caplog.set_level("DEBUG", logger=registry_notice.__name__)
    await registry_notice.async_prime_registry(hass, "e1")  # first prime
    await registry_notice.async_prime_registry(hass, "e2")  # already primed
    assert registry_notice.registry_state().source == "bundled"
    assert registry_notice._registry().data_version == _bundled_version()
    assert not registry_notice._CACHE_CHECKED
    assert caplog.text.count("bundled registry kept") == 1


# --- tariff_registry_invalid issue and diagnostics block -------------------------


def _with_state(source, reason):
    from custom_components.alpha_ems_manager.ems.tariffs.registry import RegistryState

    return patch.object(
        registry_notice, "_STATE", RegistryState(source=source, reason=reason)
    )


def test_bad_override_raises_one_invalid_issue(spies):
    create, _delete = spies
    coord = _coord(_cfg(supplier_id="", contract_id=""))
    with _with_state("bundled", "override_invalid"):
        sync_registry_issue(coord)
        sync_registry_issue(coord)
        health = registry_notice.registry_health(coord.config, date(2027, 7, 1))
    assert create.call_count == 1
    args, kwargs = create.call_args
    assert args[1:] == (DOMAIN, "tariff_registry_invalid")
    assert kwargs["translation_key"] == "tariff_registry_invalid"
    assert kwargs["translation_placeholders"] == {"reason": "override_invalid"}
    assert health == {
        "source": "bundled",
        "valid": False,
        "expired": False,
        "reason": "override_invalid",
        "uncertain": ["energy_tax_eur_kwh", "tax_reduction_eur_year"],
        "any_uncertain": True,
        "profile_fields": {"current": None, "year_2027": None},
    }


def test_valid_registry_deletes_the_invalid_issue(spies):
    create, delete = spies
    coord = _coord(_cfg(supplier_id="", contract_id=""))
    with _with_state("none", "bundled_unreadable"):
        sync_registry_issue(coord)
    with _with_state("override", None):
        sync_registry_issue(coord)
        sync_registry_issue(coord)
        assert registry_notice.registry_health(coord.config, date(2027, 7, 1))["valid"]
    assert create.call_count == 1
    assert delete.call_count == 1


def test_missing_override_file_is_not_an_error(spies):
    create, delete = spies
    coord = _coord(_cfg(supplier_id="", contract_id=""))
    with _with_state("bundled", "override_missing"):
        sync_registry_issue(coord)
    create.assert_not_called()
    delete.assert_not_called()


def test_health_reports_expired_profile_without_contents(at):
    at(date(2027, 7, 1), _registry(v2=True))
    with (
        _with_state("bundled", None),
        patch.object(registry_notice, "_BUNDLED", _registry(v2=True)),
    ):
        health = registry_notice.registry_health(_cfg(), date(2027, 7, 1))
    assert set(health) == {
        "source",
        "valid",
        "expired",
        "reason",
        "uncertain",
        "any_uncertain",
        "profile_fields",
    }
    assert health["expired"] is True and health["valid"] is True


def test_unconfirmed_components_are_listed_by_kind_without_changing_prices():
    registry = _registry(confirmed=False)
    terms = profile_terms_excl_vat(registry.profiles[0])
    assert terms.unconfirmed
    assert list(terms.unconfirmed) == sorted(set(terms.unconfirmed))
    # prices stay numerically the same as before: skipped means 0.0 of the sum
    assert terms.missing == ("purchase_markup",)
    assert (
        terms.purchase_margin or 0.0,
        terms.feed_in_compensation,
        terms.feed_in_fee_per_kwh,
        terms.feed_in_fee_fixed_month_eur,
    ) == (0.0, 0.0, 0.0, 0.0)
    confirmed = profile_terms_excl_vat(_registry(confirmed=True).profiles[0])
    assert confirmed.unconfirmed == ()


def test_health_lists_unconfirmed_profile_kinds_and_no_amounts(at):
    at(date(2027, 7, 1), _registry(confirmed=False))
    with (
        _with_state("bundled", None),
        patch.object(registry_notice, "_BUNDLED", _registry(confirmed=False)),
    ):
        health = registry_notice.registry_health(_cfg(), date(2027, 7, 1))
    assert health["any_uncertain"] is True
    assert "feed_in_bonus" in health["uncertain"]
    assert "energy_tax_eur_kwh" in health["uncertain"]
    assert all(isinstance(k, str) for k in health["uncertain"])


def test_unconfirmed_skip_leaves_confirmed_values_numerically_unchanged():
    all_ok = _registry(confirmed=True).profiles[0]
    mixed = dataclasses.replace(
        all_ok,
        components=tuple(
            dataclasses.replace(c, confirmed=(i % 2 == 0))
            for i, c in enumerate(all_ok.components)
        ),
    )
    only_confirmed = dataclasses.replace(
        all_ok, components=tuple(c for c in mixed.components if c.confirmed)
    )
    got = profile_terms_excl_vat(mixed)
    ref = profile_terms_excl_vat(only_confirmed)
    assert dataclasses.replace(got, unconfirmed=(), unconfirmed_non_blocking=()) == ref
    assert got.unconfirmed == tuple(
        sorted({c.kind for c in mixed.components if not c.confirmed})
    )


# --- #1175: price supplier repair issue ----------------------------------------


def _price_coord(cfg, store=True):
    coord = _coord(cfg)
    coord.price_store = object()
    coord.price_service = object() if store else None
    coord.priced_quarters_error = None
    coord.tariff_rules_missing = False
    return coord


def test_price_supplier_unresolved_issue_raised_and_cleared(at, spies):
    create, delete = spies
    at(date(2027, 2, 1), _registry())
    coord = _price_coord(_cfg(contract_id="no-such-contract"))
    registry_notice.sync_price_supplier_issue(coord)
    registry_notice.sync_price_supplier_issue(coord)
    assert create.call_count == 1
    assert create.call_args.args[2] == "price_supplier_unresolved_e1"
    assert create.call_args.kwargs["translation_key"] == "price_supplier_unresolved"
    coord.config = _cfg()
    registry_notice.sync_price_supplier_issue(coord)
    registry_notice.sync_price_supplier_issue(coord)
    assert delete.call_count == 1
    assert create.call_count == 1


def test_no_supplier_raises_no_price_issue(at, spies):
    create, delete = spies
    at(date(2027, 2, 1), _registry())
    coord = _price_coord(_cfg(supplier_id="", contract_id=""))
    registry_notice.sync_price_supplier_issue(coord)
    create.assert_not_called()
    delete.assert_not_called()


def test_beta61_state_supplier_set_empty_date_raises_no_issue(at, spies):
    create, _ = spies
    at(date(2027, 2, 1), _registry())
    coord = _price_coord(_cfg(tariff_rules_from=""))
    registry_notice.sync_price_supplier_issue(coord)
    create.assert_not_called()


def test_unload_clears_the_price_issue_and_state(at, spies):
    create, delete = spies
    at(date(2027, 2, 1), _registry())
    coord = _price_coord(_cfg(contract_id="no-such-contract"))
    registry_notice.sync_price_supplier_issue(coord)
    registry_notice.clear_price_supplier_issue(coord.hass, "e1")
    assert delete.call_args.args[2] == "price_supplier_unresolved_e1"
    registry_notice.sync_price_supplier_issue(coord)
    assert create.call_count == 2


def test_health_flags_configured_supplier_without_resolvable_profile(at):
    at(date(2027, 7, 1), _registry())
    with (
        _with_state("bundled", None),
        patch.object(registry_notice, "_BUNDLED", _registry()),
    ):
        health = registry_notice.registry_health(
            _cfg(contract_id="no_such_contract"), date(2027, 7, 1)
        )
        none_set = registry_notice.registry_health(
            _cfg(supplier_id="", contract_id=""), date(2027, 7, 1)
        )
    assert health["any_uncertain"] is True
    assert "unconfirmed_supplier_profile" in health["uncertain"]
    assert "unconfirmed_supplier_profile" not in none_set["uncertain"]


def test_health_lists_field_status_for_current_and_2027_profile(at):
    registry = _registry(confirmed=False)
    at(date(2026, 12, 1), registry)
    with (
        _with_state("bundled", None),
        patch.object(registry_notice, "_BUNDLED", registry),
    ):
        health = registry_notice.registry_health(_cfg(), date(2027, 1, 5))
        before = registry_notice.registry_health(_cfg(), date(2026, 12, 1))
        none = registry_notice.registry_health(
            _cfg(supplier_id="", contract_id=""), date(2027, 1, 5)
        )
    fields = health["profile_fields"]
    assert fields["current"]["version"] == 1
    assert fields["current"]["profile_confirmed"] is True
    assert {r["status"] for r in fields["current"]["fields"]} == {"unconfirmed"}
    assert fields["year_2027"] == fields["current"]
    # before 2027 there is no profile today, but the 2027 one is still reported
    assert before["profile_fields"]["current"] is None
    assert before["profile_fields"]["year_2027"] == fields["current"]
    assert none["profile_fields"] == {"current": None, "year_2027": None}


def test_health_override_confirms_only_that_field(at):
    registry = _registry(confirmed=False)
    at(date(2027, 1, 5), registry)
    cfg = _cfg(user_terms={"overrides": {"feed_in_bonus": 0.01}})
    with (
        _with_state("bundled", None),
        patch.object(registry_notice, "_BUNDLED", registry),
    ):
        rows = registry_notice.registry_health(cfg, date(2027, 1, 5))["profile_fields"][
            "current"
        ]["fields"]
    by = {r["kind"]: r for r in rows}
    assert by["feed_in_bonus"] == {
        "kind": "feed_in_bonus",
        "status": "confirmed",
        "source": "override",
    }
    assert any(r["status"] == "unconfirmed" for r in rows)


def _profile_with(*specs):
    prof = _registry().profiles[0]
    comp = prof.components[0]
    comps = tuple(
        dataclasses.replace(comp, kind=k, unit=u, value=v, incl_vat=False)
        for k, u, v in specs
    )
    return dataclasses.replace(prof, components=comps)


def test_fraction_markup_is_a_floor_not_a_flat_amount():
    prof = _profile_with(
        ("feed_in_markup", "fraction_of_supply_tariff", 0.5),
        ("feed_in_markup", "fraction_of_supply_tariff", 0.3),
        ("feed_in_bonus", "fraction", 0.2),
        ("feed_in_markup", "eur_per_kwh", 0.01),
        ("feed_in_bonus", "eur_per_kwh", 0.02),
    )
    terms = profile_terms_excl_vat(prof)
    assert terms.feed_in_compensation == pytest.approx(0.03)
    assert terms.feed_in_floor_fraction == 0.5


def test_fraction_floor_reaches_the_live_export_price(at):
    from zoneinfo import ZoneInfo

    from custom_components.alpha_ems_manager.ems.tariffs.from_options import (
        prices_for_quarters,
    )

    prof = _profile_with(
        ("feed_in_markup", "fraction_of_supply_tariff", 0.5),
        ("feed_in_fee_per_kwh", "eur_per_kwh", 0.15),
        ("purchase_markup", "eur_per_kwh", 0.0),
    )
    registry = _registry()
    registry = dataclasses.replace(registry, profiles=(prof,))
    at(date(2027, 2, 1), registry)
    opts = ems_runner._tariff_options(_cfg())
    assert opts.profile_terms[0][5] == 0.5
    tz = ZoneInfo("Europe/Amsterdam")
    post = datetime(2027, 2, 1, 12, tzinfo=ZoneInfo("UTC"))
    assert prices_for_quarters([0.20], [post], opts, tz)[1] == [pytest.approx(0.10)]
    assert prices_for_quarters([-0.05], [post], opts, tz)[1] == [pytest.approx(-0.20)]
    pre = datetime(2026, 12, 1, 12, tzinfo=ZoneInfo("UTC"))
    imp, exp = prices_for_quarters([0.20], [pre], opts, tz)
    assert exp == imp


# --- #1298: unconfirmed supplier profile -----------------------------------------


def test_unconfirmed_profile_reason_and_exactly_one_repair(at, spies):
    from custom_components.alpha_ems_manager.sensor_provider import (
        REASON_SUPPLIER_UNCONFIRMED,
        price_unavailable_reason,
    )

    create, _ = spies
    at(date(2027, 7, 1), _registry(v2=True))
    coord = _price_coord(_cfg(user_terms={}))
    assert resolve_supplier(coord.config).profile is None
    assert price_unavailable_reason(coord) == REASON_SUPPLIER_UNCONFIRMED
    sync_registry_issue(coord)
    registry_notice.sync_price_supplier_issue(coord)
    registry_notice.sync_price_supplier_issue(coord)
    sync_registry_issue(coord)
    assert create.call_count == 1
    assert create.call_args.args[2] == ISSUE_ID
    assert create.call_args.kwargs["translation_key"] == "supplier_profile_unconfirmed"


def test_unconfirmed_repair_switches_text_when_a_confirmed_version_exists(at, spies):
    create, _ = spies
    at(date(2027, 7, 1), _registry(v2=True))
    coord = _price_coord(_cfg(user_terms={}))
    sync_registry_issue(coord)
    coord.config = _cfg()  # version 1 confirmed, version 2 pending
    sync_registry_issue(coord)
    keys = [c.kwargs["translation_key"] for c in create.call_args_list]
    assert keys == ["supplier_profile_unconfirmed", "supplier_profile"]


def test_unresolvable_contract_stays_unresolved_with_its_own_repair(at, spies):
    from custom_components.alpha_ems_manager.sensor_provider import (
        REASON_SUPPLIER_UNRESOLVED,
        price_unavailable_reason,
    )

    create, _ = spies
    at(date(2027, 2, 1), _registry())
    coord = _price_coord(_cfg(contract_id="no-such-contract"))
    assert price_unavailable_reason(coord) == REASON_SUPPLIER_UNRESOLVED
    sync_registry_issue(coord)
    registry_notice.sync_price_supplier_issue(coord)
    assert [c.kwargs["translation_key"] for c in create.call_args_list] == [
        "price_supplier_unresolved"
    ]


def _zonneplan_profile_on(day: date, confirmed_conditions=frozenset()):
    from custom_components.alpha_ems_manager.ems.tariffs import terms as terms_mod

    reg = load_registry(json.loads(BUNDLED.read_text(encoding="utf-8")))
    prof = profile_at(reg, "zonneplan", "dynamic", day)
    user = terms_mod.UserTerms(
        confirmations=(
            terms_mod.ProfileConfirmation(
                prof.version,
                prof.valid_from,
                frozenset(),
                frozenset(confirmed_conditions),
            ),
        )
    )
    res = terms_mod.resolve(reg, user, "zonneplan", "dynamic", day)
    assert res.profile is not None
    return reg, res.profile


@pytest.mark.parametrize("day", [date(2026, 6, 1), date(2027, 6, 1)])
def test_zonneplan_purchase_compensation_is_paid_not_deducted(day):
    from zoneinfo import ZoneInfo

    from custom_components.alpha_ems_manager.ems.tariffs.calculator import (
        supplier_quarter_tariffs,
    )

    reg, profile = _zonneplan_profile_on(day)
    reg = dataclasses.replace(reg, profiles=(profile,))
    start = datetime(day.year, day.month, day.day, 10, tzinfo=ZoneInfo("UTC"))
    [t] = supplier_quarter_tariffs(
        [0.10],
        [start],
        reg,
        "zonneplan",
        "dynamic",
        ZoneInfo("Europe/Amsterdam"),
        energy_tax_excl=0.1,
        vat=0.21,
    )
    assert t is not None
    assert t.net_feed_in == pytest.approx(0.12)


@pytest.mark.parametrize("day", [date(2026, 6, 1), date(2027, 6, 1)])
def test_zonneplan_live_path_gives_compensation_and_skips_fraction_bonus(day):
    from custom_components.alpha_ems_manager.ems.tariffs.model import (
        TariffRules,
        quarter_prices,
    )

    _, profile = _zonneplan_profile_on(day, {"daytime_positive_price"})
    assert any(c.kind == "feed_in_bonus" for c in profile.components)
    terms = profile_terms_excl_vat(profile)
    assert terms.feed_in_fee_per_kwh == pytest.approx(0.0)
    assert terms.feed_in_compensation == pytest.approx(0.02)
    rules = TariffRules(
        energy_tax=0.1,
        purchase_margin=0.015,
        export_adjustment=terms.feed_in_compensation,
        feed_in_fee=terms.feed_in_fee_per_kwh,
    )
    _, exports = quarter_prices([0.10], rules)
    # The 10% fraction bonus is not a flat amount in the live path: pinned.
    assert exports[0] == pytest.approx(0.12)


# --- cached registry update: apply, fallback, several entries ----------------------


class _FakeCache:
    """Stands in for ``RegistryCache``: one record per entry id, no storage."""

    records: ClassVar[dict[str, dict]] = {}
    loads: ClassVar[list[str]] = []

    def __init__(self, hass, entry_id: str) -> None:
        self.entry_id = entry_id

    async def async_load(self) -> dict:
        type(self).loads.append(self.entry_id)
        return dict(type(self).records.get(self.entry_id, {}))


EXAMPLE = Path(__file__).parent / "ems" / "data" / "registry_example.json"


def _record(version_bump: int = 1, mutate=None, text: str | None = None) -> dict:
    import hashlib

    # Synthetic catalogue: the shipped file is not used as a candidate body.
    doc = json.loads(EXAMPLE.read_text(encoding="utf-8"))
    doc["data_version"] = _bundled_version() + version_bump
    if mutate:
        mutate(doc)
    raw = text if text is not None else json.dumps(doc)
    return {
        "candidate_version": doc["data_version"],
        "candidate_raw": raw,
        "candidate_sha256": hashlib.sha256(raw.encode()).hexdigest(),
    }


@pytest.fixture
def cache_env(monkeypatch, tmp_path):
    _reset(monkeypatch)
    monkeypatch.setattr(registry_notice, "RegistryCache", _FakeCache)
    monkeypatch.setattr(_FakeCache, "records", {})
    monkeypatch.setattr(_FakeCache, "loads", [])
    registry_notice._CACHE_CHECKED.clear()
    return _ThreadHass(tmp_path / "absent.json"), _FakeCache.records


def _reset_state() -> None:
    registry_notice._BUNDLED = None
    registry_notice._STATE = registry_notice.RegistryState("none", "x")


def _bundled_version() -> int:
    return json.loads(BUNDLED.read_text(encoding="utf-8"))["data_version"]


async def test_valid_cache_is_applied_at_the_first_prime(cache_env):
    hass, records = cache_env
    records["e1"] = _record(2)
    cfg = _cfg(supplier_id="example-energy", contract_id="dynamic-basic")
    await registry_notice.async_prime_registry(_ThreadHass(Path("/none")))
    assert resolve_supplier(cfg).profile is None  # not in the shipped catalogue
    _reset_state()
    await registry_notice.async_prime_registry(hass, "e1")
    assert registry_notice.registry_state() == registry_notice.RegistryState("cached")
    assert registry_notice._registry().data_version == _bundled_version() + 2
    resolution = resolve_supplier(cfg)  # a period only the cached file carries
    assert resolution.needs_confirmation  # seen, but still awaits confirmation


async def test_prime_without_entry_id_never_reads_a_cache(cache_env):
    hass, records = cache_env
    records["e1"] = _record(2)
    await registry_notice.async_prime_registry(hass)
    assert registry_notice.registry_state().source == "bundled"
    assert _FakeCache.loads == []


@pytest.mark.parametrize(
    ("make", "reason"),
    [
        (lambda: {**_record(), "candidate_sha256": "0" * 64}, "cache_hash_mismatch"),
        (
            lambda: _record(mutate=lambda d: d.update(schema_version=99)),
            "cache_schema",
        ),
        (lambda: _record(text="{not json"), "cache_corrupt"),
    ],
)
async def test_bad_cache_falls_back_logs_once_and_raises_the_notice(
    cache_env, spies, caplog, make, reason
):
    hass, records = cache_env
    records["e1"] = make()
    await registry_notice.async_prime_registry(hass, "e1")
    await registry_notice.async_prime_registry(hass, "e1")  # no second read or log
    state = registry_notice.registry_state()
    assert state.source == "bundled"
    assert state.reason == reason
    assert registry_notice._registry().data_version == _bundled_version()
    assert caplog.text.count("Cached registry update ignored") == 1
    assert _FakeCache.loads == ["e1"]
    create, _delete = spies
    data: dict = {}
    registry_notice._sync_invalid_issue(MagicMock(), data, "e1")
    assert create.call_args.kwargs["translation_placeholders"] == {"reason": reason}


async def test_cache_older_than_bundled_is_ignored_without_a_notice(cache_env, caplog):
    hass, records = cache_env
    records["e1"] = _record(0)  # same data_version as the bundled file
    await registry_notice.async_prime_registry(hass, "e1")
    state = registry_notice.registry_state()
    assert state.source == "bundled"
    assert not registry_notice._state_invalid(state)
    assert "Cached registry update ignored" not in caplog.text


async def test_record_without_stored_text_counts_as_absent(cache_env, caplog):
    hass, records = cache_env
    records["e1"] = {"candidate_version": 9, "candidate": {"data_version": 9}}
    await registry_notice.async_prime_registry(hass, "e1")
    assert registry_notice.registry_state().source == "bundled"
    assert "Cached registry update ignored" not in caplog.text


@pytest.mark.parametrize("order", [("hi", "lo"), ("lo", "hi")])
async def test_highest_valid_data_version_wins_whatever_the_prime_order(
    cache_env, order
):
    hass, records = cache_env
    records["hi"], records["lo"] = _record(3), _record(1)
    for entry in order:
        await registry_notice.async_prime_registry(hass, entry)
    assert registry_notice._registry().data_version == _bundled_version() + 3
    assert registry_notice.registry_state().source == "cached"


async def test_invalid_higher_cache_and_tie_never_win(cache_env):
    hass, records = cache_env
    records["ok"] = _record(2)
    records["bad"] = {**_record(5), "candidate_sha256": "f" * 64}
    records["tie"] = _record(2, mutate=lambda d: d.update(generated_at="2020-01-01"))
    for entry in ("ok", "bad", "tie"):
        await registry_notice.async_prime_registry(hass, entry)
    registry = registry_notice._registry()
    assert registry.data_version == _bundled_version() + 2
    assert registry.generated_at.year != 2020  # the tie kept the one in force


async def test_reprime_applies_in_the_same_process_and_a_bad_one_keeps_it(cache_env):
    hass, records = cache_env
    await registry_notice.async_prime_registry(hass, "e1")
    assert registry_notice.registry_state().source == "bundled"
    records["e1"] = _record(2)
    await registry_notice.async_reprime_registry(hass, "e1")
    assert registry_notice._registry().data_version == _bundled_version() + 2
    records["e1"] = {**_record(4), "candidate_sha256": "0" * 64}
    await registry_notice.async_reprime_registry(hass, "e1")
    assert registry_notice._registry().data_version == _bundled_version() + 2
    assert registry_notice.registry_state().source == "cached"
    assert registry_notice._state_invalid(registry_notice.registry_state())
    records["e1"] = _record(6)
    await registry_notice.async_reprime_registry(hass, "e1")
    assert registry_notice._registry().data_version == _bundled_version() + 6
    assert registry_notice.registry_state() == registry_notice.RegistryState("cached")


async def test_reprime_before_any_prime_does_a_full_prime(cache_env):
    hass, records = cache_env
    records["e1"] = _record(2)
    await registry_notice.async_reprime_registry(hass, "e1")
    assert registry_notice.registry_state().source == "cached"


async def test_a_valid_override_outranks_the_cache(monkeypatch, tmp_path):
    _reset(monkeypatch)
    monkeypatch.setattr(registry_notice, "RegistryCache", _FakeCache)
    monkeypatch.setattr(_FakeCache, "records", {"e1": _record(2)})
    monkeypatch.setattr(_FakeCache, "loads", [])
    path = tmp_path / "registry_override.json"
    path.write_text(json.dumps(_override_doc()), encoding="utf-8")
    await registry_notice.async_prime_registry(_ThreadHass(path), "e1")
    assert registry_notice.registry_state().source == "override"
    assert registry_notice._registry().data_version == 987654


def test_both_call_sites_pass_the_entry_id():
    import inspect

    import custom_components.alpha_ems_manager as pkg_init

    assert "async_prime_registry(hass, entry.entry_id)" in inspect.getsource(pkg_init)
    assert (
        "async_prime_registry(coordinator.hass, _registry_entry_id(coordinator))"
        in (inspect.getsource(ems_runner))
    )


def test_runner_entry_id_comes_from_the_entry_and_is_none_without_one():
    real = SimpleNamespace(entry=SimpleNamespace(entry_id="e1"))
    assert ems_runner._registry_entry_id(real) == "e1"
    bare = object.__new__(ems_runner.ShadowRunner)  # no ``entry`` attribute
    assert ems_runner._registry_entry_id(bare) is None
    assert ems_runner._registry_entry_id(SimpleNamespace(entry=None)) is None


async def test_runner_prime_without_an_entry_loads_bundled_and_reads_no_cache(
    cache_env,
):
    hass, records = cache_env
    records["e1"] = _record(2)
    await registry_notice.async_prime_registry(
        hass, ems_runner._registry_entry_id(SimpleNamespace(hass=hass))
    )
    assert registry_notice.registry_state().source == "bundled"
    assert registry_notice._registry().data_version == _bundled_version()
    assert _FakeCache.loads == []


# --- #1402: the plan window is priced per quarter -----------------------------


def _two_year_registry(with_2027: bool = True):
    doc = json.loads(BUNDLED.read_text(encoding="utf-8"))
    base = next(
        p
        for p in doc["profiles"]
        if p["supplier_id"] == "zonneplan" and p["valid_to"] is None
    )
    profiles = []
    # Both periods share version 1; a confirmation is bound to its valid_from.
    for start, end, markup in (
        ("2026-01-01", "2027-01-01", 0.03),
        ("2027-01-01", None, 0.05),
    ):
        if start == "2027-01-01" and not with_2027:
            continue
        prof = copy.deepcopy(base)
        prof.update(version=1, valid_from=start, valid_to=end)
        prof["components"] = [
            c for c in prof["components"] if c["kind"] == "feed_in_markup"
        ]
        prof["components"][0].update(value=markup, incl_vat=False)
        prof["components"].append(_markup_component())
        profiles.append(prof)
    doc["profiles"] = profiles
    return load_registry(doc)


def _window_view():
    from zoneinfo import ZoneInfo

    tz = ZoneInfo("Europe/Amsterdam")
    first = datetime(2026, 12, 31, 22, 30, tzinfo=ZoneInfo("UTC"))  # 23:30 local
    starts = [first + timedelta(minutes=15 * i) for i in range(4)]
    by_start = {
        t: SimpleNamespace(market_price_eur_kwh=0.10, import_price_eur_kwh=9.0)
        for t in starts
    }
    return SimpleNamespace(tz=tz), first, starts, by_start


def _two_year_cfg():
    """Both periods confirmed, so each resolves to its own profile."""
    confirmations = [
        {"version": 1, "valid_from": day, "components": [], "conditions": []}
        for day in ("2026-01-01", "2027-01-01")
    ]
    return _cfg(
        tariff_rules_from="2026-01-01", user_terms={"confirmations": confirmations}
    )


def _price_window(cfg):
    view, first, _starts, by_start = _window_view()
    return ems_runner._tariff_prices(cfg, view, first, by_start, [9.0] * 4, [9.0] * 4)


def test_runner_prices_each_quarter_with_the_profile_of_its_date(at):
    at(date(2026, 12, 31), _two_year_registry())
    cfg = _two_year_cfg()
    _, exports = _price_window(cfg)
    assert exports[:2] == [pytest.approx(0.13)] * 2
    assert exports[2:] == [pytest.approx(0.15)] * 2
    view, _first, starts, _ = _window_view()
    opts = ems_runner._tariff_options(cfg, view.tz, starts)
    assert opts.unresolved_profile_dates == ()
    assert [row[0] for row in opts.profile_terms] == [
        date(2026, 1, 1),
        date(2027, 1, 1),
    ]


def test_runner_never_prices_missing_2027_quarters_with_2026_terms(at):
    at(date(2026, 12, 31), _two_year_registry(with_2027=False))
    cfg = _two_year_cfg()
    _, exports = _price_window(cfg)
    assert exports[:2] == [pytest.approx(0.13)] * 2
    assert exports[2:] == [pytest.approx(0.1182)] * 2  # plain path default
    view, _first, starts, _ = _window_view()
    opts = ems_runner._tariff_options(cfg, view.tz, starts)
    assert opts.unresolved_profile_dates == (date(2027, 1, 1),)


def test_runner_single_profile_window_is_unchanged(at):
    at(date(2027, 2, 1), _registry())
    cfg = _cfg()
    view, _, _, _ = _window_view()
    from zoneinfo import ZoneInfo

    starts = [datetime(2027, 2, 1, 12, tzinfo=ZoneInfo("UTC"))]
    opts = ems_runner._tariff_options(cfg, view.tz, starts)
    assert len(opts.profile_terms) == 1
    assert opts.unresolved_profile_dates == ()
    imp, exp = ems_runner.priced_intervals(
        [0.10], starts, opts, view.tz, [None], [None]
    )
    assert imp == [pytest.approx((0.10 + 0.0 + 0.1) * 1.21)]
    assert exp == [pytest.approx(0.12)]


def _contract_history(first: str, second: str):
    """Two zonneplan periods (2026, 2027); ``first``/``second`` set the markup.

    ``"present"`` lists a confirmed purchase markup, ``"absent"`` omits the kind,
    ``"none"`` lists it with no value (status ``missing``, the Frank 2027 case).
    """
    doc = json.loads(BUNDLED.read_text(encoding="utf-8"))
    base = next(
        p
        for p in doc["profiles"]
        if p["supplier_id"] == "zonneplan" and p["valid_to"] is None
    )
    profiles = []
    for start, end, mode in (
        ("2026-01-01", "2027-01-01", first),
        ("2027-01-01", None, second),
    ):
        prof = copy.deepcopy(base)
        prof.update(version=1, valid_from=start, valid_to=end)
        prof["components"] = [
            c for c in prof["components"] if c["kind"] != "purchase_markup"
        ]
        if mode == "present":
            prof["components"].append(_markup_component())
        elif mode == "none":
            prof["components"].append(
                {
                    **_markup_component(),
                    "value": None,
                    "confirmed": False,
                    "status": "missing",
                }
            )
        profiles.append(prof)
    doc["profiles"] = profiles
    return load_registry(doc)


def test_listed_markup_without_value_is_missing_not_zero(at):
    registry = _contract_history("present", "none")
    at(date(2027, 2, 1), registry)
    terms = profile_terms_excl_vat(registry.profiles[1])
    assert terms.missing == ("purchase_markup",)
    assert terms.purchase_margin is None
    assert not terms.complete
    assert (
        registry_notice.missing_component_reason(terms)
        == "missing_component:purchase_markup"
    )


def test_kind_dropped_after_an_earlier_period_carried_it_is_missing(at):
    registry = _contract_history("present", "absent")
    at(date(2027, 2, 1), registry)
    terms = profile_terms_excl_vat(registry.profiles[1])
    assert terms.missing == ("purchase_markup",)
    assert terms.purchase_margin is None
    # The earlier period itself is complete.
    assert profile_terms_excl_vat(registry.profiles[0]).missing == ()


def test_kind_no_period_ever_carried_is_absent_by_design_and_priced(at):
    registry = _contract_history("absent", "absent")
    at(date(2027, 2, 1), registry)
    terms = profile_terms_excl_vat(registry.profiles[1])
    assert terms.missing == ()
    assert terms.purchase_margin == 0.0
    assert terms.complete


def test_unconfirmed_purchase_markup_is_missing_too():
    profile = _registry(confirmed=False).profiles[0]
    terms = profile_terms_excl_vat(profile)
    assert terms.missing == ("purchase_markup",)
    assert terms.purchase_margin is None


def test_complete_profile_has_no_missing_kind():
    terms = profile_terms_excl_vat(_registry().profiles[0])
    assert terms.missing == ()
    assert terms.purchase_margin == 0.0
    assert terms.complete


def test_runner_gives_no_terms_and_blocks_the_date_for_a_missing_component(at):
    at(date(2027, 2, 1), _contract_history("present", "absent"))
    opts = ems_runner._tariff_options(_cfg())
    assert opts.profile_terms == ()
    assert opts.unresolved_profile_dates == (date(2027, 2, 1),)


def test_runner_prices_a_feed_in_only_contract_with_margin_zero(at):
    at(date(2027, 2, 1), _contract_history("absent", "absent"))
    opts = ems_runner._tariff_options(_cfg())
    assert len(opts.profile_terms) == 1
    assert opts.profile_terms[0][1] == 0.0
    assert opts.unresolved_profile_dates == ()


def test_runner_extension_prices_each_quarter_with_its_own_profile(at, monkeypatch):
    """The forecast extension after the supplier prices goes per quarter too."""
    at(date(2026, 12, 31), _two_year_registry())
    view, first, _starts, _ = _window_view()
    view.price_history = {first: 0.10}

    class _Forecaster:
        def extend(self, **_kw):
            return SimpleNamespace(series=SimpleNamespace(start=first, p50=[0.10] * 4))

    monkeypatch.setattr(ems_runner, "PriceForecaster", _Forecaster)
    # One supplier quarter (23:30 local); the extension adds 23:45, 00:00, 00:15.
    _, exports = ems_runner._extend_prices(
        _two_year_cfg(), view, first, first, {}, [0.3], [0.1], horizon_steps=4
    )
    assert exports == [
        pytest.approx(0.13),
        pytest.approx(0.15),
        pytest.approx(0.15),
    ]


def _bundled_groups(supplier, day):
    from custom_components.alpha_ems_manager.ems.tariffs.registry import (
        load_bundled,
        profile_at,
    )
    from custom_components.alpha_ems_manager.ems.tariffs.terms import UserTerms

    profile = profile_at(load_bundled(), supplier, "dynamic", day)
    terms = UserTerms.from_dict({})
    return (
        registry_notice.profile_term_groups(profile, terms),
        registry_notice.term_group_texts(profile, terms),
    )


def test_frank_2026_groups_compensation_and_unconfirmed_bonus():
    groups, texts = _bundled_groups("frank-energie", date(2026, 6, 1))
    assert [(e["kind"], e["value"]) for e in groups["compensation"]] == [
        ("feed_in_markup", 0.01815)
    ]
    (bonus,) = groups["conditional_bonus"]
    assert bonus["condition"] == "frank_panel_control_daytime"
    assert bonus["value"] == 0.15 and bonus["status"] == "unconfirmed"
    assert all(e["kind"] != "feed_in_markup" for e in groups["costs"])
    assert "feed_in_markup 0.01815" in texts["compensation"]
    assert "feed_in_markup" not in texts["costs"]
    assert "15%" in texts["conditional_bonus"]
    assert "frank_panel_control_daytime" in texts["conditional_bonus"]
    assert "(unconfirmed)" in texts["conditional_bonus"]


def test_tibber_2026_lists_the_feed_in_fee_under_costs():
    groups, texts = _bundled_groups("tibber", date(2026, 10, 1))
    fee = [e for e in groups["costs"] if e["kind"] == "feed_in_fee_per_kwh"]
    assert [(e["value"], e["status"]) for e in fee] == [(0.018, "confirmed")]
    assert groups["compensation"] == [] and groups["conditional_bonus"] == []
    assert "feed_in_fee_per_kwh 0.018" in texts["costs"]
    assert texts["compensation"] == "-" and texts["conditional_bonus"] == "-"


def test_groups_none_without_profile_and_health_carries_them(at):
    assert registry_notice.profile_term_groups(None, None) is None
    registry = _registry(confirmed=False)
    at(date(2027, 1, 5), registry)
    with (
        _with_state("bundled", None),
        patch.object(registry_notice, "_BUNDLED", registry),
    ):
        cur = registry_notice.registry_health(_cfg(), date(2027, 1, 5))[
            "profile_fields"
        ]["current"]
    assert set(cur["groups"]) == {"compensation", "costs", "conditional_bonus"}
    assert [e["kind"] for e in cur["groups"]["conditional_bonus"]] == ["feed_in_bonus"]


# --- tariff_missing_future_period -------------------------------------------

from custom_components.alpha_ems_manager.ems_bridge import (  # noqa: E402
    MAX_STEPS,
    MAX_STEPS_EXTENDED,
)
from custom_components.alpha_ems_manager.ems_runtime.registry_notice import (  # noqa: E402
    FUTURE_ISSUE_ID,
    sync_future_period_issue,
    window_starts,
)

# profile valid 2027-01-01 .. 2027-06-01, no successor
FUT_NOW = datetime(2027, 5, 30, 12, 7, tzinfo=UTC)


def _gap():
    reg = _registry(v2=True)
    # drop the successor: the first profile ends 2027-06-01 with nothing after it
    return dataclasses.replace(reg, profiles=tuple(reg.profiles[:1]))


def _future_calls(create):
    return [c for c in create.call_args_list if c.args[2].startswith(FUTURE_ISSUE_ID)]


def test_window_starts_floors_to_the_quarter():
    starts = window_starts(FUT_NOW, 3)
    assert starts[0] == datetime(2027, 5, 30, 12, 0, tzinfo=UTC)
    assert starts[2] - starts[0] == timedelta(minutes=30)


def test_gap_raises_once_with_dates_and_no_amount(at, spies):
    create, _ = spies
    at(date(2027, 5, 30), _gap())
    coord = _coord(_cfg())
    sync_future_period_issue(coord, FUT_NOW, UTC, MAX_STEPS)
    sync_future_period_issue(coord, FUT_NOW, UTC, MAX_STEPS)
    calls = _future_calls(create)
    assert len(calls) == 1
    kw = calls[0].kwargs
    assert kw["translation_key"] == FUTURE_ISSUE_ID
    ph = kw["translation_placeholders"]
    last_day = (window_starts(FUT_NOW, MAX_STEPS)[-1]).date()
    assert ph["from"] == "2027-06-01"
    assert ph["to"] == last_day.isoformat()
    assert set(ph) == {"from", "to", "supplier"}


def test_extended_horizon_reaches_further_than_normal(at, spies):
    create, _ = spies
    at(date(2027, 5, 30), _gap())
    now = datetime(2027, 5, 29, 12, 0, tzinfo=UTC)
    normal = window_starts(now, MAX_STEPS)[-1].date()
    extended = window_starts(now, MAX_STEPS_EXTENDED)[-1].date()
    assert extended > normal
    # The normal window ends before the gap; the extended one reaches it.
    sync_future_period_issue(_coord(_cfg()), now, UTC, MAX_STEPS)
    assert _future_calls(create) == []
    sync_future_period_issue(_coord(_cfg()), now, UTC, MAX_STEPS_EXTENDED)
    assert len(_future_calls(create)) == 1


def test_fallback_to_an_older_confirmed_profile_is_not_a_gap(at, spies):
    create, _ = spies
    at(date(2027, 6, 2), _registry(v2=True, confirmed=True))
    reg = _registry(v2=True)
    unconfirmed = dataclasses.replace(
        reg.profiles[1],
        components=tuple(
            dataclasses.replace(c, confirmed=False) for c in reg.profiles[1].components
        ),
    )
    at(
        date(2027, 5, 30),
        dataclasses.replace(reg, profiles=(reg.profiles[0], unconfirmed)),
    )
    sync_future_period_issue(_coord(_cfg()), FUT_NOW, UTC, MAX_STEPS_EXTENDED)
    assert _future_calls(create) == []


def test_unconfirmed_covering_profile_is_not_a_gap(at, spies):
    create, _ = spies
    at(date(2027, 5, 1), _registry(v2=True, confirmed=False))
    now = datetime(2027, 5, 1, 12, 0, tzinfo=UTC)
    # Three days, all inside the profile's validity, no user confirmation.
    sync_future_period_issue(_coord(_cfg(user_terms={})), now, UTC, 3 * 96)
    assert _future_calls(create) == []


def test_unconfirmed_profile_still_reports_dates_past_its_end(at, spies):
    create, _ = spies
    reg = _gap()
    unconfirmed = dataclasses.replace(
        reg.profiles[0],
        components=tuple(
            dataclasses.replace(c, confirmed=False) for c in reg.profiles[0].components
        ),
    )
    at(date(2027, 5, 30), dataclasses.replace(reg, profiles=(unconfirmed,)))
    sync_future_period_issue(_coord(_cfg(user_terms={})), FUT_NOW, UTC, MAX_STEPS)
    calls = _future_calls(create)
    assert len(calls) == 1
    ph = calls[0].kwargs["translation_placeholders"]
    assert ph["from"] == "2027-06-01"
    assert ph["to"] == window_starts(FUT_NOW, MAX_STEPS)[-1].date().isoformat()


def test_covering_profile_clears_the_issue(at, spies):
    create, delete = spies
    at(date(2027, 5, 30), _gap())
    coord = _coord(_cfg())
    sync_future_period_issue(coord, FUT_NOW, UTC, MAX_STEPS)
    at(date(2027, 5, 30), _registry(v2=True))
    sync_future_period_issue(coord, FUT_NOW, UTC, MAX_STEPS)
    sync_future_period_issue(coord, FUT_NOW, UTC, MAX_STEPS)
    assert len(_future_calls(create)) == 1
    assert delete.call_count == 1
    assert delete.call_args.args[2].startswith(FUTURE_ISSUE_ID)


def test_no_supplier_or_unreadable_registry_creates_nothing(at, spies):
    create, _ = spies
    at(date(2027, 5, 30), _gap())
    sync_future_period_issue(
        _coord(_cfg(supplier_id="", contract_id="")), FUT_NOW, UTC, MAX_STEPS
    )
    with patch.object(registry_notice, "_registry", side_effect=OSError("x")):
        sync_future_period_issue(_coord(_cfg()), FUT_NOW, UTC, MAX_STEPS)
    assert _future_calls(create) == []


def test_runner_passes_its_own_now_tz_and_horizon():
    from tests.test_ems_shadow_runner import NOW, _coordinator
    from tests.test_ems_unconfirmed_market_plan import _market_only_view

    coord = _coordinator(lambda p, s: None)
    view = _market_only_view()
    with patch.object(registry_notice, "sync_future_period_issue") as spy:
        import asyncio

        asyncio.run(coord.ems_shadow.async_run(coord, NOW, view))
    spy.assert_called_once()
    args = spy.call_args.args
    assert args[0] is coord and args[1] == NOW and args[2] == view.tz
    assert args[3] == MAX_STEPS
