import pytest
from pydantic import ValidationError

from sandbox_app.settings import Settings


def test_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "SANDBOX_APP_CURRENCY",
        "SANDBOX_APP_MAX_DISCOUNT_PERCENT",
        "SANDBOX_APP_LOG_JSON",
    ):
        monkeypatch.delenv(name, raising=False)
    settings = Settings()
    assert (settings.currency, settings.max_discount_percent, settings.log_json) == (
        "USD",
        50,
        False,
    )


def test_reads_prefixed_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SANDBOX_APP_MAX_DISCOUNT_PERCENT", "20")
    monkeypatch.setenv("SANDBOX_APP_LOG_JSON", "true")
    settings = Settings()
    assert settings.max_discount_percent == 20
    assert settings.log_json is True


def test_rejects_out_of_range_discount(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SANDBOX_APP_MAX_DISCOUNT_PERCENT", "150")
    with pytest.raises(ValidationError, match="max_discount_percent"):
        Settings()
