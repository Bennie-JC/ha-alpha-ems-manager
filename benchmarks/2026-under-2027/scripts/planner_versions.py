"""Load the real Alpha EMS planner (LP) of a git ref from its own worktree.

The benchmark compares planner versions (S3 = release beta.113, S4 = the head of
the programme line, S5 = variants). A version is a git ref; it is checked out into
a temporary detached worktree and ``ems.optimizer.model`` is imported from THERE,
never from the working tree. The commit sha of every version is recorded.

One Python process can hold one version only (the integration package name is
fixed), so a process pool worker calls :func:`load_planner` once and keeps the
result. ``load_planner`` refuses a second, different directory in the same process
and refuses to run when the package already came from somewhere else.

``PlannerAdapter`` builds the ``Problem`` of a version from version-neutral
inputs. It passes only the fields the version's ``Problem`` knows, so an older
or newer API does not break the call; the dropped fields are recorded per version
(``dropped_fields``) and end up in the results.

The planner here is the production LP (``ems.optimizer.model.build_and_solve``,
HiGHS) with the production ``Problem``; the coordinator loop around it (HA
inputs, write paths) is not part of the replay.
"""

from __future__ import annotations

import contextlib
import dataclasses
import importlib
import shutil
import subprocess
import sys
import tempfile
import types
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path

PARENT = "custom_components"
PACKAGE = f"{PARENT}.alpha_ems_manager"
PKG_REL = Path(PARENT) / "alpha_ems_manager"


class PlannerLoadError(RuntimeError):
    """The planner of a ref cannot be loaded as asked."""


def git(repo: Path, *args: str) -> str:
    out = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return out.stdout.strip()


def resolve_sha(repo: Path, ref: str) -> str:
    """Full commit sha of ``ref`` (tag, branch or sha)."""
    try:
        return git(repo, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
    except subprocess.CalledProcessError as exc:
        raise PlannerLoadError(f"git ref {ref!r} not found in {repo}") from exc


@contextlib.contextmanager
def worktree(
    repo: Path, ref: str, parent: Path | None = None
) -> Iterator[tuple[Path, str]]:
    """Detached temp worktree of ``ref``: yields ``(path, sha)``, removed on exit."""
    sha = resolve_sha(repo, ref)
    base = Path(tempfile.mkdtemp(prefix="bench-planner-", dir=parent))
    path = base / "wt"
    try:
        git(repo, "worktree", "add", "--detach", "--force", str(path), sha)
        yield path, sha
    finally:
        with contextlib.suppress(subprocess.CalledProcessError):
            git(repo, "worktree", "remove", "--force", str(path))
        shutil.rmtree(base, ignore_errors=True)
        with contextlib.suppress(subprocess.CalledProcessError):
            git(repo, "worktree", "prune")


@dataclass(slots=True)
class Planner:
    """The imported planner modules of one version."""

    root: Path
    sha: str
    model: types.ModuleType
    terminal: types.ModuleType
    battery: types.ModuleType
    pv: types.ModuleType
    problem_fields: frozenset[str] = field(default_factory=frozenset)


_LOADED: Planner | None = None


def _install_stubs(pkg_dir: Path) -> None:
    parent = types.ModuleType(PARENT)
    parent.__path__ = []
    package = types.ModuleType(PACKAGE)
    package.__path__ = [str(pkg_dir)]
    sys.modules[PARENT] = parent
    sys.modules[PACKAGE] = package


def load_planner(root: Path, sha: str) -> Planner:
    """Import the planner from the worktree ``root`` (once per process)."""
    global _LOADED
    root = Path(root).resolve()
    if _LOADED is not None:
        if _LOADED.root == root:
            return _LOADED
        raise PlannerLoadError(
            f"this process already holds the planner of {_LOADED.root}"
        )
    if PACKAGE in sys.modules or PARENT in sys.modules:
        raise PlannerLoadError(f"{PACKAGE} is already imported from another place")
    pkg_dir = root / PKG_REL
    if not (pkg_dir / "ems" / "optimizer" / "model.py").is_file():
        raise PlannerLoadError(f"no planner under {pkg_dir}")
    _install_stubs(pkg_dir)
    try:
        mods = {
            name: importlib.import_module(f"{PACKAGE}.{mod}")
            for name, mod in (
                ("model", "ems.optimizer.model"),
                ("terminal", "ems.optimizer.terminal"),
                ("battery", "ems.assets.battery"),
                ("pv", "ems.assets.pv"),
            )
        }
    except BaseException:
        for name in [
            n for n in sys.modules if n == PARENT or n.startswith(PARENT + ".")
        ]:
            del sys.modules[name]
        raise
    for mod in mods.values():
        origin = Path(mod.__file__ or "").resolve()
        if root not in origin.parents:
            raise PlannerLoadError(f"{mod.__name__} came from {origin}, not {root}")
    fields = frozenset(f.name for f in dataclasses.fields(mods["model"].Problem))
    _LOADED = Planner(root=root, sha=sha, problem_fields=fields, **mods)
    return _LOADED


@dataclass(frozen=True, slots=True)
class PlanInputs:
    """Version-neutral inputs of one plan (energies kWh per step, prices EUR/kWh)."""

    step_h: float
    import_price: Sequence[float]
    export_price: Sequence[float]
    load_kwh: Sequence[float]
    pv_kwh: Sequence[float]
    soc0_kwh: float
    capacity_kwh: float
    floor_frac: float
    reserve_frac: float
    max_charge_kw: float
    max_discharge_kw: float
    eff_charge: float
    eff_discharge: float
    wear_eur_per_dc_kwh: float
    inverter_ac_max_kw: float
    grid_limit_kw: float
    terminal_slope_eur_kwh: float = 0.0
    hurdle_eur_kwh: float = 0.0
    # Hard end condition: SoC after the LAST step >= this (kWh), set only when the
    # plan's horizon reaches the end of the simulated trace. It becomes the
    # emergency floor of the last step and replaces the terminal value (energy
    # left after the trace end is worth nothing, so the LP keeps no surplus).
    # None = no end condition (the behaviour before this option).
    end_soc_kwh: float | None = None


@dataclass(slots=True)
class PlannerAdapter:
    """Build and solve the ``Problem`` of one planner version."""

    planner: Planner
    time_limit_s: float = 20.0
    dropped_fields: set[str] = field(default_factory=set)
    solve_failures: int = 0
    failure_kinds: dict[str, int] = field(default_factory=dict)

    @property
    def sha(self) -> str:
        return self.planner.sha

    def problem(self, p: PlanInputs):
        m = self.planner
        n = len(p.import_price)
        battery = m.battery.BatterySpec(
            capacity_kwh=p.capacity_kwh,
            min_soc_frac=p.floor_frac,
            max_soc_frac=1.0,
            max_charge_kw=p.max_charge_kw,
            max_discharge_kw=p.max_discharge_kw,
            bands=(
                m.battery.EfficiencyBand(
                    max(p.max_charge_kw, p.max_discharge_kw),
                    p.eff_charge,
                    p.eff_discharge,
                ),
            ),
            wear_eur_per_dc_kwh=p.wear_eur_per_dc_kwh,
        )
        inverter = m.pv.InverterSpec(
            max_ac_kw=p.inverter_ac_max_kw, curtail_supported=True
        )
        export, _ = m.model.clamp_exports(list(p.import_price), list(p.export_price))
        usable = p.capacity_kwh * (1.0 - p.floor_frac)
        floors = (p.reserve_frac,) * n
        if p.end_soc_kwh is not None:
            if "emergency_floor_frac" not in m.problem_fields:
                raise PlannerLoadError(
                    f"Problem of {self.sha[:9]} has no per-step floor: "
                    "end_soc_kwh cannot be enforced"
                )
            end = max(p.reserve_frac, p.end_soc_kwh / p.capacity_kwh)
            floors = (*floors[:-1], end)
        kwargs = {
            "steps": n,
            "step_h": p.step_h,
            "import_price": list(p.import_price),
            "export_price": list(export),
            "load_kwh": list(p.load_kwh),
            "pv_kwh": list(p.pv_kwh),
            "battery": battery,
            "inverter": inverter,
            "soc0_kwh": p.soc0_kwh,
            "max_import_kw": p.grid_limit_kw,
            "emergency_floor_frac": floors,
            "hurdle_eur_kwh": p.hurdle_eur_kwh,
        }
        if p.terminal_slope_eur_kwh > 0 and p.end_soc_kwh is None:
            kwargs["terminal"] = m.terminal.TerminalValue.constant(
                usable, p.terminal_slope_eur_kwh
            )
        known = {k: v for k, v in kwargs.items() if k in m.problem_fields}
        self.dropped_fields |= set(kwargs) - set(known)
        for required in ("steps", "import_price", "load_kwh", "pv_kwh", "battery"):
            if required not in known:
                raise PlannerLoadError(f"Problem of {self.sha[:9]} lacks {required}")
        return m.model.Problem(**known)

    def plan(self, p: PlanInputs) -> tuple[list[float], list[float]]:
        """Planned (charge, discharge) AC kWh per step; zeros when the LP fails."""
        problem = self.problem(p)
        try:
            raw = self.planner.model.build_and_solve(
                problem, time_limit_s=self.time_limit_s
            )
        except self.planner.model.SolveError as exc:
            self.solve_failures += 1
            kind = f"{type(exc).__name__}: {str(exc)[:80]}"
            self.failure_kinds[kind] = self.failure_kinds.get(kind, 0) + 1
            n = len(p.import_price)
            return [0.0] * n, [0.0] * n
        return (
            [float(v) for v in raw.charge_ac_kwh],
            [float(v) for v in raw.discharge_ac_kwh],
        )
