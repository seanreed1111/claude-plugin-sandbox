"""Order status labels."""


def status_label(code: int) -> str:
    """Human label for a status code."""
    labels = {0: "new", 1: "paid", 2: "shipped"}
    return labels.get(code, "unknown")
