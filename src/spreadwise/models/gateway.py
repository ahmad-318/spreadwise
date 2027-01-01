"""The one place that talks to language models.

Every host we use offers the same chat API, first made by OpenAI. Another model or host is
therefore a new entry in ``configs/models.toml``, not new code.
"""

import hashlib
import json
import os
import re
import time
import tomllib
from collections.abc import Callable
from pathlib import Path
from types import TracebackType
from typing import Any, Self

import httpx
from pydantic import BaseModel, ConfigDict, ValidationError

from spreadwise.errors import SpreadWiseError
from spreadwise.retry import has_temporary_status, with_retries

RETRY_DELAYS = (1.0, 5.0)  # seconds to wait before each retry

# Tokenizers do not join these pieces, so a prompt has at least this many tokens.
_PIECE = re.compile(r"[^\W\d]+|\d{1,3}|[^\w\s]+")  # a word, up to three digits, or punctuation


class ModelError(SpreadWiseError):
    """A model could not be reached, or did not give a usable reply."""


class ModelProfile(BaseModel):
    """How to reach one model on one host.

    Attributes:
        base_url: Address of the chat API, up to and including ``/v1``.
        model: Name of the model on that host.
        context_tokens: Longest prompt plus answer that the host accepts.
        api_key_env_var: Name of the environment variable with the API key, if one is needed.
        max_answer_tokens: Longest answer we allow.
        timeout_seconds: Longest time to wait for an answer.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    base_url: str
    model: str
    context_tokens: int
    api_key_env_var: str | None = None
    max_answer_tokens: int = 2000
    timeout_seconds: float = 300


class ModelRequest(BaseModel):
    """What we ask a model.

    Attributes:
        instructions: What the model should do.
        content: The text to work on.
        answer_schema: JSON schema that the answer must match.
    """

    instructions: str
    content: str
    answer_schema: dict[str, Any]


class ModelReply(BaseModel):
    """What a model answered, and what it took.

    Attributes:
        text: The answer.
        complete: False if the answer was cut off at the length limit.
        input_tokens: Length of the prompt.
        output_tokens: Length of the answer.
        seconds: Time the successful request took, without retries.
    """

    text: str
    complete: bool
    input_tokens: int
    output_tokens: int
    seconds: float


class ModelGateway:
    """Sends requests to one model."""

    def __init__(
        self,
        profile: ModelProfile,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        """Open a connection to a model.

        Args:
            profile: The model and its host.
            transport: Replaces the network in tests.
            sleep: Waits between retries.

        Raises:
            ModelError: If the API key is needed but not set.
        """
        self._profile = profile
        self._http = httpx.Client(
            base_url=profile.base_url,
            headers=_authorization(profile),
            timeout=httpx.Timeout(profile.timeout_seconds, connect=10.0),
            transport=transport,
        )
        self._sleep = sleep

    def __enter__(self) -> Self:
        """Return the gateway, so it can be used in a ``with`` statement."""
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

    def fingerprint(self, request: ModelRequest) -> str:
        """Return a hash that changes when anything that decides the reply changes.

        It covers the host, model, settings, prompt and schema, but not the API key.

        Args:
            request: What to ask.

        Returns:
            The SHA-256 hash as hexadecimal text.
        """
        content = json.dumps([self._profile.base_url, self._build_body(request)], sort_keys=True)
        return hashlib.sha256(content.encode()).hexdigest()

    def ask(self, request: ModelRequest) -> ModelReply:
        """Send a request and wait for the reply.

        Args:
            request: What to ask.

        Returns:
            The reply, which may be incomplete.

        Raises:
            ModelError: If the host fails, or the prompt is too long for it.
        """
        body = self._build_body(request)
        fewest_tokens = len(_PIECE.findall(f"{request.instructions} {request.content}"))
        if fewest_tokens + self._profile.max_answer_tokens > self._profile.context_tokens:
            raise ModelError(
                f"The prompt is too long for {self._name}: it has at least {fewest_tokens} tokens"
            )

        def send() -> tuple[httpx.Response, float]:
            """Try the request once.

            Returns:
                The response, and the seconds it took.
            """
            started = time.perf_counter()
            response = self._http.post("chat/completions", json=body)
            response.raise_for_status()
            return response, time.perf_counter() - started

        try:
            response, seconds = with_retries(send, RETRY_DELAYS, has_temporary_status, self._sleep)
        except httpx.HTTPStatusError as error:
            reason = f"{error.response.status_code} {error.response.text[:300]}"
            raise ModelError(f"{self._name} refused the request: {reason}") from error
        except httpx.HTTPError as error:
            raise ModelError(f"Could not reach {self._name}: {error!r}") from error

        reply = self._parse_reply(response, seconds)
        # Ollama cuts a prompt that is too long and answers anyway, without an error.
        if reply.input_tokens < fewest_tokens:
            raise ModelError(
                f"{self._name} read only {reply.input_tokens} tokens of a prompt that has at "
                f"least {fewest_tokens}. Raise the context length of the host."
            )
        return reply

    @property
    def _name(self) -> str:
        """Name of the model and its host, for error messages."""
        return f"{self._profile.model} at {self._profile.base_url}"

    def _build_body(self, request: ModelRequest) -> dict[str, Any]:
        """Build the request in the format of the chat API.

        Args:
            request: What to ask.

        Returns:
            The request as JSON data.
        """
        return {
            "model": self._profile.model,
            "messages": [
                {"role": "system", "content": request.instructions},
                {"role": "user", "content": request.content},
            ],
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "answer", "strict": True, "schema": request.answer_schema},
            },
            "temperature": 0,
            "max_tokens": self._profile.max_answer_tokens,
        }

    def _parse_reply(self, response: httpx.Response, seconds: float) -> ModelReply:
        """Read the parts of a response that we use.

        Args:
            response: Response from the host.
            seconds: Time the request took.

        Returns:
            The reply.

        Raises:
            ModelError: If the response does not have the expected format.
        """
        try:
            body = response.json()
            [choice] = body["choices"]
            return ModelReply(
                text=choice["message"]["content"],
                complete=choice["finish_reason"] == "stop",
                input_tokens=body["usage"]["prompt_tokens"],
                output_tokens=body["usage"]["completion_tokens"],
                seconds=seconds,
            )
        except (KeyError, TypeError, ValueError) as error:
            raise ModelError(f"Unexpected response from {self._name}: {error!r}") from error


def load_profile(path: Path, name: str) -> ModelProfile:
    """Read one model profile from a config file.

    Args:
        path: TOML file with one table for each profile.
        name: Name of the profile.

    Returns:
        The profile.

    Raises:
        ModelError: If the file or the profile is missing or not valid.
    """
    try:
        profiles = tomllib.loads(path.read_text(encoding="utf-8"))
        if name not in profiles:
            raise ModelError(
                f"No model called {name} in {path}. Choose from: {', '.join(profiles)}"
            )
        return ModelProfile.model_validate(profiles[name])
    except (OSError, tomllib.TOMLDecodeError, ValidationError) as error:
        raise ModelError(f"Could not read the model {name} from {path}: {error}") from error


def _authorization(profile: ModelProfile) -> dict[str, str]:
    """Return the header that holds the API key.

    Args:
        profile: Profile of the model.

    Returns:
        The header, or nothing if the host needs no key.

    Raises:
        ModelError: If the key is needed but not set.
    """
    if profile.api_key_env_var is None:
        return {}
    key = os.environ.get(profile.api_key_env_var)
    if not key:
        raise ModelError(f"Set the environment variable {profile.api_key_env_var} first")
    return {"Authorization": f"Bearer {key}"}
