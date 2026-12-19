"""A new module that arrives with a smell."""


def build_label(sku: str, name: str, size: str, color: str, material: str, language: str) -> str:
    """Shelf label for a product."""
    return f"{sku}: {name} ({size}, {color}, {material}, {language})"
