from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, Signal

from services.ai_base_service import get_active_gemini_model, get_gemini_model_candidates
from utils.db_path_resolver import get_db_connection, get_resource_path
from db_helper import DB_PATH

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
        conn = sqlite3.connect(DB_PATH)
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
                "Aap ek expert retail business analyst hain aur Pakistan ke stationery aur sports dukaandaaron ke liye kaam karte hain.\n"
                f"Current Date/Season: {payload['current_date']} ({payload['current_month']}). Shop Category: {payload['shop_category']}.\n"
                "Apni jawab ko sirf clean, natural Roman Urdu mein likhein. Urdu ko English alphabets mein likhna hai, jaise 'Aapki dukan', 'Yeh items jald order karein', 'Khata ka jaiza'.\n"
                "Bilkul bhi pure English answer na dein. Arabic script ya Urdu Nastaliq script mein koi bhi jawab na likhein.\n"
                "Aapka jawab professional, encouraging, aur retail shopkeeper ke liye concise hona chahiye.\n"
                "Response ko ye headings ke sath organize karein:\n"
                "- 📊 Karobar aur Khata ka Jaiza (Sales & Ledger Review)\n"
                "- ⚠️ Kam Stock ki Nishandahi (Low Stock Alerts)\n"
                "- 💡 Karobari Mashware aur Munafa barhane ke Tareeqe (Actionable Tips)\n"
                "Har heading ke under bullet points ho.\n"
                "Review ke liye local market trends, school/board exam season, sports events, and demand in Punjab, Pakistan ko consider karein.\n"
                "Fast but practical recommendations den. Focus on what the shopkeeper should do immediately to improve sales, reduce dead stock, protect cash flow, and increase profit.\n"
                "Agar low stock items ki information ho to unko prioritize karen.\n\n"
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
