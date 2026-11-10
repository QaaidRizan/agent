from app.modules.tools.internal.compare_invoice_to_po import compare_invoice_to_po
from app.modules.tools.internal.recalculate_invoice_total import recalculate_invoice_total


def test_invoice_math_uses_decimal_and_flags_differences():
    invoice = {
        "lines": [
            {
                "productId": "P-1",
                "productName": "Widget",
                "quantity": 3,
                "unitPrice": 0.1,
                "lineTotal": 0.3,
            }
        ],
        "tax": 0.03,
        "discount": 0,
        "total": 0.34,
    }
    po = {
        "lines": [{"productId": "P-1", "productName": "Widget", "quantity": 3, "unitPrice": 0.09}]
    }
    total = recalculate_invoice_total(invoice)
    assert total["calculatedTotal"] == 0.33
    assert total["difference"] == 0.01
    comparison = compare_invoice_to_po(invoice, po, 2)
    assert not comparison["matches"]
    assert any(x["type"] == "unit_price" for x in comparison["differences"])
