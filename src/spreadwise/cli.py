"""Command line interface."""

import argparse
import sys
from collections.abc import Sequence
from decimal import Decimal
from pathlib import Path

from spreadwise.core.cache import StepCache, StepResult
from spreadwise.core.extractor import ExtractedFigure, extract_figures
from spreadwise.core.pages import DocumentText
from spreadwise.data.answer_key import Answer, read_answer_key
from spreadwise.data.client import FilingsClient
from spreadwise.data.report_text import read_report_text
from spreadwise.data.store import FilingStore
from spreadwise.errors import SpreadWiseError
from spreadwise.evaluation.experiment import Dataset, Experiment, load_config
from spreadwise.evaluation.runner import run_reports
from spreadwise.evaluation.scorer import (
    ExperimentSummary,
    FigureScore,
    Outcome,
    ReportScore,
    summarise,
)
from spreadwise.evaluation.tracking import RunSetup, code_version, log_run
from spreadwise.models.gateway import ModelGateway, load_profile


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command line interface.

    Args:
        argv: Arguments to parse. Defaults to those given on the command line.

    Returns:
        The exit code: 0 for success, 1 for an expected error.
    """
    args = _build_parser().parse_args(argv)
    try:
        if args.command == "list":
            _list_filings(args.country, args.limit)
        elif args.command == "download":
            _download_filings(args.filing_ids, args.data_dir)
        elif args.command == "answers":
            _show_answers(args.filing_id, args.data_dir)
        elif args.command == "extract":
            with ModelGateway(load_profile(args.models_file, args.model)) as model:
                _show_extraction(args.filing_id, args.pages, model, args.data_dir)
        elif args.command == "run":
            _run_experiment(args.experiment_file, args.models_file, args.data_dir, args.runs_dir)
        else:
            _show_text(args.filing_id, args.page, args.data_dir)
    except SpreadWiseError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    return 0


def _build_parser() -> argparse.ArgumentParser:
    """Build the parser for all commands.

    Returns:
        A parser that requires one command and sets ``command`` to its name.
    """
    parser = argparse.ArgumentParser(prog="spreadwise", description=__doc__)
    data = argparse.ArgumentParser(add_help=False)
    data.add_argument("--data-dir", type=Path, default=Path("data"))
    models = argparse.ArgumentParser(add_help=False)
    models.add_argument("--models-file", type=Path, default=Path("configs/models.toml"))

    commands = parser.add_subparsers(dest="command", required=True)

    list_parser = commands.add_parser("list", help="list recent filings for a country")
    list_parser.add_argument("--country", default="NL", help="two-letter code (default: NL)")
    list_parser.add_argument("--limit", type=int, default=20)

    download = commands.add_parser(
        "download", parents=[data], help="save filings and their tagged facts"
    )
    download.add_argument("filing_ids", nargs="+", metavar="FILING_ID")

    text = commands.add_parser(
        "text", parents=[data], help="convert a saved filing to PDF and page text"
    )
    text.add_argument("filing_id", metavar="FILING_ID")
    text.add_argument("--page", type=int, help="print the text of this PDF page")

    answers = commands.add_parser(
        "answers", parents=[data], help="show the expected values of a saved filing"
    )
    answers.add_argument("filing_id", metavar="FILING_ID")

    extract = commands.add_parser(
        "extract", parents=[data, models], help="extract figures from pages of a saved filing"
    )
    extract.add_argument("filing_id", metavar="FILING_ID")
    extract.add_argument("--pages", type=int, nargs="+", required=True, help="PDF pages to read")
    extract.add_argument("--model", default="local-ministral-8b", help="name in the models file")

    run = commands.add_parser("run", parents=[data, models], help="run an experiment and score it")
    run.add_argument("experiment_file", type=Path, metavar="EXPERIMENT_FILE")
    run.add_argument(
        "--runs-dir", type=Path, default=Path("mlruns"), help="where MLflow saves runs"
    )
    return parser


def _list_filings(country: str, limit: int) -> None:
    """Print recent filings, one per line.

    Args:
        country: Two-letter country code.
        limit: Largest number of filings to print.

    Raises:
        FilingsSiteError: If the filings site fails.
    """
    with FilingsClient() as client:
        for filing in client.list_filings(country, limit):
            language = filing.language or "??"
            print(f"{filing.filing_id}  {filing.listed_period_end}  {language}  {filing.company}")


def _download_filings(filing_ids: Sequence[str], data_dir: Path) -> None:
    """Download filings, skipping those already saved and unchanged.

    Args:
        filing_ids: IDs of the filings to download.
        data_dir: Folder that holds the manifest and the filings.

    Raises:
        SpreadWiseError: If a filing cannot be downloaded or stored.
    """
    store = FilingStore(data_dir)
    with FilingsClient() as client:
        for filing_id in filing_ids:
            stored = store.find(filing_id)
            status = "already saved"
            if stored is None:
                stored = store.add(client.get_filing(filing_id), client.download)
                status = "downloaded"
            print(f"{stored.filing.company}: {status} in {store.folder(filing_id)}")


def _show_text(filing_id: str, page_number: int | None, data_dir: Path) -> None:
    """Convert a saved filing to PDF and page text, and optionally print one page.

    Args:
        filing_id: ID of a filing that has been downloaded.
        page_number: PDF page to print, starting at 1, or None to print no page.
        data_dir: Folder that holds the filings and the cache.

    Raises:
        SpreadWiseError: If the filing is not saved, cannot be converted, or has no such page.
    """
    document = _read_text(filing_id, data_dir)
    if page_number is not None:
        print(document.page(page_number).text)


def _show_extraction(
    filing_id: str, page_numbers: Sequence[int], model: ModelGateway, data_dir: Path
) -> None:
    """Extract the figures from some pages of a saved filing and print them.

    Args:
        filing_id: ID of a filing that has been downloaded.
        page_numbers: Pages for the model to read, starting at 1.
        model: Model to ask.
        data_dir: Folder that holds the filings and the cache.

    Raises:
        SpreadWiseError: If a page does not exist or the model gives no usable answer.
    """
    document = _read_text(filing_id, data_dir)
    pages = [document.page(number) for number in page_numbers]
    extraction, result = extract_figures(pages, model, StepCache(data_dir / "cache"))

    reply = extraction.reply
    print(
        f"Model: {_describe(result)}, {reply.input_tokens} tokens in, {reply.output_tokens} out",
        file=sys.stderr,
    )
    for figure, extracted in extraction.figures.items():
        print(f"  {figure:<12}{_describe_extracted(extracted)}")


def _run_experiment(
    experiment_file: Path, models_file: Path, data_dir: Path, runs_dir: Path
) -> None:
    """Run an experiment, print its scores and save it in MLflow.

    Args:
        experiment_file: File that describes the experiment.
        models_file: File with the model profiles.
        data_dir: Folder that holds the filings and the cache.
        runs_dir: Folder for the MLflow database and files.

    Raises:
        SpreadWiseError: If a file is not valid, a report is not saved, the model cannot be
            reached or the run cannot be saved.
    """
    experiment = load_config(experiment_file, Experiment)
    setup = RunSetup(
        name=experiment_file.stem,
        code_version=code_version(),
        experiment=experiment,
        dataset=load_config(experiment.dataset, Dataset),
        profile=load_profile(models_file, experiment.model),
    )
    store, cache = FilingStore(data_dir), StepCache(data_dir / "cache")
    reports = []
    with ModelGateway(setup.profile) as model:
        for report in run_reports(setup.dataset, model, store, cache):
            _show_report_score(report)
            reports.append(report)

    summary = summarise(reports)
    _show_summary(summary)
    log_run(setup, reports, summary, runs_dir)
    print(f"Saved in {runs_dir}. To compare runs: make runs", file=sys.stderr)


def _show_report_score(report: ReportScore) -> None:
    """Print the score of each figure in a report.

    Args:
        report: Scores to print.
    """
    print(report.company)
    if report.error is not None:
        print(f"  unusable answer: {report.error}")
    for figure, score in report.figures.items():
        print(f"  {figure:<12}{_describe_score(score)}")


def _show_summary(summary: ExperimentSummary) -> None:
    """Print the scores of a whole experiment.

    Args:
        summary: Scores to print.
    """
    shares = {
        "Recall": summary.recall,
        "Precision": summary.precision,
        "Rounded": summary.rounded_share,
        "Right source": summary.source_accuracy,
        "Fully correct reports": summary.fully_correct_share,
    }
    counts = ", ".join(f"{count} {name}" for name, count in summary.outcomes.items() if count)
    print(f"\nReports: {summary.reports}\nFigures: {counts}")
    for name, share in shares.items():
        print(f"  {name:<23}{'n/a' if share is None else f'{share:.1%}'}")
    print(
        f"  {'Tokens per report':<23}{summary.input_tokens_per_report:,.0f} in, "
        f"{summary.output_tokens_per_report:,.0f} out"
    )
    print(
        f"  {'Model time per report':<23}{summary.median_seconds:.1f} s typical, "
        f"{summary.slowest_seconds:.1f} s slowest"
    )


def _read_text(filing_id: str, data_dir: Path) -> DocumentText:
    """Convert a saved filing to page text and print where the results are.

    Args:
        filing_id: ID of a filing that has been downloaded.
        data_dir: Folder that holds the filings and the cache.

    Returns:
        The text of every page.

    Raises:
        SpreadWiseError: If the filing is not saved or cannot be converted.
    """
    store, cache = FilingStore(data_dir), StepCache(data_dir / "cache")
    document, pdf, text = read_report_text(filing_id, store, cache)

    # Progress goes to stderr, so the output itself can be piped to a file.
    print(f"PDF: {_describe(pdf)}", file=sys.stderr)
    print(f"Text: {_describe(text)}, {len(document.pages)} pages", file=sys.stderr)
    return document


def _show_answers(filing_id: str, data_dir: Path) -> None:
    """Print the expected values of a saved filing.

    Args:
        filing_id: ID of a filing that has been downloaded.
        data_dir: Folder that holds the filings.

    Raises:
        SpreadWiseError: If the filing is not saved or its facts cannot be used.
    """
    store = FilingStore(data_dir)
    stored = store.get(filing_id)
    key = read_answer_key(store.folder(filing_id) / stored.facts_file)

    print(f"{stored.filing.company}, year ending {key.year_end}")
    for figure, answer in key.answers.items():
        print(f"  {figure:<12}{_describe_answer(answer)}")


def _describe_answer(answer: Answer) -> str:
    """Describe an expected value.

    Args:
        answer: Answer to describe.

    Returns:
        The amount, or why there is none.
    """
    if answer.value is None:
        return f"{answer.label}: {answer.reason}"
    return _describe_amount(answer.value, answer.decimals, answer.currency)


def _describe_score(score: FigureScore) -> str:
    """Describe the score of one figure, with both values if they differ.

    Args:
        score: Score to describe.

    Returns:
        The outcome, and what is needed to understand it.
    """
    lines = [str(score.outcome)]
    if score.source_correct is False:
        lines[0] += ", but the source is not"
    if score.outcome != Outcome.CORRECT:
        lines.append(f"expected: {_describe_answer(score.expected)}")
    if score.extracted is not None and not score.source_correct:
        lines.append(f"got: {_describe_extracted(score.extracted)}")
    return f"\n{'':<14}".join(lines)


def _describe_extracted(extracted: ExtractedFigure) -> str:
    """Describe an extracted figure, its source and any problems.

    Args:
        extracted: Result to describe.

    Returns:
        Text that starts with the amount, or with what the model copied if it is not readable.
    """
    printed, amount = extracted.printed, extracted.amount
    if printed is None:
        return "not reported"
    text = repr(printed.amount)
    if amount is not None:
        text = _describe_amount(amount.value, amount.decimals, amount.currency)
    lines = [f"{text}, page {printed.page}", f"quote: {' '.join(printed.quote.split())}"]
    lines += [f"check: {problem}" for problem in extracted.problems]
    return f"\n{'':<14}".join(lines)


def _describe_amount(value: Decimal, decimals: int | None, currency: str | None) -> str:
    """Describe an amount and its precision.

    Args:
        value: The full amount.
        decimals: Its precision, or None if it is exact.
        currency: Its currency code.

    Returns:
        Text such as ``109,007,000 EUR (to the nearest 1,000)``.
    """
    text = f"{value.normalize():,f} {currency}"
    if decimals is None:
        return f"{text} (exact)"
    return f"{text} (to the nearest {Decimal(1).scaleb(-decimals):,f})"


def _describe(result: StepResult) -> str:
    """Describe where a result is and how long it took to make.

    Args:
        result: Result of a cached step.

    Returns:
        Text such as ``report.pdf (made in 3.4 s)``.
    """
    status = "reused, originally" if result.reused else "made in"
    return f"{result.path} ({status} {result.seconds:.1f} s)"
