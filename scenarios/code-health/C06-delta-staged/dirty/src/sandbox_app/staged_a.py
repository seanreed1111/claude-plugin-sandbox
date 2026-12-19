"""Order totals."""


def order_total(prices: list[int], tax_percent: int, express: bool = False, region: str = "us") -> int:
    """Sum of the prices plus tax and shipping."""
    subtotal = sum(prices)
    total = subtotal + subtotal * tax_percent // 100
    if express:
        if region == "us":
            if subtotal > 100:
                if tax_percent > 10:
                    total += 5
                else:
                    total += 8
    return total
