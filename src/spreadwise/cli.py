"""Command line interface."""

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from spreadwise.data.client import FilingsClient
from spreadwise.data.store import FilingStore
from spreadwise.errors import SpreadWiseError


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        if args.command == "list":
            _list_filings(args.country, args.limit)
        else:
            _download_filings(args.filing_ids, args.data_dir)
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
