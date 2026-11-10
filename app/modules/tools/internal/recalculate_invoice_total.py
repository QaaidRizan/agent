from decimal import ROUND_HALF_UP, Decimal


def money(value: object) -> Decimal:
    return Decimal(str(value or 0)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def recalculate_invoice_total(invoice: dict[str, object]) -> dict[str, object]:
    lines = invoice["lines"]
    if not isinstance(lines, list):
        raise ValueError("lines must be an array")
    subtotal = Decimal("0.00")
    errors = []
    for line in lines:
        expected = money(Decimal(str(line["quantity"])) * money(line["unitPrice"]))
        stored = money(line.get("lineTotal", expected))
        subtotal += expected
        if expected != stored:
            errors.append(
                {
                    "lineRef": line.get("productId") or line.get("productName"),
                    "expected": float(expected),
                    "stored": float(stored),
                }
            )
    calculated = money(subtotal + money(invoice.get("tax")) - money(invoice.get("discount")))
    stored_total = money(invoice["total"])
    return {
        "calculatedSubtotal": float(subtotal),
        "calculatedTotal": float(calculated),
        "storedTotal": float(stored_total),
        "difference": float(stored_total - calculated),
        "lineErrors": errors,
    }
