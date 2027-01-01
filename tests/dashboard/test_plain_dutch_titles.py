"""The Dutch dashboard titles avoid jargon the director could not read."""

import pytest

from custom_components.alpha_ems_manager.dashboard.titles import TITLES

FORBIDDEN = (
    "meetgat",
    "oorzaak onbekend",
    "nooit opgeteld",
    "Kasresultaat",
    "Opgeslagen waarde",
)


@pytest.mark.parametrize("term", FORBIDDEN)
def test_nl_titles_avoid_jargon(term: str) -> None:
    hits = [k for k, v in TITLES["nl"].items() if isinstance(v, str) and term in v]
    assert hits == []
