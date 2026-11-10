from decimal import Decimal

from app.modules.tools.internal.recalculate_invoice_total import money


def _ref(line: dict) -> str:
    return str(line.get("productId") or " ".join(str(line.get("productName", "")).lower().split()))


def compare_invoice_to_po(
    invoice: dict[str, object],
    purchase_order: dict[str, object],
    price_tolerance_percent: int | float = 0,
) -> dict[str, object]:
    invoice_lines = {_ref(x): x for x in invoice["lines"]}
    po_lines = {_ref(x): x for x in purchase_order["lines"]}
    differences = []
    tolerance = Decimal(str(price_tolerance_percent))
    for ref in invoice_lines.keys() | po_lines.keys():
        left, right = invoice_lines.get(ref), po_lines.get(ref)
        if left is None or right is None:
            differences.append(
                {"type": "missing_line" if left is None else "extra_line", "lineRef": ref}
            )
            continue
        for field, kind in (
            ("productName", "product_name"),
            ("quantity", "quantity"),
            ("unitPrice", "unit_price"),
        ):
            a, b = left.get(field), right.get(field)
            if kind == "product_name":
                if str(a).strip().lower() != str(b).strip().lower():
                    differences.append(
                        {"type": kind, "lineRef": ref, "invoiceValue": a, "poValue": b}
                    )
                continue
            x, y = (
                (Decimal(str(a)), Decimal(str(b))) if kind == "quantity" else (money(a), money(b))
            )
            if x == y:
                continue
            delta = x - y
            percent = abs(delta / y * 100) if y else Decimal("100")
            within = kind == "unit_price" and percent <= tolerance
            differences.append(
                {
                    "type": kind,
                    "lineRef": ref,
                    "invoiceValue": float(x),
                    "poValue": float(y),
                    "delta": float(delta),
                    "deltaPercent": float(percent.quantize(Decimal("0.01"))),
                    "withinTolerance": within,
                }
            )
        if "lineTotal" in left:
            expected = money(Decimal(str(right.get("quantity"))) * money(right.get("unitPrice")))
            stored = money(left["lineTotal"])
            if expected != stored:
                differences.append(
                    {
                        "type": "line_total",
                        "lineRef": ref,
                        "invoiceValue": float(stored),
                        "poValue": float(expected),
                        "delta": float(stored - expected),
                        "withinTolerance": False,
                    }
                )
    return {
        "matches": not any(not x.get("withinTolerance", False) for x in differences),
        "differences": differences,
    }
