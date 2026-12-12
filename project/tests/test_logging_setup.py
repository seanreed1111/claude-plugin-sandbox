import json

import pytest
import structlog

from sandbox_app.logging_setup import configure_logging


@pytest.fixture(autouse=True)
def reset_structlog() -> None:
    structlog.reset_defaults()


def test_json_lines_carry_level_timestamp_and_bound_context(
    capsys: pytest.CaptureFixture[str],
) -> None:
    configure_logging(json=True)
    structlog.contextvars.bind_contextvars(order_id="o-1")
    try:
        structlog.get_logger().info("order_priced", total="7.50")
    finally:
        structlog.contextvars.clear_contextvars()
    line = json.loads(capsys.readouterr().err)
    assert line["event"] == "order_priced"
    assert line["level"] == "info"
    assert line["order_id"] == "o-1"
    assert "timestamp" in line


def test_level_filter_drops_debug(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging(json=True)
    structlog.get_logger().debug("noise")
    assert capsys.readouterr().err == ""
