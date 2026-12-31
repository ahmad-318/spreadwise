"""What we know about a filing before opening it."""

import re
from datetime import date
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, StringConstraints


def _require_site_path(value: str) -> str:
    """Accept only paths on the filings site, so its data cannot send us elsewhere.

    Args:
        value: Path to check.

    Returns:
        The same path.

    Raises:
        ValueError: If the value is not a path starting with a single slash.
    """
    if not value.startswith("/") or value.startswith("//"):
        raise ValueError("expected a path starting with a single '/'")
    return value


# The ID becomes a folder name, so it must not contain path characters.
FilingId = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9-]+$")]
SitePath = Annotated[str, AfterValidator(_require_site_path)]


class Filing(BaseModel):
    """One annual report, as listed by filings.xbrl.org.

    Attributes:
        filing_id: The site's ID for the filing.
        company: Name of the company.
        country: Two-letter code of the country where the report was filed.
        listed_period_end: End of the financial year, according to the site.
        report_path: Path of the tagged HTML report on the site, if there is one.
        facts_path: Path of the tagged facts on the site, if there are any.
    """

    model_config = ConfigDict(frozen=True)

    filing_id: FilingId
    company: str
    country: str
    # The site's date is sometimes wrong. The answer key uses the dates in the facts instead.
    listed_period_end: date
    report_path: SitePath | None
    facts_path: SitePath | None

    @property
    def language(self) -> str | None:
        """Two-letter language code from the file name, if it has one (``...-en.xhtml``)."""
        match = re.search(r"-([a-z]{2})\.x?html?$", self.report_path or "")
        return match.group(1) if match else None
