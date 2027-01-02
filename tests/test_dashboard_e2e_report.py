"""Report logic and CLI wiring of the dashboard browser check. No browser needed."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from scripts.dashboard_e2e import browser, lovelace, run

ROOT = Path(__file__).resolve().parents[1]


#: A recorded EMS charge write on the simulated inverter (the write scenario).
WRITE_STATES = [
    {
        "entity_id": "number.sim_inverter_dispatch_power",
        "attributes": {"writes": [-2.3]},
    },
    {
        "entity_id": "switch.sim_inverter_dispatch_enable",
        "attributes": {"writes": [True]},
    },
]


def _patch_pipeline(monkeypatch, tmp_path, results, calls):
    monkeypatch.setattr(
        run, "start_boot", lambda a, w, s="blocked": ({"base_url": "http://x:1"}, 4242)
    )
    monkeypatch.setattr(run, "stop_ha", lambda pid: calls.append(("stop", pid)))
    monkeypatch.setattr(
        run.token,
        "token_path",
        lambda w: _token_file(tmp_path),
    )
    monkeypatch.setattr(
        run.lovelace, "inject_broken_card", lambda *a: calls.append(("inject",))
    )

    class _WS:
        def close(self):
            pass

    monkeypatch.setattr(run.token, "api_get", lambda *a: [])
    monkeypatch.setattr(run.lovelace, "connect", lambda *a: _WS())
    monkeypatch.setattr(run.lovelace, "get_config", lambda ws: {"views": [{}]})
    monkeypatch.setattr(run.browser, "check_views", lambda *a, **k: results)
    monkeypatch.setattr(run.boot, "resolve_workdir", lambda w: tmp_path)
    monkeypatch.setattr(
        run.drive,
        "drive",
        lambda b, a, s, **k: (
            calls.extend([("drive", s), ("drive_kwargs", s, k)]) or {"reached": True}
        ),
    )
    monkeypatch.setattr(run.drive, "states", lambda *a: list(WRITE_STATES))


def _token_file(tmp_path: Path) -> Path:
    path = tmp_path / "t.json"
    path.write_text(json.dumps({"access_token": "tok"}))
    return path


def _args(tmp_path, *extra):
    return ["--artifacts-dir", str(tmp_path / "art"), *extra]


def test_clean_result_exits_zero(monkeypatch, tmp_path, capsys) -> None:
    calls: list = []
    clean = [browser.PageResult("0", "nl"), browser.PageResult("0", "en")]
    _patch_pipeline(monkeypatch, tmp_path, clean, calls)
    assert run.main(_args(tmp_path)) == 0
    assert json.loads(capsys.readouterr().out)["ok"] is True
    assert ("stop", 4242) in calls and ("inject",) not in calls


def test_error_card_exits_nonzero_and_is_listed(monkeypatch, tmp_path, capsys) -> None:
    bad = browser.PageResult("overview", "nl", error_cards=["Custom element missing"])
    _patch_pipeline(monkeypatch, tmp_path, [browser.PageResult("0", "en"), bad], [])
    assert run.main(_args(tmp_path)) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["ok"] is False
    # The same canned results come back for each of the two scenarios.
    assert len(report["failing"]) == 2
    assert report["failing"][0] == {
        "scenario": "",
        "missing_texts": [],
        "view": "overview",
        "language": "nl",
        "error_cards": ["Custom element missing"],
        "bad_texts": [],
        "console_errors": [],
        "overflow": [],
        "width": 0,
    }


def test_bad_text_and_console_error_fail() -> None:
    for kwargs in ({"bad_texts": ["Entity not available"]}, {"console_errors": ["e"]}):
        report = browser.build_report([browser.PageResult("v", "en", **kwargs)])
        assert browser.exit_code(report) == 1


def test_no_pages_is_not_clean() -> None:
    assert browser.exit_code(browser.build_report([])) == 1


def test_inject_flag_reaches_injection_step(monkeypatch, tmp_path) -> None:
    assert run.build_parser().parse_args(_args(tmp_path)).inject_broken_card is False
    calls: list = []
    broken = [browser.PageResult("0", "en", error_cards=["x"])]
    _patch_pipeline(monkeypatch, tmp_path, broken, calls)
    assert run.main(_args(tmp_path, "--inject-broken-card")) == 1
    assert ("inject",) in calls


def test_artifacts_dir_inside_repo_is_refused(capsys) -> None:
    inside = ROOT / "tmp-e2e-artifacts"
    with pytest.raises(ValueError, match="inside the repository"):
        browser.check_artifacts_dir(inside, ROOT)
    assert run.main(["--artifacts-dir", str(inside)]) == 2
    assert not inside.exists()


def test_broken_card_is_added_to_first_view() -> None:
    cfg = {"views": [{"cards": [{"type": "entities"}]}, {"cards": []}]}
    out = lovelace.add_broken_card(cfg)
    assert out["views"][0]["cards"][-1] == lovelace.BROKEN_CARD
    assert len(cfg["views"][0]["cards"]) == 1
    sections = lovelace.add_broken_card({"views": [{"sections": []}]})
    assert sections["views"][0]["sections"][0]["cards"] == [lovelace.BROKEN_CARD]


def test_view_paths_fall_back_to_index() -> None:
    assert lovelace.view_paths({"views": [{"path": "a"}, {}]}) == ["a", "1"]


_FAKE_DOM = """
const T = (t) => ({nodeType: 3, textContent: t});
const E = (name, kids = [], shadow = null) =>
  ({nodeType: 1, localName: name, childNodes: kids, shadowRoot: shadow,
    get textContent() { return kids.map((k) => k.textContent).join(''); }});
const R = (kids) => ({nodeType: 11, childNodes: kids,
  get textContent() { return kids.map((k) => k.textContent).join(''); }});
// text deep in light DOM, inside a nested shadow root, plus an error card
const doc = R([E('div', [E('span', [T('Entity not available')])]),
  E('hui-card', [], R([E('hui-warning', [E('p', [T('Entity not FOUND: x')])]),
    E('hui-error-card', [], R([T('Custom element missing')]))])),
  E('p', [T('all fine')])]);
const document = doc;
const found = (%s)('entity not available|entity not found');
console.log(JSON.stringify(found));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_collect_js_finds_nested_texts_and_cards_once() -> None:
    script = _FAKE_DOM % browser.COLLECT_JS
    out = subprocess.run(
        ["node", "-e", script], capture_output=True, text=True, check=True, timeout=60
    )
    found = json.loads(out.stdout)
    assert found["cards"] == ["Custom element missing"]
    assert found["texts"] == ["Entity not available", "Entity not FOUND: x"]


def test_missing_text_fails_and_is_listed() -> None:
    gap = browser.PageResult(
        browser.EXPECTATIONS_VIEW, "nl", scenario="blocked", missing_texts=["x"]
    )
    report = browser.build_report([browser.PageResult("0", "nl"), gap])
    assert browser.exit_code(report) == 1
    assert report["failing"][0]["missing_texts"] == ["x"]
    assert [r["ok"] for r in report["results"]] == [True, False]
    assert report["results"][1]["scenario"] == "blocked"


def test_every_scenario_is_booted_and_checked(monkeypatch, tmp_path, capsys) -> None:
    seen: list = []
    clean = [browser.PageResult("0", "nl"), browser.PageResult("0", "en")]
    _patch_pipeline(monkeypatch, tmp_path, clean, [])
    monkeypatch.setattr(
        run,
        "start_boot",
        lambda a, w, s="blocked": (seen.append(("boot", s)), ({"base_url": "u"}, 1))[1],
    )
    monkeypatch.setattr(
        run.browser,
        "check_views",
        lambda *a, **k: (seen.append(("check", k["scenario"])), clean)[1],
    )
    assert run.main(_args(tmp_path)) == 0
    assert seen == [
        ("boot", "blocked"),
        ("check", "blocked"),
        ("boot", "confirmed"),
        ("check", "confirmed"),
        ("boot", "charge_write"),
        ("boot", "charge_write_mid_quarter"),
    ]
    assert json.loads(capsys.readouterr().out)["pages_checked"] == 4


def test_only_the_write_scenario_waits_for_its_charge_window(
    monkeypatch, tmp_path
) -> None:
    calls: list = []
    _patch_pipeline(monkeypatch, tmp_path, [browser.PageResult("0", "nl")], calls)
    run.main(_args(tmp_path))
    timeouts = {c[1]: c[2].get("timeout_s") for c in calls if c[0] == "drive_kwargs"}
    assert timeouts == {
        "blocked": None,
        "confirmed": None,
        "charge_write": run.drive.WRITE_DRIVE_TIMEOUT_S,
        "charge_write_mid_quarter": run.drive.WRITE_DRIVE_TIMEOUT_S,
    }


def test_scenario_check_text_is_wired_to_expectations(monkeypatch, tmp_path) -> None:
    got: dict = {}
    _patch_pipeline(monkeypatch, tmp_path, [browser.PageResult("0", "nl")], [])
    monkeypatch.setattr(
        run.browser,
        "check_views",
        lambda *a, **k: got.setdefault(k["scenario"], k["check_text"]) and [],
    )
    run.main(_args(tmp_path))
    assert got["blocked"]("en", "nothing here")
    assert got["confirmed"]("nl", "nothing here")


def test_expectations_result_name_is_no_view_path() -> None:
    from scripts.dashboard_e2e import lovelace as lv

    cfg = {"views": [{"path": "expectations"}, {"path": "plan"}]}
    assert browser.EXPECTATIONS_VIEW not in lv.view_paths(cfg)
    assert "/" not in browser.EXPECTATIONS_VIEW


def test_each_scenario_is_driven_before_its_views(monkeypatch, tmp_path) -> None:
    calls: list = []
    clean = [browser.PageResult("0", "nl")]
    _patch_pipeline(monkeypatch, tmp_path, clean, calls)
    monkeypatch.setattr(
        run.browser,
        "check_views",
        lambda *a, **k: calls.append(("check", k["scenario"])) or clean,
    )
    assert run.main(_args(tmp_path)) == 0
    order = [c for c in calls if c[0] in ("drive", "check")]
    assert order == [
        ("drive", "blocked"),
        ("check", "blocked"),
        ("drive", "confirmed"),
        ("check", "confirmed"),
        ("drive", "charge_write"),
        ("drive", "charge_write_mid_quarter"),
    ]


def test_a_missing_ems_write_fails_the_run_and_stops_ha(
    monkeypatch, tmp_path, capsys
) -> None:
    calls: list = []
    _patch_pipeline(monkeypatch, tmp_path, [browser.PageResult("0", "nl")], calls)
    monkeypatch.setattr(run.drive, "states", lambda *a: [])
    assert run.main(_args(tmp_path)) == 1
    assert "no write recorded" in capsys.readouterr().out
    assert calls[-1] == ("stop", 4242)


def test_language_switch_waits_unless_a_broken_card_was_injected(
    monkeypatch, tmp_path
) -> None:
    used: list = []
    _patch_pipeline(monkeypatch, tmp_path, [browser.PageResult("0", "nl")], [])
    monkeypatch.setattr(
        run.browser, "check_views", lambda *a, **k: used.append(a[5]) or []
    )
    run.main(_args(tmp_path))
    assert set(used) == {run.set_language_and_wait}
    used.clear()
    run.main(_args(tmp_path, "--inject-broken-card"))
    assert set(used) == {run.lovelace.set_language}


def _plan_view(language: str) -> dict:
    from scripts.dashboard_e2e import expect

    return {"views": [{"title": expect.view_title("view_plan", language)}]}


def test_dashboard_in_language_reads_the_plan_view_title() -> None:
    assert run.dashboard_in_language(_plan_view("nl"), "nl")
    assert not run.dashboard_in_language(_plan_view("en"), "nl")
    assert run.dashboard_in_language(_plan_view("en"), "en")
    assert not run.dashboard_in_language({"views": []}, "en")


def _fake_language_env(monkeypatch, configs: list[dict], calls: list):
    class _WS:
        def close(self):
            pass

    monkeypatch.setattr(
        run.lovelace, "set_language", lambda b, a, lang: calls.append(lang)
    )
    monkeypatch.setattr(run.lovelace, "connect", lambda *a: _WS())
    monkeypatch.setattr(run.lovelace, "get_config", lambda ws: configs.pop(0))


def test_set_language_and_wait_returns_once_regenerated(monkeypatch) -> None:
    calls: list = []
    configs = [_plan_view("en"), _plan_view("en"), _plan_view("nl")]
    _fake_language_env(monkeypatch, configs, calls)
    slept: list = []
    run.set_language_and_wait(
        "http://h:1", "tok", "nl", sleep=slept.append, clock=lambda: 0.0
    )
    assert calls == ["nl"]
    assert slept == [1.0, 1.0]
    assert configs == []


def test_set_language_and_wait_times_out(monkeypatch) -> None:
    configs = [_plan_view("en")] * 5
    _fake_language_env(monkeypatch, list(configs), [])
    ticks = iter([0.0, 30.0, 61.0])
    with pytest.raises(TimeoutError, match="nl"):
        run.set_language_and_wait(
            "http://h:1", "tok", "nl", sleep=lambda s: None, clock=lambda: next(ticks)
        )


def test_set_language_updates_core_language_before_the_user(monkeypatch) -> None:
    sent: list = []

    class _WS:
        def command(self, message):
            sent.append(message)

        def close(self):
            pass

    monkeypatch.setattr(lovelace, "connect", lambda *a: _WS())
    lovelace.set_language("http://h:1", "tok", "nl")
    assert sent[0] == {"type": "config/core/update", "language": "nl"}
    assert sent[1]["type"] == "frontend/set_user_data"
    assert sent[1]["value"]["language"] == "nl"


_DUTCH_DOM = _FAKE_DOM.replace("Entity not available", "Entiteit niet gevonden")


@pytest.mark.parametrize(
    "text",
    [
        "Entiteit niet gevonden: sensor.x",
        "ENTITEIT NIET GEVONDEN",
        "Entiteit niet beschikbaar",
        "Entity not found: sensor.x",
        "entity NOT available",
    ],
)
def test_bad_text_matches_dutch_and_english(text: str) -> None:
    assert browser.BAD_TEXT.search(text)


def test_bad_text_ignores_ordinary_text() -> None:
    assert not browser.BAD_TEXT.search("Boiler: 52 °C, next legionella run Sunday")


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_collect_js_finds_the_dutch_text_with_the_real_pattern() -> None:
    script = (
        _DUTCH_DOM.replace(
            "'entity not available|entity not found'",
            repr(browser.BAD_TEXT.pattern),
        )
        % browser.COLLECT_JS
    )
    out = subprocess.run(
        ["node", "-e", script], capture_output=True, text=True, check=True, timeout=60
    )
    assert json.loads(out.stdout)["texts"] == [
        "Entiteit niet gevonden",
        "Entity not FOUND: x",
    ]


def test_a_page_with_the_text_fails_the_report() -> None:
    page = browser.PageResult("thermal", "nl", bad_texts=["Entiteit niet gevonden"])
    report = browser.build_report([browser.PageResult("0", "nl"), page])
    assert browser.exit_code(report) == 1
    assert report["failing"][0]["bad_texts"] == ["Entiteit niet gevonden"]


class _FakePage:
    def __init__(self, log: list, overflow: list[str]) -> None:
        self.log, self.overflow, self.width = log, overflow, 0

    def on(self, *_a) -> None:
        pass

    def set_viewport_size(self, size: dict) -> None:
        self.width = size["width"]

    def goto(self, url: str) -> None:
        self.log.append(("goto", url, self.width))

    def wait_for_selector(self, *_a) -> None:
        pass

    def wait_for_load_state(self, *_a, **_k) -> None:
        pass

    def wait_for_timeout(self, *_a) -> None:
        pass

    def evaluate(self, script: str, *_a):
        if script == browser.COLLECT_JS:
            return {"cards": [], "texts": []}
        if script == browser.OVERFLOW_JS:
            return self.overflow if self.width == 390 else []
        return "text"

    def screenshot(self, path: str, full_page: bool) -> None:
        self.log.append(("shot", Path(path).name, self.width))

    def close(self) -> None:
        pass


def _run_fake_browser(monkeypatch, tmp_path, overflow: list[str]):
    import sys
    import types

    log: list = []

    class Context:
        def add_init_script(self, *_a) -> None:
            pass

        def new_page(self):
            return _FakePage(log, overflow)

        def close(self) -> None:
            pass

    class Browser:
        def new_context(self, **_k):
            return Context()

        def close(self) -> None:
            pass

    class PW:
        chromium = types.SimpleNamespace(launch=lambda: Browser())

        def __enter__(self):
            return self

        def __exit__(self, *_a) -> None:
            pass

    pkg = types.ModuleType("playwright")
    api = types.ModuleType("playwright.sync_api")
    api.sync_playwright = lambda: PW()
    monkeypatch.setitem(sys.modules, "playwright", pkg)
    monkeypatch.setitem(sys.modules, "playwright.sync_api", api)
    results = browser.check_views(
        "http://ha", "tok", ["overview", "financial"], tmp_path, "ems",
        lambda *_a: None, scenario="s",
    )  # fmt: skip
    return results, log


def test_financial_view_is_shot_at_two_widths_in_both_languages(
    monkeypatch, tmp_path
) -> None:
    results, log = _run_fake_browser(monkeypatch, tmp_path, [])
    report = browser.build_report(results)
    financial = sorted(
        p for p in report["screenshots"] if "-financial-" in Path(p).name
    )
    assert [Path(p).name for p in financial] == [
        "s-ems-financial-en-w1440.png",
        "s-ems-financial-en-w390.png",
        "s-ems-financial-nl-w1440.png",
        "s-ems-financial-nl-w390.png",
    ]
    shots = {(n, w) for kind, n, w in log if kind == "shot"}
    assert ("s-ems-financial-en-w390.png", 390) in shots
    assert ("s-ems-financial-nl-w1440.png", 1440) in shots
    assert ("s-ems-overview-en.png", 1400) in shots
    assert report["ok"] is True


def test_horizontal_overflow_in_financial_view_fails_and_names_the_element(
    monkeypatch, tmp_path
) -> None:
    results, _ = _run_fake_browser(
        monkeypatch, tmp_path, ["div.wide (scrollWidth 500)"]
    )
    report = browser.build_report(results)
    assert report["ok"] is False
    assert {(f["view"], f["width"]) for f in report["failing"]} == {("financial", 390)}
    assert report["failing"][0]["overflow"] == ["div.wide (scrollWidth 500)"]
