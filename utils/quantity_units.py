"""Shared stock and transaction quantity units."""

from __future__ import annotations

import math
from typing import Any


QUANTITY_UNITS = ("pcs", "meter", "gaz")
UNIT_LABELS = {
    "pcs": "Piece (pcs)",
    "meter": "Meter (meter)",
    "gaz": "Gaz (gaz)",
}


def normalize_unit(value: Any) -> str:
    unit = str(value or "pcs").strip().lower()
    aliases = {
        "piece": "pcs",
        "pieces": "pcs",
        "pc": "pcs",
        "pcs": "pcs",
        "m": "meter",
        "metre": "meter",
        "meters": "meter",
        "metres": "meter",
        "meter": "meter",
        "yd": "gaz",
        "yard": "gaz",
        "yards": "gaz",
        "gaz": "gaz",
    }
    return aliases.get(unit, "pcs")


def format_quantity_number(value: Any) -> str:
    try:
        quantity = float(value or 0)
    except (TypeError, ValueError):
        quantity = 0.0
    formatted = f"{quantity:.3f}".rstrip("0").rstrip(".")
    if not formatted or formatted == "-0":
        formatted = "0"
    return formatted


def format_quantity(value: Any, unit: Any = "pcs") -> str:
    return f"{format_quantity_number(value)} {normalize_unit(unit)}"


def _item_value(item: Any, key: str, default: Any = None) -> Any:
    if hasattr(item, "get"):
        return item.get(key, default)
    try:
        return item[key] if key in item.keys() else default
    except (AttributeError, IndexError, KeyError, TypeError):
        return default


def format_quantity_totals(items: Any) -> str:
    totals = {unit: 0.0 for unit in QUANTITY_UNITS}
    for item in items or []:
        try:
            quantity_value = _item_value(item, "quantity")
            if quantity_value in (None, ""):
                quantity_value = _item_value(item, "qty", 0)
            quantity = float(quantity_value or 0)
            unit = normalize_unit(_item_value(item, "unit"))
        except (TypeError, ValueError):
            continue
        if math.isfinite(quantity):
            totals[unit] += quantity

    return " | ".join(
        format_quantity(totals[unit], unit)
        for unit in QUANTITY_UNITS
        if totals[unit] > 0
    ) or "0 pcs"


def format_item_quantities(items: Any) -> str:
    details = []
    for item in items or []:
        name = _item_value(item, "item_name") or _item_value(item, "name") or "Item"
        quantity = _item_value(item, "quantity")
        if quantity in (None, ""):
            quantity = _item_value(item, "qty", 0)
        unit = _item_value(item, "unit")
        details.append(f"{str(name).strip() or 'Item'}: {format_quantity(quantity, unit)}")
    return "; ".join(details)


def is_valid_quantity(value: Any, unit: Any = "pcs") -> bool:
    try:
        quantity = float(value)
    except (TypeError, ValueError):
        return False
    if not math.isfinite(quantity) or quantity <= 0:
        return False
    if normalize_unit(unit) == "pcs":
        return quantity.is_integer()
    return abs(quantity * 1000 - round(quantity * 1000)) < 1e-8


def ensure_garment_unit_schema(connection) -> None:
    """Add unit metadata to existing products, sale lines, and return rows."""
    for table in ("products", "sale_items", "sale_returns"):
        columns = {
            row[1]
            for row in connection.execute(f"PRAGMA table_info({table})").fetchall()
        }
        if columns and "unit" not in columns:
            connection.execute(
                f"ALTER TABLE {table} ADD COLUMN unit TEXT NOT NULL DEFAULT 'pcs'"
            )
        if columns and "unit" in columns:
            connection.execute(
                f"UPDATE {table} SET unit = 'pcs' WHERE unit IS NULL OR TRIM(unit) = ''"
            )
    connection.commit()
