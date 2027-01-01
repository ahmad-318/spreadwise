"""Tests for turning printed amounts into numbers."""

from decimal import Decimal

import pytest

from spreadwise.core.normaliser import Amount, NormaliserError, Scale, normalise


@pytest.mark.parametrize(
    ("printed", "scale", "value", "decimals"),
    [
        ("109,007", "thousands", 109007000, -3),
        ("245.5", "millions", 245500000, -5),
        ("1,250.40", "units", Decimal("1250.40"), 2),
        ("0.125", "units", Decimal("0.125"), 3),
        ("2", "billions", 2000000000, -9),
        ("(4.5)", "millions", -4500000, -5),
        ("-4.5", "millions", -4500000, -5),
        ("\N{MINUS SIGN}4.5", "millions", -4500000, -5),
        ("( 57,173 )", "thousands", -57173000, -3),
        ("€ 1,953", "thousands", 1953000, -3),
        ("\N{EN DASH}", "thousands", 0, -3),
    ],
)
def test_amounts_are_read_in_full_with_their_precision(
    printed: str, scale: Scale, value: Decimal | int, decimals: int
) -> None:
    """The precision follows from the scale and the printed decimals."""
    assert normalise(printed, scale, "EUR") == Amount(
        value=Decimal(value), decimals=decimals, currency="EUR"
    )


@pytest.mark.parametrize("printed", ["", "n/a", "1.250,4", "12,34", "(4.5", "19.5 4.5", "4.5%"])
def test_anything_that_is_not_an_english_number_is_refused(printed: str) -> None:
    """A wrong guess would be worse than no value."""
    with pytest.raises(NormaliserError, match="English notation"):
        normalise(printed, "units", "EUR")


def test_a_number_that_fits_two_notations_is_refused() -> None:
    """It is 1,250 in a Dutch report and 1.25 in an English one."""
    with pytest.raises(NormaliserError, match="could be in English or in European"):
        normalise("1.250", "thousands", "EUR")


def test_the_currency_must_be_a_code() -> None:
    """Case does not matter, but words are refused."""
    assert normalise("1", "units", "eur").currency == "EUR"
    with pytest.raises(NormaliserError, match="not a currency code"):
        normalise("1", "units", "euros")
