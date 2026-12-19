"""One smell: deep nesting."""

from collections.abc import Iterable, Mapping
from typing import Any


def first_late_line(orders: Iterable[Mapping[str, Any]]) -> Mapping[str, Any] | None:
    """The first late line of the first open order that has one."""
    for order in orders:
        if order["open"]:
            for line in order["lines"]:
                if line["late"]:
                    return line
    return None
