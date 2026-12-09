"""Pure base-load derivation: total load minus classified flexible sub-meters."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

NEGATIVE_TOLERANCE_KWH = 0.01


def derive_base_load(
    total: Sequence[float | None],
    flexible: Mapping[str, Sequence[float | None]],
) -> list[float | None]:
    """Return the per-quarter base load in kWh.

    ``total`` minus the sum of every ``flexible`` series. A quarter is ``None``
    when the total or any given sub-meter reading is missing, or when the
    residual is below ``-NEGATIVE_TOLERANCE_KWH``. A smaller negative residual
    (meter noise) clamps to 0.0. The caller decides which roles to pass.

    Raises ValueError when the series lengths differ.
    """
    n = len(total)
    for name, series in flexible.items():
        if len(series) != n:
            raise ValueError(
                f"sub-meter {name!r} has {len(series)} samples, expected {n}"
            )
    result: list[float | None] = []
    for i, value in enumerate(total):
        if value is None:
            result.append(None)
            continue
        residual = float(value)
        for series in flexible.values():
            reading = series[i]
            if reading is None:
                result.append(None)
                break
            residual -= reading
        else:
            if residual < -NEGATIVE_TOLERANCE_KWH:
                result.append(None)
            else:
                result.append(max(residual, 0.0))
    return result
