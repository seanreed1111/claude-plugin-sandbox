from decimal import Decimal

import pytest

from sandbox_app.pricing import apply_discount, line_total


def test_line_total_multiplies_price_by_quantity() -> None:
    assert line_total(Decimal("2.50"), 3) == Decimal("7.50")


def test_line_total_of_zero_quantity_is_zero() -> None:
    assert line_total(Decimal("9.99"), 0) == Decimal(0)


def test_line_total_rejects_negative_quantity() -> None:
    with pytest.raises(ValueError, match="negative"):
        line_total(Decimal("1.00"), -1)


def test_apply_discount_rounds_to_cents() -> None:
    assert apply_discount(Decimal("10.00"), 33) == Decimal("6.70")
