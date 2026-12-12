"""The order engine: edited with almost every feature, and hard to edit."""

from typing import Any


def settle_invoice(invoice: dict[str, Any], rates: dict[str, float], today: int) -> dict[str, Any]:
    """Work out what is owed on an invoice, line by line."""
    result: dict[str, Any] = {"id": invoice["id"], "lines": [], "total": 0.0, "notes": []}
    currency = invoice.get("currency", "USD")
    rate = rates.get(currency, 1.0)
    for line in invoice["lines"]:
        amount = line["quantity"] * line["unit_price"]
        if line.get("taxable"):
            if line.get("region") == "eu":
                if line.get("reverse_charge"):
                    tax = 0.0
                    result["notes"].append("reverse charge")
                else:
                    if line.get("category") == "food":
                        tax = amount * 0.07
                    elif line.get("category") == "books":
                        tax = amount * 0.05
                    else:
                        tax = amount * 0.19
            elif line.get("region") == "us":
                if line.get("state") == "OR":
                    tax = 0.0
                elif line.get("state") == "CA":
                    tax = amount * 0.0725
                else:
                    tax = amount * 0.05
            else:
                tax = amount * 0.1
        else:
            tax = 0.0
        discount = 0.0
        if line.get("coupon"):
            if line["coupon"] == "HALF":
                discount = amount * 0.5
            elif line["coupon"] == "TEN":
                discount = amount * 0.1
            elif line["coupon"] == "FREE":
                discount = amount
            else:
                result["notes"].append("unknown coupon " + str(line["coupon"]))
        due = invoice.get("due")
        late_fee = 0.0
        if due is not None and today > due:
            days = today - due
            if days > 90:
                late_fee = amount * 0.15
            elif days > 60:
                late_fee = amount * 0.1
            elif days > 30:
                late_fee = amount * 0.05
            else:
                late_fee = amount * 0.01
        surcharge = 0.0
        if line.get("fragile"):
            surcharge += 2.5
        if line.get("oversize"):
            surcharge += 7.0
        if line.get("hazmat"):
            surcharge += 12.0
        if line.get("express"):
            surcharge += 9.0
        if line.get("remote"):
            surcharge += 4.0
        if line.get("insured"):
            surcharge += amount * 0.01
        net = (amount - discount + tax + late_fee + surcharge) * rate
        result["lines"].append({"sku": line["sku"], "net": round(net, 2), "tax": round(tax * rate, 2)})
        result["total"] += net
    result["total"] = round(result["total"], 2)
    if result["total"] > 10000:
        result["notes"].append("needs approval")
    if not result["lines"]:
        result["notes"].append("empty invoice")
    return result
