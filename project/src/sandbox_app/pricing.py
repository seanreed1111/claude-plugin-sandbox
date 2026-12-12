"""Order pricing for the sandbox app."""

from decimal import Decimal


def line_total(unit_price: Decimal, quantity: int) -> Decimal:
    """Price of one order line."""
    if quantity < 0:
        raise ValueError("quantity must not be negative")
    return unit_price * quantity


def apply_discount(amount: Decimal, percent: int) -> Decimal:
    """Amount after a whole-number percentage discount, rounded to cents."""
    if not 0 <= percent <= 100:
        raise ValueError("percent must be between 0 and 100")
    return (amount * (100 - percent) / 100).quantize(Decimal("0.01"))
