import hashlib
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest

from spreadwise.data.client import RETRY_DELAYS, FilingsClient, FilingsSiteError

FILING_ID = "ABC-2025-12-31-ESEF-NL-0"


def api_response(**changes: object) -> dict[str, Any]:
    attributes = {
        "fxo_id": FILING_ID,
        "country": "NL",
        "period_end": "2025-12-31",
        "report_url": "/abc/report-2025-12-31-1-en.xhtml",
        "json_url": "/abc/facts.json",
        **changes,
    }
    return {
        "data": [
            {
                "type": "filing",
                "attributes": attributes,
                "relationships": {"entity": {"data": {"type": "entity", "id": "7"}}},
            }
        ],
        "included": [{"type": "entity", "id": "7", "attributes": {"name": "Example N.V."}}],
    }


def make_client(
    handler: Callable[[httpx.Request], httpx.Response], waits: list[float] | None = None
) -> FilingsClient:
    record = waits if waits is not None else []
    return FilingsClient(transport=httpx.MockTransport(handler), sleep=record.append)


def test_list_filings_sends_filters_and_reads_the_response() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json=api_response())

    with make_client(handler) as client:
        [filing] = client.list_filings("NL", limit=5)

    assert requests[0].url.params["filter[country]"] == "NL"
    assert requests[0].url.params["page[size]"] == "5"
    assert filing.company == "Example N.V."
    assert filing.language == "en"


def test_download_retries_and_discards_the_failed_attempt(tmp_path: Path) -> None:
    waits: list[float] = []
    responses = iter([httpx.Response(503, content=b"busy"), httpx.Response(200, content=b"report")])
    destination = tmp_path / "report"

    with make_client(lambda _: next(responses), waits) as client:
        checksum = client.download("/abc/report", destination)

    assert destination.read_bytes() == b"report"
    assert checksum == hashlib.sha256(b"report").hexdigest()
    assert waits == [RETRY_DELAYS[0]]


def test_gives_up_after_the_last_retry() -> None:
    waits: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("timed out", request=request)

    with make_client(handler, waits) as client, pytest.raises(FilingsSiteError, match="timed out"):
        client.list_filings("NL", limit=1)

    assert waits == list(RETRY_DELAYS)


def test_does_not_retry_a_missing_file(tmp_path: Path) -> None:
    waits: list[float] = []

    with (
        make_client(lambda _: httpx.Response(404), waits) as client,
        pytest.raises(FilingsSiteError, match="404"),
    ):
        client.download("/missing", tmp_path / "file")

    assert waits == []


def test_get_filing_reports_an_unknown_id() -> None:
    with (
        make_client(lambda _: httpx.Response(200, json={"data": []})) as client,
        pytest.raises(FilingsSiteError, match="No filing found"),
    ):
        client.get_filing("UNKNOWN")


@pytest.mark.parametrize(
    "changes",
    [
        {"report_url": "https://elsewhere.example/report.xhtml"},
        {"json_url": "//elsewhere.example/facts.json"},
        {"fxo_id": "../../outside"},
        {"period_end": None},
    ],
)
def test_rejects_unsafe_or_invalid_metadata(changes: dict[str, object]) -> None:
    with (
        make_client(lambda _: httpx.Response(200, json=api_response(**changes))) as client,
        pytest.raises(FilingsSiteError, match="Unexpected response format"),
    ):
        client.list_filings("NL", limit=1)


def test_rejects_a_response_that_is_not_json() -> None:
    with (
        make_client(lambda _: httpx.Response(200, text="<html>")) as client,
        pytest.raises(FilingsSiteError, match="Invalid response"),
    ):
        client.list_filings("NL", limit=1)
