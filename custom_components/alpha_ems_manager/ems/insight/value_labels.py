"""Shared value labels for the insight sections (pure).

One vocabulary for how a published figure came about, so the wear, regret and
efficiency sections label their numbers the same way:

* ``measured``: read straight from a meter or counter;
* ``derived``: computed from measured inputs by a fixed rule;
* ``model``: an estimate from a model or an assumed parameter;
* ``not computed``: nothing is published, with a short machine-readable reason.
"""

from __future__ import annotations

from typing import Final

LABEL_MEASURED: Final = "measured"
LABEL_DERIVED: Final = "derived"
LABEL_MODEL: Final = "model"
LABEL_NOT_COMPUTED: Final = "not computed"

VALUE_LABELS: Final[tuple[str, ...]] = (
    LABEL_MEASURED,
    LABEL_DERIVED,
    LABEL_MODEL,
    LABEL_NOT_COMPUTED,
)


def not_computed(reason: str) -> dict[str, str]:
    """The ``not computed`` marker with the reason it was not computed."""
    return {"label": LABEL_NOT_COMPUTED, "reason": reason}
