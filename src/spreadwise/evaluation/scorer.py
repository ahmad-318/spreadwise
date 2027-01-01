"""Comparing extracted figures with the answer key.

This is plain Python without a model, a network or MLflow, so the same results always get the
same score, and the rules can be tested on their own.
"""

from collections import Counter
from collections.abc import Sequence
from enum import StrEnum
from statistics import median

from pydantic import BaseModel

from spreadwise.core.extractor import ExtractedFigure
from spreadwise.core.figures import Figure
from spreadwise.core.normaliser import Amount, rounding_margin
from spreadwise.data.answer_key import Answer


class Outcome(StrEnum):
    """How a result compares with the answer key."""

    CORRECT = "correct"
    ROUNDED = "rounded"  # right figure, but copied from a place that shows it less precisely
    WRONG = "wrong"
    MISSED = "missed"  # the model said "not reported", but there is a value
    UNREADABLE = "unreadable"  # the model answered, but not with a usable amount
    NOT_SCORED = "not scored"  # the answer key has no clear value


# Outcomes where a user would see a value.
_RETURNED = (Outcome.CORRECT, Outcome.ROUNDED, Outcome.WRONG)


class FigureScore(BaseModel):
    """The score of one figure in one report.

    Attributes:
        outcome: How the result compares with the answer key.
        expected: The expected value.
        extracted: The result, or None if the model's whole answer was unusable.
        source_correct: For a correct value, whether it cites the right page and passed every
            check. None for other outcomes.
    """

    outcome: Outcome
    expected: Answer
    extracted: ExtractedFigure | None
    source_correct: bool | None = None


class ReportScore(BaseModel):
    """The scores of one report, and what it took.

    Attributes:
        filing_id: ID of the filing.
        company: Name of the company.
        figures: The score of each figure.
        input_tokens: Length of the prompt.
        output_tokens: Length of the answer.
        seconds: Time the model took, also when its reply was reused.
        error: Why the whole answer was unusable, or None.
    """

    filing_id: str
    company: str
    figures: dict[Figure, FigureScore]
    input_tokens: int
    output_tokens: int
    seconds: float
    error: str | None = None


class ExperimentSummary(BaseModel):
    """The scores of a whole experiment.

    Shares are between 0 and 1, or None if there is nothing to divide by.

    Attributes:
        reports: Number of reports.
        outcomes: Number of figures with each outcome.
        scored_figures: Number of figures with a clear expected value.
        recall: Share of scored figures that are correct.
        precision: Share of returned values that are correct. Rounded values count as returned.
        rounded_share: Share of scored figures that are right but rounded.
        source_accuracy: Share of correct values with the right source.
        fully_correct_share: Share of reports where every scored figure is correct.
        input_tokens_per_report: Average length of the prompt.
        output_tokens_per_report: Average length of the answer.
        median_seconds: Typical time the model took for a report.
        slowest_seconds: Longest time the model took for a report.
    """

    reports: int
    outcomes: dict[Outcome, int]
    scored_figures: int
    recall: float | None
    precision: float | None
    rounded_share: float | None
    source_accuracy: float | None
    fully_correct_share: float | None
    input_tokens_per_report: float
    output_tokens_per_report: float
    median_seconds: float
    slowest_seconds: float


def score_figure(
    expected: Answer, extracted: ExtractedFigure | None, main_page: int | None
) -> FigureScore:
    """Compare one result with the answer key.

    Args:
        expected: The expected value.
        extracted: The result, or None if the model's whole answer was unusable.
        main_page: Page of the main statement that shows the figure, if known.

    Returns:
        The score.
    """
    outcome = _compare(expected, extracted)
    source_correct = None
    if outcome == Outcome.CORRECT and extracted is not None and extracted.printed is not None:
        source_correct = extracted.printed.page == main_page and not extracted.problems
    return FigureScore(
        outcome=outcome, expected=expected, extracted=extracted, source_correct=source_correct
    )


def summarise(reports: Sequence[ReportScore]) -> ExperimentSummary:
    """Combine the scores of all reports.

    Args:
        reports: Scores of at least one report.

    Returns:
        The summary.
    """
    by_report = [
        [score for score in report.figures.values() if score.outcome != Outcome.NOT_SCORED]
        for report in reports
    ]
    scored = [score for scores in by_report for score in scores]
    correct = [score for score in scored if score.outcome == Outcome.CORRECT]
    returned = [score for score in scored if score.outcome in _RETURNED]
    fully_correct = [
        all(score.outcome == Outcome.CORRECT for score in scores) for scores in by_report if scores
    ]
    counts = Counter(score.outcome for report in reports for score in report.figures.values())
    return ExperimentSummary(
        reports=len(reports),
        outcomes={outcome: counts[outcome] for outcome in Outcome},
        scored_figures=len(scored),
        recall=_share(len(correct), len(scored)),
        precision=_share(len(correct), len(returned)),
        rounded_share=_share(counts[Outcome.ROUNDED], len(scored)),
        source_accuracy=_share(
            sum(score.source_correct is True for score in correct), len(correct)
        ),
        fully_correct_share=_share(sum(fully_correct), len(fully_correct)),
        input_tokens_per_report=sum(report.input_tokens for report in reports) / len(reports),
        output_tokens_per_report=sum(report.output_tokens for report in reports) / len(reports),
        median_seconds=median(report.seconds for report in reports),
        slowest_seconds=max(report.seconds for report in reports),
    )


def _compare(expected: Answer, extracted: ExtractedFigure | None) -> Outcome:
    """Decide the outcome for one figure.

    Args:
        expected: The expected value.
        extracted: The result, or None if the model's whole answer was unusable.

    Returns:
        The outcome.
    """
    if expected.value is None:
        return Outcome.NOT_SCORED
    if extracted is None:
        return Outcome.UNREADABLE
    if extracted.printed is None:
        return Outcome.MISSED
    amount = extracted.amount
    if amount is None:
        return Outcome.UNREADABLE

    difference = abs(amount.value - expected.value)
    if amount.currency != expected.currency:
        return Outcome.WRONG
    if difference == 0:
        return Outcome.CORRECT
    # The tag itself can be the rounded one. A more precise amount that fits it is correct.
    if not _is_less_precise(amount, expected):
        fits = difference <= rounding_margin(expected.decimals)
        return Outcome.CORRECT if fits else Outcome.WRONG
    # Zero "rounds" any small amount, but it tells the user nothing.
    fits = difference <= rounding_margin(amount.decimals) and amount.value != 0
    return Outcome.ROUNDED if fits else Outcome.WRONG


def _is_less_precise(amount: Amount, expected: Answer) -> bool:
    """Return whether an amount is less precise than the expected value.

    Args:
        amount: The extracted amount.
        expected: The expected value, which is exact if it has no decimals.

    Returns:
        True if it is less precise.
    """
    return expected.decimals is None or amount.decimals < expected.decimals


def _share(part: int, whole: int) -> float | None:
    """Divide two counts.

    Args:
        part: Number of hits.
        whole: Number of cases.

    Returns:
        The share, or None if there are no cases.
    """
    return part / whole if whole else None
