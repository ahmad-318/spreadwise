"""Turning a printed amount into a number.

The model only copies what is printed. Everything that can be worked out by rules happens
here, because code does not make calculation mistakes.
"""

import re
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel

from spreadwise.errors import SpreadWiseError

Scale = Literal["units", "thousands", "millions", "billions"]

_ZEROS: dict[Scale, int] = {"units": 0, "thousands": 3, "millions": 6, "billions": 9}
_MINUS_SIGNS = ("-", "\N{MINUS SIGN}", "\N{EN DASH}", "\N{EM DASH}")
_CURRENCY_SIGNS = "€$£"

# English notation only. "1.250,4" is refused instead of being read as another number.
_ENGLISH_NUMBER = re.compile(r"(\d{1,3}(,\d{3})+|\d+)(\.\d+)?")

# "1.250" is 1,250 in Dutch notation and 1.25 in English. Only "0.125" is surely a decimal.
_UNCLEAR_NUMBER = re.compile(r"[1-9]\d{0,2}\.\d{3}")


class NormaliserError(SpreadWiseError):
    """A printed amount could not be turned into a number."""


class Amount(BaseModel):
    """An amount of money.

    Attributes:
        value: The full amount, so 109,007 thousand is 109007000.
        decimals: Precision of the value: -3 means thousands. The answer key uses the same.
        currency: Three-letter currency code.
    """

    value: Decimal
    decimals: int
    currency: str


def normalise(printed: str, scale: Scale, currency: str) -> Amount:
    """Turn a printed amount into a number.

    Args:
        printed: The amount as printed, such as ``(1,250.4)``.
        scale: What the amount is counted in.
        currency: Three-letter currency code.

    Returns:
        The amount in full.

    Raises:
        NormaliserError: If the amount or the currency cannot be read.
    """
    code = currency.strip().upper()
    if not re.fullmatch("[A-Z]{3}", code):
        raise NormaliserError(f"{currency!r} is not a currency code")
    # Changing only the exponent keeps the precision: 245.5 million is exact to 0.1 million.
    value = _read_number(printed).scaleb(_ZEROS[scale])
    return Amount(value=value, decimals=-int(value.as_tuple().exponent), currency=code)


def rounding_margin(decimals: int | None) -> Decimal:
    """Return how far a rounded value can be from the real one.

    Args:
        decimals: Precision of the value, or None if it is exact.

    Returns:
        Half of the last printed unit, so 500 for a value in thousands. Zero if it is exact.
    """
    return Decimal(0) if decimals is None else Decimal(5).scaleb(-decimals - 1)


def _read_number(printed: str) -> Decimal:
    """Read a number in English notation.

    Args:
        printed: Number as printed. Brackets or a minus sign make it negative, and a single
            dash means zero.

    Returns:
        The number, with as many decimals as printed.

    Raises:
        NormaliserError: If it is not in English notation, or could be in another one.
    """
    text = "".join(char for char in printed if not char.isspace() and char not in _CURRENCY_SIGNS)
    if text in _MINUS_SIGNS:
        return Decimal(0)

    negative = False
    if text.startswith("(") and text.endswith(")"):
        negative, text = True, text[1:-1]
    elif text.startswith(_MINUS_SIGNS):
        negative, text = True, text[1:]
    if not _ENGLISH_NUMBER.fullmatch(text):
        raise NormaliserError(f"{printed!r} is not a number in English notation")
    if _UNCLEAR_NUMBER.fullmatch(text):
        raise NormaliserError(f"{printed!r} could be in English or in European notation")
    number = Decimal(text.replace(",", ""))
    return -number if negative else number
