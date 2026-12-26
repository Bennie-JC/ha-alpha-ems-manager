"""The execution target tolerance is defined once, in ``const``."""

from __future__ import annotations

import re
from pathlib import Path

from custom_components.alpha_ems_manager import const, execution


def test_constant_is_quarter_kwh_bucket() -> None:
    assert const.EXECUTION_TARGET_TOLERANCE_KWH == 0.25


def test_execution_alias_is_the_shared_constant() -> None:
    assert const.EXECUTION_TARGET_TOLERANCE_KWH is execution.TARGET_TOLERANCE_KWH
    assert execution.TARGET_TOLERANCE_KWH == 0.25


def test_const_declares_final_annotation() -> None:
    src = Path(const.__file__).read_text()
    assert re.search(r"^EXECUTION_TARGET_TOLERANCE_KWH: Final = 0\.25$", src, re.M)


def test_execution_has_no_literal_tolerance_assignment() -> None:
    src = Path(execution.__file__).read_text()
    assert not re.search(r"^TARGET_TOLERANCE_KWH\b.*=\s*0\.25", src, re.M)


def test_quarter_comment_names_new_constant() -> None:
    src = Path(const.__file__).read_text()
    assert (
        "deliberately not** :data:`execution.TARGET_TOLERANCE_KWH`" not in src.lower()
    )
    assert ":data:`EXECUTION_TARGET_TOLERANCE_KWH`" in src
