"""Order pipeline, renamed once during its life."""


def create_order(
    customer: str,
    sku: str,
    quantity: int,
    unit_price: int,
    currency: str,
    region: str,
    coupon: str | None,
) -> dict[str, object]:
    """Build an order record from seven loose parameters."""
    return {
        "customer": customer,
        "sku": sku,
        "quantity": quantity,
        "total": unit_price * quantity,
        "currency": currency,
        "region": region,
        "coupon": coupon,
    }
