"""Order totals."""


def order_total(prices: list[int], tax_percent: int) -> int:
    """Sum of the prices plus tax."""
    subtotal = sum(prices)
    return subtotal + subtotal * tax_percent // 100
