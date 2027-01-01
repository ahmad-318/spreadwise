"""Local storage for downloaded filings."""

from collections.abc import Callable
from pathlib import Path

from pydantic import BaseModel, Field, ValidationError

from spreadwise.core.cache import file_sha256
from spreadwise.data.filings import Filing
from spreadwise.errors import SpreadWiseError

# Saves the file at a site path to a local path and returns its SHA-256 checksum.
Download = Callable[[str, Path], str]


class StoreError(SpreadWiseError):
    """A filing could not be stored or read."""


class StoredFiling(BaseModel):
    """A downloaded filing and the checksums of its files.

    Attributes:
        filing: What the site says about the filing.
        report_file: Name of the report in the filing's folder.
        report_sha256: Checksum of the report.
        facts_file: Name of the file with tagged facts in the filing's folder.
        facts_sha256: Checksum of the facts file.
    """

    filing: Filing
    report_file: str
    report_sha256: str
    facts_file: str
    facts_sha256: str


class Manifest(BaseModel):
    """Every stored filing. This file is committed; the reports are not.

    Attributes:
        filings: Stored filings by ID.
    """

    filings: dict[str, StoredFiling] = Field(default_factory=dict)


class FilingStore:
    """Keeps filings under ``root/filings/<filing id>/`` and lists them in a manifest."""

    def __init__(self, root: Path) -> None:
        """Open a store.

        Args:
            root: Folder for the manifest and the filings.
        """
        self._root = root
        self._manifest_path = root / "manifest.json"

    def folder(self, filing_id: str) -> Path:
        """Return the folder of a filing, whether or not it exists.

        Args:
            filing_id: ID of the filing.

        Returns:
            The folder that holds the filing's files.
        """
        return self._root / "filings" / filing_id

    def find(self, filing_id: str) -> StoredFiling | None:
        """Return a stored filing if its files are present and unchanged.

        Args:
            filing_id: ID of the filing.

        Returns:
            The filing, or None if it is not stored or a file is missing or changed.

        Raises:
            StoreError: If the manifest cannot be read.
        """
        stored = self._read_manifest().filings.get(filing_id)
        if stored is None:
            return None
        folder = self.folder(filing_id)
        intact = _matches(folder / stored.report_file, stored.report_sha256) and _matches(
            folder / stored.facts_file, stored.facts_sha256
        )
        return stored if intact else None

    def get(self, filing_id: str) -> StoredFiling:
        """Return a stored filing, or explain how to get it.

        Args:
            filing_id: ID of the filing.

        Returns:
            The filing.

        Raises:
            StoreError: If the filing is not stored, a file has changed, or the manifest cannot
                be read.
        """
        stored = self.find(filing_id)
        if stored is None:
            raise StoreError(f"{filing_id} is not saved. Run: spreadwise download {filing_id}")
        return stored

    def add(self, filing: Filing, download: Download) -> StoredFiling:
        """Download a filing's report and facts, then record them in the manifest.

        Args:
            filing: Filing to download.
            download: Saves a file from the site and returns its checksum.

        Returns:
            The stored filing.

        Raises:
            StoreError: If the filing has no report or no facts, or the manifest cannot be read.
        """
        if filing.report_path is None or filing.facts_path is None:
            raise StoreError(f"{filing.filing_id} has no report or no tagged facts")

        folder = self.folder(filing.filing_id)
        folder.mkdir(parents=True, exist_ok=True)
        report_file = "report" + Path(filing.report_path).suffix
        facts_file = "facts.json"
        stored = StoredFiling(
            filing=filing,
            facts_file=facts_file,
            facts_sha256=_save(download, filing.facts_path, folder / facts_file),
            report_file=report_file,
            report_sha256=_save(download, filing.report_path, folder / report_file),
        )

        manifest = self._read_manifest()
        manifest.filings[filing.filing_id] = stored
        self._write_manifest(manifest)
        return stored

    def _read_manifest(self) -> Manifest:
        """Read the manifest.

        Returns:
            The manifest, which is empty if there is no file yet.

        Raises:
            StoreError: If the file is not a valid manifest.
        """
        if not self._manifest_path.exists():
            return Manifest()
        try:
            return Manifest.model_validate_json(self._manifest_path.read_bytes())
        except ValidationError as error:
            raise StoreError(f"{self._manifest_path} is not a valid manifest: {error}") from error

    def _write_manifest(self, manifest: Manifest) -> None:
        """Replace the manifest in one step, so an interrupted run cannot damage it.

        Args:
            manifest: Manifest to save.
        """
        # Sorted, so adding a filing gives a small, readable diff.
        ordered = Manifest(filings=dict(sorted(manifest.filings.items())))
        temporary = self._manifest_path.with_suffix(".part")
        temporary.write_text(ordered.model_dump_json(indent=2) + "\n", encoding="utf-8")
        temporary.replace(self._manifest_path)


def _save(download: Download, site_path: str, destination: Path) -> str:
    """Download to a temporary name first, so an interrupted run leaves no half-written file.

    Args:
        download: Saves a file from the site and returns its checksum.
        site_path: Path of the file on the site.
        destination: Where to save it.

    Returns:
        The checksum of the file.
    """
    temporary = destination.with_name(destination.name + ".part")
    try:
        checksum = download(site_path, temporary)
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)
    return checksum


def _matches(path: Path, sha256: str) -> bool:
    """Return whether a file exists and has the expected checksum.

    Args:
        path: File to check.
        sha256: Expected checksum.

    Returns:
        True if the file is present and unchanged.
    """
    return path.is_file() and file_sha256(path) == sha256
