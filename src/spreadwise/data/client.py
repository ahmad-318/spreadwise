"""Client for the filings.xbrl.org API."""

import hashlib
import time
from collections.abc import Callable
from pathlib import Path
from types import TracebackType
from typing import Any, Self

import httpx
from pydantic import ValidationError

from spreadwise.data.filings import Filing
from spreadwise.errors import SpreadWiseError

BASE_URL = "https://filings.xbrl.org"
RETRY_DELAYS = (2.0, 5.0, 15.0)  # seconds to wait before each retry
RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504})


class FilingsSiteError(SpreadWiseError):
    """The filings site failed or returned something unexpected."""


class FilingsClient:
    """Lists and downloads filings.

    Use one client for a whole session. It keeps its connection open, because opening
    a new one to this site often fails.
    """

    def __init__(
        self,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._http = httpx.Client(
            base_url=BASE_URL,
            timeout=httpx.Timeout(60.0, connect=20.0),
            transport=transport,
        )
        self._sleep = sleep

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self._http.close()

    def list_filings(self, country: str, limit: int) -> list[Filing]:
        """Return the most recent filings for a two-letter country code."""
        return self._query(
            {"filter[country]": country, "sort": "-period_end", "page[size]": str(limit)}
        )

    def get_filing(self, filing_id: str) -> Filing:
        """Return one filing by its ID."""
        filings = self._query({"filter[fxo_id]": filing_id})
        for filing in filings:
            if filing.filing_id == filing_id:
                return filing
        raise FilingsSiteError(f"No filing found with ID {filing_id}")

    def download(self, path: str, destination: Path) -> str:
        """Save a file and return its SHA-256 checksum."""

        def fetch() -> str:
            digest = hashlib.sha256()
            # Opening with "wb" clears anything left by a failed attempt.
            with self._http.stream("GET", path) as response, destination.open("wb") as file:
                response.raise_for_status()
                for chunk in response.iter_bytes():
                    file.write(chunk)
                    digest.update(chunk)
            return digest.hexdigest()

        return self._with_retries(fetch, path)

    def _query(self, params: dict[str, str]) -> list[Filing]:
        def fetch() -> Any:  # noqa: ANN401 - unvalidated JSON, checked in _parse_filings
            response = self._http.get("/api/filings", params={**params, "include": "entity"})
            response.raise_for_status()
            return response.json()

        return _parse_filings(self._with_retries(fetch, "/api/filings"))

    def _with_retries[T](self, action: Callable[[], T], path: str) -> T:
        for delay in (*RETRY_DELAYS, None):
            try:
                return action()
            except (httpx.HTTPStatusError, httpx.TransportError) as error:
                if delay is None or not _is_temporary(error):
                    raise FilingsSiteError(f"Could not fetch {path}: {error}") from error
                self._sleep(delay)
            except ValueError as error:
                raise FilingsSiteError(f"Invalid response from {path}: {error}") from error
        raise AssertionError("unreachable: the last attempt returns or raises")


def _is_temporary(error: httpx.HTTPStatusError | httpx.TransportError) -> bool:
    if isinstance(error, httpx.HTTPStatusError):
        return error.response.status_code in RETRYABLE_STATUS
    return True


def _parse_filings(body: Any) -> list[Filing]:  # noqa: ANN401 - unvalidated JSON
    try:
        companies = {
            item["id"]: item["attributes"]["name"]
            for item in body.get("included", [])
            if item["type"] == "entity"
        }
        return [
            Filing(
                filing_id=item["attributes"]["fxo_id"],
                company=companies[item["relationships"]["entity"]["data"]["id"]],
                country=item["attributes"]["country"],
                listed_period_end=item["attributes"]["period_end"],
                report_path=item["attributes"]["report_url"],
                facts_path=item["attributes"]["json_url"],
            )
            for item in body["data"]
        ]
    except (AttributeError, KeyError, TypeError, ValidationError) as error:
        raise FilingsSiteError(f"Unexpected response format: {error!r}") from error
