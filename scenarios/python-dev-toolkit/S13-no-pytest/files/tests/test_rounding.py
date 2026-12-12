from decimal import Decimal

from sandbox_app.rounding import to_cents


def test_to_cents_rounds_halves_up() -> None:
    assert to_cents(Decimal("1.005")) == Decimal("1.01")
