"""Conformance suite: synthetic multi-vendor register fixtures.

One parametrised test runs every ``fixtures/*.json`` file through the
classifiers and compares the result with its ``expected`` role table. Adding a
fixture needs no code change; the schema is documented in
``scenarios/loader.py``. Names are invented: no real vendor, entity or value.
"""

from __future__ import annotations

import pytest

from custom_components.alpha_ems_manager.ems.discovery import (
    Confidence,
    balance,
    own,
)
from custom_components.alpha_ems_manager.ems.discovery.capacity import (
    SOURCE_UNCONFIRMED,
    resolve_capacity,
)
from custom_components.alpha_ems_manager.ems.discovery.classify import run_classifiers
from custom_components.alpha_ems_manager.ems.discovery.history import (
    build_history_evidence,
)
from tests.ems.discovery.scenarios import loader

FIXTURES = loader.load_all()
NAMES = sorted(FIXTURES)


def _run(fx: loader.Fixture) -> list[str]:
    return loader.check(fx, run_classifiers(fx.snapshot))


@pytest.mark.parametrize("name", NAMES)
def test_fixture_conforms(name):
    fx = FIXTURES[name]
    problems = _run(fx)
    if fx.pending:
        if not problems:
            pytest.fail(f"{name} is conformant now: remove its 'pending' key")
        pytest.xfail(f"{fx.pending}: {problems}")
    assert problems == []


def test_vendor_and_language_coverage():
    vendors = {v for fx in FIXTURES.values() for v in fx.vendors}
    languages = {fx.language for fx in FIXTURES.values()}
    assert len(vendors) >= 6, vendors
    assert len(languages) >= 2, languages


def test_every_cause_has_a_regression_fixture_named_after_it():
    for cause in loader.CAUSES:
        named = [n for n, fx in FIXTURES.items() if fx.cause == cause]
        assert named, f"no fixture for cause {cause}"
        assert all(n.startswith(f"cause_{cause}_") for n in named), named


def test_every_expected_role_has_confidence_and_never_select():
    for fx in FIXTURES.values():
        assert fx.expected
        for role, spec in fx.expected.items():
            assert spec["min_confidence"] in loader.CONFIDENCES, (fx.name, role)
            assert isinstance(spec["never_select"], list), (fx.name, role)


def test_fixtures_contain_own_sensors_and_never_select_them():
    with_own = [fx for fx in FIXTURES.values() if fx.own_ids]
    assert len(with_own) >= 2
    for fx in with_own:
        picked = loader.selections(run_classifiers(fx.snapshot))
        selected = {str(v) for items in picked.values() for v, _ in items}
        assert not selected & fx.own_ids, fx.name
        assert not {e.entity_id for e in fx.snapshot.entities} & fx.own_ids


# --- schema validation -------------------------------------------------------


def _valid() -> dict:
    return {
        "name": "x",
        "vendors": ["V"],
        "language": "en",
        "devices": [],
        "entities": [{"entity_id": "sensor.a"}],
        "states": {"sensor.a": "1"},
        "expected": {
            "grid_power": {
                "entity": None,
                "min_confidence": "likely",
                "never_select": [],
            }
        },
    }


def _path():
    return loader.FIXTURE_DIR / "x.json"


def test_schema_accepts_minimal_fixture():
    loader.validate(_valid(), _path())


@pytest.mark.parametrize(
    "mutate",
    [
        lambda d: d["expected"]["grid_power"].pop("min_confidence"),
        lambda d: d["expected"]["grid_power"].pop("never_select"),
        lambda d: d["expected"]["grid_power"].update(never_select="sensor.a"),
        lambda d: d["expected"]["grid_power"].update(min_confidence="high"),
        lambda d: d["expected"].update(bogus_role=d["expected"]["grid_power"]),
        lambda d: d["states"].clear(),
        lambda d: d.update(name="other"),
        lambda d: d.update(cause="z"),
        lambda d: d.update(extra=1),
        lambda d: d.update(own_entities=["sensor.missing"]),
    ],
)
def test_schema_rejects_bad_fixture(mutate):
    raw = _valid()
    mutate(raw)
    with pytest.raises(loader.FixtureError):
        loader.validate(raw, _path())


# --- history generator -------------------------------------------------------


@pytest.mark.parametrize(
    "params",
    [
        {"load": "sensor.load", "sources": ["sensor.a", "sensor.b", "sensor.c"]},
        *[fx.history_params for fx in FIXTURES.values() if fx.history_params],
    ],
)
def test_generated_history_has_a_known_balance(params):
    hist = loader.generate_history(params)
    assert loader.balance_residual(hist, params["load"], params["sources"]) < 1e-6
    assert loader.balance_residual(hist, params["load"], params["sources"][:-1]) > 100
    end = params.get("points", 288) * params.get("step", 300.0)
    found = build_history_evidence(hist, hist, 0.0, end)
    assert set(found) == set(hist)


def _balance_candidates(fx):
    return (fx.history_params or {}).get("candidates")


@pytest.mark.parametrize("name", [n for n in NAMES if _balance_candidates(FIXTURES[n])])
def test_balance_picks_the_balancing_combination(name):
    params = FIXTURES[name].history_params
    hist = loader.generate_history(params)
    series = {eid: samples for eid, (_, samples) in hist.items()}
    result = balance.choose_combination(series, params["candidates"])
    assert result.status == balance.CONFIRMED, result.reason
    assert result.house == params["load"]
    assert {result.grid, result.pv} == set(params["sources"])


# --- cause f: capacity ---------------------------------------------------------


def test_cause_f_capacity_has_no_silent_default():
    res = resolve_capacity()
    assert res.value_kwh is None
    assert res.source == SOURCE_UNCONFIRMED
    assert res.confidence is None
    assert resolve_capacity(learned_kwh=7.0).confidence is Confidence.LIKELY


# --- mutation checks -----------------------------------------------------------


def test_mutation_without_own_exclusion_fails_the_suite(monkeypatch):
    monkeypatch.setattr(own, "is_own_entity", lambda entity, ctx: False)
    failing = [
        n
        for n, fx in loader.load_all().items()
        if fx.own_ids and not fx.pending and _run(fx)
    ]
    assert failing, "own-exclusion mutation went unnoticed by every fixture"


def _first_candidate(series, candidates, own=None, own_series=None):
    """The mutation: take the first candidate of every role, no balance check."""
    pick = {role: (ids[0] if ids else None) for role, ids in candidates.items()}
    return balance.BalanceResult(
        balance.CONFIRMED,
        house=pick.get("house"),
        grid=pick.get("grid"),
        pv=pick.get("pv"),
        battery=pick.get("battery"),
    )


def test_mutation_balance_choose_combination_first_candidate(monkeypatch):
    # Decoys come first in every candidate list, so a first-candidate pick is wrong.
    assert any(_balance_candidates(fx) for fx in FIXTURES.values())
    monkeypatch.setattr(balance, "choose_combination", _first_candidate)
    names = [n for n in NAMES if _balance_candidates(FIXTURES[n])]
    with pytest.raises(AssertionError):
        test_balance_picks_the_balancing_combination(names[0])
