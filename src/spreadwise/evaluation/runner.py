"""Running one setup on every report of a dataset.

It calls the same extraction code as the product. The answer key is read only after the model
has answered, and goes to the scorer alone.
"""

from collections.abc import Iterator

from spreadwise.core.cache import StepCache
from spreadwise.core.extractor import ExtractedFigure, ExtractionError, extract_figures
from spreadwise.core.figures import Figure
from spreadwise.data.answer_key import read_answer_key
from spreadwise.data.report_text import read_report_text
from spreadwise.data.store import FilingStore
from spreadwise.evaluation.experiment import Dataset, DatasetReport, ExperimentError
from spreadwise.evaluation.scorer import ReportScore, score_figure
from spreadwise.models.gateway import ModelGateway


def run_reports(
    dataset: Dataset, model: ModelGateway, store: FilingStore, cache: StepCache
) -> Iterator[ReportScore]:
    """Extract and score the figures of each report.

    Replies are saved, so a run that stopped halfway continues where it was.

    Args:
        dataset: Reports to use.
        model: Model to ask.
        store: Store that holds the filings.
        cache: Cache for every step.

    Yields:
        The scores of each report, as soon as it is done.

    Raises:
        SpreadWiseError: If a report is not saved or the model cannot be reached. An unusable
            answer is not an error but a bad score.
    """
    for report in dataset.reports:
        yield _run_report(report, model, store, cache)


def _run_report(
    report: DatasetReport, model: ModelGateway, store: FilingStore, cache: StepCache
) -> ReportScore:
    """Extract and score the figures of one report.

    Args:
        report: Report to use, with the pages to read.
        model: Model to ask.
        store: Store that holds the filing.
        cache: Cache for every step.

    Returns:
        The scores.

    Raises:
        SpreadWiseError: If the report is not saved or the model cannot be reached.
        ExperimentError: If the dataset gives no page for a figure that has a value.
    """
    document, _, _ = read_report_text(report.filing_id, store, cache)
    pages = [document.page(number) for number in sorted(set(report.pages.values()))]
    figures: dict[Figure, ExtractedFigure] = {}
    error = None
    try:
        extraction, _ = extract_figures(pages, model, cache)
        figures, reply = extraction.figures, extraction.reply
    except ExtractionError as unusable:
        error, reply = str(unusable), unusable.reply

    stored = store.get(report.filing_id)
    key = read_answer_key(store.folder(report.filing_id) / stored.facts_file)
    for figure, answer in key.answers.items():
        if answer.value is not None and figure not in report.pages:
            raise ExperimentError(f"The dataset has no page for {figure} in {report.filing_id}")
    return ReportScore(
        filing_id=report.filing_id,
        company=stored.filing.company,
        figures={
            figure: score_figure(answer, figures.get(figure), report.pages.get(figure))
            for figure, answer in key.answers.items()
        },
        input_tokens=reply.input_tokens,
        output_tokens=reply.output_tokens,
        seconds=reply.seconds,
        error=error,
    )
