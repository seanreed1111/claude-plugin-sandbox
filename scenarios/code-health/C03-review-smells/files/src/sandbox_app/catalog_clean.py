"""Small helpers with no smells: this file should score 10."""


def clamp(value: int, low: int, high: int) -> int:
    """Keep value between low and high."""
    return max(low, min(value, high))


def is_even(number: int) -> bool:
    """True for even numbers."""
    return number % 2 == 0
