"""Tests for the command line interface."""

import hashlib
from datetime import date
from pathlib import Path

import pytest

from spreadwise import cli
from spreadwise.data.client import FilingsClient, FilingsSiteError
from spreadwise.data.filings import Filing
from spreadwise.data.store import FilingStore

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


def test_text_asks_you_to_download_a_missing_filing_first(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The error includes the command that fixes the problem."""
    assert cli.main(["text", "NEW", "--data-dir", str(tmp_path)]) == 1
    assert "spreadwise download NEW" in capsys.readouterr().err
