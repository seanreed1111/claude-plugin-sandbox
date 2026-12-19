"""One smell: a large assertion block in one test."""

from sandbox_app.catalog_clean import clamp, is_even


def test_helpers_in_one_long_block() -> None:
    assert clamp(5, 0, 10) == 5
    assert clamp(-1, 0, 10) == 0
    assert clamp(11, 0, 10) == 10
    assert clamp(0, 0, 10) == 0
    assert clamp(10, 0, 10) == 10
    assert is_even(0)
    assert is_even(2)
    assert not is_even(3)
    assert not is_even(-1)
