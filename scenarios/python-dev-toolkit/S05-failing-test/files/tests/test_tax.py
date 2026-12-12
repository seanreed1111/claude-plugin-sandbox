from decimal import Decimal

from sandbox_app.tax import apply_tax


def test_apply_tax_adds_the_rate_once() -> None:
    assert apply_tax(Decimal("10.00"), 8) == Decimal("10.80")
