"""What we know about a filing before opening it."""

import re
from datetime import date
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, StringConstraints


def _require_site_path(value: str) -> str:
    """Accept only paths on the filings site, so its data cannot send us elsewhere."""
    if not value.startswith("/") or value.startswith("//"):
        raise ValueError("expected a path starting with a single '/'")
    return value


# The ID becomes a folder name, so it must not contain path characters.
FilingId = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9-]+$")]
SitePath = Annotated[str, AfterValidator(_require_site_path)]


class Filing(BaseModel):
    """One annual report, as listed by filings.xbrl.org."""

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
