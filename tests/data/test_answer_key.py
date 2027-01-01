"""Tests for the answer key, using small sets of made-up facts."""

import json
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from spreadwise.core.figures import Figure
from spreadwise.data.answer_key import Answer, AnswerKey, AnswerKeyError, Label, read_answer_key

YEAR = "2025-01-01T00:00:00/2026-01-01T00:00:00"
YEAR_BEFORE = "2024-01-01T00:00:00/2025-01-01T00:00:00"
YEAR_END = "2026-01-01T00:00:00"


def fact(concept: str, period: str, value: str | None, **changes: Any) -> dict[str, Any]:  # noqa: ANN401
    """Build a fact in thousands of euros.

    Args:
        concept: Name of the IFRS concept, without the prefix.
        period: Period or date, as the facts file writes it.
        value: The full amount.
        **changes: ``decimals`` or ``unit`` to replace, or extra dimensions.

    Returns:
        The fact as JSON data.
    """
    decimals = changes.pop("decimals", -3)
    dimensions = {
        "concept": f"ifrs-full:{concept}",
        "entity": "scheme:ABC",
        "period": period,
        "unit": "iso4217:EUR",
        **changes,
    }
    return {"value": value, "decimals": decimals, "dimensions": dimensions}


REVENUE = fact("Revenue", YEAR, "109007000.0")


def read(folder: Path, *facts: dict[str, Any]) -> AnswerKey:
    """Save facts to a file and read the answer key from it.

    Args:
        folder: Folder for the file.
        *facts: Facts to save.

    Returns:
        The answer key.
    """
    path = folder / "facts.json"
    path.write_text(json.dumps({"facts": {f"f{i}": item for i, item in enumerate(facts)}}))
    return read_answer_key(path)


def test_the_latest_year_is_used_for_every_figure(tmp_path: Path) -> None:
    """Last year's values are ignored, for periods as well as dates."""
    key = read(
        tmp_path,
        fact("Revenue", YEAR_BEFORE, "112347000.0"),
        REVENUE,
        fact("ProfitLoss", YEAR, "-3484000.0"),
        fact("Assets", "2025-01-01T00:00:00", "82784000.0"),
        fact("Assets", YEAR_END, "75282000.0"),
    )

    assert key.year_end == date(2025, 12, 31)
    assert [item.value for item in key.answers.values()] == [109007000, -3484000, 75282000]
    assert key.answers[Figure.REVENUE] == Answer(
        label=Label.VALUE,
        value=Decimal(109007000),
        decimals=-3,
        currency="EUR",
    )


@pytest.mark.parametrize(
    "other",
    [
        fact("Revenue", YEAR, "40000000.0", **{"ifrs-full:SegmentsAxis": "abc:Europe"}),
        fact("Revenue", "2025-07-01T00:00:00/2026-01-01T00:00:00", "60000000.0"),
        fact("Revenue", YEAR, None),
        fact("RevenueAndOperatingIncome", YEAR, "249900000.0"),
    ],
    ids=["one segment", "half a year", "empty", "another concept"],
)
def test_facts_about_something_else_are_ignored(tmp_path: Path, other: dict[str, Any]) -> None:
    """None of these is the revenue of the whole group for the whole year."""
    assert read(tmp_path, other, REVENUE).answers[Figure.REVENUE].value == 109007000


@pytest.mark.parametrize(
    "other",
    [
        fact("RevenueFromInterest", "2026-01-01T00:00:00/2027-01-01T00:00:00", "5000.0"),
        fact("RevenueFromInterest", YEAR, "many"),
    ],
    ids=["a later year", "not a number"],
)
def test_other_concepts_cannot_change_the_year_or_stop_the_run(
    tmp_path: Path, other: dict[str, Any]
) -> None:
    """Only the figures that we extract decide the year."""
    key = read(tmp_path, other, REVENUE)

    assert key.year_end == date(2025, 12, 31)
    assert key.answers[Figure.REVENUE].value == 109007000


def test_a_year_that_is_tagged_one_day_too_long_is_accepted(tmp_path: Path) -> None:
    """Kendrion tags its 2025 figures as starting on 31 December 2024."""
    key = read(tmp_path, fact("Revenue", "2024-12-31T00:00:00/2026-01-01T00:00:00", "245500000.0"))

    assert key.year_end == date(2025, 12, 31)
    assert key.answers[Figure.REVENUE].value == 245500000


def test_a_figure_repeated_in_rounded_form_gives_the_precise_value(tmp_path: Path) -> None:
    """A rounded copy is not a contradiction, whichever comes first."""
    rounded = fact("Revenue", YEAR, "109000000.0", decimals=-5)

    found = read(tmp_path, rounded, REVENUE, REVENUE).answers[Figure.REVENUE]

    assert (found.value, found.decimals) == (Decimal(109007000), -3)


@pytest.mark.parametrize(
    "other",
    [
        fact("Revenue", YEAR, "109008000.0"),
        fact("Revenue", YEAR, "109100000.0", decimals=-5),
        fact("Revenue", YEAR, "109007000.0", unit="iso4217:USD"),
    ],
    ids=["another value", "not a rounded form", "another currency"],
)
def test_facts_that_disagree_are_ambiguous(tmp_path: Path, other: dict[str, Any]) -> None:
    """We never pick one of two conflicting values."""
    found = read(tmp_path, REVENUE, other).answers[Figure.REVENUE]

    assert (found.label, found.value) == (Label.AMBIGUOUS, None)
    assert "different values" in (found.reason or "")


def test_a_figure_without_a_tag_is_ambiguous(tmp_path: Path) -> None:
    """The report may still show the figure, so this does not mean "not reported"."""
    found = read(tmp_path, REVENUE).answers[Figure.TOTAL_ASSETS]

    assert found.label == Label.AMBIGUOUS
    assert found.reason == "ifrs-full:Assets has no usable tag"


@pytest.mark.parametrize(
    ("content", "message"),
    [
        ("not json", "Could not read"),
        (json.dumps({"facts": {"f": fact("Assets", "soon", "1")}}), "Could not read"),
        (json.dumps({"facts": {"f": fact("Assets", YEAR_END, "many")}}), "Could not read"),
        (json.dumps({"facts": {"f": fact("Assets", YEAR_END, "1")}}), "no figures for a full year"),
    ],
)
def test_unusable_facts_give_a_clear_error(tmp_path: Path, content: str, message: str) -> None:
    """A damaged file stops the run instead of giving an empty answer key."""
    path = tmp_path / "facts.json"
    path.write_text(content)

    with pytest.raises(AnswerKeyError, match=message):
        read_answer_key(path)
