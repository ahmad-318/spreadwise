"""From a saved filing to the text of its pages."""

from spreadwise.core.cache import StepCache, StepResult
from spreadwise.core.pages import DocumentText, page_text
from spreadwise.data.render import report_pdf
from spreadwise.data.store import FilingStore


def read_report_text(
    filing_id: str, store: FilingStore, cache: StepCache
) -> tuple[DocumentText, StepResult, StepResult]:
    """Print a saved report to PDF and read its text, reusing earlier results.

    Args:
        filing_id: ID of a filing that has been downloaded.
        store: Store that holds the filing.
        cache: Cache for the PDF and the text.

    Returns:
        The text of every page, and the cached steps that made the PDF and the text.

    Raises:
        SpreadWiseError: If the filing is not saved or cannot be converted.
    """
    stored = store.get(filing_id)
    report = store.folder(filing_id) / stored.report_file
    pdf = report_pdf(report, stored.report_sha256, cache)
    document, text = page_text(pdf.path, pdf.sha256, cache)
    return document, pdf, text
