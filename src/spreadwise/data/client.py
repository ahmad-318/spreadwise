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
        """Open a client.

        Args:
            transport: Replaces the network in tests.
            sleep: Waits between retries. Replaced in tests, so that they do not wait.
        """
        self._http = httpx.Client(
            base_url=BASE_URL,
            timeout=httpx.Timeout(60.0, connect=20.0),
            transport=transport,
        )
        self._sleep = sleep

    def __enter__(self) -> Self:
        """Return the client, so it can be used in a ``with`` statement."""
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Close the connection.

        Args:
            exc_type: Type of the error that ended the ``with`` block, if any.
            exc: The error itself, if any.
            traceback: Where the error happened, if there was one.
        """
        self._http.close()

    def list_filings(self, country: str, limit: int) -> list[Filing]:
        """Return the most recent filings for a country.

        Args:
            country: Two-letter country code.
            limit: Largest number of filings to return.

        Returns:
            The filings, newest first.

        Raises:
            FilingsSiteError: If the site fails or returns something unexpected.
        """
        return self._query(
            {"filter[country]": country, "sort": "-period_end", "page[size]": str(limit)}
        )

    def get_filing(self, filing_id: str) -> Filing:
        """Return one filing by its ID.

        Args:
            filing_id: The site's ID for the filing.

        Returns:
            The filing.

        Raises:
            FilingsSiteError: If the filing does not exist or the site fails.
        """
        filings = self._query({"filter[fxo_id]": filing_id})
        for filing in filings:
            if filing.filing_id == filing_id:
                return filing
        raise FilingsSiteError(f"No filing found with ID {filing_id}")

    def download(self, path: str, destination: Path) -> str:
        """Save a file from the site.

        Args:
            path: Path of the file on the site.
            destination: Where to save it. An existing file is overwritten.

        Returns:
            The SHA-256 checksum of the file.

        Raises:
            FilingsSiteError: If the download still fails after the retries.
        """

        def fetch() -> str:
            """Try the download once.

            Returns:
                The SHA-256 checksum of the file.
            """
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
        """Search the site's list of filings.

        Args:
            params: Filters and options for the site's API.

        Returns:
            The matching filings.

        Raises:
            FilingsSiteError: If the site fails or returns something unexpected.
        """

        def fetch() -> Any:  # noqa: ANN401 - unvalidated JSON, checked in _parse_filings
            """Try the search once.

            Returns:
                The response as unchecked JSON.
            """
            response = self._http.get("/api/filings", params={**params, "include": "entity"})
            response.raise_for_status()
            return response.json()

        return _parse_filings(self._with_retries(fetch, "/api/filings"))

    def _with_retries[T](self, action: Callable[[], T], path: str) -> T:
        """Run an action, trying again after temporary failures.

        Args:
            action: Makes the request. It must be safe to run more than once.
            path: Path being requested, named in error messages.

        Returns:
            Whatever the action returns.

        Raises:
            FilingsSiteError: If the failure is permanent or the retries run out.
        """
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
    """Return whether a failed request is worth trying again.

    Args:
        error: The failure.

    Returns:
        True for connection problems and for responses that mean "try later".
    """
    if isinstance(error, httpx.HTTPStatusError):
        return error.response.status_code in RETRYABLE_STATUS
    return True


def _parse_filings(body: Any) -> list[Filing]:  # noqa: ANN401 - unvalidated JSON
    """Turn a response from the site into filings.

    Args:
        body: Unchecked JSON from the site.

    Returns:
        The filings, with company names filled in.

    Raises:
        FilingsSiteError: If the response does not have the expected format.
    """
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
