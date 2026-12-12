from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from hashlib import sha256
from typing import Any

from utils.quantity_units import normalize_unit


def ensure_invoice_snapshot_schema(conn: sqlite3.Connection) -> None:
    """Create the immutable invoice snapshot table if it does not exist."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS invoice_snapshots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sale_id INTEGER NOT NULL UNIQUE,
            snapshot_hash TEXT NOT NULL,
            snapshot_version INTEGER NOT NULL DEFAULT 1,
            snapshot_data TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_invoice_snapshots_sale_id ON invoice_snapshots(sale_id)"
    )


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        if value is None or value == "":
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _normalize_item_snapshot(item: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    raw = dict(item)
    quantity = _safe_float(raw.get("quantity", raw.get("qty", 1)))
    unit_price = _safe_float(raw.get("unit_price", raw.get("price", 0.0)))
    item_total = _safe_float(raw.get("total", quantity * unit_price))
    discount = _safe_float(raw.get("discount", 0.0))
    discount_percent = _safe_float(raw.get("discount_percent", raw.get("disc_pct", 0.0)))
    return {
        "id": raw.get("id"),
        "product_id": raw.get("product_id"),
        "barcode": raw.get("barcode"),
        "name": str(raw.get("item_name") or raw.get("name") or "Custom Item"),
        "quantity": float(quantity),
        "qty": float(quantity),
        "unit": normalize_unit(raw.get("unit")),
        "unit_price": float(unit_price),
        "price": float(unit_price),
        "discount": float(discount),
        "discount_percent": float(discount_percent),
        "total": float(item_total),
        "category": raw.get("category") or raw.get("item_category") or "",
        "cost_price": _safe_float(raw.get("cost_price", 0.0)),
    }


def build_invoice_snapshot_payload(
    conn: sqlite3.Connection,
    sale_id: int,
    *,
    shop_info: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a deterministic invoice payload that is frozen at the time of sale."""
    sale_row = conn.execute("SELECT * FROM sales WHERE id = ?", (sale_id,)).fetchone()
    if sale_row is None:
        raise ValueError(f"Sale {sale_id} not found.")

    item_rows = conn.execute(
        "SELECT * FROM sale_items WHERE sale_id = ? ORDER BY id",
        (sale_id,),
    ).fetchall()

    sale = dict(sale_row)
    items = [_normalize_item_snapshot(item) for item in item_rows]
    normalized_shop_info = shop_info or {}
    if not isinstance(normalized_shop_info, dict):
        normalized_shop_info = {}

    payload = {
        "sale_id": int(sale_id),
        "id": int(sale.get("id") or sale_id),
        "invoice_no": str(sale.get("invoice_no") or "N/A"),
        "customer_id": sale.get("customer_id"),
        "customer_name": str(sale.get("customer_name") or "Walk-in Customer"),
        "customer_phone": sale.get("customer_phone"),
        "is_khata": int(sale.get("is_khata") or 0),
        "billing_mode": str(sale.get("billing_mode") or sale.get("sale_type") or "Retail"),
        "gross_total": float(sale.get("gross_total") or sale.get("net_total") or 0.0),
        "cart_discount": float(sale.get("cart_discount") or sale.get("discount") or 0.0),
        "net_total": float(sale.get("net_total") or 0.0),
        "paid_amount": float(sale.get("paid_amount") or 0.0),
        "credit_amount": float(sale.get("credit_amount") or 0.0),
        "printed_format": str(sale.get("printed_format") or "A5"),
        "created_at": str(sale.get("created_at") or datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
        "items": items,
        "shop_info": normalized_shop_info,
        "snapshot_version": 1,
        "snapshot_created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }

    payload_json = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    payload["snapshot_hash"] = sha256(payload_json.encode("utf-8")).hexdigest()
    return payload


def create_invoice_snapshot(
    conn: sqlite3.Connection,
    sale_id: int,
    *,
    shop_info: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Persist and return an immutable snapshot for a sale."""
    ensure_invoice_snapshot_schema(conn)
    payload = build_invoice_snapshot_payload(conn, sale_id, shop_info=shop_info)
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    payload_json = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)

    existing = conn.execute(
        "SELECT id, snapshot_hash FROM invoice_snapshots WHERE sale_id = ?",
        (sale_id,),
    ).fetchone()
    if existing is None:
        conn.execute(
            """
            INSERT INTO invoice_snapshots(sale_id, snapshot_hash, snapshot_version, snapshot_data, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (sale_id, payload["snapshot_hash"], 1, payload_json, now, now),
        )
    else:
        conn.execute(
            """
            UPDATE invoice_snapshots
            SET snapshot_hash = ?, snapshot_version = ?, snapshot_data = ?, updated_at = ?
            WHERE sale_id = ?
            """,
            (payload["snapshot_hash"], 1, payload_json, now, sale_id),
        )
    return payload


def get_invoice_snapshot_for_reprint(
    conn: sqlite3.Connection,
    sale_id: int,
    *,
    shop_info: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Return the original immutable invoice snapshot, or create one on demand."""
    ensure_invoice_snapshot_schema(conn)
    row = conn.execute(
        "SELECT snapshot_data FROM invoice_snapshots WHERE sale_id = ?",
        (sale_id,),
    ).fetchone()
    if row is not None and row["snapshot_data"]:
        try:
            data = json.loads(row["snapshot_data"])
            if isinstance(data, dict):
                return data
        except (TypeError, ValueError):
            pass
    return create_invoice_snapshot(conn, sale_id, shop_info=shop_info)
