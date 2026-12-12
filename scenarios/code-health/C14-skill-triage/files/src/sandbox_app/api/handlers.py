"""HTTP-facing handlers: thin, healthy, and edited whenever the engine is."""

from typing import Any

from sandbox_app.core.engine import settle_invoice


def settle_handler(payload: dict[str, Any]) -> dict[str, Any]:
    """Settle the invoice in the request body."""
    return settle_invoice(payload["invoice"], payload.get("rates", {}), payload.get("today", 0))
