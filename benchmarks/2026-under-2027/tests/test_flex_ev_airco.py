"""Synthetic, seeded tests for the EV / airco shift model (no private data)."""

from __future__ import annotations

import json
import random
import re
import sys
from pathlib import Path

_BM = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_BM / "scripts"))

import flex_ev_airco as fx  # noqa: E402

RESULT = _BM / "results" / "flex_ev_airco" / "flex_ev_airco.json"


def _fixture(seed: int = 7, n: int = 400):
    rnd = random.Random(seed)
    price = [rnd.uniform(-0.1, 0.4) for _ in range(n)]
    ev = [0.0] * n
    for a, ln in ((20, 10), (120, 16), (126 + 30, 6), (300, 12)):
        for i in range(a, a + ln):
            ev[i] = rnd.uniform(0.5, 1.5)
    ac = [rnd.choice([0.0, 0.0, 0.1, 0.3]) for _ in range(n)]
    return price, ev, ac


def test_ev_energy_per_session_is_conserved():
    price, ev, _ = _fixture()
    for pre, post in ((0, 0), (8, 8), (24, 24)):
        out = fx.shift_ev(ev, price, pre, post, [2.0] * len(ev))
        sess = fx.find_sessions(ev)
        for a, b in sess:
            lo, hi = max(0, a - pre), min(len(ev), b + post)
            assert sum(out[lo:hi]) >= sum(ev[a:b]) - 1e-9
        assert abs(sum(out) - sum(ev)) < 1e-9


def test_ev_nothing_outside_window_and_cap_respected():
    price, ev, _ = _fixture()
    pre = post = 8
    out = fx.shift_ev(ev, price, pre, post, [2.0] * len(ev))
    allowed = set()
    for a, b in fx.find_sessions(ev):
        allowed.update(range(max(0, a - pre), min(len(ev), b + post)))
    assert all(v <= 1e-12 for i, v in enumerate(out) if i not in allowed)
    assert max(out) <= 2.0 + 1e-9


def test_ev_session_total_matches_session_by_session():
    price, ev, _ = _fixture()
    out = fx.shift_ev(ev, price, 0, 0, [5.0] * len(ev))
    for a, b in fx.find_sessions(ev):
        assert abs(sum(out[a:b]) - sum(ev[a:b])) < 1e-9


def test_ev_shift_never_costs_more_and_zero_window_keeps_span():
    price, ev, _ = _fixture()
    out = fx.shift_ev(ev, price, 8, 8, [2.0] * len(ev))
    assert (
        sum(p * x for p, x in zip(price, out, strict=True))
        <= sum(p * x for p, x in zip(price, ev, strict=True)) + 1e-9
    )


def test_ev_tight_capacity_keeps_measured_profile():
    price = [0.3, 0.1, 0.2, 0.4]
    ev = [1.0, 1.0, 0.0, 0.0]
    out = fx.shift_ev(ev, price, 0, 0, [1.0, 1.0, 1.0, 1.0])
    assert out == [1.0, 1.0, 0.0, 0.0]


def test_airco_only_moves_earlier_within_window_and_conserves_delivery():
    price, _, ac = _fixture()
    w, loss = 8, 0.05
    elec, delivered = fx.shift_airco(ac, price, w, loss, [1.0] * len(ac))
    assert abs(sum(delivered) - sum(ac)) < 1e-9
    assert sum(elec) >= sum(ac) - 1e-9  # the storage loss costs energy
    # cumulative delivered energy never runs ahead of the original: nothing later
    c0 = c1 = 0.0
    for a, d in zip(ac, delivered, strict=True):
        c0 += a
        c1 += d
        assert c1 >= c0 - 1e-9
    # nothing is delivered earlier than the window
    for t in range(len(ac)):
        moved_in = max(0.0, delivered[t] - ac[t])
        if moved_in > 1e-12:
            assert any(ac[s] > 0 for s in range(t + 1, min(len(ac), t + w + 1)))
    assert max(elec) <= 1.0 + 1e-9


def test_airco_no_move_when_not_cheaper():
    price = [0.5, 0.4, 0.3, 0.2]  # falling: earlier is never cheaper
    ac = [0.0, 0.0, 0.0, 1.0]
    elec, delivered = fx.shift_airco(ac, price, 8, 0.0, [2.0] * 4)
    assert elec == ac and delivered == ac


def test_apply_measure_moves_house_load_by_the_delta_and_never_negative():
    price, ev, ac = _fixture()
    n = len(ev)
    rows = [
        {
            "timestamp": f"t{i}",
            "ev_kwh": f"{ev[i]:.6f}",
            "airco_kwh": f"{ac[i]:.6f}",
            "house_load_kwh": f"{1.0 + ev[i] + ac[i]:.6f}",
            "base_load_kwh": f"{1.0 + ev[i] + ac[i]:.6f}",
        }
        for i in range(n)
    ]
    # a counter-mismatch quarter: less house load than EV energy
    rows[22]["house_load_kwh"] = "0.100000"
    rows[22]["base_load_kwh"] = "0.100000"
    out = fx.apply_measure(
        rows, price, "ev", fx.BOUNDS["central"], 2.0, 1.0, [50.0] * n
    )
    h0 = sum(float(r["house_load_kwh"]) for r in rows)
    h1 = sum(float(r["house_load_kwh"]) for r in out)
    assert abs(h0 - h1) < 1e-4
    assert min(float(r["house_load_kwh"]) for r in out) >= 0.0
    assert all(a["airco_kwh"] == b["airco_kwh"] for a, b in zip(rows, out, strict=True))


def test_committed_result_is_euros_and_ratios_only():
    txt = RESULT.read_text()
    d = json.loads(txt)
    assert d["baseline_eur"] == {"S3": 827.42, "J_causal": 822.68}
    assert d["calibration_sha256"] == fx.cs.CANONICAL_SHA256
    assert d["calibration_sha256"].startswith("1c265280e210")
    # nothing from which the number of measured days follows (D-0488): no
    # annualisation factor, no window savings next to the per-year ones, no
    # window totals next to the baseline
    assert "annualisation_factor" not in d and "total_cost_eur" not in d
    assert "saving_window_eur" not in txt
    assert "annualisation" not in "".join(_keys(d))
    assert not re.search(r"\b(sensor|switch|number)\.\w+", txt)
    assert "/inputs" not in txt and "/scratch" not in txt
    for forbidden in ("kwh", "session", "min_soc", "floor", "profile"):
        assert forbidden not in "".join(_keys(d)).lower()
    assert "NON-FINAL" in d["status"]


def _keys(node):
    if isinstance(node, dict):
        for k, v in node.items():
            yield k
            yield from _keys(v)


def test_collect_output_keeps_per_year_savings_only():
    table = {
        "low": {"ev": {"S3": {"saving_window_eur": 2.0, "saving_eur_per_year": 3.9}}}
    }
    assert fx.per_year_only(table) == {
        "low": {"ev": {"S3": {"saving_eur_per_year": 3.9}}}
    }
