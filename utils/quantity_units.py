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
