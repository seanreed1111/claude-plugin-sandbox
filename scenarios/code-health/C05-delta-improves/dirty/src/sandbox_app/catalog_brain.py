"""The same invoice settlement, split into small functions."""

from typing import Any

EU_RATES = {"food": 0.07, "books": 0.05}
US_STATE_RATES = {"OR": 0.0, "CA": 0.0725}
COUPON_SHARE = {"HALF": 0.5, "TEN": 0.1, "FREE": 1.0}
SURCHARGES = {"fragile": 2.5, "oversize": 7.0, "hazmat": 12.0, "express": 9.0, "remote": 4.0}
LATE_FEES = ((90, 0.15), (60, 0.1), (30, 0.05), (0, 0.01))


def tax_for(line: dict[str, Any], amount: float) -> float:
    """Tax on one line."""
    if not line.get("taxable"):
        return 0.0
    region = line.get("region")
    if region == "eu":
        return 0.0 if line.get("reverse_charge") else amount * EU_RATES.get(line.get("category"), 0.19)
    if region == "us":
        return amount * US_STATE_RATES.get(line.get("state"), 0.05)
    return amount * 0.1


def discount_for(line: dict[str, Any], amount: float) -> float:
    """Coupon discount on one line."""
    return amount * COUPON_SHARE.get(line.get("coupon"), 0.0)


def late_fee_for(due: int | None, today: int, amount: float) -> float:
    """Fee for paying after the due date."""
    if due is None or today <= due:
        return 0.0
    days = today - due
    return amount * next(rate for limit, rate in LATE_FEES if days > limit)


def surcharge_for(line: dict[str, Any], amount: float) -> float:
    """Handling surcharges on one line."""
    total = sum(fee for key, fee in SURCHARGES.items() if line.get(key))
    return total + (amount * 0.01 if line.get("insured") else 0.0)


def settle_invoice(invoice: dict[str, Any], rates: dict[str, float], today: int) -> dict[str, Any]:
    """Work out what is owed on an invoice, line by line."""
    rate = rates.get(invoice.get("currency", "USD"), 1.0)
    lines = []
    for line in invoice["lines"]:
        amount = line["quantity"] * line["unit_price"]
        tax = tax_for(line, amount)
        fee = late_fee_for(invoice.get("due"), today, amount)
        net = (amount - discount_for(line, amount) + tax + fee + surcharge_for(line, amount)) * rate
        lines.append({"sku": line["sku"], "net": round(net, 2), "tax": round(tax * rate, 2)})
    total = round(sum(item["net"] for item in lines), 2)
    notes = ["needs approval"] if total > 10000 else []
    return {"id": invoice["id"], "lines": lines, "total": total, "notes": notes or (["empty invoice"] if not lines else [])}
