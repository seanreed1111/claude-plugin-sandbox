"""Product labels."""


def label(sku: str, name: str, size: str, color: str, material: str, language: str) -> str:
    """Shelf label for a product."""
    return f"{sku}: {name} ({size}, {color}, {material}, {language})"
