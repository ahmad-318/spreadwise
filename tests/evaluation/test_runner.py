"""Tests for running an experiment, using a fake model and a small report."""

import hashlib
import json
from collections.abc import Callable
from datetime import date
from pathlib import Path

import httpx
import pytest

from spreadwise.core.cache import StepCache, StepResult
from spreadwise.core.figures import Figure
from spreadwise.core.pages import DocumentText, Page
from spreadwise.data.filings import Filing
from spreadwise.data.store import FilingStore
from spreadwise.evaluation import runner
from spreadwise.evaluation.experiment import Dataset, DatasetReport, ExperimentError
from spreadwise.evaluation.scorer import Outcome, ReportScore
from spreadwise.models.gateway import ModelError, ModelGateway, ModelProfile

PAGES = ["Contents", "In thousands of euros\nRevenue 109,007", "Parent company\nRevenue 11,085"]
ANSWER = json.dumps(
    {
        "Revenue": {
            "status": "reported",
            "page": 2,
            "quote": "Revenue 109,007",
            "amount": "109,007",
            "scale": "thousands",
            "currency": "EUR",
        },
        "ProfitLoss": {"status": "not_reported"},
        "Assets": {"status": "not_reported"},
    }
)
FACTS = json.dumps(
    {
        "facts": {
            "f1": {
                "value": "109007000",
                "decimals": -3,
                "dimensions": {
                    "concept": "ifrs-full:Revenue",
                    "entity": "scheme:ABC",
                    "unit": "iso4217:EUR",
                    "period": "2025-01-01T00:00:00/2026-01-01T00:00:00",
                },
            }
        }
    }
).encode()

Run = Callable[..., list[ReportScore]]


@pytest.fixture
def prompts() -> list[str]:
    """Return a list that collects every prompt the model receives."""
    return []


@pytest.fixture
def run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, prompts: list[str]) -> Run:
    """Return a function that runs the small report with a fixed model answer."""
    store = FilingStore(tmp_path)

    def download(site_path: str, destination: Path) -> str:
        destination.write_bytes(FACTS)
        return hashlib.sha256(FACTS).hexdigest()

    store.add(
        Filing(
            filing_id="ABC",
            company="Example N.V.",
            country="NL",
            listed_period_end=date(2025, 12, 31),
            report_path="/report.xhtml",
            facts_path="/facts.json",
        ),
        download,
    )
    document = DocumentText(
        pages=[Page(number=number, text=text) for number, text in enumerate(PAGES, start=1)]
    )
    step = StepResult(path=tmp_path, sha256="", seconds=0, reused=True)
    monkeypatch.setattr(runner, "read_report_text", lambda *_: (document, step, step))

    def run_once(
        answer: str = ANSWER, pages: dict[Figure, int] | None = None, status: int = 200
    ) -> list[ReportScore]:
        def respond(request: httpx.Request) -> httpx.Response:
            prompts.append(request.content.decode())
            choice = {"message": {"content": answer}, "finish_reason": "stop"}
            usage = {"prompt_tokens": 900, "completion_tokens": 50}
            return httpx.Response(status, json={"choices": [choice], "usage": usage})

        profile = ModelProfile(base_url="http://model.test/v1", model="m", context_tokens=9000)
        dataset = Dataset(
            reports=[DatasetReport(filing_id="ABC", pages=pages or {Figure.REVENUE: 2})]
        )
        with ModelGateway(profile, transport=httpx.MockTransport(respond)) as model:
            return list(runner.run_reports(dataset, model, store, StepCache(tmp_path / "cache")))

    return run_once


def test_a_report_is_extracted_and_scored(run: Run) -> None:
    """Figures without a clear expected value are kept apart."""
    [report] = run()
    assert report.company == "Example N.V."
    assert report.figures[Figure.REVENUE].outcome == Outcome.CORRECT
    assert report.figures[Figure.REVENUE].source_correct is True
    assert report.figures[Figure.TOTAL_ASSETS].outcome == Outcome.NOT_SCORED
    assert (report.input_tokens, report.output_tokens) == (900, 50)


def test_the_model_sees_only_the_pages_in_the_dataset_and_no_answers(
    run: Run, prompts: list[str]
) -> None:
    """Otherwise the benchmark would test nothing."""
    run(pages={Figure.REVENUE: 2, Figure.PROFIT: 2})
    [prompt] = prompts
    assert prompt.count(r"<page number=\"") == 1
    assert "Revenue 109,007" in prompt
    assert "Parent company" not in prompt
    assert "109007000" not in prompt


def test_a_second_run_reports_the_original_time(run: Run, prompts: list[str]) -> None:
    """A saved reply is not free: it took this long when it was made."""
    [first], [second] = run(), run()
    assert len(prompts) == 1
    assert second == first
    assert second.seconds > 0


def test_an_unusable_answer_counts_against_the_model(run: Run) -> None:
    """One bad answer must not stop the run, and its tokens still cost money."""
    [report] = run(answer="Revenue was 109,007")
    assert report.figures[Figure.REVENUE].outcome == Outcome.UNREADABLE
    assert report.figures[Figure.TOTAL_ASSETS].outcome == Outcome.NOT_SCORED
    assert report.error is not None
    assert report.input_tokens == 900


def test_a_failing_host_stops_the_run(run: Run) -> None:
    """A host that is down says nothing about the quality of the model."""
    with pytest.raises(ModelError):
        run(status=400)


def test_a_figure_with_a_value_needs_a_page(run: Run) -> None:
    """Without its page the model could never find it, which would look like a model mistake."""
    with pytest.raises(ExperimentError, match="no page for Revenue in ABC"):
        run(pages={Figure.PROFIT: 2})
