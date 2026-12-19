"""Product labels."""


def label(sku: str, name: str) -> str:
    """Shelf label for a product."""
    return f"{sku}: {name}"
