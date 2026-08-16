from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, Signal

from services.ai_base_service import get_active_gemini_model, get_gemini_model_candidates
from utils.db_path_resolver import get_db_connection, get_resource_path

try:
    from google import genai
except Exception:  # pragma: no cover - optional dependency
    genai = None


class MarketAdvisorWorker(QObject):
    """Background worker that asks Gemini for a quick market analysis."""

    finished = Signal(str)
    error = Signal(str)

    def __init__(self, category: str = "All"):
        super().__init__()
        self.category = category or "All"

    def _load_api_key(self) -> str:
        config_path = Path(__file__).resolve().parent.parent / "config.json"
        if config_path.exists():
            try:
                with config_path.open("r", encoding="utf-8") as fh:
                    data = json.load(fh) or {}
                    value = data.get("gemini_api_key")
                    if value:
                        return str(value).strip()
            except (OSError, json.JSONDecodeError):
                return ""
        return ""

    def _fetch_product_snapshot(self) -> dict[str, Any]:
        db_path = get_resource_path("super_pos.db")
        conn = sqlite3.connect(str(db_path))
        conn.row_factory = sqlite3.Row
        try:
            month_label = datetime.now().strftime("%B %Y")
            today = datetime.now().strftime("%Y-%m-%d")

            columns = {row["name"] for row in conn.execute("PRAGMA table_info(products)").fetchall()}
            name_col = "name" if "name" in columns else "product_name"
            stock_col = "stock_qty" if "stock_qty" in columns else "stock" if "stock" in columns else None
            alert_col = "min_stock_alert" if "min_stock_alert" in columns else "minimum_alert_level" if "minimum_alert_level" in columns else None
            category_col = "category" if "category" in columns else None
            brand_col = "brand" if "brand" in columns else None

            low_stock_rows = []
            if stock_col and alert_col:
                query = f"SELECT {name_col} AS name, {stock_col} AS stock, {alert_col} AS alert_level, {category_col} AS category, {brand_col} AS brand FROM products WHERE {stock_col} <= {alert_col} ORDER BY stock ASC LIMIT 10"
                if category_col is None:
                    query = f"SELECT {name_col} AS name, {stock_col} AS stock, {alert_col} AS alert_level FROM products WHERE {stock_col} <= {alert_col} ORDER BY stock ASC LIMIT 10"
                for row in conn.execute(query).fetchall():
                    low_stock_rows.append({
                        "name": row["name"] or "Unknown item",
                        "stock": float(row["stock"] or 0),
                        "alert_level": float(row["alert_level"] or 0),
                        "category": row["category"] if category_col and row["category"] else "General",
                        "brand": row["brand"] if brand_col and row["brand"] else "",
                    })

            summary = {
                "current_date": today,
                "current_month": month_label,
                "shop_category": self.category,
                "low_stock_items": low_stock_rows,
                "top_10_low_stock": low_stock_rows[:10],
            }
            return summary
        finally:
            conn.close()

    def _save_active_model(self, model_name: str) -> None:
        try:
            conn = get_db_connection()
            from services.ai_base_service import attach_db_settings
            conn = attach_db_settings(conn)
            conn.set_setting("gemini_active_model", model_name)
            conn.close()
        except Exception:
            pass

    def run(self):
        try:
            api_key = self._load_api_key()
            if not api_key:
                raise RuntimeError("Gemini API key is missing. Add gemini_api_key in config.json.")
            if genai is None:
                raise RuntimeError("google-genai is not installed in this environment.")

            payload = self._fetch_product_snapshot()
            prompt = (
                "Act as an expert retail business analyst for stationery and sports shops in Pakistan.\n"
                f"Current Date/Season: {payload['current_date']} ({payload['current_month']}). Shop Category: {payload['shop_category']}.\n"
                "Analyze current seasonal trends, upcoming school/board exam cycles, sports tournaments, and market demand in Punjab, Pakistan.\n"
                "Provide structured actionable business recommendations:\n"
                "1. Top 5 trending items the shopkeeper MUST stock right now.\n"
                "2. Items currently seeing declining demand.\n"
                "3. Practical tips to maximize profit this month.\n"
                "Format response in clean bullet points in clear Roman Urdu / English.\n\n"
                "Quick inventory context (JSON):\n"
                + json.dumps(payload, ensure_ascii=False, indent=2)
            )

            client = genai.Client(api_key=api_key)
            last_error = None
            for model_name in get_gemini_model_candidates():
                try:
                    response = client.models.generate_content(model=model_name, contents=prompt)
                    content = getattr(response, "text", str(response))
                    self._save_active_model(model_name)
                    self.finished.emit(content)
                    return
                except Exception as exc:  # pragma: no cover - runtime model compatibility can vary
                    last_error = exc
            raise RuntimeError(str(last_error) if last_error else "No compatible Gemini model was available.")
        except Exception as exc:
            self.error.emit(f"AI market analysis failed: {exc}")
