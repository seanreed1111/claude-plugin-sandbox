"""Edited often; its health never moves."""


def build_tag(major: int, minor: int) -> str:
    """Release tag."""
    return f"v{major}.{minor}"
