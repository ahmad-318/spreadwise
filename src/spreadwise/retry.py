"""Trying web requests again after temporary failures."""

import time
from collections.abc import Callable, Sequence

import httpx

_TEMPORARY_STATUS = frozenset({429, 500, 502, 503, 504})


def with_retries[T](
    action: Callable[[], T],
    delays: Sequence[float],
    is_temporary: Callable[[httpx.HTTPError], bool],
    sleep: Callable[[float], None] = time.sleep,
) -> T:
    """Run an action, trying again after temporary failures.

    Args:
        action: Makes the request. It must be safe to run more than once.
        delays: Seconds to wait before each retry. Its length is the number of retries.
        is_temporary: Decides whether a failure is worth another try.
        sleep: Waits between retries.

    Returns:
        Whatever the action returns.

    Raises:
        httpx.HTTPError: The last failure, if it is permanent or the retries run out.
    """
    for delay in delays:
        try:
            return action()
        except httpx.HTTPError as error:
            if not is_temporary(error):
                raise
            sleep(delay)
    return action()


def has_temporary_status(error: httpx.HTTPError) -> bool:
    """Return whether the server answered with a status that means "try later".

    Args:
        error: The failure.

    Returns:
        True for such a status. False for any other status, and if there was no answer.
    """
    return (
        isinstance(error, httpx.HTTPStatusError) and error.response.status_code in _TEMPORARY_STATUS
    )
