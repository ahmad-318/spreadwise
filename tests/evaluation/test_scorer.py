"""Tests for the scorer."""

from decimal import Decimal

import pytest

from spreadwise.core.extractor import ExtractedFigure, PrintedFigure
from spreadwise.core.figures import Figure
from spreadwise.core.normaliser import Amount
from spreadwise.data.answer_key import Answer, Label
from spreadwise.evaluation.scorer import (
    FigureScore,
    Outcome,
    ReportScore,
    score_figure,
    summarise,
)

EXPECTED = Answer(label=Label.VALUE, value=Decimal(109007000), decimals=-3, currency="EUR")
AMBIGUOUS = Answer(label=Label.AMBIGUOUS, reason="no usable tag")
NOT_REPORTED = ExtractedFigure()


def extracted(
    value: int | str | None = 109007000,
    decimals: int = -3,
    currency: str = "EUR",
    page: int = 101,
    problems: tuple[str, ...] = (),
) -> ExtractedFigure:
    """Build a result. The printed text does not matter to the scorer.

    Args:
        value: The full amount, or None if it could not be read.
        decimals: Precision of the value.
        currency: Currency code.
        page: Page that the model cited.
        problems: Checks that failed.

    Returns:
        The result.
    """
    printed = PrintedFigure(
        status="reported", page=page, quote="", amount="", scale="units", currency=currency
    )
    amount = (
        None
        if value is None
        else Amount(value=Decimal(value), decimals=decimals, currency=currency)
    )
    return ExtractedFigure(printed=printed, amount=amount, problems=list(problems))


@pytest.mark.parametrize(
    ("result", "outcome"),
    [
        (extracted(), Outcome.CORRECT),
        (extracted(109007400, decimals=0), Outcome.CORRECT),  # more precise than the tag
        (extracted(109007600, decimals=0), Outcome.WRONG),
        (extracted(109000000, decimals=-5), Outcome.ROUNDED),
        (extracted(109100000, decimals=-5), Outcome.WRONG),
        (extracted(0, decimals=-9), Outcome.WRONG),  # a dash in a table in billions
        (extracted(109008000), Outcome.WRONG),
        (extracted(-109007000), Outcome.WRONG),
        (extracted(109007, decimals=0), Outcome.WRONG),
        (extracted(currency="USD"), Outcome.WRONG),
        (extracted(109000000, decimals=-5, currency="USD"), Outcome.WRONG),
        (extracted(None), Outcome.UNREADABLE),
        (None, Outcome.UNREADABLE),
        (NOT_REPORTED, Outcome.MISSED),
    ],
)
def test_outcomes(result: ExtractedFigure | None, outcome: Outcome) -> None:
    """Each kind of mistake is told apart."""
    assert score_figure(EXPECTED, result, 101).outcome == outcome


def test_any_less_precise_amount_is_rounded_when_the_tag_is_exact() -> None:
    """A tag without decimals is exact, not imprecise."""
    exact = EXPECTED.model_copy(update={"decimals": None})
    assert score_figure(exact, extracted(109007000), 101).outcome == Outcome.CORRECT
    assert score_figure(exact, extracted(109000000, -5), 101).outcome == Outcome.ROUNDED


@pytest.mark.parametrize("result", [extracted(), NOT_REPORTED, None])
def test_figures_without_a_clear_value_are_not_scored(result: ExtractedFigure | None) -> None:
    """We cannot call a result right or wrong if we do not know the answer."""
    assert score_figure(AMBIGUOUS, result, None).outcome == Outcome.NOT_SCORED


@pytest.mark.parametrize(
    ("result", "source_correct"),
    [
        (extracted(), True),
        (extracted(page=12), False),
        (extracted(problems=("the quote is not on page 101",)), False),
        (extracted(1), None),
    ],
)
def test_the_source_is_judged_only_for_correct_values(
    result: ExtractedFigure, source_correct: bool | None
) -> None:
    """A correct value with a bad source stays correct, but an analyst cannot verify it."""
    assert score_figure(EXPECTED, result, 101).source_correct is source_correct


def report(*scores: FigureScore, seconds: float = 1) -> ReportScore:
    """Build the scores of one report.

    Args:
        scores: Scores of the first figures.
        seconds: Time the model took.

    Returns:
        The scores.
    """
    figures = dict(zip(Figure, scores, strict=False))
    return ReportScore(
        filing_id="ABC",
        company="Example",
        figures=figures,
        input_tokens=100,
        output_tokens=10,
        seconds=seconds,
    )


def test_summary_counts_each_share_over_the_right_cases() -> None:
    """Each share has its own denominator, which is the easiest thing to get wrong."""
    correct = score_figure(EXPECTED, extracted(), 101)
    bad_source = score_figure(EXPECTED, extracted(page=12), 101)
    rounded = score_figure(EXPECTED, extracted(109000000, -5), 101)
    wrong = score_figure(EXPECTED, extracted(1), 101)
    missed = score_figure(EXPECTED, NOT_REPORTED, 101)
    not_scored = score_figure(AMBIGUOUS, extracted(), None)

    summary = summarise(
        [
            report(correct, bad_source, not_scored, seconds=2),
            report(rounded, wrong, missed, seconds=9),
            report(not_scored, seconds=3),
        ]
    )

    assert summary.scored_figures == 5
    assert summary.outcomes[Outcome.NOT_SCORED] == 2
    assert summary.recall == 2 / 5
    assert summary.precision == 2 / 4  # a missed figure returns no value
    assert summary.rounded_share == 1 / 5
    assert summary.source_accuracy == 1 / 2
    assert summary.fully_correct_share == 1 / 2  # the third report has nothing to score
    assert (summary.median_seconds, summary.slowest_seconds) == (3, 9)
    assert summary.input_tokens_per_report == 100


def test_shares_without_cases_are_not_zero() -> None:
    """Zero would look like a bad result, while there was nothing to measure."""
    missed = summarise([report(score_figure(EXPECTED, NOT_REPORTED, 101))])
    assert (missed.recall, missed.precision, missed.source_accuracy) == (0, None, None)
    nothing = summarise([report(score_figure(AMBIGUOUS, NOT_REPORTED, None))])
    assert (nothing.recall, nothing.fully_correct_share) == (None, None)
