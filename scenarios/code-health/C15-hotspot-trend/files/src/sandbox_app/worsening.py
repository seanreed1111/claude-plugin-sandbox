"""Starts small and clean; grows a brain method later."""


def settle_invoice(invoice: dict[str, int], today: int) -> int:
    """Amount due."""
    return invoice["total"] if today >= invoice["due"] else 0
