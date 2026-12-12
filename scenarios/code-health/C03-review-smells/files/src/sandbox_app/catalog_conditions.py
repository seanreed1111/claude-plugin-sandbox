"""One smell: a complex conditional."""


def can_ship(paid: bool, in_stock: bool, address_ok: bool, on_hold: bool) -> bool:
    """Whether an order may leave the warehouse."""
    if paid and in_stock and address_ok and not on_hold:
        return True
    return False
