"""Tests for the command line interface."""

import hashlib
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from spreadwise import cli
from spreadwise.core.cache import StepResult
from spreadwise.core.extractor import ExtractedFigure, Extraction, PrintedFigure
from spreadwise.core.figures import Figure
from spreadwise.core.normaliser import Amount
from spreadwise.core.pages import DocumentText, Page
from spreadwise.data.answer_key import Answer, Label
from spreadwise.data.client import FilingsClient, FilingsSiteError
from spreadwise.data.filings import Filing
from spreadwise.data.store import FilingStore
from spreadwise.evaluation.scorer import ReportScore, score_figure
from spreadwise.models.gateway import ModelReply

FILING = Filing(
    filing_id="ABC",
    company="Example N.V.",
    country="NL",
    listed_period_end=date(2025, 12, 31),
    report_path="/report-en.xhtml",
    facts_path="/facts.json",
)


def fake_download(site_path: str, destination: Path) -> str:
    """Write the site path into the file instead of downloading it.

    Args:
        site_path: Path on the filings site.
        destination: File to write.

    Returns:
        The SHA-256 checksum of the file.
    """
    destination.write_bytes(site_path.encode())
    return hashlib.sha256(site_path.encode()).hexdigest()


@pytest.fixture(autouse=True)
def site_is_down(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make every request for a filing fail, so tests cannot reach the network."""

    def refuse(self: FilingsClient, filing_id: str) -> Filing:
        raise FilingsSiteError("site is down")

    monkeypatch.setattr(FilingsClient, "get_filing", refuse)


def test_download_does_not_contact_the_site_for_a_saved_filing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A saved filing is reported as such, even when the site is down."""
    FilingStore(tmp_path).add(FILING, fake_download)

    assert cli.main(["download", "ABC", "--data-dir", str(tmp_path)]) == 0
    assert "already saved" in capsys.readouterr().out


def test_expected_errors_are_shown_without_a_traceback(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An expected error gives one clear line and exit code 1."""
    assert cli.main(["download", "NEW", "--data-dir", str(tmp_path)]) == 1
    assert capsys.readouterr().err == "Error: site is down\n"


def test_answers_shows_values_and_explains_missing_ones(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Values are written in full, with their precision."""
    facts = b"""{"facts": {"f1": {"value": "109007000.0", "decimals": -3, "dimensions": {
        "concept": "ifrs-full:Revenue", "entity": "scheme:ABC", "unit": "iso4217:EUR",
        "period": "2025-01-01T00:00:00/2026-01-01T00:00:00"}}}}"""

    def download_facts(site_path: str, destination: Path) -> str:
        destination.write_bytes(facts)
        return hashlib.sha256(facts).hexdigest()

    FilingStore(tmp_path).add(FILING, download_facts)

    assert cli.main(["answers", "ABC", "--data-dir", str(tmp_path)]) == 0
    output = capsys.readouterr().out
    assert "Example N.V., year ending 2025-12-31" in output
    assert "109,007,000 EUR (to the nearest 1,000)" in output
    assert "ambiguous: ifrs-full:Assets has no usable tag" in output


def test_extract_shows_values_sources_and_problems(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """An analyst must be able to see where a value came from, and whether to doubt it."""
    printed = PrintedFigure(
        status="reported",
        page=1,
        quote="Revenue   109,007",
        amount="109,007",
        scale="thousands",
        currency="EUR",
    )
    amount = Amount(value=Decimal(109007000), decimals=-3, currency="EUR")
    extraction = Extraction(
        figures={
            Figure.REVENUE: ExtractedFigure(printed=printed, amount=amount),
            Figure.PROFIT: ExtractedFigure(printed=printed, problems=["not on page 1"]),
            Figure.TOTAL_ASSETS: ExtractedFigure(),
        },
        reply=ModelReply(text="", complete=True, input_tokens=1, output_tokens=1, seconds=1),
    )
    result = StepResult(path=tmp_path, sha256="", seconds=1, reused=False)
    document = DocumentText(pages=[Page(number=1, text="")])
    monkeypatch.setattr(cli, "_read_text", lambda *_: document)
    monkeypatch.setattr(cli, "extract_figures", lambda *_: (extraction, result))

    assert cli.main(["extract", "ABC", "--pages", "1", "--data-dir", str(tmp_path)]) == 0
    output = capsys.readouterr().out
    assert "109,007,000 EUR (to the nearest 1,000), page 1" in output
    assert "quote: Revenue 109,007" in output
    assert "check: not on page 1" in output
    assert "not reported" in output

    assert cli.main(["extract", "ABC", "--pages", "2", "--data-dir", str(tmp_path)]) == 1
    assert "Page 2 must be between 1 and 1" in capsys.readouterr().err


@pytest.mark.parametrize("command", [["text"], ["answers"], ["extract", "--pages", "1"]])
def test_commands_ask_you_to_download_a_missing_filing_first(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], command: list[str]
) -> None:
    """The error includes the command that fixes the problem."""
    assert cli.main([command[0], "NEW", *command[1:], "--data-dir", str(tmp_path)]) == 1
    assert "spreadwise download NEW" in capsys.readouterr().err


def test_run_shows_both_values_when_a_figure_is_wrong(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The output must be enough to understand a mistake, and the run must be saved."""
    expected = Answer(label=Label.VALUE, value=Decimal(109007000), decimals=-3, currency="EUR")
    printed = PrintedFigure(
        status="reported",
        page=3,
        quote="Revenue 11,085",
        amount="11,085",
        scale="thousands",
        currency="EUR",
    )
    wrong = Amount(value=Decimal(11085000), decimals=-3, currency="EUR")
    right = Amount(value=Decimal(109007000), decimals=-3, currency="EUR")
    report = ReportScore(
        filing_id="ABC",
        company="Example N.V.",
        figures={
            Figure.REVENUE: score_figure(
                expected, ExtractedFigure(printed=printed, amount=wrong), 2
            ),
            Figure.PROFIT: score_figure(
                expected, ExtractedFigure(printed=printed, amount=right), 2
            ),
            Figure.TOTAL_ASSETS: score_figure(expected, None, 2),
        },
        input_tokens=900,
        output_tokens=50,
        seconds=2,
        error="wrong format",
    )
    saved = []
    monkeypatch.setattr(cli, "run_reports", lambda *_: iter([report]))
    monkeypatch.setattr(cli, "log_run", lambda setup, *_: saved.append(setup.name))

    experiment = "configs/experiments/chosen-pages-ministral-8b.toml"
    assert cli.main(["run", experiment, "--data-dir", str(tmp_path)]) == 0
    output = capsys.readouterr().out
    assert "expected: 109,007,000 EUR" in output
    assert "got: 11,085,000 EUR (to the nearest 1,000), page 3" in output
    assert "correct, but the source is not" in output
    assert "unusable answer: wrong format" in output
    assert "Figures: 1 correct, 1 wrong, 1 unreadable" in output
    assert "33.3%" in output
    assert saved == ["chosen-pages-ministral-8b"]
