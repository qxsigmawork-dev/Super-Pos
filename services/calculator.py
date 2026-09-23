"""Centralized cart and invoice calculation engine."""
from __future__ import annotations

from typing import Any


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _discount_percent(item: dict[str, Any]) -> float:
    for key in ("discount_percent", "disc_pct", "discount_pct"):
        if key in item and item.get(key) not in (None, ""):
            return max(0.0, _as_float(item.get(key)))
    return 0.0


def calculate_cart_payload(
    items_raw: list[dict[str, Any]],
    bill_discount: float = 0.0,
    is_wholesale: bool = False,
) -> dict[str, Any]:
    """Normalize cart rows and calculate all invoice totals in one place."""
    processed_items: list[dict[str, Any]] = []
    gross_total = 0.0
    subtotal = 0.0

    for raw_item in items_raw or []:
        item = dict(raw_item or {})
        quantity = max(0.0, _as_float(item.get("quantity", item.get("qty", 0.0))))
        base_price = _as_float(item.get("unit_price", item.get("price", 0.0)))
        has_discount = any(
            key in item and item.get(key) not in (None, "")
            for key in ("discount_percent", "disc_pct", "discount_pct")
        )
        disc_pct = _discount_percent(item) if has_discount else 0.0

        unit_price = base_price

        line_gross = quantity * unit_price
        line_total = round(line_gross * (1.0 - (disc_pct / 100.0)), 2)
        processed_item = dict(item)
        processed_item.update({
            "quantity": quantity,
            "qty": quantity,
            "unit_price": unit_price,
            "price": unit_price,
            "discount_percent": disc_pct,
            "total": line_total,
        })
        processed_items.append(processed_item)
        gross_total += line_gross
        subtotal += line_total

    gross_total = round(gross_total, 2)
    subtotal = round(subtotal, 2)
    bill_discount = max(0.0, _as_float(bill_discount))
    net_payable = max(0.0, round(subtotal - bill_discount, 2))
    total_discount_given = round(gross_total - net_payable, 2)

    return {
        "items": processed_items,
        "gross_total": gross_total,
        "subtotal": subtotal,
        "bill_discount": bill_discount,
        "net_payable": net_payable,
        "total_discount_given": total_discount_given,
        "item_count": len(processed_items),
        "total_quantity": sum(item["quantity"] for item in processed_items),
    }
