"""Expected values for the benchmark, taken from the tagged facts of a filing.

Only the scorer and the training data may use these values. They must never reach the
extractor, because then the benchmark would test nothing.
"""

from collections.abc import Sequence
from datetime import date, datetime, timedelta
from decimal import Decimal
from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel

from spreadwise.core.figures import Figure
from spreadwise.errors import SpreadWiseError

# The facts file writes concepts with this prefix, such as "ifrs-full:Revenue".
_IFRS_PREFIX = "ifrs-full:"
_FIGURES_BY_CONCEPT = {f"{_IFRS_PREFIX}{figure}": figure for figure in Figure}

# Every number has these. Anything extra means the fact is only part of a total, such as
# one segment or one column of the equity statement.
_BASIC_DIMENSIONS = frozenset({"concept", "entity", "period", "unit"})

# Some companies tag a year that is a day too long, and some have years of 52 or 53 weeks.
_FULL_YEAR = range(350, 381)  # days


class AnswerKeyError(SpreadWiseError):
    """The tagged facts of a filing could not be used."""


class Label(StrEnum):
    """Whether an answer can be scored."""

    VALUE = "value"
    AMBIGUOUS = "ambiguous"


class Answer(BaseModel):
    """The expected value of one figure.

    Attributes:
        label: ``AMBIGUOUS`` if the facts give no single clear value. It is then not scored.
        value: The full amount, so 109,007 thousand is 109007000. None if ambiguous.
        decimals: Precision of the value: -3 means thousands. None if exact or ambiguous.
        currency: Three-letter currency code. None if ambiguous.
        reason: Why the answer is ambiguous. None if it has a value.
    """

    label: Label
    value: Decimal | None = None
    decimals: int | None = None
    currency: str | None = None
    reason: str | None = None


class AnswerKey(BaseModel):
    """The expected values for one report.

    Attributes:
        year_end: Last day of the financial year that the report is about.
        answers: The answer for each figure.
    """

    year_end: date
    answers: dict[Figure, Answer]


class _Fact(BaseModel):
    """One tagged fact.

    Attributes:
        value: Number or text as the file gives it, or None if the company left it empty.
        decimals: Precision of a number, or None if it is exact or not a number.
        dimensions: What the value is about, such as its concept, period and unit.
    """

    value: str | None = None
    decimals: int | None = None
    dimensions: dict[str, str | None]


class _FactsFile(BaseModel):
    """The parts of ``facts.json`` that we use.

    Attributes:
        facts: Facts by ID.
    """

    facts: dict[str, _Fact]


class _GroupTotal(BaseModel):
    """The value of a figure for the whole group, for a full year or at one date.

    Attributes:
        figure: What was measured.
        end: Last day of the year, or the date itself.
        covers_year: True for a full year, False for one date.
        value: The full amount.
        decimals: Precision of the value, or None if it is exact.
        unit: What it is measured in, such as ``iso4217:EUR``.
    """

    figure: Figure
    end: date
    covers_year: bool
    value: Decimal
    decimals: int | None
    unit: str


def read_answer_key(facts_file: Path) -> AnswerKey:
    """Work out the expected values for a report.

    Args:
        facts_file: The ``facts.json`` that belongs to the report.

    Returns:
        An answer for every figure, for the latest year in the report.

    Raises:
        AnswerKeyError: If the file is not valid or has no figures for a full year.
    """
    try:
        facts = _FactsFile.model_validate_json(facts_file.read_bytes()).facts.values()
        totals = [total for fact in facts if (total := _read_group_total(fact)) is not None]
    except (OSError, ValueError, ArithmeticError) as error:
        raise AnswerKeyError(f"Could not read {facts_file}: {error}") from error

    # Use one year for all figures, so that they never come from different years.
    years = [total.end for total in totals if total.covers_year]
    if not years:
        raise AnswerKeyError(f"{facts_file} has no figures for a full year")
    year_end = max(years)
    current = [total for total in totals if total.end == year_end]
    answers = {figure: _choose_answer(figure, current) for figure in Figure}
    return AnswerKey(year_end=year_end, answers=answers)


def _read_group_total(fact: _Fact) -> _GroupTotal | None:
    """Read a fact if it gives one of our figures for the whole group.

    Args:
        fact: Any fact.

    Returns:
        The total, or None for other concepts, empty facts, parts of a total and periods
        that are not a full year.

    Raises:
        ValueError: If a date is not valid.
        ArithmeticError: If the value is not a number.
    """
    if fact.value is None or set(fact.dimensions) != _BASIC_DIMENSIONS:
        return None
    figure = _FIGURES_BY_CONCEPT.get(fact.dimensions["concept"] or "")
    period, unit = fact.dimensions["period"], fact.dimensions["unit"]
    if figure is None or period is None or unit is None:
        return None

    start, _, end = period.rpartition("/")
    last_day = _last_day(end)
    if start and (last_day - _last_day(start)).days not in _FULL_YEAR:
        return None
    return _GroupTotal(
        figure=figure,
        end=last_day,
        covers_year=bool(start),
        value=Decimal(fact.value),
        decimals=fact.decimals,
        unit=unit,
    )


def _last_day(moment: str) -> date:
    """Return the last day that is complete at a moment.

    The facts give the end of 31 December as midnight at the start of 1 January.

    Args:
        moment: Date and time, such as ``2026-01-01T00:00:00``.

    Returns:
        The day before, for midnight. Otherwise the same day.
    """
    return (datetime.fromisoformat(moment) - timedelta(microseconds=1)).date()


def _choose_answer(figure: Figure, totals: Sequence[_GroupTotal]) -> Answer:
    """Choose the expected value of one figure.

    Args:
        figure: Figure to answer.
        totals: Totals of all figures for the right year.

    Returns:
        The most precise value, or an ambiguous answer if there is none or they disagree.
    """
    concept = f"{_IFRS_PREFIX}{figure}"
    found = [total for total in totals if total.figure == figure]
    if not found:
        return Answer(label=Label.AMBIGUOUS, reason=f"{concept} has no usable tag")

    # Companies tag a figure again wherever it is repeated, sometimes in rounded form.
    best = max(found, key=_precision)
    if not all(_is_same_amount(best, other) for other in found):
        values = ", ".join(sorted({f"{total.value:,f} {total.unit}" for total in found}))
        reason = f"{concept} has different values: {values}"
        return Answer(label=Label.AMBIGUOUS, reason=reason)
    return Answer(
        label=Label.VALUE,
        value=best.value,
        decimals=best.decimals,
        currency=best.unit.removeprefix("iso4217:"),
    )


def _precision(total: _GroupTotal) -> float:
    """Return a precision that can be compared, where higher is more precise.

    Args:
        total: Total to look at.

    Returns:
        Its decimals, or infinity if it is exact.
    """
    return float("inf") if total.decimals is None else total.decimals


def _is_same_amount(best: _GroupTotal, other: _GroupTotal) -> bool:
    """Return whether a total repeats the best one, exactly or in rounded form.

    Args:
        best: The most precise total.
        other: Total to compare with it.

    Returns:
        True if they have the same unit and differ by no more than rounding explains.
    """
    # With -3 decimals, rounding explains a difference of up to 500.
    rounding = Decimal(0) if other.decimals is None else Decimal(5).scaleb(-other.decimals - 1)
    return best.unit == other.unit and abs(best.value - other.value) <= rounding
