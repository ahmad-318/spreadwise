"""Tests for the model gateway, using fake responses."""

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest

from spreadwise.models.gateway import (
    RETRY_DELAYS,
    ModelError,
    ModelGateway,
    ModelProfile,
    ModelRequest,
    load_profile,
)

PROFILE = ModelProfile(base_url="http://model.test/v1", model="small", context_tokens=5000)
REQUEST = ModelRequest(
    instructions="Copy the revenue.", content="Revenue 109,007", answer_schema={"type": "object"}
)


def chat_response(**changes: Any) -> dict[str, Any]:  # noqa: ANN401
    """Build a response from the chat API.

    Args:
        **changes: ``finish_reason`` or ``prompt_tokens`` to replace.

    Returns:
        The response as JSON data.
    """
    return {
        "choices": [
            {"message": {"content": "{}"}, "finish_reason": changes.get("finish_reason", "stop")}
        ],
        "usage": {"prompt_tokens": changes.get("prompt_tokens", 20), "completion_tokens": 2},
    }


def make_gateway(
    handler: Callable[[httpx.Request], httpx.Response],
    profile: ModelProfile = PROFILE,
    waits: list[float] | None = None,
) -> ModelGateway:
    """Create a gateway that never uses the network and never waits.

    Args:
        handler: Answers each request.
        profile: Profile of the model.
        waits: Collects the seconds the gateway would have waited.

    Returns:
        The gateway.
    """
    record = waits if waits is not None else []
    return ModelGateway(profile, transport=httpx.MockTransport(handler), sleep=record.append)


def test_a_request_uses_the_chat_api_and_returns_the_reply() -> None:
    """The schema and the exact settings are sent, and the usage is kept."""
    sent: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(200, json=chat_response())

    reply = make_gateway(handler).ask(REQUEST)

    assert (reply.text, reply.complete) == ("{}", True)
    assert (reply.input_tokens, reply.output_tokens) == (20, 2)
    assert str(sent[0].url) == "http://model.test/v1/chat/completions"
    body = json.loads(sent[0].content)
    assert (body["model"], body["temperature"]) == ("small", 0)
    assert body["response_format"]["json_schema"]["schema"] == {"type": "object"}
    assert "Authorization" not in sent[0].headers


def test_an_answer_cut_off_at_the_limit_is_marked_incomplete() -> None:
    """The caller decides what to do with half an answer."""
    gateway = make_gateway(
        lambda _: httpx.Response(200, json=chat_response(finish_reason="length"))
    )

    assert not gateway.ask(REQUEST).complete


def test_a_prompt_that_the_host_cut_is_an_error() -> None:
    """Ollama does this without warning, and the answer then looks normal."""
    gateway = make_gateway(lambda _: httpx.Response(200, json=chat_response(prompt_tokens=3)))

    with pytest.raises(ModelError, match="read only 3 tokens"):
        gateway.ask(REQUEST)


def test_a_prompt_that_cannot_fit_is_never_sent() -> None:
    """The handler would fail the test if it were called."""
    request = REQUEST.model_copy(update={"content": "word " * 5000})

    with pytest.raises(ModelError, match="too long"):
        make_gateway(lambda _: pytest.fail("sent")).ask(request)


def test_busy_hosts_are_tried_again() -> None:
    """Two failures are followed by a success."""
    statuses = iter([429, 503, 200])
    waits: list[float] = []
    gateway = make_gateway(
        lambda _: httpx.Response(next(statuses), json=chat_response()), waits=waits
    )

    assert gateway.ask(REQUEST).text == "{}"
    assert waits == list(RETRY_DELAYS)


def test_a_refused_request_shows_the_reason_and_is_not_repeated() -> None:
    """For example, when the model has not been downloaded."""
    waits: list[float] = []
    gateway = make_gateway(lambda _: httpx.Response(404, text="model not found"), waits=waits)

    with pytest.raises(ModelError, match="404 model not found"):
        gateway.ask(REQUEST)
    assert waits == []


def test_a_host_that_is_not_running_fails_at_once() -> None:
    """Waiting would not help, and a slow answer should not be paid for twice."""

    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    waits: list[float] = []
    with pytest.raises(ModelError, match="Could not reach small"):
        make_gateway(refuse, waits=waits).ask(REQUEST)
    assert waits == []


@pytest.mark.parametrize("content", ["not json", "{}", '{"choices": []}'])
def test_an_unexpected_response_is_an_error(content: str) -> None:
    """Hosts may differ from the format that we expect."""
    with pytest.raises(ModelError, match="Unexpected response"):
        make_gateway(lambda _: httpx.Response(200, text=content)).ask(REQUEST)


def test_the_api_key_is_sent_but_does_not_change_the_fingerprint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Replacing a key must not make every saved reply useless."""
    monkeypatch.setenv("TEST_KEY", "secret")
    profile = PROFILE.model_copy(update={"api_key_env_var": "TEST_KEY"})
    sent: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(200, json=chat_response())

    gateway = make_gateway(handler, profile)
    gateway.ask(REQUEST)

    assert sent[0].headers["Authorization"] == "Bearer secret"
    before = gateway.fingerprint(REQUEST)
    monkeypatch.setenv("TEST_KEY", "another")
    assert make_gateway(handler, profile).fingerprint(REQUEST) == before


@pytest.mark.parametrize(
    "changes", [{"base_url": "http://other.test/v1"}, {"model": "large"}, {"max_answer_tokens": 9}]
)
def test_another_host_model_or_setting_changes_the_fingerprint(changes: dict[str, Any]) -> None:
    """Otherwise one model could get the saved reply of another."""

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200)

    other = PROFILE.model_copy(update=changes)
    assert make_gateway(handler).fingerprint(REQUEST) != make_gateway(handler, other).fingerprint(
        REQUEST
    )


def test_a_missing_api_key_is_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """The message names the variable to set."""
    monkeypatch.delenv("TEST_KEY", raising=False)

    with pytest.raises(ModelError, match="TEST_KEY"):
        ModelGateway(PROFILE.model_copy(update={"api_key_env_var": "TEST_KEY"}))


def test_the_profiles_in_the_repository_are_valid() -> None:
    """The default model of the command line must exist."""
    path = Path(__file__).parents[2] / "configs" / "models.toml"

    assert load_profile(path, "local-ministral-8b").model == "ministral-3:8b"


@pytest.mark.parametrize(
    ("content", "message"),
    [
        ("[other]", "No model called mine.*other"),
        ("[mine]\nmodel = 'small'", "Could not read"),
        ("not toml", "Could not read"),
    ],
)
def test_a_bad_profile_gives_a_clear_error(tmp_path: Path, content: str, message: str) -> None:
    """Covers an unknown name, missing settings and a damaged file."""
    path = tmp_path / "models.toml"
    path.write_text(content)

    with pytest.raises(ModelError, match=message):
        load_profile(path, "mine")
