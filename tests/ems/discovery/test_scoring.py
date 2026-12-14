"""Tests for the evidence scoring core."""

from custom_components.alpha_ems_manager.ems.discovery import scoring
from custom_components.alpha_ems_manager.ems.discovery.confidence import Confidence
from custom_components.alpha_ems_manager.ems.discovery.scoring import (
    SCORE_CERTAIN_MIN,
    SCORE_LIKELY_MIN,
    SCORE_TIE_MARGIN,
    Candidate,
    Evidence,
    best_candidate,
    rank_candidates,
    score_to_confidence,
)


def _cand(key, *weights):
    return Candidate(key, tuple(Evidence(f"e{i}", w) for i, w in enumerate(weights)))


def test_score_sums_and_clamps():
    assert _cand("a", 0.25, 0.25).score == 0.5
    assert _cand("a", 0.8, 0.8).score == 1.0
    assert _cand("a", 0.2, -0.5).score == 0.0
    assert _cand("a").score == 0.0


def test_candidate_keeps_evidence():
    ev = (Evidence("name", 0.4, "matches"), Evidence("unit", 0.3))
    assert Candidate("a", ev).evidence == ev


def test_thresholds_are_ordered():
    assert 0 < SCORE_LIKELY_MIN < SCORE_CERTAIN_MIN <= 1
    assert 0 < SCORE_TIE_MARGIN < 1


def test_certain_boundary():
    assert score_to_confidence(SCORE_CERTAIN_MIN) is Confidence.CERTAIN
    assert score_to_confidence(SCORE_CERTAIN_MIN + 0.01) is Confidence.CERTAIN
    assert score_to_confidence(SCORE_CERTAIN_MIN - 0.01) is Confidence.LIKELY


def test_likely_boundary():
    assert score_to_confidence(SCORE_LIKELY_MIN) is Confidence.LIKELY
    assert score_to_confidence(SCORE_LIKELY_MIN + 0.01) is Confidence.LIKELY
    assert score_to_confidence(SCORE_LIKELY_MIN - 0.01) is Confidence.UNCERTAIN


def test_tie_margin_boundary():
    top = 1.0
    assert score_to_confidence(top, top) is Confidence.UNCERTAIN
    assert score_to_confidence(top, top - SCORE_TIE_MARGIN) is Confidence.UNCERTAIN
    assert score_to_confidence(top, top - SCORE_TIE_MARGIN - 0.01) is Confidence.CERTAIN


def test_best_candidate_close_second_is_uncertain():
    best, conf = best_candidate([_cand("a", 0.9), _cand("b", 0.85)])
    assert best.key == "a"
    assert conf is Confidence.UNCERTAIN


def test_best_candidate_clear_winner():
    best, conf = best_candidate([_cand("a", 0.9), _cand("b", 0.2)])
    assert (best.key, conf) == ("a", Confidence.CERTAIN)


def test_best_candidate_single_and_empty():
    assert best_candidate([_cand("a", 0.6)])[1] is Confidence.LIKELY
    assert best_candidate([]) is None


def test_tie_orders_by_key_regardless_of_input_order():
    a, b, c = _cand("a", 0.5), _cand("b", 0.5), _cand("c", 0.9)
    expected = ["c", "a", "b"]
    assert [x.key for x in rank_candidates([b, c, a])] == expected
    assert [x.key for x in rank_candidates([a, b, c])] == expected
    assert best_candidate([b, a])[0].key == "a"


def test_module_is_pure_inputs_not_mutated():
    cands = [_cand("b", 0.1), _cand("a", 0.2)]
    rank_candidates(cands)
    assert [c.key for c in cands] == ["b", "a"]
    assert hasattr(scoring, "SCORE_TIE_MARGIN")
