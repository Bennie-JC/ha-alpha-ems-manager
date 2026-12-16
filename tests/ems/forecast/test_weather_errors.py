"""Raw weather issue ring buffer (pure)."""

import random
from datetime import UTC, datetime, timedelta

from custom_components.alpha_ems_manager.ems.forecast.weather_errors import (
    push_issue,
    to_series,
)
from custom_components.alpha_ems_manager.ems.forecast.weather_sigma import sigma_k

T0 = datetime(2026, 1, 5, 6, 0, tzinfo=UTC)


def make_issue(hours: int, temps=(1.0, 2.0), start=None):
    return {
        "issued_at": (T0 + timedelta(hours=hours)).isoformat(),
        "start": (start or T0 + timedelta(hours=hours)).isoformat(),
        "step_minutes": 15,
        "t_c": list(temps),
    }


def _issued(section):
    return [i["issued_at"] for i in section["issues"]]


def test_ring_capped_at_48():
    section: dict = {}
    order = list(range(49))
    order[0], order[10] = order[10], order[0]  # out of order arrival
    for hour in order:
        section = push_issue(section, make_issue(hour))
    assert len(section["issues"]) == 48
    assert _issued(section) == sorted(_issued(section))
    assert make_issue(0)["issued_at"] not in _issued(section)
    assert make_issue(48)["issued_at"] in _issued(section)


def test_same_issue_replaced():
    section = push_issue({}, make_issue(1, (1.0,)))
    section = push_issue(section, make_issue(0))
    section = push_issue(section, make_issue(1, (9.0,)))
    assert len(section["issues"]) == 2
    assert _issued(section) == sorted(_issued(section))
    assert section["issues"][1]["t_c"] == [9.0]


def test_issue_capped_at_400_points():
    section = push_issue({}, make_issue(0, [float(i) for i in range(500)]))
    stored = section["issues"][0]["t_c"]
    assert stored == [float(i) for i in range(400)]


def test_to_series_degenerate_bands():
    issue = push_issue({}, make_issue(0, (3.5, 4.5)))["issues"][0]
    series = to_series(issue)
    assert series.p10 == series.p50 == series.p90 == (3.5, 4.5)
    assert series.issued_at == T0 and series.step_minutes == 15


def test_non_finite_dropped():
    nan, inf = float("nan"), float("inf")
    section = push_issue({}, make_issue(0, (1.0, nan, inf, -inf, None, 2.0)))
    assert section["issues"][0]["t_c"] == [1.0, 2.0]


def test_raw_forecast_stored_uncorrected():
    temps = (-3.25, 0.0, 17.125)
    section = push_issue({}, make_issue(0, temps))
    assert section["issues"][0]["t_c"] == list(temps)


def test_push_never_mutates_input():
    first = push_issue({"obs": {"a": 1}}, make_issue(0))
    snapshot = {"obs": {"a": 1}, "issues": [dict(first["issues"][0])]}
    second = push_issue(first, make_issue(1))
    assert first == snapshot or first["issues"] == snapshot["issues"]
    assert len(first["issues"]) == 1 and len(second["issues"]) == 2
    assert second["obs"] == {"a": 1}


# ------------------------------------------------------------- learning
from custom_components.alpha_ems_manager.ems.forecast.weather_errors import (  # noqa: E402
    bucket_index,
    learn_error_table,
)
from custom_components.alpha_ems_manager.ems.forecast.weather_obs import (  # noqa: E402
    ObsBuffer,
)

OBS_C = 10.0


def _obs(hours: int) -> dict[int, float]:
    """Constant observed temperature for ``hours`` closed hours, via ObsBuffer."""
    buf = ObsBuffer()
    for h in range(hours + 1):
        for minute in (0, 30):
            buf.add(T0 + timedelta(hours=h, minutes=minute), OBS_C)
    return {int(t.timestamp()): v for t, v in buf.hourly() if v is not None}


def _scenario(residuals: list[list[float]], hours: int = 400):
    """Issue ``i`` is issued at hour ``i``; ``residuals[i][j]`` hits hour i+j."""
    section: dict = {}
    for i, row in enumerate(residuals):
        temps = [OBS_C + r for r in row for _ in range(4)]
        section = push_issue(section, make_issue(i, temps))
    obs = _obs(hours)
    return section["issues"], obs, (T0 + timedelta(hours=hours)).timestamp()


def _bucket0(table):
    return table["0"]


def test_few_pairs_no_correction():
    issues, obs, now = _scenario([[5.0] * 6 for _ in range(7)])  # 42 pairs
    table = learn_error_table(issues, obs, now)
    assert table["0"]["n"] == 42
    assert table["0"]["bias_k"] == 0.0
    assert table["0"]["sigma_k"] == sigma_k(3.0)
    for key, mid in (
        ("6", 9.0),
        ("12", 18.0),
        ("24", 36.0),
        ("48", 72.0),
        ("96", 120.0),
    ):
        assert table[key] == {"n": 0, "bias_k": 0.0, "sigma_k": sigma_k(mid)}


def test_bucket_boundaries():
    assert bucket_index(0.0) == 0 and bucket_index(5.99) == 0
    assert bucket_index(6.0) == 1 and bucket_index(12.0) == 2
    assert bucket_index(24.0) == 3 and bucket_index(48.0) == 4
    assert bucket_index(96.0) == 5 and bucket_index(500.0) == 5


def test_bias_clamp():
    issues, obs, now = _scenario([[8.0] * 6 for _ in range(10)])
    assert learn_error_table(issues, obs, now)["0"]["bias_k"] == 3.0
    issues, obs, now = _scenario([[-8.0] * 6 for _ in range(10)])
    assert learn_error_table(issues, obs, now)["0"]["bias_k"] == -3.0


def test_bias_shrinks_with_n():
    for count in (10, 20):  # 60 and 120 pairs
        issues, obs, now = _scenario([[2.0] * 6 for _ in range(count)])
        entry = learn_error_table(issues, obs, now)["0"]
        assert entry["n"] == count * 6
        assert abs(entry["bias_k"] - 2.0 * entry["n"] / (entry["n"] + 20)) < 1e-9


def test_sigma_is_std_about_bias():
    rows = [[1.0 + (2.0 if (i + j) % 2 else -2.0) for j in range(6)] for i in range(10)]
    issues, obs, now = _scenario(rows)
    entry = learn_error_table(issues, obs, now)["0"]
    assert abs(entry["sigma_k"] - 2.0) < 1e-9  # std about the raw bias of 1.0
    assert abs(entry["bias_k"] - 1.0 * 60 / 80) < 1e-9


def test_sigma_grows_with_lead_learned():
    rng = random.Random(7)
    rows = [[rng.gauss(0.0, 0.5 + 0.03 * j) for j in range(96)] for _ in range(48)]
    issues, obs, now = _scenario(rows, hours=300)
    table = learn_error_table(issues, obs, now)
    sigmas = [table[k]["sigma_k"] for k in ("0", "6", "12", "24", "48")]
    assert all(table[k]["n"] >= 48 for k in ("0", "6", "12", "24", "48"))
    assert sigmas == sorted(sigmas) and sigmas[0] < sigmas[-1]


def test_pairing_is_causal():
    # An issue whose series starts 3 h before its issue time.
    issue = make_issue(
        10, [OBS_C + 50.0] * 12 + [OBS_C + 1.0] * 24, start=T0 + timedelta(hours=7)
    )
    obs = _obs(40)
    issues = push_issue({}, issue)["issues"]
    now = (T0 + timedelta(hours=14, minutes=30)).timestamp()
    table = learn_error_table(issues, obs, now)
    # Hours 10..13 are complete at 14:30; the 3 earlier hours are never paired.
    assert table["0"]["n"] == 4
    # An hour still open at ``now`` is not paired either.
    early = learn_error_table(
        issues, obs, (T0 + timedelta(hours=10, minutes=59)).timestamp()
    )
    assert early["0"]["n"] == 0
    # Hours without an observation are skipped.
    assert learn_error_table(issues, {}, now)["0"]["n"] == 0


def _prev(bias=1.5, sigma=2.5, day="2026-01-01"):
    return {"bias_k": bias, "sigma_k": sigma, "n": 99, "last_trusted_day": day}


def test_thin_bucket_keeps_previous_bias_and_sigma():
    issues, obs, now = _scenario([[5.0] * 6 for _ in range(7)])  # 42 pairs
    previous = {"0": _prev(), "6": _prev(-1.0, 3.0, "2026-02-02")}
    table = learn_error_table(issues, obs, now, previous)
    assert table["0"]["n"] == 42
    assert table["0"]["bias_k"] == 1.5
    assert table["0"]["sigma_k"] == 2.5
    assert table["6"]["bias_k"] == -1.0 and table["6"]["sigma_k"] == 3.0


def test_kept_bucket_is_marked_and_carries_last_trusted_day():
    issues, obs, now = _scenario([[5.0] * 6 for _ in range(7)])
    table = learn_error_table(issues, obs, now, {"0": _prev(day="2026-03-03")})
    assert table["0"]["kept"] is True
    assert table["0"]["last_trusted_day"] == "2026-03-03"
    # A bucket without a previous entry is not marked.
    assert "kept" not in table["12"]


def test_enough_pairs_recomputed_despite_previous():
    issues, obs, now = _scenario([[1.0 + (j % 2) for j in range(1)] for _ in range(60)])
    plain = learn_error_table(issues, obs, now)
    merged = learn_error_table(issues, obs, now, {"0": _prev(9.0, 9.0)})
    assert plain["0"]["n"] >= 48
    assert merged["0"] == plain["0"]
    assert "kept" not in merged["0"]
    assert merged["0"]["last_trusted_day"] == "2026-01-21"


def test_previous_without_new_keys_or_malformed_loads_unchanged():
    issues, obs, now = _scenario([[5.0] * 6 for _ in range(7)])
    old_style = {"0": {"n": 3, "bias_k": 0.4, "sigma_k": 1.1}}
    table = learn_error_table(issues, obs, now, old_style)
    assert table["0"]["bias_k"] == 0.4 and table["0"]["sigma_k"] == 1.1
    assert table["0"]["last_trusted_day"] is None
    bad = {"0": {"bias_k": "x", "sigma_k": 1.0}, "6": "junk", "12": {"bias_k": 1.0}}
    table = learn_error_table(issues, obs, now, bad)
    assert table["0"]["bias_k"] == 0.0 and table["0"]["sigma_k"] == sigma_k(3.0)
    assert "kept" not in table["6"] and "kept" not in table["12"]
    assert learn_error_table(issues, obs, now, None)["0"]["bias_k"] == 0.0
