"""Tests for the extractor, using fake model replies."""

import json
import re
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest

from spreadwise.core.cache import StepCache
from spreadwise.core.extractor import Extraction, ExtractionError, extract_figures
from spreadwise.core.figures import Figure
from spreadwise.core.pages import Page
from spreadwise.models.gateway import ModelGateway, ModelProfile

PAGE = Page(number=101, text="In thousands of euros   2025   2024\nRevenue     109,007    112,347")
REVENUE = {
    "status": "reported",
    "page": 101,
    "quote": "Revenue 109,007 112,347",
    "amount": "109,007",
    "scale": "thousands",
    "currency": "EUR",
}
NOT_REPORTED = {"status": "not_reported"}
ANSWER = {"Revenue": REVENUE, "ProfitLoss": NOT_REPORTED, "Assets": NOT_REPORTED}


class FakeModel:
    """A chat API that always gives the same answer.

    Attributes:
        requests: Body of every request it received.
    """

    def __init__(self, answer: object, finish_reason: str = "stop") -> None:
        """Choose the answer.

        Args:
            answer: Text to answer, or data to send as JSON.
            finish_reason: Why the answer ended.
        """
        self.requests: list[dict[str, Any]] = []
        self._text = answer if isinstance(answer, str) else json.dumps(answer)
        self._finish_reason = finish_reason

    def extract(self, folder: Path, name: str = "small") -> Extraction:
        """Extract the figures from the example page.

        Args:
            folder: Folder for the cache.
            name: Name of the model.

        Returns:
            The results.
        """
        profile = ModelProfile(base_url="http://model.test/v1", model=name, context_tokens=9000)
        with ModelGateway(profile, transport=httpx.MockTransport(self._respond)) as model:
            return extract_figures([PAGE], model, StepCache(folder))[0]

    def _respond(self, request: httpx.Request) -> httpx.Response:
        """Answer a request.

        Args:
            request: Request to the chat API.

        Returns:
            The response.
        """
        self.requests.append(json.loads(request.content))
        choice = {"message": {"content": self._text}, "finish_reason": self._finish_reason}
        usage = {"prompt_tokens": 900, "completion_tokens": 50}
        return httpx.Response(200, json={"choices": [choice], "usage": usage})


def test_a_copied_figure_becomes_a_number_with_its_source(tmp_path: Path) -> None:
    """The quote may have other spacing than the page."""
    figures = FakeModel(ANSWER).extract(tmp_path).figures

    revenue = figures[Figure.REVENUE]
    assert revenue.amount is not None
    assert revenue.printed is not None
    assert (revenue.amount.value, revenue.amount.decimals) == (Decimal(109007000), -3)
    assert revenue.printed.page == 101
    assert revenue.problems == []


@pytest.mark.parametrize("amount", ["(4.5)", "( 4.5 )"])
def test_a_copied_loss_matches_its_quote(tmp_path: Path, amount: str) -> None:
    """Brackets belong to the amount."""
    answer = {**ANSWER, "Revenue": {**REVENUE, "quote": f"Loss 19.5 {amount}", "amount": amount}}
    revenue = FakeModel(answer).extract(tmp_path).figures[Figure.REVENUE]

    assert revenue.problems == ["the quote is not on page 101"]
    assert revenue.amount is not None
    assert revenue.amount.value == -4500


def test_not_reported_is_a_result_without_problems(tmp_path: Path) -> None:
    """It is a valid answer, so it must not look like a failure."""
    assets = FakeModel(ANSWER).extract(tmp_path).figures[Figure.TOTAL_ASSETS]

    assert (assets.printed, assets.amount, assets.problems) == (None, None, [])


@pytest.mark.parametrize(
    ("changes", "problem"),
    [
        ({"page": 7}, "page 7 was not given"),
        ({"quote": "Revenue 999,999", "amount": "999,999"}, "quote is not on page 101"),
        ({"quote": ""}, "quote is not on page 101"),
        ({"amount": "109.007.000"}, "amount does not match"),
        ({"amount": "09,007"}, "amount does not match"),
        ({"amount": "109"}, "amount does not match"),
        ({"quote": "Loss (4.5)", "amount": "4.5"}, "amount does not match"),
        ({"quote": "Loss -4.5", "amount": "4.5"}, "amount does not match"),
        ({"amount": "Revenue"}, "not a number"),
    ],
)
def test_doubtful_answers_are_flagged(
    tmp_path: Path, changes: dict[str, Any], problem: str
) -> None:
    """Nothing is dropped or repaired: the result says what is wrong with it."""
    answer = {**ANSWER, "Revenue": {**REVENUE, **changes}}
    revenue = FakeModel(answer).extract(tmp_path).figures[Figure.REVENUE]

    assert revenue.printed is not None
    assert any(problem in found for found in revenue.problems)


@pytest.mark.parametrize(
    ("answer", "finish_reason", "message"),
    [
        (ANSWER, "length", "cut off"),
        ("Revenue was 109,007", "stop", "wrong format"),
        ({**ANSWER, "Revenue": {"status": "reported"}}, "stop", "wrong format"),
        ({"Revenue": REVENUE}, "stop", "no answer for: ProfitLoss, Assets"),
    ],
)
def test_an_unusable_answer_is_an_error(
    tmp_path: Path, answer: object, finish_reason: str, message: str
) -> None:
    """Hosts do not always follow the schema, so we check it again."""
    with pytest.raises(ExtractionError, match=message) as error:
        FakeModel(answer, finish_reason).extract(tmp_path)
    assert error.value.reply.input_tokens == 900


def test_only_an_identical_request_reuses_the_reply(tmp_path: Path) -> None:
    """Another model gets its own reply."""
    model = FakeModel(ANSWER)

    first = model.extract(tmp_path)
    assert model.extract(tmp_path) == first
    assert len(model.requests) == 1

    model.extract(tmp_path, name="large")
    assert len(model.requests) == 2


def test_the_model_sees_the_page_and_must_answer_every_figure(tmp_path: Path) -> None:
    """The prompt describes each figure, and the schema requires it."""
    model = FakeModel(ANSWER)
    model.extract(tmp_path)

    instructions, content = (message["content"] for message in model.requests[0]["messages"])
    schema = model.requests[0]["response_format"]["json_schema"]["schema"]
    assert f'<page number="101">\n{PAGE.text}\n</page>' in content
    assert all(f"- {figure}: " in instructions for figure in Figure)
    assert schema["required"] == list(Figure)
    assert "Attributes:" not in json.dumps(schema)  # our docstrings stay out of it


def test_the_extractor_cannot_reach_the_answer_key() -> None:
    """If it could, the benchmark would test nothing. The answer key is in ``data``."""
    source = Path(__file__).parents[2] / "src" / "spreadwise"
    files = [*source.glob("core/**/*.py"), *source.glob("models/**/*.py")]

    assert files
    for file in files:
        assert not re.search(
            r"spreadwise\.(data|evaluation)|import (data|evaluation)", file.read_text()
        ), file.name
