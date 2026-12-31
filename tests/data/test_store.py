"""Tests for the local store of filings."""

import hashlib
from datetime import date
from pathlib import Path

import pytest

from spreadwise.data.filings import Filing
from spreadwise.data.store import FilingStore, StoreError

FILING = Filing(
    filing_id="ABC-2025-12-31-ESEF-NL-0",
    company="Example N.V.",
    country="NL",
    listed_period_end=date(2025, 12, 31),
    report_path="/abc/report-en.xhtml",
    facts_path="/abc/facts.json",
)


def fake_download(site_path: str, destination: Path) -> str:
    """Write known content instead of downloading a file.

    Args:
        site_path: Path on the filings site.
        destination: File to write.

    Returns:
        The SHA-256 checksum of the file.
    """
    content = f"content of {site_path}".encode()
    destination.write_bytes(content)
    return hashlib.sha256(content).hexdigest()


def test_a_stored_filing_can_be_found_by_a_new_store(tmp_path: Path) -> None:
    """The manifest is saved to disk, not only kept in memory."""
    added = FilingStore(tmp_path).add(FILING, fake_download)

    assert FilingStore(tmp_path).find(FILING.filing_id) == added
    folder = FilingStore(tmp_path).folder(FILING.filing_id)
    assert (folder / "report.xhtml").read_text() == "content of /abc/report-en.xhtml"
    assert (folder / "facts.json").read_text() == "content of /abc/facts.json"


def test_an_unknown_filing_is_not_found(tmp_path: Path) -> None:
    """A filing that was never added gives None."""
    assert FilingStore(tmp_path).find("UNKNOWN") is None


@pytest.mark.parametrize("damage", [Path.unlink, lambda path: path.write_text("changed")])
def test_a_missing_or_changed_file_is_not_reused(tmp_path: Path, damage: object) -> None:
    """The checksums are compared with the files on disk."""
    store = FilingStore(tmp_path)
    store.add(FILING, fake_download)

    assert callable(damage)
    damage(store.folder(FILING.filing_id) / "report.xhtml")

    assert store.find(FILING.filing_id) is None


def test_a_failed_download_leaves_nothing_behind(tmp_path: Path) -> None:
    """An interrupted download leaves no file and no entry in the manifest."""

    def broken_download(site_path: str, destination: Path) -> str:
        destination.write_bytes(b"half a fi")
        raise StoreError("connection lost")

    store = FilingStore(tmp_path)
    with pytest.raises(StoreError, match="connection lost"):
        store.add(FILING, broken_download)

    assert list(store.folder(FILING.filing_id).iterdir()) == []
    assert store.find(FILING.filing_id) is None


def test_a_filing_without_facts_is_rejected(tmp_path: Path) -> None:
    """Without tagged facts there would be no answer key."""
    filing = FILING.model_copy(update={"facts_path": None})

    with pytest.raises(StoreError, match="no tagged facts"):
        FilingStore(tmp_path).add(filing, fake_download)
