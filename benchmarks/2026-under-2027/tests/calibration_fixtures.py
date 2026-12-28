"""Test helpers: a stand-in for the canonical calibration (kept outside git).

The real calibration holds installation specifications and is not in the
repository (D-0487/D-0488). Logic tests run on a temporary copy of the fictional
example whose sha256 is pinned as "canonical" for the duration of the test, so
the scripts' real hash check and ``BENCH_CALIBRATION`` path are exercised
without private data. Tests that need the real file use ``cs.find()`` and skip
when ``BENCH_CALIBRATION`` does not point at it. A plain module, not a conftest:
the documented commands run pytest with ``--noconftest``.
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pytest

_BASE = Path(__file__).resolve().parents[1]
if str(_BASE / "scripts") not in sys.path:
    sys.path.insert(0, str(_BASE / "scripts"))

import calibration_source as cs  # noqa: E402

REAL_CALIBRATION = cs.find()
needs_real_calibration = pytest.mark.skipif(
    REAL_CALIBRATION is None,
    reason=f"set {cs.ENV_VAR} to the canonical calibration (kept outside git)",
)


def install_fake_canonical(mp: pytest.MonkeyPatch, directory: Path) -> Path:
    """Copy the example to ``directory`` and treat it as the canonical file."""
    path = Path(directory) / "calibration.json"
    shutil.copyfile(cs.EXAMPLE, path)
    mp.setattr(cs, "CANONICAL_SHA256", cs.sha256(path))
    mp.setenv(cs.ENV_VAR, str(path))
    return path
