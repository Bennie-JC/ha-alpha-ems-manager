"""Contract-comparison private-run guard (SYNTHETIC values only).

Refusals before data is opened, the allow-list and the shape guards.
"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from twin import contract_private_run as cpr

FIX = Path(__file__).parent / "fixtures" / "private_like"
HEX = "a" * 64


ROW = {
    "scenario": 1,
    "total_low_eur": 10.5,
    "total_high_eur": 12.0,
    "end_soc_fraction": 0.5,
    "corrected_total_eur": 10.4,
}
GROUP = {"scenario": 1, "period": 0, "days": 6, "total_eur": 3.2}


def _body(rows=None, groups=None):
    return {
        "contracts": rows if rows is not None else [dict(ROW)],
        "groups": groups if groups is not None else [dict(GROUP)],
    }


def _inputs(data: Path):
    names = {}
    for i, k in enumerate(cpr.INPUT_KEYS):
        f = data / f"in{i}.bin"
        f.write_bytes(bytes([i]))
        names[k] = f.name
    return names


@pytest.fixture
def data(tmp_path):
    d = tmp_path / "data"
    d.mkdir()
    return d


def _git_dir(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    return repo


def test_refuses_out_in_git_tree_before_data_is_opened(tmp_path):
    repo = _git_dir(tmp_path)
    calls = []
    with pytest.raises(ValueError, match="git work tree"):
        cpr.run_guarded(
            lambda d: calls.append(d), tmp_path / "missing_data", repo / "o", {}
        )
    assert calls == []
    assert not (repo / "o").exists()


def test_refuses_out_inside_the_repo_checkout():
    out = Path(__file__).parent / "never_written"
    with pytest.raises(ValueError, match="git work tree"):
        cpr.run_guarded(lambda d: _body(), Path("/nonexistent_data_dir"), out, {})
    assert not out.exists()


def test_refuses_out_equal_to_or_inside_data(data):
    for out in (data, data / "sub"):
        with pytest.raises(ValueError, match="data directory"):
            cpr.run_guarded(lambda d: _body(), data, out, _inputs(data))
    assert not (data / "sub").exists()


def test_refuses_symlink_into_git_tree(tmp_path, data):
    repo = _git_dir(tmp_path)
    link = tmp_path / "link"
    link.symlink_to(repo)
    with pytest.raises(ValueError, match="git work tree"):
        cpr.run_guarded(lambda d: _body(), data, link / "o", _inputs(data))
    assert not (repo / "o").exists()


def test_writes_only_allow_listed_aggregates(tmp_path, data):
    out = tmp_path / "out"
    target = cpr.run_guarded(lambda d: _body(), data, out, _inputs(data))
    res = json.loads(target.read_text())
    assert set(res) == set(cpr.CONTRACT_ALLOWED_KEYS)
    assert set(res["input_sha256"]) == set(cpr.INPUT_KEYS)
    assert all(cpr._is_hex64(v) for v in res["input_sha256"].values())
    assert [p.name for p in out.iterdir()] == [cpr.OUT_NAME]


def test_stub_runs_on_the_synthetic_fixture(tmp_path):
    seen = []
    inputs = dict.fromkeys(cpr.INPUT_KEYS, "generate.py")
    cpr.run_guarded(lambda d: seen.append(d) or _body(), FIX, tmp_path / "o", inputs)
    assert seen == [FIX]


def test_module_does_not_import_the_package_itself():
    # The reused guard modules load the package transitively; this one must not.
    src = Path(cpr.__file__).read_text()
    assert "custom_components" not in src
    assert "integration_shim" not in src
    assert "ems_core" not in src


@pytest.mark.parametrize(
    "bad",
    [
        {"extra": 1},
        {"contracts": [{**ROW, "note": 3}], "groups": []},
        {"contracts": [{**ROW, "scenario": "sensor.secret_meter"}], "groups": []},
        {"contracts": [ROW] * 13, "groups": []},
        {"contracts": [ROW], "groups": [{**GROUP, "extra": 1}]},
        {"contracts": [ROW], "groups": [{**GROUP, "period": "sensor.secret_meter"}]},
        {"contracts": [ROW], "groups": [GROUP] * 13},
    ],
)
def test_bad_result_is_rejected_without_echoing_values(tmp_path, data, bad):
    full = {**_body(), **bad} if "extra" in bad else bad
    out = tmp_path / "out"
    with pytest.raises(ValueError, match=r"unexpected|non-numeric") as e:
        cpr.run_guarded(lambda d: full, data, out, _inputs(data))
    msg = str(e.value)
    assert "sensor.secret_meter" not in msg
    assert "extra" not in msg
    assert not out.exists()


def test_check_output_guards_apply(tmp_path):
    base = {"schema_version": 3, "input_sha256": dict.fromkeys(cpr.INPUT_KEYS, HEX)}
    cpr.check_contract_result({**base, **_body()})
    with pytest.raises(ValueError, match="64-hex"):
        cpr.check_contract_result(
            {**base, "input_sha256": dict.fromkeys(cpr.INPUT_KEYS, "xyz"), **_body()}
        )
    with pytest.raises(ValueError, match=r"date|epoch|entity"):
        cpr.check_contract_result({**base, "schema_version": 20250110, **_body()})


def test_unreadable_input_names_the_key_only(tmp_path, data):
    inputs = _inputs(data)
    inputs["pv"] = "absent.bin"
    with pytest.raises(ValueError, match="'pv'") as e:
        cpr.run_guarded(lambda d: _body(), data, tmp_path / "o", inputs)
    assert "absent.bin" not in str(e.value)


def test_precomputed_digest_is_validated(tmp_path, data):
    inputs = _inputs(data)
    inputs.pop("config")
    with pytest.raises(ValueError, match="64-hex"):
        cpr.run_guarded(
            lambda d: _body(), data, tmp_path / "o", inputs, {"config": "xyz"}
        )
    target = cpr.run_guarded(
        lambda d: _body(), data, tmp_path / "o", inputs, {"config": HEX}
    )
    assert json.loads(target.read_text())["input_sha256"]["config"] == HEX


# --- CLI on the synthetic fixture; contracts are invented here, never committed
CONTRACTS = [
    {"import_markup_eur_kwh": 0.02, "energy_tax_eur_kwh": 0.09, "vat": 0.2},
    {
        "import_markup_eur_kwh": 0.05,
        "export_markup_eur_kwh": 0.01,
        "net_metering": True,
    },
]


@pytest.fixture
def cli_data(tmp_path):
    root = tmp_path / "private"
    shutil.copytree(FIX, root)
    (root / "contracts.json").write_text(json.dumps(CONTRACTS))
    return root


def _cli(cli_data, out, *extra, contracts="contracts.json"):
    args = ["--data", str(cli_data), "--out", str(out)]
    args += ["--contracts", str(cli_data / contracts), *extra]
    return cpr.main(args)


def test_cli_writes_allowed_keys_and_five_digests(tmp_path, cli_data):
    out = tmp_path / "out"
    assert _cli(cli_data, out, "--seed", "7") == 0
    res = json.loads((out / cpr.OUT_NAME).read_text())
    assert set(res) == set(cpr.CONTRACT_ALLOWED_KEYS)
    assert res["schema_version"] == 3
    assert set(res["input_sha256"]) == {"prices", "load", "pv", "config", "contracts"}
    assert all(cpr._is_hex64(v) for v in res["input_sha256"].values())
    assert [r["scenario"] for r in res["contracts"]] == [0, 1]
    assert all(set(r) == set(cpr.ROW_KEYS) for r in res["contracts"])
    assert [p.name for p in out.iterdir()] == [cpr.OUT_NAME]


def test_cli_same_seed_is_byte_identical(tmp_path, cli_data):
    outs = []
    for n in range(2):
        _cli(cli_data, tmp_path / f"o{n}", "--seed", "3")
        outs.append((tmp_path / f"o{n}" / cpr.OUT_NAME).read_bytes())
    assert outs[0] == outs[1]


def test_cli_refuses_out_inside_git_or_data_before_data_is_opened(tmp_path):
    repo = _git_dir(tmp_path)
    ghost = tmp_path / "ghost"  # absent: opening it would fail differently
    base = ["--data", str(ghost), "--contracts", str(ghost / "c.json")]
    with pytest.raises(SystemExit, match="git work tree"):
        cpr.main([*base, "--out", str(repo / "o")])
    with pytest.raises(SystemExit, match="data directory"):
        cpr.main([*base, "--out", str(ghost / "o")])


@pytest.mark.parametrize(
    ("bad", "match"),
    [
        ([{"import_markup_eur_kwh": "sensor.secret"}], r"contract 0: non-numeric"),
        ([CONTRACTS[0], {"secret_name": 1.0}], r"contract 1: unknown keys"),
        ([{"vat": True}], r"contract 0: non-numeric"),
        ([{}] * 13, r"1\.\.12"),
        ("notalist", r"1\.\.12"),
    ],
)
def test_cli_bad_contracts_name_the_index_not_the_content(
    tmp_path, cli_data, bad, match
):
    (cli_data / "c.json").write_text(json.dumps(bad))
    out = tmp_path / "out"
    with pytest.raises(SystemExit, match=match) as e:
        _cli(cli_data, out, contracts="c.json")
    assert "secret" not in str(e.value)
    assert not out.exists()


def test_cli_missing_or_foreign_contracts_file(tmp_path, cli_data):
    with pytest.raises(SystemExit, match="cannot be read"):
        _cli(cli_data, tmp_path / "o", contracts="nope.json")
    elsewhere = tmp_path / "elsewhere.json"
    elsewhere.write_text("[]")
    args = ["--data", str(cli_data), "--out", str(tmp_path / "o")]
    with pytest.raises(SystemExit, match="below the data directory"):
        cpr.main([*args, "--contracts", str(elsewhere)])


def test_unknown_or_missing_input_is_refused(tmp_path, data):
    with pytest.raises(ValueError, match="unknown input"):
        cpr.run_guarded(lambda d: _body(), data, tmp_path / "o", {"nope": "x"})
    with pytest.raises(ValueError, match="every fixed input"):
        cpr.run_guarded(lambda d: _body(), data, tmp_path / "o", {})


def _daily(days_per_month):
    import pandas as pd

    idx = [
        f"2025-{m:02d}-{d:02d}"
        for m, n in days_per_month.items()
        for d in range(1, n + 1)
    ]
    return pd.DataFrame(
        {"grid_cost_eur": 1.0, "degradation_eur": 0.5}, index=pd.Index(idx)
    )


def test_month_groups_drop_short_months_and_keep_latest():
    from twin.private_run import MIN_MONTH_DAYS

    daily = _daily({1: MIN_MONTH_DAYS - 1, 2: MIN_MONTH_DAYS, 3: 7, 4: 8})
    rows = cpr._month_groups(2, daily, keep=2)
    assert [r["days"] for r in rows] == [7, 8]
    assert [r["period"] for r in rows] == [1, 2]  # month 1 (short) is absent
    assert all(set(r) == set(cpr.GROUP_KEYS) and r["scenario"] == 2 for r in rows)
    assert rows[0]["total_eur"] == 7 * 1.5


def test_groups_total_never_exceeds_twelve_rows_with_four_contracts(monkeypatch):
    from types import SimpleNamespace

    daily = _daily(dict.fromkeys(range(1, 13), 9))
    summary = {"total_cost_eur": 5.0, "end_soc_kwh": 6.0}
    monkeypatch.setattr(cpr, "pessimistic_frame", lambda f, s: None)
    monkeypatch.setattr(cpr, "run_strategy", lambda *a, **k: (summary, daily))
    body = cpr.make_compare([SimpleNamespace()] * 4, 1, frames=[object()])(Path("."))
    assert len(body["groups"]) == 12
    assert {r["scenario"] for r in body["groups"]} == {0, 1, 2, 3}
    cpr.check_contract_result(
        {
            "schema_version": cpr.SCHEMA_VERSION,
            "input_sha256": dict.fromkeys(cpr.INPUT_KEYS, HEX),
            **body,
        }
    )


def test_end_soc_fraction_and_corrected_total(monkeypatch):
    from types import SimpleNamespace

    from twin.battery import BatteryParams

    b = BatteryParams()
    summary = {"total_cost_eur": 5.0, "end_soc_kwh": 0.8 * b.capacity_kwh}
    monkeypatch.setattr(cpr, "pessimistic_frame", lambda f, s: None)
    monkeypatch.setattr(cpr, "run_strategy", lambda *a, **k: (summary, _daily({1: 6})))
    row = cpr.make_compare([SimpleNamespace()], 1, frames=[object()])(Path("."))[
        "contracts"
    ][0]
    assert row["end_soc_fraction"] == 0.8
    gain = (0.8 - b.initial_soc_frac) * b.capacity_kwh
    assert row["corrected_total_eur"] == round(5.0 - gain * 0.10, 4)
