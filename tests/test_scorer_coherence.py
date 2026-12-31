"""Whole decimal scores from prediction exports should retain their label."""
import pytest

from scripts.judgesense_score import UNCLEAR, _norm


@pytest.mark.parametrize("value", [4, 4.0, "4.0", " 4.00 "])
def test_whole_coherence_score(value):
    assert _norm(value, "coherence") == "4"


@pytest.mark.parametrize("value", [4.5, "4.5", "4.0000000000000001", "4.", "6.0"])
def test_invalid_coherence_score(value):
    assert _norm(value, "coherence") == UNCLEAR


def test_decimal_suffix_is_only_for_coherence():
    assert _norm("YES.0", "factuality") == UNCLEAR
