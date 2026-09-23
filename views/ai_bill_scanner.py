from __future__ import annotations

import json
import os
import random
import re
import sqlite3
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication, QDialog, QFileDialog, QFormLayout, QHBoxLayout, QLabel,
    QLineEdit, QMessageBox, QPushButton, QTextEdit, QVBoxLayout, QInputDialog,
)

from services.ai_base_service import get_active_gemini_model, get_gemini_model_candidates

try:
    from google import genai
except Exception:  # pragma: no cover - dependency may be absent on first import
    genai = None


class AIBillScannerDialog(QDialog):
    """Scan a purchase bill with Gemini and save the results back into the inventory table."""

    def __init__(self, db=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("AI Bill Scanner")
        self.resize(760, 560)
        self.db = db if isinstance(db, sqlite3.Connection) else sqlite3.connect(str(db)) if db else None
        self.image_path = ""
        self._ensure_schema()

        self.layout = QVBoxLayout(self)
        self.layout.setContentsMargins(16, 16, 16, 16)

        self.bill_text = QTextEdit()
        self.bill_text.setPlaceholderText("Paste the bill text here or scan a photo to extract product details.")

        btn_row = QHBoxLayout()
        self.select_image_btn = QPushButton("Open Bill Image")
        self.select_image_btn.clicked.connect(self._select_image)
        self.scan_btn = QPushButton("Scan with Gemini")
        self.scan_btn.clicked.connect(self._scan_bill)
        self.save_btn = QPushButton("Save to Inventory")
        self.save_btn.clicked.connect(self._save_to_database)
        btn_row.addWidget(self.select_image_btn)
        btn_row.addWidget(self.scan_btn)
        btn_row.addWidget(self.save_btn)

        self.image_label = QLabel("No image selected")
        self.image_label.setStyleSheet("color: #475569; font-size: 12px;")

        self.layout.addWidget(QLabel("Bill Content / OCR Input"))
        self.layout.addWidget(self.bill_text)
        self.layout.addLayout(btn_row)
        self.layout.addWidget(self.image_label)

    def _ensure_schema(self):
        if self.db is None:
            return
        self.db.execute("""
            CREATE TABLE IF NOT EXISTS products (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL DEFAULT '',
                barcode TEXT,
                stock_qty REAL NOT NULL DEFAULT 0,
                cost_price REAL NOT NULL DEFAULT 0,
                selling_price REAL NOT NULL DEFAULT 0,
                stock REAL NOT NULL DEFAULT 0,
                buy_price REAL NOT NULL DEFAULT 0,
                retail_price REAL NOT NULL DEFAULT 0,
                wholesale_price REAL NOT NULL DEFAULT 0,
                minimum_alert_level REAL NOT NULL DEFAULT 5,
                brand TEXT DEFAULT '',
                supplier_name TEXT DEFAULT '',
                supplier_phone TEXT DEFAULT '',
                min_stock_alert REAL NOT NULL DEFAULT 5
            )
        """)
        columns = {row["name"] for row in self.db.execute("PRAGMA table_info(products)").fetchall()}
        for column, definition in {
            "name": "TEXT NOT NULL DEFAULT ''",
            "barcode": "TEXT",
            "stock_qty": "REAL NOT NULL DEFAULT 0",
            "cost_price": "REAL NOT NULL DEFAULT 0",
            "selling_price": "REAL NOT NULL DEFAULT 0",
            "stock": "REAL NOT NULL DEFAULT 0",
            "buy_price": "REAL NOT NULL DEFAULT 0",
            "retail_price": "REAL NOT NULL DEFAULT 0",
            "wholesale_price": "REAL NOT NULL DEFAULT 0",
            "minimum_alert_level": "REAL NOT NULL DEFAULT 5",
            "brand": "TEXT DEFAULT ''",
            "supplier_name": "TEXT DEFAULT ''",
            "supplier_phone": "TEXT DEFAULT ''",
            "min_stock_alert": "REAL NOT NULL DEFAULT 5",
        }.items():
            if column not in columns:
                self.db.execute(f"ALTER TABLE products ADD COLUMN {column} {definition}")
        self.db.commit()

    @staticmethod
    def _load_config() -> dict:
        config = {}
        config_path = Path(__file__).resolve().parent.parent / "config.json"
        if config_path.exists():
            try:
                with open(config_path, "r", encoding="utf-8") as fh:
                    config = json.load(fh) or {}
            except (OSError, json.JSONDecodeError):
                config = {}
        return config

    @staticmethod
    def _save_config(config: dict):
        config_path = Path(__file__).resolve().parent.parent / "config.json"
        with open(config_path, "w", encoding="utf-8") as fh:
            json.dump(config, fh, indent=4)

    def _get_gemini_key(self) -> str:
        if self.db is not None and hasattr(self.db, "get_setting"):
            key = self.db.get_setting("gemini_api_key")
            if key:
                return str(key)
        config = self._load_config()
        if config.get("gemini_api_key"):
            return str(config["gemini_api_key"])
        return ""

    def _prompt_for_api_key(self) -> str:
        key, ok = QInputDialog.getText(self, "Gemini API Key Required", "Enter your free Gemini API key:", QLineEdit.Password)
        if not ok or not key.strip():
            return ""
        key = key.strip()
        config = self._load_config()
        config["gemini_api_key"] = key
        self._save_config(config)
        if self.db is not None and hasattr(self.db, "save_setting"):
            self.db.save_setting("gemini_api_key", key)
        return key

    def _select_image(self):
        file_path, _ = QFileDialog.getOpenFileName(self, "Open bill image", "", "Images (*.png *.jpg *.jpeg *.bmp *.webp)")
        if not file_path:
            return
        self.image_path = file_path
        self.image_label.setText(f"Selected image: {Path(file_path).name}")

    def _scan_bill(self):
        api_key = self._get_gemini_key()
        if not api_key:
            api_key = self._prompt_for_api_key()
        if not api_key:
            QMessageBox.warning(self, "API Key Missing", "Gemini API key is required to scan bills.")
            return

        if genai is None:
            QMessageBox.critical(self, "Gemini Not Available", "The google-genai package is not installed in this environment.")
            return

        text = self.bill_text.toPlainText().strip()
        if not text and not self.image_path:
            QMessageBox.warning(self, "No Bill Data", "Paste bill text or select a bill image first.")
            return

        try:
            # === STEP 1: Validate and load image if provided ===
            bill_image = None
            if self.image_path:
                image_path_obj = Path(self.image_path)
                if not image_path_obj.exists():
                    QMessageBox.critical(self, "Image Not Found", f"The selected image file does not exist:\n{self.image_path}")
                    return
                try:
                    from PIL import Image
                    bill_image = Image.open(self.image_path)
                except Exception as exc:
                    QMessageBox.critical(self, "Image Load Failed", f"Could not load the image file:\n{exc}")
                    return

            client = genai.Client(api_key=api_key)
            prompt = """
            Extract purchase items from this bill and return JSON only.
            Format: [{"name": "Product Name", "barcode": "", "qty": 2, "cost_price": 120.00, "selling_price": 140.00}]
            Rules:
            - If a barcode is not visible, use empty string or generate a short SKU in the barcode field.
            - Use qty as a positive integer.
            - Return only valid JSON, no markdown fences.
            - If the bill contains totals only, infer product names and quantities conservatively.
            Bill:
            """ + text
            last_error = None
            for model_name in get_gemini_model_candidates():
                try:
                    # === STEP 2: Build request payload with validated image (if any) ===
                    if bill_image is not None:
                        contents = [prompt, bill_image]
                    else:
                        contents = prompt
                    response = client.models.generate_content(model=model_name, contents=contents)
                    # === STEP 3: Parse strict JSON output ===
                    parsed = self._parse_json_response(getattr(response, "text", str(response)))
                    if not parsed:
                        raise ValueError("No valid JSON data found in Gemini response.")
                    self.bill_text.setPlainText(json.dumps(parsed, indent=2, ensure_ascii=False))
                    if hasattr(self.db, "set_setting"):
                        self.db.set_setting("gemini_active_model", model_name)
                    QMessageBox.information(self, "Scan Complete", "Bill scanned successfully. Review and save to inventory.")
                    return
                except Exception as exc:
                    last_error = exc
            raise RuntimeError(str(last_error) if last_error else "No compatible Gemini model was available for bill scanning.")
        except Exception as exc:  # pragma: no cover - runtime environment dependent
            QMessageBox.critical(self, "Scan Failed", f"Could not parse the bill: {exc}")

    @staticmethod
    def _parse_json_response(response_text: str):
        """Parse JSON from Gemini response, stripping markdown codeblocks if present."""
        text = response_text.strip()
        
        # Remove markdown codeblock fences (``` or ```json)
        if text.startswith("```"):
            # Match opening fence with optional language (json, etc.)
            text = re.sub(r"^```(?:json)?\s*\n?", "", text)
            # Match closing fence
            text = re.sub(r"\n?```\s*$", "", text)
            text = text.strip()
        
        # Extract JSON array if it's embedded in other text
        match = re.search(r"\[[\s\S]*\]", text)
        if match:
            text = match.group(0)
        
        try:
            data = json.loads(text)
            if isinstance(data, list):
                return data
            return []
        except json.JSONDecodeError as exc:
            return []

    @staticmethod
    def _generate_sku() -> str:
        return f"SKU-{random.randint(100000, 999999)}"

    def _save_to_database(self):
        if self.db is None:
            QMessageBox.warning(self, "No Database", "No database connection available.")
            return

        try:
            payload = json.loads(self.bill_text.toPlainText().strip()) if self.bill_text.toPlainText().strip().startswith("[") else []
        except Exception:
            payload = []

        if not payload:
            QMessageBox.warning(self, "No Items", "No bill items were available to save.")
            return

        columns = {row["name"] for row in self.db.execute("PRAGMA table_info(products)").fetchall()}
        for item in payload:
            name = str(item.get("name") or "").strip()
            if not name:
                continue
            qty = float(item.get("qty") or 0)
            if qty <= 0:
                continue
            scanned_cost = float(item.get("cost_price") or item.get("cost") or 0.0)
            selling_price = float(item.get("selling_price") or item.get("price") or scanned_cost or 0.0)
            barcode = str(item.get("barcode") or "").strip()
            if not barcode:
                barcode = self._generate_sku()

            existing = self.db.execute(
                "SELECT * FROM products WHERE barcode = ? OR name = ? LIMIT 1",
                (barcode, name),
            ).fetchone()

            if existing is not None:
                existing_stock = float(existing["stock_qty"] if "stock_qty" in existing.keys() else existing["stock"] if "stock" in existing.keys() else 0)
                new_stock = existing_stock + qty
                self.db.execute(
                    "UPDATE products SET name = ?, barcode = ?, stock_qty = ?, cost_price = ?, selling_price = ? WHERE id = ?",
                    (name, barcode, new_stock, scanned_cost, selling_price, existing["id"]),
                )
                if "stock" in columns:
                    self.db.execute("UPDATE products SET stock = ? WHERE id = ?", (new_stock, existing["id"]))
            else:
                self.db.execute(
                    "INSERT INTO products(name, barcode, stock_qty, cost_price, selling_price, stock, minimum_alert_level, min_stock_alert) VALUES(?,?,?,?,?,?,?,?)",
                    (name, barcode, qty, scanned_cost, selling_price, qty, 5, 5),
                )

        self.db.commit()
        QMessageBox.information(self, "Inventory Updated", "AI-scanned bill items have been saved to the inventory database.")
        self.accept()


if __name__ == "__main__":
    app = QApplication([])
    dialog = AIBillScannerDialog()
    dialog.show()
    app.exec()
