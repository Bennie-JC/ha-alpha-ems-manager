"""Guard: the legacy boiler flag never decides a permission (permit_boiler does)."""

from __future__ import annotations

from pathlib import Path

PKG = Path("custom_components/alpha_ems_manager")
ALLOWED = {"migration.py", "const.py"}
TOKENS = ("CONF_BOILER_CONTROL_ENABLED", "DEFAULT_BOILER_CONTROL_ENABLED")


def _offenders(root: Path) -> list[str]:
    found = []
    for path in sorted(root.rglob("*.py")):
        if path.name in ALLOWED and path.parent == root:
            continue
        text = path.read_text()
        found += [f"{path}: {t}" for t in TOKENS if t in text]
    return found


def test_no_legacy_boiler_flag_read_outside_migration_and_const() -> None:
    assert _offenders(PKG) == []


def test_guard_finds_a_real_offender(tmp_path: Path) -> None:
    (tmp_path / "gate.py").write_text("if o.get(CONF_BOILER_CONTROL_ENABLED): pass\n")
    (tmp_path / "migration.py").write_text("CONF_BOILER_CONTROL_ENABLED\n")
    assert len(_offenders(tmp_path)) == 1
