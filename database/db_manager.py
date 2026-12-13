from __future__ import annotations

import difflib
import re
import json
import sqlite3
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from services.calculator import calculate_cart_payload
from utils.quantity_units import is_valid_quantity, normalize_unit


def get_shop_metadata() -> dict[str, str]:
    """Read current shop branding fields from the System Settings config."""
    settings: dict[str, Any] = {}
    config_path = Path(__file__).resolve().parent.parent / "config.json"
    try:
        with config_path.open("r", encoding="utf-8") as config_file:
            loaded = json.load(config_file)
            if isinstance(loaded, dict):
                settings = loaded
    except (OSError, json.JSONDecodeError):
        pass

    shop_name = str(settings.get("shop_name") or "Business Name").strip()
    address = str(settings.get("address") or "").strip()
    phone = str(settings.get("phone_numbers") or "").strip()
    branch = str(settings.get("branch_name") or "").strip()
    return {
        "shop_name": shop_name,
        "business_name": shop_name,
        "brand_name": shop_name,
        "branch_location": branch,
        "shop_address": address,
        "address": address,
        "shop_phone": phone,
        "phone": phone,
        "contact": phone,
    }


def auto_patch_database(target: Any = None) -> None:
    """Standalone auto-patch function for engine, connection, or db_path to ensure is_khata and contact_person exist."""
    # If target is SQLAlchemy Engine or Connection with .begin() / .connect()
    if hasattr(target, "begin"):
        try:
            with target.begin() as conn:
                try:
                    conn.execute("ALTER TABLE customers ADD COLUMN is_khata BOOLEAN DEFAULT 0;")
                except Exception:
                    pass
                try:
                    conn.execute("ALTER TABLE suppliers ADD COLUMN contact_person VARCHAR(255);")
                except Exception:
                    pass
            return
        except Exception:
            pass

    # If target is sqlite3.Connection or DatabaseManager or path or None
    from db_helper import DB_PATH
    db_path = target if (isinstance(target, (str, Path)) and target) else DB_PATH
    try:
        if isinstance(target, sqlite3.Connection):
            conn = target
            should_close = False
        else:
            conn = sqlite3.connect(db_path)
            should_close = True

        try:
            conn.execute("ALTER TABLE customers ADD COLUMN is_khata BOOLEAN DEFAULT 0;")
        except Exception:
            pass

        try:
            conn.execute("ALTER TABLE suppliers ADD COLUMN contact_person VARCHAR(255);")
        except Exception:
            pass

        ensure_supplier_name_schema(conn)
        from services.internal_accounts import ensure_internal_accounts_schema
        from services.recycle_bin import ensure_recycle_bin_schema
        ensure_internal_accounts_schema(conn)
        ensure_recycle_bin_schema(conn)
        conn.commit()
        if should_close:
            conn.close()
    except Exception as e:
        print(f"[DB AUTO-PATCH] Warning during auto_patch_database: {e}")


def ensure_supplier_name_schema(connection: sqlite3.Connection) -> None:
    """Keep supplier name aliases available and backfill the required canonical name."""
    columns = {row[1] for row in connection.execute("PRAGMA table_info(suppliers)").fetchall()}
    if not columns:
        return

    if "name" not in columns:
        connection.execute("ALTER TABLE suppliers ADD COLUMN name TEXT NOT NULL DEFAULT ''")
        columns.add("name")
    if "company_name" not in columns:
        connection.execute("ALTER TABLE suppliers ADD COLUMN company_name TEXT")
        columns.add("company_name")

    name_sources = [
        f"NULLIF(TRIM({column}), '')"
        for column in ("company_name", "supplier_name")
        if column in columns
    ]
    if name_sources:
        connection.execute(
            "UPDATE suppliers SET name = COALESCE("
            + ", ".join(["NULLIF(TRIM(name), '')", *name_sources, "''"])
            + ") WHERE name IS NULL OR TRIM(name) = ''"
        )

    company_sources = [
        f"NULLIF(TRIM({column}), '')"
        for column in ("supplier_name", "name")
        if column in columns
    ]
    if company_sources:
        connection.execute(
            "UPDATE suppliers SET company_name = COALESCE("
            + ", ".join(["NULLIF(TRIM(company_name), '')", *company_sources, "''"])
            + ") WHERE company_name IS NULL OR TRIM(company_name) = ''"
        )


class DatabaseManager:
    """Central helper for customer balance and ledger synchronization."""

    def __init__(self, connection: sqlite3.Connection | str | Path | None = None, db_path: str | Path | None = None):
        self._cached_catalog_text: str | None = None
        self._catalog_lock = threading.Lock()
        if connection is not None and isinstance(connection, sqlite3.Connection):
            self.connection = connection
            self.connection.row_factory = sqlite3.Row
            self.db_path = str(connection.execute("PRAGMA database_list").fetchone()[2])
        else:
            self.db_path = str(db_path or connection or ":memory:")
            self.connection = self.get_connection()

    def invalidate_catalog_cache(self) -> None:
        """Clear the in-memory voice catalog cache so it is rebuilt on next use."""
        with self._catalog_lock:
            self._cached_catalog_text = None

    def get_voice_catalog_context(self, force_refresh: bool = False, limit: int = 1000) -> str:
        """Return a compact in-memory catalog for Gemini voice matching."""
        with self._catalog_lock:
            if self._cached_catalog_text is not None and not force_refresh:
                return self._cached_catalog_text

            # Create a separate read-only connection for background threads to avoid SQLite threading errors
            conn = sqlite3.connect(self.db_path, timeout=15.0, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            try:
                product_columns = {row[1] for row in conn.execute("PRAGMA table_info(products)").fetchall()}
                
                # Detect which columns exist for filtering
                active_flag = "is_active" if "is_active" in product_columns else None
                stock_col = None
                if "stock" in product_columns:
                    stock_col = "stock"
                elif "stock_qty" in product_columns:
                    stock_col = "stock_qty"
                elif "stock_quantity" in product_columns:
                    stock_col = "stock_quantity"
                
                # Build query based on available columns
                if active_flag:
                    rows = conn.execute(
                        "SELECT id, name, retail_price FROM products WHERE is_active = 1 ORDER BY name ASC LIMIT ?",
                        (limit,),
                    ).fetchall()
                elif stock_col:
                    rows = conn.execute(
                        f"SELECT id, name, retail_price FROM products WHERE {stock_col} >= 0 ORDER BY name ASC LIMIT ?",
                        (limit,),
                    ).fetchall()
                else:
                    # Fallback: no stock filter available, just get all products
                    rows = conn.execute(
                        "SELECT id, name, retail_price FROM products ORDER BY name ASC LIMIT ?",
                        (limit,),
                    ).fetchall()

                catalog_lines = []
                for row in rows:
                    product_id = row["id"] if hasattr(row, "keys") else row[0]
                    name = str(row["name"] if hasattr(row, "keys") else row[1] or "").strip()
                    price = row["retail_price"] if hasattr(row, "keys") else row[2]
                    try:
                        retail_price = float(price or 0.0)
                    except (TypeError, ValueError):
                        retail_price = 0.0
                    if name:
                        catalog_lines.append(f"[ID: {product_id}] {name} (Rs. {retail_price})")

                self._cached_catalog_text = "\n".join(catalog_lines)
            finally:
                conn.close()
            return self._cached_catalog_text

    def add_product(self, product_data: dict[str, Any]) -> int | None:
        """Insert a product and invalidate the cached voice catalog."""
        if not product_data:
            return None
        if self.connection is None:
            return None
        columns = [
            "barcode", "name", "category", "location", "brand", "supplier_name",
            "supplier_phone", "buy_price", "retail_price", "wholesale_price",
            "stock", "minimum_alert_level", "min_stock_alert", "stock_quantity",
        ]
        product_columns = {
            row[1] for row in self.connection.execute("PRAGMA table_info(products)")
        }
        if "unit" in product_columns:
            columns.append("unit")
        values = []
        for column in columns:
            values.append(product_data.get(column, "pcs" if column == "unit" else None))
        try:
            with self.connection:
                cursor = self.connection.execute(
                    "INSERT INTO products (" + ", ".join(columns) + ") VALUES (" + ", ".join("?" for _ in columns) + ")",
                    tuple(values),
                )
            self.invalidate_catalog_cache()
            return int(cursor.lastrowid)
        except sqlite3.Error:
            return None

    def add_quick_custom_product(
        self,
        name: str,
        retail_price: float,
        cost_price: float = 0.0,
        stock_quantity: float = 10,
        category: str = "Custom",
        unit: str = "pcs",
    ) -> dict[str, Any]:
        """Create a catalog product for an item entered directly at checkout."""
        product_columns = {
            row[1] for row in self.connection.execute("PRAGMA table_info(products)").fetchall()
        }
        cost_column = "cost_price" if "cost_price" in product_columns else "buy_price"
        stock_column = "stock_quantity" if "stock_quantity" in product_columns else "stock"
        required_columns = {"name", "barcode", "retail_price", "category", cost_column, stock_column}
        if not required_columns.issubset(product_columns):
            raise sqlite3.OperationalError("Products table is missing required custom-item columns")

        insert_columns = ["name", "barcode", "retail_price", cost_column, stock_column, "category"]
        if "unit" in product_columns:
            insert_columns.append("unit")
        insert_sql = (
            f"INSERT INTO products ({', '.join(insert_columns)}) "
            f"VALUES ({', '.join('?' for _ in insert_columns)})"
        )
        for _ in range(5):
            barcode = f"CUST-{int(time.time() * 1000)}-{uuid.uuid4().hex[:6].upper()}"
            try:
                with self.connection:
                    values = (
                        str(name).strip(), barcode, float(retail_price), float(cost_price),
                        float(stock_quantity), category,
                    )
                    if "unit" in product_columns:
                        values += (unit,)
                    cursor = self.connection.execute(
                        insert_sql,
                        values,
                    )
                self.invalidate_catalog_cache()
                product = self.connection.execute(
                    "SELECT * FROM products WHERE id = ?", (cursor.lastrowid,)
                ).fetchone()
                if product is None:
                    raise sqlite3.DatabaseError("Created custom product could not be reloaded")
                return dict(product)
            except sqlite3.IntegrityError:
                continue
        raise sqlite3.IntegrityError("Could not generate a unique custom-item barcode")

    def update_product(self, product_id: int | str, product_data: dict[str, Any]) -> bool:
        """Update a product and invalidate the cached voice catalog."""
        if product_id is None or not product_data:
            return False
        update_cols = []
        update_values = []
        for key, value in product_data.items():
            if key == "id":
                continue
            update_cols.append(f"{key} = ?")
            update_values.append(value)
        if not update_cols:
            return False
        try:
            with self.connection:
                self.connection.execute(
                    f"UPDATE products SET {', '.join(update_cols)} WHERE id = ?",
                    (*update_values, int(product_id)),
                )
            self.invalidate_catalog_cache()
            return True
        except sqlite3.Error:
            return False

    def delete_product(self, product_id: int | str, *, pin: str | None = None) -> bool:
        """Move a product to the recycle bin and invalidate the cached voice catalog."""
        try:
            from services.recycle_bin import soft_delete
            from utils.delete_protection import PIN_ENABLED_SETTING, PIN_HASH_SETTING, verify_pin_hash

            if self.get_setting(PIN_ENABLED_SETTING, "false").lower() == "true":
                saved_pin_hash = self.get_setting(PIN_HASH_SETTING, "")
                if not pin or not verify_pin_hash(pin, saved_pin_hash):
                    return False
            row = self.connection.execute(
                "SELECT name FROM products WHERE id = ?", (int(product_id),)
            ).fetchone()
            if row is None:
                return False
            with self.connection:
                soft_delete(
                    self.connection,
                    entity_type="Product",
                    table="products",
                    record_id=int(product_id),
                    summary=str(row["name"] if isinstance(row, sqlite3.Row) else row[0]),
                )
            self.invalidate_catalog_cache()
            return True
        except (sqlite3.Error, ValueError, LookupError):
            return False

    def bulk_import_products(self, products: list[dict[str, Any]]) -> int:
        """Bulk insert products and invalidate the cached voice catalog."""
        if not products:
            return 0
        inserted = 0
        try:
            with self.connection:
                for product in products:
                    self.connection.execute(
                        "INSERT INTO products (barcode, name, category, location, brand, supplier_name, supplier_phone, buy_price, retail_price, wholesale_price, stock, minimum_alert_level, min_stock_alert, stock_quantity) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            product.get("barcode"), product.get("name"), product.get("category"), product.get("location"),
                            product.get("brand"), product.get("supplier_name"), product.get("supplier_phone"),
                            product.get("buy_price"), product.get("retail_price"), product.get("wholesale_price"),
                            product.get("stock", 0), product.get("minimum_alert_level", 0), product.get("min_stock_alert", 0),
                            product.get("stock_quantity", product.get("stock", 0)),
                        ),
                    )
                    inserted += 1
            self.invalidate_catalog_cache()
            return inserted
        except sqlite3.Error:
            return 0

    def get_connection(self, *, check_same_thread: bool = False) -> sqlite3.Connection:
        """Create a SQLite connection with WAL mode and busy timeout for multi-threaded app usage."""
        target_db = self.db_path
        if target_db in (":memory:", "") or target_db.lower() == "file::memory:?cache=shared":
            temp_dir = Path(tempfile.gettempdir()) / "superpos_sqlite"
            temp_dir.mkdir(parents=True, exist_ok=True)
            target_db = str(temp_dir / f"superpos_{uuid.uuid4().hex}.sqlite")
        conn = sqlite3.connect(target_db, timeout=15.0, check_same_thread=check_same_thread)
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA busy_timeout = 5000;")
        conn.row_factory = sqlite3.Row
        return conn

    def auto_patch_database(self) -> None:
        """Permanently patch existing database schemas with any newly required columns without deleting data."""
        if self.connection is None:
            return
        
        # 1. Patch customers table
        try:
            cust_cols = {row[1] for row in self.connection.execute("PRAGMA table_info(customers)").fetchall()}
            if cust_cols and "is_khata" not in cust_cols:
                self.connection.execute("ALTER TABLE customers ADD COLUMN is_khata BOOLEAN DEFAULT 0;")
        except Exception:
            pass

        # 2. Patch suppliers table
        try:
            supp_cols = {row[1] for row in self.connection.execute("PRAGMA table_info(suppliers)").fetchall()}
            if supp_cols and "contact_person" not in supp_cols:
                self.connection.execute("ALTER TABLE suppliers ADD COLUMN contact_person VARCHAR(255);")
        except Exception:
            pass

        ensure_supplier_name_schema(self.connection)
        from services.internal_accounts import ensure_internal_accounts_schema
        from services.recycle_bin import ensure_recycle_bin_schema
        ensure_internal_accounts_schema(self.connection)
        ensure_recycle_bin_schema(self.connection)

        # 3. Customer balance columns
        self.ensure_customer_balance_columns()
        from utils.khata_reminders import ensure_khata_reminder_schema
        from utils.module_permissions import ensure_user_permissions_schema
        from utils.quantity_units import ensure_garment_unit_schema

        ensure_khata_reminder_schema(self.connection)
        ensure_user_permissions_schema(self.connection)
        ensure_garment_unit_schema(self.connection)

    @staticmethod
    def _resolve_supplier_name(
        name: str | None = None,
        company_name: str | None = None,
        supplier_name: str | None = None,
    ) -> str:
        for candidate in (name, company_name, supplier_name):
            resolved_name = str(candidate or "").strip()
            if resolved_name:
                return resolved_name
        raise ValueError("Supplier name is required.")

    def add_supplier(
        self,
        name: str | None = None,
        *,
        company_name: str | None = None,
        supplier_name: str | None = None,
        contact_person: str = "",
        phone: str = "",
        address: str = "",
        opening_balance: float = 0.0,
    ) -> int:
        """Insert a supplier while populating every name alias supported by the schema."""
        if self.connection is None:
            raise RuntimeError("Database connection is not available.")
        ensure_supplier_name_schema(self.connection)
        resolved_name = self._resolve_supplier_name(name, company_name, supplier_name)
        columns = {row[1] for row in self.connection.execute("PRAGMA table_info(suppliers)").fetchall()}
        values: dict[str, Any] = {
            column: resolved_name
            for column in ("name", "company_name", "supplier_name")
            if column in columns
        }
        values.update(
            {
                column: value
                for column, value in (
                    ("contact_person", contact_person),
                    ("phone", phone),
                    ("address", address),
                    ("opening_balance", opening_balance),
                )
                if column in columns
            }
        )
        if not values:
            raise sqlite3.OperationalError("Suppliers table is not initialized.")

        column_names = ", ".join(values)
        placeholders = ", ".join("?" for _ in values)
        cursor = self.connection.execute(
            f"INSERT INTO suppliers ({column_names}) VALUES ({placeholders})",
            tuple(values.values()),
        )
        return int(cursor.lastrowid)

    def update_supplier(
        self,
        supplier_id: int,
        name: str | None = None,
        *,
        company_name: str | None = None,
        supplier_name: str | None = None,
        contact_person: str | None = None,
        phone: str | None = None,
        address: str | None = None,
    ) -> None:
        """Update a supplier while keeping the schema's name aliases in sync."""
        if self.connection is None:
            raise RuntimeError("Database connection is not available.")
        ensure_supplier_name_schema(self.connection)
        resolved_name = self._resolve_supplier_name(name, company_name, supplier_name)
        columns = {row[1] for row in self.connection.execute("PRAGMA table_info(suppliers)").fetchall()}
        values: dict[str, Any] = {
            column: resolved_name
            for column in ("name", "company_name", "supplier_name")
            if column in columns
        }
        values.update(
            {
                column: value
                for column, value in (
                    ("contact_person", contact_person),
                    ("phone", phone),
                    ("address", address),
                )
                if column in columns and value is not None
            }
        )
        if not values:
            raise sqlite3.OperationalError("Suppliers table is not initialized.")

        assignments = ", ".join(f"{column} = ?" for column in values)
        self.connection.execute(
            f"UPDATE suppliers SET {assignments} WHERE id = ?",
            (*values.values(), supplier_id),
        )

    def ensure_customer_balance_columns(self) -> None:
        """Create or migrate any customer balance columns used across the app."""
        if self.connection is None:
            return
        columns = {row[1] for row in self.connection.execute("PRAGMA table_info(customers)").fetchall()}
        if "opening_balance" not in columns:
            self.connection.execute("ALTER TABLE customers ADD COLUMN opening_balance REAL NOT NULL DEFAULT 0")
        if "balance" not in columns:
            self.connection.execute("ALTER TABLE customers ADD COLUMN balance REAL NOT NULL DEFAULT 0")
        if "current_balance" not in columns:
            self.connection.execute("ALTER TABLE customers ADD COLUMN current_balance REAL NOT NULL DEFAULT 0")
        if not self.connection.in_transaction:
            self.connection.commit()

    def initialize_database(self) -> None:
        """Create all standard application tables and schema if they don't exist yet on a fresh machine."""
        if self.connection is None:
            return
        with self.connection:
            self.connection.executescript("""
                CREATE TABLE IF NOT EXISTS products (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    barcode TEXT UNIQUE,
                    name TEXT NOT NULL,
                    category TEXT,
                    location TEXT,
                    brand TEXT,
                    supplier_name TEXT,
                    supplier_phone TEXT,
                    buy_price REAL NOT NULL DEFAULT 0,
                    retail_price REAL NOT NULL DEFAULT 0,
                    wholesale_price REAL NOT NULL DEFAULT 0,
                    stock REAL NOT NULL DEFAULT 0,
                    minimum_alert_level REAL NOT NULL DEFAULT 0,
                    min_stock_alert REAL NOT NULL DEFAULT 0,
                    stock_quantity REAL NOT NULL DEFAULT 0,
                    is_active INTEGER NOT NULL DEFAULT 1
                );

                CREATE TABLE IF NOT EXISTS customers (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    phone TEXT,
                    address TEXT,
                    prefix_code TEXT UNIQUE,
                    opening_balance REAL NOT NULL DEFAULT 0,
                    current_balance REAL NOT NULL DEFAULT 0,
                    balance REAL NOT NULL DEFAULT 0,
                    is_khata INTEGER NOT NULL DEFAULT 1
                );

                CREATE TABLE IF NOT EXISTS customer_ledger (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    customer_id INTEGER NOT NULL,
                    transaction_date TEXT NOT NULL,
                    invoice_no TEXT,
                    debit REAL NOT NULL DEFAULT 0,
                    credit REAL NOT NULL DEFAULT 0,
                    note TEXT,
                    description TEXT,
                    FOREIGN KEY (customer_id) REFERENCES customers(id)
                );

                CREATE TABLE IF NOT EXISTS sales (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    invoice_no TEXT NOT NULL UNIQUE,
                    customer_id INTEGER,
                    customer_name TEXT,
                    cashier_username TEXT,
                    is_khata INTEGER NOT NULL DEFAULT 0,
                    billing_mode TEXT NOT NULL DEFAULT 'Retail',
                    gross_total REAL NOT NULL DEFAULT 0,
                    cart_discount REAL NOT NULL DEFAULT 0,
                    net_total REAL NOT NULL DEFAULT 0,
                    total_amount REAL NOT NULL DEFAULT 0,
                    paid_amount REAL NOT NULL DEFAULT 0,
                    credit_amount REAL NOT NULL DEFAULT 0,
                    printed_format TEXT NOT NULL DEFAULT 'A5',
                    receipt_data_json TEXT,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS sale_items (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    sale_id INTEGER NOT NULL,
                    product_id INTEGER,
                    barcode TEXT,
                    item_name TEXT NOT NULL,
                    unit_price REAL NOT NULL DEFAULT 0,
                    quantity REAL NOT NULL DEFAULT 1,
                    discount REAL NOT NULL DEFAULT 0,
                    discount_percent REAL NOT NULL DEFAULT 0,
                    total REAL NOT NULL DEFAULT 0,
                    cost_price REAL NOT NULL DEFAULT 0,
                    FOREIGN KEY (sale_id) REFERENCES sales(id)
                );

                CREATE TABLE IF NOT EXISTS invoice_counters (
                    counter_key TEXT PRIMARY KEY,
                    last_number INTEGER NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS held_sales (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    customer_name TEXT,
                    total_items INTEGER NOT NULL DEFAULT 0,
                    total_amount REAL NOT NULL DEFAULT 0,
                    cart_data TEXT NOT NULL,
                    held_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS suppliers (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    phone TEXT,
                    company_name TEXT,
                    address TEXT,
                    balance REAL NOT NULL DEFAULT 0,
                    created_at TEXT
                );

                CREATE TABLE IF NOT EXISTS supplier_ledger (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    supplier_id INTEGER NOT NULL,
                    date TEXT NOT NULL,
                    description TEXT,
                    debit REAL NOT NULL DEFAULT 0,
                    credit REAL NOT NULL DEFAULT 0,
                    FOREIGN KEY (supplier_id) REFERENCES suppliers(id)
                );

                CREATE TABLE IF NOT EXISTS expenses (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    date TEXT NOT NULL,
                    category TEXT NOT NULL,
                    amount REAL NOT NULL,
                    description TEXT,
                    payment_method TEXT DEFAULT 'Cash',
                    created_at TEXT
                );

                CREATE TABLE IF NOT EXISTS users (
                    user_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    full_name TEXT NOT NULL,
                    username TEXT NOT NULL UNIQUE,
                    password_hash TEXT NOT NULL,
                    role TEXT NOT NULL CHECK(role IN ('Admin', 'Cashier', 'Salesman')),
                    phone_number TEXT,
                    account_status TEXT NOT NULL DEFAULT 'Active' CHECK(account_status IN ('Active', 'Disabled')),
                    allow_discount_override INTEGER DEFAULT 0,
                    allow_inventory_deletion INTEGER DEFAULT 0,
                    view_profit_reports INTEGER DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS returns (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    return_invoice_no TEXT NOT NULL UNIQUE,
                    original_invoice_no TEXT,
                    customer_id INTEGER,
                    customer_name TEXT,
                    total_refund REAL NOT NULL DEFAULT 0,
                    return_type TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    cashier_username TEXT
                );

                CREATE TABLE IF NOT EXISTS return_items (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    return_id INTEGER NOT NULL,
                    product_id INTEGER,
                    barcode TEXT,
                    item_name TEXT NOT NULL,
                    quantity REAL NOT NULL,
                    unit_price REAL NOT NULL,
                    refund_amount REAL NOT NULL,
                    FOREIGN KEY (return_id) REFERENCES returns(id)
                );

                CREATE TABLE IF NOT EXISTS app_settings (
                    key TEXT PRIMARY KEY,
                    value TEXT
                );
            """)
        self.auto_patch_database()

    def get_setting(self, key: str, default: str = "") -> str:
        """Read an application setting from the shared SQLite settings store."""
        self.connection.execute(
            "CREATE TABLE IF NOT EXISTS app_settings (key TEXT PRIMARY KEY, value TEXT)"
        )
        row = self.connection.execute(
            "SELECT value FROM app_settings WHERE key = ?", (str(key),)
        ).fetchone()
        return default if row is None or row[0] is None else str(row[0])

    def set_setting(self, key: str, value: str) -> None:
        """Persist an application setting for all windows to consume."""
        self.connection.execute(
            "CREATE TABLE IF NOT EXISTS app_settings (key TEXT PRIMARY KEY, value TEXT)"
        )
        self.connection.execute(
            "INSERT INTO app_settings(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (str(key), "" if value is None else str(value)),
        )
        self.connection.commit()

    def search_products_smart_tokens(self, query_str: str) -> list[sqlite3.Row]:
        """Find products matching every query token across name, barcode, or category."""
        tokens = re.findall(r"[a-zA-Z0-9]+", str(query_str or "").lower())
        if not tokens:
            return []

        conditions = []
        params: list[str] = []
        for token in tokens:
            pattern = f"%{token}%"
            conditions.append(
                "(LOWER(COALESCE(name, '')) LIKE ? "
                "OR LOWER(COALESCE(barcode, '')) LIKE ? "
                "OR LOWER(COALESCE(category, '')) LIKE ?)"
            )
            params.extend((pattern, pattern, pattern))

        relevance_parts = []
        relevance_params: list[str] = []
        for token in tokens:
            relevance_parts.append(
                "(CASE WHEN LOWER(COALESCE(name, '')) LIKE ? THEN 3 "
                "WHEN LOWER(COALESCE(barcode, '')) LIKE ? THEN 2 "
                "WHEN LOWER(COALESCE(category, '')) LIKE ? THEN 1 ELSE 0 END)"
            )
            pattern = f"%{token}%"
            relevance_params.extend((pattern, pattern, pattern))

        query = (
            "SELECT * FROM products WHERE "
            + " AND ".join(conditions)
            + " ORDER BY ("
            + " + ".join(relevance_parts)
            + ") DESC, name COLLATE NOCASE ASC"
        )
        return self.connection.execute(query, (*params, *relevance_params)).fetchall()

    @staticmethod
    def _normalize_catalog_query(query_str: str) -> str:
        """Collapse common Pakistani bookstore subject synonyms before matching."""
        normalized = str(query_str or "").lower()
        replacements = (
            (r"\bcomputer\s+science\b", "computer"),
            (r"\bcomp\s+sc\b", "computer"),
            (r"\bcs\b", "computer"),
            (r"\bmaths?\b", "math"),
            (r"\b(?:tarjuma|tarjama)\b", "tarjuma tul quran"),
            (r"\bpak\s+study\b", "pakistan studies"),
            (r"\bmutaliah?\b", "pakistan studies"),
            (r"\bbio\b", "biology"),
            (r"\bphy\b", "physics"),
            (r"\bchem\b", "chemistry"),
            (r"\b(?:english|eng|e)\s+medium\b", "em"),
            (r"\b(?:urdu|u)\s+medium\b", "um"),
            (r"\be\s*/\s*m\b|\be\s+m\b", "em"),
            (r"\bu\s*/\s*m\b|\bu\s+m\b", "um"),
        )
        for pattern, replacement in replacements:
            normalized = re.sub(pattern, replacement, normalized)
        return normalized

    @staticmethod
    def normalize_query_synonyms(query_str: str) -> str:
        """Public compatibility API for normalizing voice catalog queries."""
        return DatabaseManager._normalize_catalog_query(query_str)

    @staticmethod
    def _medium_preference(query_str: str) -> str | None:
        normalized = str(query_str or "").lower()
        if re.search(r"\b(?:english|eng|e)\s+medium\b|\be\s*(?:/\s*|\s+)m\b", normalized):
            return "em"
        if re.search(r"\b(?:urdu|u)\s+medium\b|\bu\s*(?:/\s*|\s+)m\b", normalized):
            return "um"
        return None

    @staticmethod
    def _matches_medium(product_name: str, medium: str | None) -> bool:
        if medium is None:
            return True
        product_name = str(product_name or "").lower()
        has_em = bool(re.search(r"\be\s*/\s*m\b", product_name))
        has_um = bool(re.search(r"\bu\s*/\s*m\b", product_name))
        if medium == "em":
            return has_em
        return has_um or not has_em

    @staticmethod
    def _class_tokens(query_str: str) -> list[str]:
        """Return normalized class numbers, keeping quantity numbers out of matching."""
        return [re.sub(r"[a-z]", "", token) for token in re.findall(
            r"\b(9|10|11|12|9th|10th|11th|12th)\b", str(query_str or "").lower()
        )]

    @staticmethod
    def _has_strict_class_token(product_name: str, class_tokens: list[str]) -> bool:
        if not class_tokens:
            return True
        product_classes = {
            re.sub(r"[a-z]", "", token)
            for token in re.findall(r"\b(9|10|11|12|9th|10th|11th|12th)\b", str(product_name).lower())
        }
        return all(token in product_classes for token in class_tokens)

    def search_products_by_tokens(self, query_str: str) -> list[dict[str, Any]]:
        """Find products whose names match every token, with smart board prefix handling and relevance ordering.
        
        Handles Pakistani textbook dialect:
        - 'Math 12' matches 'PTB Math 12', 'P.T.B Math 12', 'PCTB Math 12', etc.
        - Extracts subject (math, physics, etc.) and class tokens separately
        - Orders results by relevance (exact matches first, then board-prefixed variants)
        """
        medium = self._medium_preference(query_str)
        normalized_query = self._normalize_catalog_query(query_str)
        normalized_query = re.sub(r"\bem\b|\bum\b", " ", normalized_query)
        tokens = re.findall(r"[a-zA-Z0-9]+", normalized_query)
        if not tokens:
            return []

        aliases = {
            "math": ("math", "mathematics"),
            "computer": ("computer", "computer science"),
            "pakistan": ("pakistan", "pak"),
            "studies": ("studies", "study"),
            "phy": ("phy", "physics"),
            "chem": ("chem", "chemistry"),
            "bio": ("bio", "biology"),
            "urdu": ("urdu",),
            "islam": ("islamyat", "islam", "islamic"),
            "9": ("9", "9th"),
            "10": ("10", "10th"),
            "11": ("11", "11th"),
            "12": ("12", "12th"),
        }
        
        # Separate subject tokens from class/number tokens
        subject_tokens = []
        class_tokens = []
        for token in tokens:
            if token.isdigit() or token.endswith("th"):
                class_tokens.append(token)
            else:
                subject_tokens.append(token)
        
        conditions = []
        params: list[str] = []
        relevance_parts = []
        relevance_params: list[str] = []
        
        # Board prefixes that should be made optional
        board_prefixes = ("ptb", "p.t.b", "pctb", "hamdard", "caravan")
        
        # Build conditions for subject tokens
        for token in subject_tokens:
            token_aliases = aliases.get(token, (token,))
            conditions.append(
                "(" + " OR ".join("name LIKE ?" for _ in token_aliases) + ")"
            )
            params.extend(f"%{alias}%" for alias in token_aliases)
            
            # Add relevance scoring for exact subject matches
            for alias in token_aliases:
                relevance_parts.append("(CASE WHEN name LIKE ? THEN 10 ELSE 0 END)")
                relevance_params.append(f"%{alias}%")
        
        # Build conditions for class tokens
        for token in class_tokens:
            token_aliases = aliases.get(token, (token,))
            conditions.append(
                "(" + " OR ".join("name LIKE ?" for _ in token_aliases) + ")"
            )
            params.extend(f"%{alias}%" for alias in token_aliases)
            
            # Add relevance scoring for class matches
            for alias in token_aliases:
                relevance_parts.append("(CASE WHEN name LIKE ? THEN 10 ELSE 0 END)")
                relevance_params.append(f"%{alias}%")
        
        # Bonus score for matches without common board prefixes (prioritize exact matches)
        prefix_check = " AND ".join(
            f"LOWER(name) NOT LIKE ?" for _ in board_prefixes
        )
        relevance_parts.append(f"(CASE WHEN {prefix_check} THEN 5 ELSE 0 END)")
        relevance_params.extend(f"%{p}%" for p in board_prefixes)
        
        # Build final query with relevance ordering
        where_clause = " AND ".join(conditions) if conditions else "1=1"
        relevance_expr = "+".join(relevance_parts) if relevance_parts else "1"
        
        query = (
            f"SELECT * FROM products WHERE {where_clause} "
            f"ORDER BY ({relevance_expr}) DESC, name COLLATE NOCASE ASC"
        )
        
        all_params = params + relevance_params
        rows = self.connection.execute(query, all_params).fetchall()
        class_tokens = self._class_tokens(normalized_query)
        rows = [
            row for row in rows
            if self._has_strict_class_token(row["name"], class_tokens)
            and self._matches_medium(row["name"], medium)
        ]
        return [dict(row) for row in rows]

    def search_products_fuzzy_match(
        self, query_str: str, limit: int = 5, min_score: float = 0.50
    ) -> list[dict[str, Any]]:
        """Find products using ultra-resilient fuzzy token matching with typo tolerance.
        
        Handles:
        - Typos: 'meth' matches 'math', 'physix' matches 'physics'
        - Class numbers: '12' gives bonus score for products with class 12
        - Token-based similarity: calculates SequenceMatcher ratio for each token pair
        
        Returns:
        - List of products sorted by relevance score (highest first)
        - Filters results with score >= min_score
        """
        if not query_str:
            return []
        
        medium = self._medium_preference(query_str)
        query_lower = self._normalize_catalog_query(query_str).strip()
        query_lower = re.sub(r"\bem\b|\bum\b", " ", query_lower)
        
        # Extract class numbers (e.g., 9, 10, 11, 12) and word tokens
        class_tokens = self._class_tokens(query_lower)
        word_tokens = re.findall(r"[a-zA-Z]+", query_lower)
        
        # Fetch all products from database
        all_products = self.connection.execute(
            "SELECT * FROM products WHERE name IS NOT NULL"
        ).fetchall()
        
        if not all_products:
            return []
        
        # Score each product
        scored_products = []
        for product in all_products:
            product_name = str(product["name"] or "").lower()
            if not self._has_strict_class_token(product_name, class_tokens) or not self._matches_medium(product_name, medium):
                continue
            product_tokens = re.findall(r"[a-zA-Z]+", product_name)
            
            # Calculate token similarity using SequenceMatcher
            token_score = 0.0
            matched_tokens = 0
            
            for query_token in word_tokens:
                best_match_ratio = 0.0
                for product_token in product_tokens:
                    # Use SequenceMatcher for fuzzy matching (handles typos)
                    ratio = difflib.SequenceMatcher(None, query_token, product_token).ratio()
                    best_match_ratio = max(best_match_ratio, ratio)
                
                # Only count if match is reasonably good (0.7+ = similar enough)
                if best_match_ratio >= 0.7:
                    token_score += best_match_ratio
                    matched_tokens += 1
            
            # Normalize token score (0.0 to 1.0)
            if word_tokens:
                token_score = token_score / len(word_tokens)
            
            # Bonus score for class number matches
            class_score = 0.0
            if class_tokens:
                class_score = 0.4
            
            # Composite score: prioritize exact class matches, then token similarity
            composite_score = token_score * 0.7 + class_score * 0.3
            
            # Only include if score meets minimum threshold
            if composite_score >= min_score:
                scored_products.append((composite_score, dict(product)))
        
        # Sort by score (descending) and return top results
        scored_products.sort(key=lambda x: x[0], reverse=True)
        return [product for _, product in scored_products[:limit]]

    def get_product_demand_snapshot(self, limit: int = 6) -> dict[str, list[dict[str, Any]]]:
        """Return safe real-time high and slow demand results even when there are few or no sales."""
        if self.connection is None:
            return {"high_demand": [], "slow_demand": []}

        product_columns = {row[1] for row in self.connection.execute("PRAGMA table_info(products)").fetchall()}
        stock_col = "stock_quantity" if "stock_quantity" in product_columns else "stock" if "stock" in product_columns else None

        if stock_col is None:
            return {"high_demand": [], "slow_demand": []}

        high_query = """
            SELECT p.name,
                   COALESCE(SUM(si.quantity), 0) AS total_sold,
                   p.{stock_col} AS stock
            FROM products p
            LEFT JOIN sale_items si ON p.id = si.product_id
            GROUP BY p.id, p.name, p.{stock_col}
            ORDER BY total_sold DESC, p.{stock_col} DESC
            LIMIT ?
        """.format(stock_col=stock_col)

        slow_query = """
            SELECT p.name,
                   COALESCE(SUM(si.quantity), 0) AS total_sold,
                   p.{stock_col} AS stock
            FROM products p
            LEFT JOIN sale_items si ON p.id = si.product_id
            WHERE p.{stock_col} > 0
            GROUP BY p.id, p.name, p.{stock_col}
            ORDER BY total_sold ASC, p.{stock_col} DESC
            LIMIT ?
        """.format(stock_col=stock_col)

        high_rows = self.connection.execute(high_query, (limit,)).fetchall()
        slow_rows = self.connection.execute(slow_query, (limit,)).fetchall()

        def normalize(rows):
            items = []
            for row in rows:
                if isinstance(row, sqlite3.Row):
                    name = row["name"]
                    total_sold = row["total_sold"]
                    stock = row["stock"]
                else:
                    name = row[0]
                    total_sold = row[1]
                    stock = row[2]
                items.append({
                    "name": name,
                    "total_sold": float(total_sold or 0.0),
                    "stock": float(stock or 0.0),
                })
            return items

        return {
            "high_demand": normalize(high_rows),
            "slow_demand": normalize(slow_rows),
        }

    def get_customer_real_balance(self, customer_id: int | str | None) -> float:
        """Return the source-of-truth customer balance: opening balance + ledger debit - credit."""
        if customer_id is None:
            return 0.0

        try:
            customer_id = int(customer_id)
        except (TypeError, ValueError):
            return 0.0

        self.ensure_customer_balance_columns()
        customer_row = self.connection.execute(
            "SELECT COALESCE(opening_balance, 0) AS opening_balance FROM customers WHERE id = ?",
            (customer_id,),
        ).fetchone()
        opening_balance = float(customer_row["opening_balance"] or 0.0) if customer_row else 0.0

        ledger_row = self.connection.execute(
            """
            SELECT
                COALESCE(SUM(debit), 0) AS total_debit,
                COALESCE(SUM(credit), 0) AS total_credit
            FROM customer_ledger
            WHERE customer_id = ?
            """,
            (customer_id,),
        ).fetchone()
        total_debit = float(ledger_row["total_debit"] or 0.0) if ledger_row else 0.0
        total_credit = float(ledger_row["total_credit"] or 0.0) if ledger_row else 0.0
        real_balance = opening_balance + total_debit - total_credit

        self.connection.execute(
            "UPDATE customers SET balance = ?, current_balance = ? WHERE id = ?",
            (real_balance, real_balance, customer_id),
        )
        if not self.connection.in_transaction:
            self.connection.commit()
        return real_balance

    def sync_customer_real_balance(self, customer_id: int | str | None) -> float:
        """Backwards-compatible alias used by UI code and database maintenance."""
        return self.get_customer_real_balance(customer_id)

    def update_invoice_complete_atomic(
        self,
        sale_id: int | None,
        invoice_id: str | int | None,
        customer_id: int | None,
        items_list: list[dict[str, Any]],
        discount_amount: float,
        manual_net: float | None = None,
    ) -> tuple[bool, float]:
        """Replace an invoice, totals, receipt snapshot, and Khata debit atomically."""
        calculated_payload = calculate_cart_payload(
            items_list,
            bill_discount=discount_amount,
        )
        items_list = calculated_payload["items"]
        gross_total = calculated_payload["gross_total"]
        discount_amount = calculated_payload["bill_discount"]
        net_total = calculated_payload["net_payable"]
        receipt_data = {
            "invoice_no": str(invoice_id or ""),
            "items": items_list,
            "gross_total": gross_total,
            "subtotal": calculated_payload["subtotal"],
            "discount": discount_amount,
            "bill_discount": discount_amount,
            "net_total": net_total,
            "net_payable": net_total,
        }

        connection = self.connection
        try:
            with connection:
                sale_columns = {row[1] for row in connection.execute("PRAGMA table_info(sales)")}
                item_columns = {row[1] for row in connection.execute("PRAGMA table_info(sale_items)")}
                ledger_columns = {row[1] for row in connection.execute("PRAGMA table_info(customer_ledger)")}

                sale_where = "id = ?" if sale_id is not None else "invoice_no = ?"
                sale_key = sale_id if sale_id is not None else invoice_id
                if sale_key is None:
                    raise ValueError("An invoice ID or sale ID is required.")
                resolved_sale = connection.execute(
                    f"SELECT id, invoice_no FROM sales WHERE {sale_where} LIMIT 1", (sale_key,)
                ).fetchone()
                if resolved_sale is None:
                    raise ValueError("Invoice not found.")
                resolved_sale_id, resolved_invoice_id = resolved_sale["id"], resolved_sale["invoice_no"]

                stock_deltas: dict[int, float] = {}
                for old_item in connection.execute(
                    "SELECT product_id, quantity FROM sale_items WHERE sale_id = ?",
                    (resolved_sale_id,),
                ).fetchall():
                    if old_item["product_id"] is not None:
                        product_id = int(old_item["product_id"])
                        stock_deltas[product_id] = (
                            stock_deltas.get(product_id, 0.0)
                            + float(old_item["quantity"] or 0.0)
                        )

                connection.execute("DELETE FROM sale_items WHERE sale_id = ?", (resolved_sale_id,))
                insert_columns = [
                    "sale_id", "product_id", "barcode", "item_name", "unit_price",
                    "quantity", "discount", "discount_percent", "total", "cost_price",
                    "unit",
                ]
                insert_columns = [column for column in insert_columns if column in item_columns]
                for item in items_list:
                    quantity = max(0.0, float(item.get("quantity", item.get("qty", 0)) or 0.0))
                    price = max(0.0, float(item.get("unit_price", item.get("price", 0)) or 0.0))
                    unit = normalize_unit(item.get("unit"))
                    if not is_valid_quantity(quantity, unit):
                        raise ValueError("Invoice quantities must be positive; pieces must be whole numbers.")
                    product_id = item.get("product_id")
                    if product_id is not None:
                        product_columns = {
                            row[1] for row in connection.execute("PRAGMA table_info(products)")
                        }
                        if "unit" in product_columns:
                            product = connection.execute(
                                "SELECT unit FROM products WHERE id = ?", (product_id,)
                            ).fetchone()
                            if product is None or normalize_unit(product["unit"]) != unit:
                                raise ValueError("Invoice item unit does not match its inventory unit.")
                        stock_deltas[int(product_id)] = (
                            stock_deltas.get(int(product_id), 0.0) - quantity
                        )
                    values = {
                        "sale_id": resolved_sale_id,
                        "product_id": product_id,
                        "barcode": item.get("barcode"),
                        "item_name": item.get("item_name", item.get("name", "Custom Item")),
                        "unit_price": price,
                        "quantity": quantity,
                        "discount": 0.0,
                        "discount_percent": float(item.get("discount_percent", 0.0) or 0.0),
                        "total": max(0.0, float(item.get("total", quantity * price) or 0.0)),
                        "cost_price": float(item.get("cost_price", 0.0) or 0.0),
                        "unit": unit,
                    }
                    connection.execute(
                        f"INSERT INTO sale_items ({', '.join(insert_columns)}) VALUES ({', '.join('?' for _ in insert_columns)})",
                        tuple(values[column] for column in insert_columns),
                    )

                product_columns = {
                    row[1] for row in connection.execute("PRAGMA table_info(products)")
                }
                if "stock" in product_columns:
                    for product_id, delta in stock_deltas.items():
                        connection.execute(
                            "UPDATE products SET stock = COALESCE(stock, 0) + ? WHERE id = ?",
                            (delta, product_id),
                        )

                updates = []
                parameters: list[Any] = []
                for column, value in (
                    ("total_amount", net_total),
                    ("gross_total", gross_total),
                    ("discount_amount", discount_amount),
                    ("cart_discount", discount_amount),
                    ("net_total", net_total),
                    ("receipt_data_json", json.dumps(receipt_data, default=str)),
                ):
                    if column in sale_columns:
                        updates.append(f"{column} = ?")
                        parameters.append(value)
                if not updates:
                    raise ValueError("Sales table has no editable total columns.")
                parameters.append(resolved_sale_id)
                connection.execute(f"UPDATE sales SET {', '.join(updates)} WHERE id = ?", parameters)

                if customer_id is not None:
                    ledger_match = []
                    ledger_params: list[Any] = []
                    if "invoice_no" in ledger_columns:
                        ledger_match.append("invoice_no = ?")
                        ledger_params.append(resolved_invoice_id)
                    if "invoice_id" in ledger_columns:
                        ledger_match.append("invoice_id = ?")
                        ledger_params.append(resolved_invoice_id)
                    if "sale_id" in ledger_columns:
                        ledger_match.append("sale_id = ?")
                        ledger_params.append(resolved_sale_id)
                    if "description" in ledger_columns:
                        ledger_match.append("description LIKE ?")
                        ledger_params.append(f"%{resolved_invoice_id}%")
                    if ledger_match and "debit" in ledger_columns:
                        ledger_params.extend([customer_id])
                        connection.execute(
                            f"UPDATE customer_ledger SET debit = ? WHERE ({' OR '.join(ledger_match)}) AND customer_id = ?",
                            (net_total, *ledger_params),
                        )
                    self.get_customer_real_balance(customer_id)
            return True, net_total
        except (TypeError, ValueError, sqlite3.Error):
            return False, net_total

    def get_sale_by_id(self, sale_id: int | str) -> dict[str, Any] | None:
        """Return the current persisted sale, receipt snapshot, and sale items."""
        try:
            sale_row = self.connection.execute(
                "SELECT * FROM sales WHERE id = ?", (sale_id,)
            ).fetchone()
            if sale_row is None:
                return None

            sale = dict(sale_row)
            item_rows = self.connection.execute(
                "SELECT * FROM sale_items WHERE sale_id = ? ORDER BY id", (sale_row["id"],)
            ).fetchall()
            sale["items"] = [dict(item) for item in item_rows]
            receipt_json = sale.get("receipt_data_json")
            if receipt_json:
                try:
                    sale["receipt_data"] = json.loads(receipt_json)
                except (TypeError, ValueError):
                    sale["receipt_data"] = {}
            else:
                sale["receipt_data"] = {}
            return sale
        except (TypeError, ValueError, sqlite3.Error):
            return None

    def get_sale_complete_snapshot(
        self,
        sale_id: int | str | None,
        invoice_id: str | int | None = None,
    ) -> dict[str, Any] | None:
        """Build a print-ready snapshot from the current persisted invoice state."""
        sale = self.get_sale_by_id(sale_id) if sale_id is not None else None
        if sale is None and invoice_id is not None:
            try:
                row = self.connection.execute(
                    "SELECT id FROM sales WHERE invoice_no = ? LIMIT 1", (invoice_id,)
                ).fetchone()
                sale = self.get_sale_by_id(row["id"]) if row is not None else None
            except (TypeError, ValueError, sqlite3.Error):
                return None
        if sale is None:
            return None

        receipt_data = sale.get("receipt_data") or {}
        created_at = str(sale.get("created_at") or "")
        items = []
        for item in sale.get("items") or []:
            quantity = float(item.get("quantity") or item.get("qty") or 0.0)
            unit_price = float(item.get("unit_price") or item.get("price") or 0.0)
            items.append({
                "name": str(item.get("item_name") or item.get("name") or "Custom Item"),
                "item_name": str(item.get("item_name") or item.get("name") or "Custom Item"),
                "qty": quantity,
                "quantity": quantity,
                "unit": str(item.get("unit") or "pcs"),
                "price": unit_price,
                "unit_price": unit_price,
                "discount": float(item.get("discount") or 0.0),
                "discount_percent": float(item.get("discount_percent") or 0.0),
                "total": float(item.get("total") or quantity * unit_price),
                "product_id": item.get("product_id"),
                "barcode": item.get("barcode"),
            })

        return {
            "invoice_no": str(sale.get("invoice_no") or invoice_id or "N/A"),
            "customer_name": str(sale.get("customer_name") or "Walk-in Customer"),
            "customer_phone": str(sale.get("customer_phone") or ""),
            "invoice_date": created_at.split(" ", 1)[0],
            "invoice_time": created_at.split(" ", 1)[1] if " " in created_at else "",
            "sale_type": str(sale.get("billing_mode") or sale.get("sale_type") or "Retail").title(),
            "items": items,
            "gross_total": float(sale.get("gross_total") or sale.get("net_total") or 0.0),
            "subtotal": float(receipt_data.get("subtotal") or sale.get("gross_total") or 0.0),
            "cart_discount": float(sale.get("cart_discount") or sale.get("discount_amount") or 0.0),
            "net_total": float(sale.get("net_total") or sale.get("total_amount") or 0.0),
            "paid_amount": float(sale.get("paid_amount") or 0.0),
            "credit_amount": float(sale.get("credit_amount") or 0.0),
            "balance_due": max(0.0, float(sale.get("credit_amount") or 0.0)),
            "shop_info": receipt_data.get("shop_info") or {},
            "is_reprint": True,
        }

    def get_next_invoice_number(self, prefix: str = "BS") -> str:
        """Return the next invoice number for the given prefix, preserving the highest active suffix."""
        table_info = self.connection.execute("PRAGMA table_info(sales)").fetchall()
        columns = {row[1] for row in table_info}
        invoice_col = "invoice_no" if "invoice_no" in columns else "invoice_id" if "invoice_id" in columns else None
        if invoice_col is None:
            return f"{(prefix or 'BS').upper()}1"

        prefix = (prefix or "BS").upper().strip()
        if not prefix:
            prefix = "BS"

        values = self.connection.execute(
            f"SELECT {invoice_col} FROM sales WHERE {invoice_col} LIKE ?",
            (f"{prefix}%",),
        ).fetchall()

        numeric_suffixes: list[int] = []
        for row in values:
            raw_value = row[0] if isinstance(row, tuple) else row[invoice_col]
            text = str(raw_value or "").strip()
            match = re.search(rf"{re.escape(prefix)}(\d+)", text, flags=re.IGNORECASE)
            if match:
                numeric_suffixes.append(int(match.group(1)))

        next_number = max(numeric_suffixes) + 1 if numeric_suffixes else 1
        return f"{prefix}{next_number}"
