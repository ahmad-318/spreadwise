"""Command line interface."""

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from spreadwise.core.cache import StepCache, StepResult
from spreadwise.core.pages import page_text
from spreadwise.data.client import FilingsClient
from spreadwise.data.render import report_pdf
from spreadwise.data.store import FilingStore
from spreadwise.errors import SpreadWiseError


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        if args.command == "list":
            _list_filings(args.country, args.limit)
        elif args.command == "download":
            _download_filings(args.filing_ids, args.data_dir)
        else:
            _show_text(args.filing_id, args.page, args.data_dir)
    except SpreadWiseError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    return 0


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="spreadwise", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    list_parser = commands.add_parser("list", help="list recent filings for a country")
    list_parser.add_argument("--country", default="NL", help="two-letter code (default: NL)")
    list_parser.add_argument("--limit", type=int, default=20)

    download = commands.add_parser("download", help="save filings and their tagged facts")
    download.add_argument("filing_ids", nargs="+", metavar="FILING_ID")
    download.add_argument("--data-dir", type=Path, default=Path("data"))

    text = commands.add_parser("text", help="convert a saved filing to PDF and page text")
    text.add_argument("filing_id", metavar="FILING_ID")
    text.add_argument("--page", type=int, help="print the text of this PDF page")
    text.add_argument("--data-dir", type=Path, default=Path("data"))
    return parser


def _list_filings(country: str, limit: int) -> None:
    with FilingsClient() as client:
        for filing in client.list_filings(country, limit):
            language = filing.language or "??"
            print(f"{filing.filing_id}  {filing.listed_period_end}  {language}  {filing.company}")


def _download_filings(filing_ids: Sequence[str], data_dir: Path) -> None:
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
    store = FilingStore(data_dir)
    stored = store.find(filing_id)
    if stored is None:
        raise SpreadWiseError(f"{filing_id} is not saved. Run: spreadwise download {filing_id}")

    cache = StepCache(data_dir / "cache")
    report = store.folder(filing_id) / stored.report_file
    pdf = report_pdf(report, stored.report_sha256, cache)
    document, text = page_text(pdf.path, pdf.sha256, cache)

    # Progress goes to stderr, so the page itself can be piped to a file.
    print(f"PDF: {_describe(pdf)}", file=sys.stderr)
    print(f"Text: {_describe(text)}, {len(document.pages)} pages", file=sys.stderr)
    if page_number is not None:
        if not 1 <= page_number <= len(document.pages):
            raise SpreadWiseError(f"Page must be between 1 and {len(document.pages)}")
        print(document.pages[page_number - 1].text)


def _describe(result: StepResult) -> str:
    status = "reused, originally" if result.reused else "made in"
    return f"{result.path} ({status} {result.seconds:.1f} s)"
