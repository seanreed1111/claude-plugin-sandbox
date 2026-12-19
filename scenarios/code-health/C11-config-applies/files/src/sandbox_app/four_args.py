"""Four parameters: fine by default (limit 5), a smell once the repo sets arguments = 3."""


def pack(name: str, size: int, color: str, label: str) -> dict[str, object]:
    """Bundle four loose values."""
    return {"name": name, "size": size, "color": color, "label": label}
