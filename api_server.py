import sqlite3
import json
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import List, Literal, Optional

from fastapi import FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from PySide6.QtWidgets import QApplication
from utils.db_path_resolver import get_db_connection, get_resource_path
from views.customer_window import CustomerWindow
from services.recycle_bin import ensure_recycle_bin_schema, soft_delete
from utils.delete_protection import PIN_ENABLED_SETTING, PIN_HASH_SETTING, verify_pin_hash

# Server ki bunyad rakh rahe hain
app = FastAPI(title="SuperPOS API Server")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def ensure_customers_table() -> None:
    """Create the API customer table and add its balance column if needed."""
    connection = get_db_connection()
    try:
        with connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS customers (
                    id INTEGER PRIMARY KEY,
                    name TEXT NOT NULL,
                    prefix_code TEXT UNIQUE,
                    balance REAL NOT NULL DEFAULT 0
                )
                """
            )
            columns = {
                row[1] for row in connection.execute("PRAGMA table_info(customers)")
            }
            if "balance" not in columns:
                connection.execute(
                    "ALTER TABLE customers ADD COLUMN balance REAL NOT NULL DEFAULT 0"
                )
            if "prefix_code" not in columns:
                connection.execute(
                    "ALTER TABLE customers ADD COLUMN prefix_code TEXT"
                )
            if "phone" not in columns:
                connection.execute("ALTER TABLE customers ADD COLUMN phone TEXT")
            if "current_balance" not in columns:
                connection.execute(
                    "ALTER TABLE customers ADD COLUMN current_balance REAL NOT NULL DEFAULT 0"
                )
            if "opening_balance" not in columns:
                connection.execute(
                    "ALTER TABLE customers ADD COLUMN opening_balance REAL NOT NULL DEFAULT 0"
                )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS invoice_counters (
                    counter_key TEXT PRIMARY KEY,
                    last_number INTEGER NOT NULL DEFAULT 0
                )
                """
            )
    finally:
        connection.close()


ensure_customers_table()


class ProductCreate(BaseModel):
    barcode: str
    name: str
    retail_price: float
    wholesale_price: float
    stock: int


class SaleItem(BaseModel):
    product_name: str
    qty: float
    unit_price: float
    discount: float = 0.0
    subtotal: float


class SaleCreate(BaseModel):
    customer_name: Optional[str] = ""
    mode: Literal["Wholesale", "Retail"]
    total_amount: float
    paid_amount: float
    remaining_balance: float
    print_type: Literal["Thermal", "A5"]
    items: List[SaleItem]


class EditedSaleItem(BaseModel):
    product_id: Optional[int] = None
    product_name: Optional[str] = None
    item_name: Optional[str] = None
    name: Optional[str] = None
    new_quantity: Optional[float] = None
    quantity: Optional[float] = None
    qty: Optional[float] = None
    price: Optional[float] = None
    unit_price: Optional[float] = None
    discount_percent: Optional[float] = None
    discount: Optional[float] = None

    @property
    def resolved_quantity(self) -> float:
        value = self.new_quantity
        if value is None:
            value = self.quantity if self.quantity is not None else self.qty
        if value is None:
            raise ValueError("Each item must include new_quantity, quantity, or qty.")
        return float(value)

    @property
    def resolved_price(self) -> float:
        value = self.price if self.price is not None else self.unit_price
        if value is None:
            raise ValueError("Each item must include price or unit_price.")
        return float(value)

    @property
    def resolved_name(self) -> str:
        return (self.product_name or self.item_name or self.name or "").strip()

    @property
    def resolved_discount(self) -> float:
        value = self.discount_percent if self.discount_percent is not None else self.discount
        return float(value or 0.0)


class SaleUpdateRequest(BaseModel):
    items: List[EditedSaleItem]
    paid_amount: Optional[float] = None


class RecoverySyncItem(BaseModel):
    customer_id: int
    amount: float
    salesman_name: Optional[str] = ""
    date: Optional[str] = None


class RecoverySyncRequest(BaseModel):
    recoveries: List[RecoverySyncItem]


class BarcodePrintRequest(BaseModel):
    product_id: int
    quantity: int = 1
    sticker_size: str = "30mm x 19mm"
    brand_font_size: int = 10
    product_font_size: int = 10
    barcode_font_size: int = 9
    price_font_size: int = 12
    secret_code: str = ""
    show_price: bool = True
    barcode_width: Optional[int] = None
    barcode_height: Optional[int] = None


def _read_shop_name() -> str:
    """Read the same shared shop setting used by the desktop POS."""
    connection = None
    try:
        connection = get_db_connection()
        row = connection.execute(
            "SELECT value FROM app_settings WHERE key = 'shop_name' LIMIT 1"
        ).fetchone()
        if row and str(row[0]).strip():
            return str(row[0]).strip()
    except sqlite3.Error:
        pass
    finally:
        if connection is not None:
            connection.close()

    try:
        with Path(get_resource_path("config.json")).open("r", encoding="utf-8") as config_file:
            return str(json.load(config_file).get("shop_name") or "Business Name").strip()
    except (OSError, TypeError, ValueError):
        return "Business Name"


def _parse_sticker_size(value: str) -> tuple[float, float]:
    match = re.search(r"(\d+(?:\.\d+)?)\s*mm?\s*[x×]\s*(\d+(?:\.\d+)?)", str(value or ""), re.IGNORECASE)
    if not match:
        return 30.0, 19.0
    return float(match.group(1)), float(match.group(2))

# Pehla test route (Yeh check karne ke liye ke server zinda hai ya nahi)
@app.get("/")
def read_root():
    return {"status": "success", "message": "SuperPOS API Server is Running!"}

# Ek aur route jo hum mobile app mein test karenge
@app.get("/ping")
def ping_server():
    return {"ping": "pong", "device": "Main PC"}


@app.get("/api/settings")
def get_settings():
    """Return branding values from the desktop POS settings store."""
    return {"status": "success", "shop_name": _read_shop_name()}


@app.post("/api/print_barcode")
def print_barcode(request: BarcodePrintRequest):
    """Print a mobile barcode job through the configured PC label printer."""
    if request.quantity < 1:
        raise HTTPException(status_code=400, detail="quantity must be at least 1")

    connection = None
    try:
        connection = get_db_connection()
        connection.row_factory = sqlite3.Row
        product = connection.execute(
            """
            SELECT id, COALESCE(barcode, '') AS barcode,
                   COALESCE(name, '') AS name,
                   COALESCE(retail_price, 0) AS retail_price
            FROM products
            WHERE id = ?
            """,
            (request.product_id,),
        ).fetchone()
    except sqlite3.Error as error:
        raise HTTPException(status_code=500, detail="Unable to read the product database.") from error
    finally:
        if connection is not None:
            connection.close()

    if product is None:
        raise HTTPException(status_code=404, detail="Product not found.")
    if not str(product["barcode"]).strip():
        raise HTTPException(status_code=400, detail="The selected product has no barcode.")

    app_qt = QApplication.instance()
    if app_qt is None:
        app_qt = QApplication(sys.argv)

    label_width_mm, label_height_mm = _parse_sticker_size(request.sticker_size)
    from utils.hardware_manager import HardwareManager

    printer = HardwareManager()
    success, printer_name = printer.print_barcode_sticker(
        str(product["barcode"]).strip(),
        str(product["name"]).strip() or "Product",
        float(product["retail_price"] or 0),
        copies=request.quantity,
        show_price=request.show_price,
        code_word=request.secret_code.strip(),
        label_width_mm=label_width_mm,
        label_height_mm=label_height_mm,
        brand_font_size=request.brand_font_size,
        product_font_size=request.product_font_size,
        barcode_font_size=request.barcode_font_size,
        price_font_size=request.price_font_size,
        barcode_width=request.barcode_width,
        barcode_height=request.barcode_height,
        brand_text=_read_shop_name(),
    )
    if not success:
        raise HTTPException(status_code=503, detail="The barcode could not be sent to a label printer.")

    return {
        "status": "success",
        "message": "Barcode print job sent.",
        "printer": printer_name,
        "product_id": request.product_id,
        "quantity": request.quantity,
    }


@app.get("/api/products")
def get_products():
    """Return the products currently stored in the SuperPOS database."""
    connection = None
    try:
        connection = get_db_connection()
        connection.row_factory = sqlite3.Row
        rows = connection.execute(
            """
            SELECT id, COALESCE(barcode, '') AS barcode,
                   COALESCE(name, '') AS name,
                   COALESCE(retail_price, 0) AS retail_price,
                   COALESCE(wholesale_price, 0) AS wholesale_price,
                   COALESCE(stock, 0) AS stock
            FROM products
            ORDER BY name COLLATE NOCASE
            """
        ).fetchall()
        products = [dict(row) for row in rows]
        return {"status": "success", "total": len(products), "data": products}
    except sqlite3.Error:
        return {"status": "error", "message": "Unable to fetch products from the database."}
    finally:
        if connection is not None:
            connection.close()


@app.get("/api/customers")
def get_customers():
    """Return all customers with balances, last payment metadata, and activity frequency."""
    connection = None
    try:
        connection = get_db_connection()
        connection.row_factory = sqlite3.Row

        def table_columns(table_name: str) -> set[str]:
            table = connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
                (table_name,),
            ).fetchone()
            if table is None:
                return set()
            return {row[1] for row in connection.execute(f"PRAGMA table_info({table_name})").fetchall()}

        payments_columns = table_columns("payments")
        has_payments_table = bool(payments_columns)

        rows = connection.execute(
            """
            SELECT c.id, c.name, COALESCE(c.phone, '') AS phone,
                   COALESCE(SUM(l.debit - l.credit), 0) AS current_balance
            FROM customers AS c
            LEFT JOIN customer_ledger AS l ON l.customer_id = c.id
            GROUP BY c.id, c.name, c.phone
            """
        ).fetchall()

        customers = []
        for row in rows:
            customer_id = int(row["id"])

            if has_payments_table:
                payment_amount_column = next(
                    (
                        column for column in ("amount", "amount_paid", "payment_amount", "paid_amount")
                        if column in payments_columns
                    ),
                    None,
                )
                payment_date_column = next(
                    (
                        column for column in ("date", "paid_at", "created_at", "transaction_date")
                        if column in payments_columns
                    ),
                    None,
                )
                payment_by_column = next(
                    (
                        column for column in ("salesman_name", "received_by", "paid_by")
                        if column in payments_columns
                    ),
                    None,
                )

                if payment_amount_column and payment_date_column:
                    payment_row = connection.execute(
                        f"""
                        SELECT
                            {payment_amount_column} AS amount,
                            {payment_date_column} AS payment_date,
                            {payment_by_column if payment_by_column else "''"} AS received_by
                        FROM payments
                        WHERE customer_id = ?
                        ORDER BY {payment_date_column} DESC, id DESC
                        LIMIT 1
                        """,
                        (customer_id,),
                    ).fetchone()
                else:
                    payment_row = None
            else:
                payment_row = connection.execute(
                    """
                    SELECT COALESCE(credit, 0) AS amount,
                           COALESCE(transaction_date, '') AS payment_date,
                           COALESCE(salesman_name, received_by, note, description, '') AS received_by
                    FROM customer_ledger
                    WHERE customer_id = ? AND COALESCE(credit, 0) > 0
                    ORDER BY transaction_date DESC, id DESC
                    LIMIT 1
                    """,
                    (customer_id,),
                ).fetchone()

            payment_amount = float(payment_row["amount"] or 0) if payment_row is not None else 0.0
            payment_date = str(payment_row["payment_date"] or "") if payment_row is not None else ""
            payment_received_by = str(payment_row["received_by"] or "") if payment_row is not None else ""

            sales_count = connection.execute(
                "SELECT COUNT(*) AS c FROM sales WHERE customer_id = ?",
                (customer_id,),
            ).fetchone()["c"]
            payment_count = connection.execute(
                """
                SELECT COUNT(*) AS c
                FROM payments
                WHERE customer_id = ?
                """ if has_payments_table else """
                SELECT COUNT(*) AS c
                FROM customer_ledger
                WHERE customer_id = ? AND COALESCE(credit, 0) > 0
                """,
                (customer_id,),
            ).fetchone()["c"]

            transaction_frequency = int((sales_count or 0) + (payment_count or 0))

            customers.append(
                {
                    "id": row["id"],
                    "name": row["name"],
                    "phone": row["phone"],
                    "current_balance": float(row["current_balance"] or 0),
                    "last_payment_amount": payment_amount,
                    "last_payment_date": payment_date,
                    "last_payment_received_by": payment_received_by,
                    "transaction_frequency": transaction_frequency,
                }
            )

        customers.sort(key=lambda item: item["transaction_frequency"], reverse=True)

        return {"status": "success", "total": len(customers), "data": customers}
    except sqlite3.Error as error:
        raise HTTPException(status_code=500, detail="Unable to fetch customer accounts.") from error
    finally:
        if connection is not None:
            connection.close()


@app.get("/api/customers/{customer_id}/ledger")
def get_customer_ledger(customer_id: int):
    """Return a customer's complete, chronologically ordered account history."""
    connection = None
    try:
        connection = get_db_connection()
        connection.row_factory = sqlite3.Row

        def table_columns(table_name: str) -> set[str]:
            table = connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
                (table_name,),
            ).fetchone()
            if table is None:
                return set()
            return {
                row[1]
                for row in connection.execute(f"PRAGMA table_info({table_name})").fetchall()
            }

        def first_existing_table(*table_names: str) -> tuple[str | None, set[str]]:
            for table_name in table_names:
                columns = table_columns(table_name)
                if columns:
                    return table_name, columns
            return None, set()

        customer = connection.execute(
            """
            SELECT id, name, COALESCE(phone, '') AS phone,
                   COALESCE(opening_balance, 0) AS opening_balance
            FROM customers
            WHERE id = ?
            """,
            (customer_id,),
        ).fetchone()
        if customer is None:
            raise HTTPException(status_code=404, detail="Customer not found.")

        payments_table, payments_columns = first_existing_table("payments")
        if payments_table and "customer_id" in payments_columns:
            payment_amount_column = next(
                (
                    column
                    for column in ("amount", "amount_paid", "payment_amount", "paid_amount")
                    if column in payments_columns
                ),
                None,
            )
            if payment_amount_column:
                payment_total_sql = f"""
                    SELECT COALESCE(SUM({payment_amount_column}), 0) AS payment_total
                    FROM {payments_table}
                    WHERE customer_id = ?
                """
                payment_query_params = (customer_id,)
            else:
                payment_total_sql = "SELECT 0 AS payment_total"
                payment_query_params = ()
        else:
            # Payments are stored as customer_ledger credits in this application.
            payment_total_sql = """
                SELECT COALESCE(SUM(credit), 0) AS payment_total
                FROM customer_ledger
                WHERE customer_id = ?
                  AND credit > 0
                  AND LOWER(COALESCE(note, description, '')) NOT LIKE '%return%'
            """
            payment_query_params = (customer_id,)

        balance = connection.execute(
            f"""
            WITH initial_balance AS (
                SELECT
                    COALESCE(c.opening_balance, 0) +
                    COALESCE(SUM(
                        CASE
                            WHEN LOWER(COALESCE(l.note, l.description, '')) LIKE '%previous%'
                              OR LOWER(COALESCE(l.note, l.description, '')) LIKE '%opening%'
                              OR LOWER(COALESCE(l.invoice_no, '')) = 'opening balance'
                            THEN COALESCE(l.debit, 0) - COALESCE(l.credit, 0)
                            ELSE 0
                        END
                    ), 0) AS opening_balance
                FROM customers AS c
                LEFT JOIN customer_ledger AS l ON l.customer_id = c.id
                WHERE c.id = ?
                GROUP BY c.id, c.opening_balance
            ), invoice_totals AS (
                SELECT COALESCE(SUM(COALESCE(total_amount, net_total, 0)), 0) AS invoice_total
                FROM sales
                WHERE customer_id = ?
            ), payment_totals AS (
                {payment_total_sql}
            )
            SELECT
                initial_balance.opening_balance,
                invoice_totals.invoice_total,
                payment_totals.payment_total,
                initial_balance.opening_balance +
                    invoice_totals.invoice_total - payment_totals.payment_total
                    AS outstanding_balance
            FROM initial_balance
            CROSS JOIN invoice_totals
            CROSS JOIN payment_totals
            """,
            (customer_id, customer_id, *payment_query_params),
        ).fetchone()

        sales_columns = table_columns("sales")
        salesman_expression = (
            "COALESCE(s.cashier_username, '')" if "cashier_username" in sales_columns else "''"
        )
        bills = connection.execute(
            f"""
            SELECT s.id AS sale_id, s.invoice_no AS invoice_id, s.created_at AS date,
                   {salesman_expression} AS salesman_name,
                   COALESCE(s.total_amount, s.net_total, 0) AS total_amount,
                   si.id AS item_id,
                     COALESCE(p.name, si.item_name, 'Item') AS product_name,
                     COALESCE(si.item_name, p.name, 'Item') AS item_name,
                   COALESCE(si.quantity, 0) AS quantity,
                   COALESCE(si.unit_price, 0) AS unit_price,
                   COALESCE(si.total, 0) AS item_total
            FROM sales AS s
            LEFT JOIN sale_items AS si ON si.sale_id = s.id
                 LEFT JOIN products AS p ON p.id = si.product_id
            WHERE s.customer_id = ?
            ORDER BY s.created_at, s.id, si.id
            """,
            (customer_id,),
        ).fetchall()

        bill_records = []
        bills_by_sale_id: dict[int, dict] = {}
        for row in bills:
            bill = bills_by_sale_id.setdefault(
                row["sale_id"],
                {
                    "invoice_id": row["invoice_id"],
                    "bill_number": row["invoice_id"],
                    "date": row["date"],
                    "salesman_name": row["salesman_name"],
                    "total_amount": float(row["total_amount"] or 0),
                    "items": [],
                },
            )
            if row["item_id"] is not None:
                bill["items"].append(
                    {
                        "product_name": row["product_name"],
                        "item_name": row["item_name"],
                        "quantity": float(row["quantity"] or 0),
                        "unit_price": float(row["unit_price"] or 0),
                        "total": float(row["item_total"] or 0),
                    }
                )
        bill_records = list(bills_by_sale_id.values())

        ledger_columns = table_columns("customer_ledger")
        received_by_expression = (
            "COALESCE(received_by, '')" if "received_by" in ledger_columns else "''"
        )
        payments = connection.execute(
            f"""
            SELECT transaction_date AS date, credit AS amount_paid,
                   COALESCE(note, description, '') AS remarks,
                   {received_by_expression} AS received_by
            FROM customer_ledger
                        WHERE customer_id = ? AND COALESCE(credit, 0) > 0
                            AND LOWER(COALESCE(note, description, '')) NOT LIKE '%return%'
            ORDER BY transaction_date, id
            """,
            (customer_id,),
        ).fetchall()

        returns = []
        return_table, return_columns = first_existing_table("sale_returns")
        if return_table and {"sale_id", "return_date", "return_amount"}.issubset(return_columns):
            processed_by_expression = (
                "COALESCE(sr.processed_by, '')" if "processed_by" in return_columns else "''"
            )
            return_rows = connection.execute(
                f"""
                SELECT sr.return_date AS date, s.invoice_no AS invoice_id,
                       COALESCE(sr.return_quantity, 0) AS quantity,
                       COALESCE(sr.return_amount, 0) AS amount,
                       {processed_by_expression} AS processed_by,
                       COALESCE(si.item_name, 'Item') AS item_name
                FROM {return_table} AS sr
                JOIN sales AS s ON s.id = sr.sale_id
                LEFT JOIN sale_items AS si ON si.id = sr.sale_item_id
                WHERE s.customer_id = ?
                ORDER BY sr.return_date, sr.id
                """,
                (customer_id,),
            ).fetchall()
            returns = [
                {
                    "date": row["date"],
                    "invoice_id": row["invoice_id"],
                    "item_name": row["item_name"],
                    "quantity": float(row["quantity"] or 0),
                    "amount": float(row["amount"] or 0),
                    "processed_by": row["processed_by"],
                }
                for row in return_rows
            ]

        borrowed_cash = []
        loan_table, loan_columns = first_existing_table(
            "borrowed_cash", "cash_loans", "customer_loans"
        )
        if loan_table and "customer_id" in loan_columns:
            date_column = next(
                (column for column in ("date", "loan_date", "created_at") if column in loan_columns),
                None,
            )
            amount_column = next(
                (column for column in ("amount", "loan_amount", "cash_amount") if column in loan_columns),
                None,
            )
            if date_column and amount_column:
                recipient_column = next(
                    (column for column in ("given_by", "received_by", "created_by") if column in loan_columns),
                    None,
                )
                recipient_expression = f"COALESCE({recipient_column}, '')" if recipient_column else "''"
                loan_rows = connection.execute(
                    f"""
                    SELECT {date_column} AS date, {amount_column} AS amount,
                           {recipient_expression} AS given_by
                    FROM {loan_table}
                    WHERE customer_id = ?
                    ORDER BY {date_column}, rowid
                    """,
                    (customer_id,),
                ).fetchall()
                borrowed_cash = [
                    {
                        "date": row["date"],
                        "amount": float(row["amount"] or 0),
                        "given_by": row["given_by"],
                    }
                    for row in loan_rows
                ]

        transactions = [
            {**bill, "type": "bill", "amount": bill["total_amount"]}
            for bill in bill_records
        ]
        transactions.extend(
            {**dict(row), "type": "payment", "amount_paid": float(row["amount_paid"] or 0)}
            for row in payments
        )
        transactions.extend({**item, "type": "return", "amount": item["amount"]} for item in returns)
        transactions.extend({**item, "type": "borrowed_cash"} for item in borrowed_cash)
        transactions.sort(key=lambda item: (str(item.get("date") or ""), item["type"]))

        return {
            "status": "success",
            "customer_info": {
                "id": customer["id"],
                "name": customer["name"],
                "phone": customer["phone"],
                "opening_balance": float(balance["opening_balance"] or 0),
                "outstanding_balance": float(balance["outstanding_balance"] or 0),
                "total_outstanding_balance": float(balance["outstanding_balance"] or 0),
                "total_invoice_amount": float(balance["invoice_total"] or 0),
                "total_payments_received": float(balance["payment_total"] or 0),
            },
            "bills": bill_records,
            "payments": [
                {
                    "date": row["date"],
                    "amount_paid": float(row["amount_paid"] or 0),
                    "remarks": row["remarks"],
                    "received_by": row["received_by"],
                }
                for row in payments
            ],
            "returns": returns,
            "borrowed_cash": borrowed_cash,
            "transactions": transactions,
        }
    except HTTPException:
        raise
    except sqlite3.Error as error:
        raise HTTPException(status_code=500, detail="Unable to fetch the customer ledger.") from error
    finally:
        if connection is not None:
            connection.close()


@app.post("/api/recoveries/sync")
def sync_recoveries(request: RecoverySyncRequest):
    """Persist customer recovery payments and reduce the customer balance."""
    if not request.recoveries:
        return {"status": "success", "synced": 0, "message": "No recoveries to sync."}

    connection = None
    synced_count = 0
    try:
        connection = get_db_connection()
        connection.row_factory = sqlite3.Row

        def table_columns(table_name: str) -> set[str]:
            table = connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
                (table_name,),
            ).fetchone()
            if table is None:
                return set()
            return {row[1] for row in connection.execute(f"PRAGMA table_info({table_name})").fetchall()}

        ledger_columns = table_columns("customer_ledger")
        if "salesman_name" not in ledger_columns:
            connection.execute("ALTER TABLE customer_ledger ADD COLUMN salesman_name TEXT")
        if "received_by" not in ledger_columns and "salesman_name" in ledger_columns:
            connection.execute("ALTER TABLE customer_ledger ADD COLUMN received_by TEXT")

        payment_table = "payments"
        payment_columns = table_columns(payment_table)
        if payment_columns:
            if "salesman_name" not in payment_columns:
                connection.execute(f"ALTER TABLE {payment_table} ADD COLUMN salesman_name TEXT")
            if "date" not in payment_columns and "transaction_date" not in payment_columns:
                connection.execute(f"ALTER TABLE {payment_table} ADD COLUMN date TEXT")

        customer_columns = table_columns("customers")
        with connection:
            for item in request.recoveries:
                amount = float(item.amount or 0)
                if amount <= 0:
                    continue

                customer_id = int(item.customer_id)
                customer = connection.execute(
                    "SELECT id FROM customers WHERE id = ? LIMIT 1",
                    (customer_id,),
                ).fetchone()
                if customer is None:
                    raise HTTPException(status_code=404, detail=f"Customer {customer_id} not found.")

                event_date = str(item.date or datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
                salesman_name = str(item.salesman_name or "").strip() or "API"
                payment_note = f"Recovery from {salesman_name}"

                ledger_columns = table_columns("customer_ledger")
                if ledger_columns:
                    if "salesman_name" in ledger_columns:
                        connection.execute(
                            """
                            INSERT INTO customer_ledger (
                                customer_id, transaction_date, invoice_no,
                                debit, credit, note, description, salesman_name
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                customer_id,
                                event_date,
                                f"RECOVERY-{customer_id}-{datetime.now().strftime('%Y%m%d%H%M%S')}",
                                0.0,
                                amount,
                                payment_note,
                                payment_note,
                                salesman_name,
                            ),
                        )
                    else:
                        connection.execute(
                            """
                            INSERT INTO customer_ledger (
                                customer_id, transaction_date, invoice_no,
                                debit, credit, note, description, received_by
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                customer_id,
                                event_date,
                                f"RECOVERY-{customer_id}-{datetime.now().strftime('%Y%m%d%H%M%S')}",
                                0.0,
                                amount,
                                payment_note,
                                payment_note,
                                salesman_name,
                            ),
                        )

                if payment_columns:
                    payment_amount_column = next(
                        (
                            column
                            for column in ("amount", "paid_amount", "payment_amount", "amount_paid")
                            if column in payment_columns
                        ),
                        None,
                    )
                    if payment_amount_column:
                        payment_date_column = next(
                            (
                                column
                                for column in ("date", "created_at", "paid_at", "transaction_date")
                                if column in payment_columns
                            ),
                            None,
                        )
                        insert_fields = ["customer_id"]
                        insert_values = [customer_id]

                        if payment_amount_column:
                            insert_fields.append(payment_amount_column)
                            insert_values.append(amount)
                        if payment_date_column:
                            insert_fields.append(payment_date_column)
                            insert_values.append(event_date)
                        if "salesman_name" in payment_columns:
                            insert_fields.append("salesman_name")
                            insert_values.append(salesman_name)
                        if "note" in payment_columns:
                            insert_fields.append("note")
                            insert_values.append(payment_note)
                        if "description" in payment_columns:
                            insert_fields.append("description")
                            insert_values.append(payment_note)

                        placeholders = ", ".join("?" for _ in insert_values)
                        fields_sql = ", ".join(insert_fields)
                        connection.execute(
                            f"INSERT INTO {payment_table} ({fields_sql}) VALUES ({placeholders})",
                            tuple(insert_values),
                        )

                for column_name in ("balance", "current_balance"):
                    if column_name in customer_columns:
                        connection.execute(
                            f"UPDATE customers SET {column_name} = COALESCE({column_name}, 0) - ? WHERE id = ?",
                            (amount, customer_id),
                        )

                synced_count += 1

        return {
            "status": "success",
            "synced": synced_count,
            "message": f"{synced_count} recoveries synced successfully.",
        }
    except HTTPException:
        raise
    except sqlite3.Error as error:
        raise HTTPException(status_code=500, detail="Unable to sync recoveries.") from error
    finally:
        if connection is not None:
            connection.close()


@app.post("/api/products")
def create_product(product: ProductCreate):
    """Save a new product to the SuperPOS database."""
    connection = None
    try:
        connection = get_db_connection()
        with connection:
            connection.execute(
                """
                INSERT INTO products (barcode, name, retail_price, wholesale_price, stock)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    product.barcode,
                    product.name,
                    product.retail_price,
                    product.wholesale_price,
                    product.stock,
                ),
            )
        return {"message": "Product added successfully!"}
    finally:
        if connection is not None:
            connection.close()


@app.put("/api/products/{id}")
def update_product(id: int, product: ProductCreate):
    """Update an existing product in the SuperPOS database."""
    connection = None
    try:
        connection = get_db_connection()
        with connection:
            connection.execute(
                """
                UPDATE products
                SET name = ?, barcode = ?, retail_price = ?, wholesale_price = ?, stock = ?
                WHERE id = ?
                """,
                (
                    product.name,
                    product.barcode,
                    product.retail_price,
                    product.wholesale_price,
                    product.stock,
                    id,
                ),
            )
        return {"message": "Product updated successfully!"}
    finally:
        if connection is not None:
            connection.close()


@app.delete("/api/products/{id}")
def delete_product(id: int, delete_pin: Optional[str] = Header(default=None, alias="X-Delete-PIN")):
    """Move a product to the Recycle Bin, requiring the configured PIN when enabled."""
    connection = None
    try:
        connection = get_db_connection()
        connection.execute(
            "CREATE TABLE IF NOT EXISTS app_settings (key TEXT PRIMARY KEY, value TEXT)"
        )
        ensure_recycle_bin_schema(connection)
        enabled = connection.execute(
            "SELECT value FROM app_settings WHERE key = ?", (PIN_ENABLED_SETTING,)
        ).fetchone()
        if enabled and str(enabled[0] or "").lower() == "true":
            stored_hash = connection.execute(
                "SELECT value FROM app_settings WHERE key = ?", (PIN_HASH_SETTING,)
            ).fetchone()
            if not delete_pin or not stored_hash or not verify_pin_hash(delete_pin, str(stored_hash[0] or "")):
                raise HTTPException(status_code=403, detail="A valid X-Delete-PIN header is required.")
        row = connection.execute(
            "SELECT name FROM products WHERE id = ?", (id,)
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Product not found.")
        with connection:
            soft_delete(
                connection,
                entity_type="Product",
                table="products",
                record_id=id,
                summary=str(row[0] or ""),
            )
        return {"message": "Product moved to the 30-day Recycle Bin."}
    finally:
        if connection is not None:
            connection.close()


@app.post("/api/sales")
def create_sale(sale: SaleCreate):
    """Complete a sale, update inventory and record any customer credit."""
    connection = None
    try:
        connection = get_db_connection()
        connection.row_factory = sqlite3.Row
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        customer_id = None
        customer_name = sale.customer_name.strip() if sale.customer_name else None

        with connection:
            if customer_name:
                customer = connection.execute(
                    "SELECT id FROM customers WHERE name = ? LIMIT 1",
                    (customer_name,),
                ).fetchone()
                if customer is not None:
                    customer_id = customer[0]
                else:
                    customer_id = connection.execute(
                        "INSERT INTO customers (name, prefix_code, balance) VALUES (?, ?, ?)",
                        (customer_name, None, 0.0),
                    ).lastrowid

            invoice_context = CustomerWindow.__new__(CustomerWindow)
            invoice_context.connection = connection
            invoice_context._assign_missing_prefixes()
            invoice_no = invoice_context.next_invoice_number(
                customer_id if sale.remaining_balance > 0 else None
            )

            sale_id = connection.execute(
                """
                INSERT INTO sales (
                    invoice_no, customer_id, customer_name, is_khata, billing_mode,
                    gross_total, cart_discount, net_total, total_amount,
                    paid_amount, credit_amount, printed_format, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    invoice_no,
                    customer_id,
                    customer_name,
                    int(sale.remaining_balance > 0),
                    sale.mode,
                    sale.total_amount,
                    0.0,
                    sale.total_amount,
                    sale.total_amount,
                    sale.paid_amount,
                    sale.remaining_balance,
                    sale.print_type,
                    timestamp,
                ),
            ).lastrowid

            for item in sale.items:
                product = connection.execute(
                    "SELECT id, barcode, buy_price FROM products WHERE name = ? LIMIT 1",
                    (item.product_name,),
                ).fetchone()
                if product is None:
                    raise ValueError(f"Product not found: {item.product_name}")

                connection.execute(
                    """
                    INSERT INTO sale_items (
                        sale_id, product_id, barcode, item_name, unit_price,
                        quantity, discount, total, cost_price
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        sale_id,
                        product[0],
                        product[1],
                        item.product_name,
                        item.unit_price,
                        item.qty,
                        item.discount,
                        item.subtotal,
                        product[2] or 0.0,
                    ),
                )
                connection.execute(
                    "UPDATE products SET stock = stock - ? WHERE id = ?",
                    (item.qty, product[0]),
                )

            if customer_id is not None and sale.remaining_balance > 0:
                description = f"API Sale #{invoice_no}"
                connection.execute(
                    """
                    INSERT INTO customer_ledger (
                        customer_id, transaction_date, invoice_no,
                        debit, credit, note, description
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        customer_id,
                        timestamp,
                        invoice_no,
                        sale.remaining_balance,
                        0.0,
                        description,
                        description,
                    ),
                )
                connection.execute(
                    "UPDATE customers SET balance = COALESCE(balance, 0) + ? WHERE id = ?",
                    (sale.remaining_balance, customer_id),
                )

        try:
            if sale.print_type == "Thermal":
                from views.thermal_printer import print_thermal_receipt
            else:
                from views.a5_invoice_printer import print_a5_invoice

            config_path = Path(get_resource_path("config.json"))
            try:
                with config_path.open("r", encoding="utf-8") as config_file:
                    settings = json.load(config_file)
            except (OSError, TypeError, ValueError):
                settings = {}
            shop_info = {
                "shop_name": settings.get("shop_name", ""),
                "branch_location": settings.get("branch_name", ""),
                "shop_address": settings.get("address", ""),
                "shop_phone": settings.get("phone_numbers", ""),
                "receipt_header_notes": settings.get("receipt_header", ""),
                "receipt_footer_notes": settings.get("receipt_footer", ""),
            }
            receipt_items = [
                {
                    "name": item.product_name,
                    "qty": item.qty,
                    "quantity": item.qty,
                    "price": item.unit_price,
                    "unit_price": item.unit_price,
                    "discount_percent": 0.0,
                    "disc_pct": 0.0,
                    "disc_amount": 0.0,
                    "total": item.subtotal,
                    "category": "",
                }
                for item in sale.items
            ]
            receipt_total = sum(item["total"] for item in receipt_items)
            app_qt = QApplication.instance()
            if app_qt is None:
                app_qt = QApplication(sys.argv)

            if sale.print_type == "Thermal":
                thermal_printer_name = str(settings.get("thermal_printer") or "").strip()
                print_thermal_receipt(
                    {
                        "invoice_no": invoice_no,
                        "customer": customer_name or "Walk-in Customer",
                        "date": timestamp,
                        "items": receipt_items,
                        "gross": receipt_total,
                        "discount": 0.0,
                        "net": receipt_total,
                        "paid_amount": sale.paid_amount,
                        "balance_due": sale.remaining_balance,
                        "credit_amount": sale.remaining_balance,
                        "shop_info": shop_info,
                    },
                    printer_name=thermal_printer_name,
                )
            else:
                print_a5_invoice(
                    {
                        "invoice_no": invoice_no,
                        "customer_name": customer_name or "Walk-in Customer",
                        "customer_phone": "N/A",
                        "cashier_name": "API",
                        "sale_type": sale.mode,
                        "items": receipt_items,
                        "gross_total": receipt_total,
                        "cart_discount": 0.0,
                        "net_total": receipt_total,
                        "paid_amount": sale.paid_amount,
                        "balance_due": sale.remaining_balance,
                        "credit_amount": sale.remaining_balance,
                        "shop_info": shop_info,
                    }
                )
        except Exception as printing_error:
            print(f"Desktop receipt printing skipped: {printing_error}")

        return {"message": "Sale completed, Khata updated, and Print command sent!"}
    finally:
        if connection is not None:
            connection.close()


@app.post("/api/sales/{invoice_id}/update")
def update_sale(invoice_id: str, request: SaleUpdateRequest):
    """Update an invoice's quantities/prices and keep inventory in sync."""
    connection = None
    try:
        connection = get_db_connection()
        connection.row_factory = sqlite3.Row

        try:
            resolved_items = [
                {
                    "payload": item,
                    "product_id": item.product_id,
                    "quantity": item.resolved_quantity,
                    "price": item.resolved_price,
                    "discount_percent": item.resolved_discount,
                    "product_name": item.resolved_name,
                }
                for item in request.items
            ]
        except (TypeError, ValueError) as error:
            raise HTTPException(status_code=400, detail=str(error)) from error

        if any(
            item["quantity"] < 0
            or item["price"] < 0
            or item["discount_percent"] < 0
            or item["discount_percent"] > 100
            for item in resolved_items
        ):
            raise HTTPException(
                status_code=400,
                detail="Quantities, prices, and discounts must be valid non-negative values; discounts cannot exceed 100%.",
            )
        if request.paid_amount is not None and request.paid_amount < 0:
            raise HTTPException(status_code=400, detail="Paid amount cannot be negative.")

        product_ids = [item["product_id"] for item in resolved_items if item["product_id"] is not None]
        if len(product_ids) != len(set(product_ids)):
            raise HTTPException(status_code=400, detail="Each product may appear only once in items.")
        custom_names = [
            item["product_name"].casefold()
            for item in resolved_items
            if item["product_id"] is None and item["product_name"]
        ]
        if len(custom_names) != len(set(custom_names)):
            raise HTTPException(status_code=400, detail="Each custom item name may appear only once in items.")

        sale = connection.execute(
            """
            SELECT id, invoice_no, customer_id, paid_amount, credit_amount
            FROM sales
            WHERE invoice_no = ?
            LIMIT 1
            """,
            (invoice_id,),
        ).fetchone()
        if sale is None:
            raise HTTPException(status_code=404, detail="Invoice not found.")

        existing_items = connection.execute(
            """
            SELECT id, product_id, item_name, barcode, unit_price, quantity,
                     discount, discount_percent, cost_price
            FROM sale_items
            WHERE sale_id = ?
            ORDER BY id
            """,
            (sale["id"],),
        ).fetchall()
        existing_by_product = {
            row["product_id"]: row
            for row in existing_items
            if row["product_id"] is not None
        }
        existing_custom_by_name = {
            str(row["item_name"] or "").strip().casefold(): row
            for row in existing_items
            if row["product_id"] is None
        }

        products = {}
        if product_ids:
            placeholders = ", ".join("?" for _ in product_ids)
            product_rows = connection.execute(
                f"""
                SELECT id, name, barcode, buy_price
                FROM products
                WHERE id IN ({placeholders})
                """,
                product_ids,
            ).fetchall()
            products = {row["id"]: row for row in product_rows}
        missing_products = [product_id for product_id in product_ids if product_id not in products]
        if missing_products:
            raise HTTPException(
                status_code=400,
                detail=f"Product not found: {missing_products[0]}",
            )

        requested_by_product = {
            item["product_id"]: item
            for item in resolved_items
            if item["product_id"] is not None
        }
        requested_custom_names = {
            item["product_name"].casefold()
            for item in resolved_items
            if item["product_id"] is None and item["product_name"]
        }
        gross_total = sum(item["quantity"] * item["price"] for item in resolved_items)
        updated_total = sum(
            item["quantity"]
            * item["price"]
            * (1 - item["discount_percent"] / 100)
            for item in resolved_items
        )
        paid_amount = (
            float(request.paid_amount)
            if request.paid_amount is not None
            else float(sale["paid_amount"] or 0)
        )
        paid_amount = min(paid_amount, updated_total)
        credit_amount = max(0.0, updated_total - paid_amount)

        with connection:
            # Restore quantities for lines removed from the edited invoice.
            for old_item in existing_items:
                old_product_id = old_item["product_id"]
                old_custom_name = str(old_item["item_name"] or "").strip().casefold()
                item_was_requested = (
                    old_product_id in requested_by_product
                    if old_product_id is not None
                    else old_custom_name in requested_custom_names
                )
                if not item_was_requested:
                    if old_product_id is not None:
                        connection.execute(
                            "UPDATE products SET stock = stock + ? WHERE id = ?",
                            (float(old_item["quantity"] or 0), old_product_id),
                        )
                    connection.execute("DELETE FROM sale_items WHERE id = ?", (old_item["id"],))

            for item in resolved_items:
                product_id = item["product_id"]
                product = products.get(product_id) if product_id is not None else None
                custom_name = item["product_name"] or "Custom Item"
                old_item = (
                    existing_by_product.get(product_id)
                    if product_id is not None
                    else existing_custom_by_name.get(custom_name.casefold())
                )
                old_quantity = float(old_item["quantity"] or 0) if old_item else 0.0
                quantity_delta = item["quantity"] - old_quantity

                # Positive delta consumes stock; negative delta returns it.
                if quantity_delta and product_id is not None:
                    connection.execute(
                        "UPDATE products SET stock = stock - ? WHERE id = ?",
                        (quantity_delta, product_id),
                    )

                line_total = item["quantity"] * item["price"]
                line_total *= 1 - item["discount_percent"] / 100
                if old_item is not None:
                    if item["quantity"] == 0:
                        connection.execute("DELETE FROM sale_items WHERE id = ?", (old_item["id"],))
                    else:
                        connection.execute(
                            """
                            UPDATE sale_items
                            SET item_name = ?, barcode = ?, unit_price = ?, quantity = ?,
                                discount_percent = ?, total = ?
                            WHERE id = ?
                            """,
                            (
                                product["name"] if product is not None else custom_name,
                                product["barcode"] if product is not None else None,
                                item["price"],
                                item["quantity"],
                                item["discount_percent"],
                                line_total,
                                old_item["id"],
                            ),
                        )
                elif item["quantity"] > 0:
                    connection.execute(
                        """
                        INSERT INTO sale_items (
                            sale_id, product_id, barcode, item_name, unit_price,
                            quantity, discount, discount_percent, total, cost_price
                        ) VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?, ?)
                        """,
                        (
                            sale["id"],
                            product_id,
                            product["barcode"] if product is not None else None,
                            product["name"] if product is not None else custom_name,
                            item["price"],
                            item["quantity"],
                            item["discount_percent"],
                            line_total,
                            product["buy_price"] if product is not None else 0.0,
                        ),
                    )

            connection.execute(
                """
                UPDATE sales
                SET total_amount = ?, net_total = ?, gross_total = ?,
                    cart_discount = ?, paid_amount = ?, credit_amount = ?
                WHERE id = ?
                """,
                (
                    updated_total,
                    updated_total,
                    gross_total,
                    max(0.0, gross_total - updated_total),
                    paid_amount,
                    credit_amount,
                    sale["id"],
                ),
            )

            if sale["customer_id"] is not None:
                ledger_entry = connection.execute(
                    """
                    SELECT id
                    FROM customer_ledger
                    WHERE customer_id = ? AND invoice_no = ?
                    ORDER BY id DESC
                    LIMIT 1
                    """,
                    (sale["customer_id"], sale["invoice_no"]),
                ).fetchone()
                ledger_note = f"Bill #{sale['invoice_no']} (updated)"
                if ledger_entry is None and (updated_total > 0 or paid_amount > 0):
                    connection.execute(
                        """
                        INSERT INTO customer_ledger (
                            customer_id, transaction_date, invoice_no, debit, credit, note, description
                        ) VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            sale["customer_id"],
                            datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                            sale["invoice_no"],
                            updated_total,
                            paid_amount,
                            ledger_note,
                            ledger_note,
                        ),
                    )
                elif ledger_entry is not None:
                    connection.execute(
                        """
                        UPDATE customer_ledger
                        SET debit = ?, credit = ?, note = ?, description = ?
                        WHERE id = ?
                        """,
                        (
                            updated_total,
                            paid_amount,
                            ledger_note,
                            ledger_note,
                            ledger_entry["id"],
                        ),
                    )

            payments_exists = connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'payments'"
            ).fetchone()
            payments_columns = (
                {
                    row[1]
                    for row in connection.execute("PRAGMA table_info(payments)").fetchall()
                }
                if payments_exists
                else set()
            )
            if payments_columns:
                payment_amount_column = next(
                    (
                        column
                        for column in ("paid_amount", "amount_paid", "payment_amount", "amount")
                        if column in payments_columns
                    ),
                    None,
                )
                payment_match_column = next(
                    (
                        column
                        for column in ("invoice_id", "invoice_no", "sale_id")
                        if column in payments_columns
                    ),
                    None,
                )
                if payment_amount_column and payment_match_column:
                    payment_match_value = (
                        sale["id"] if payment_match_column == "sale_id" else sale["invoice_no"]
                    )
                    connection.execute(
                        f"UPDATE payments SET {payment_amount_column} = ? WHERE {payment_match_column} = ?",
                        (paid_amount, payment_match_value),
                    )

        return {
            "status": "success",
            "invoice_id": sale["invoice_no"],
            "total_amount": float(updated_total),
            "items": [
                {
                    "product_id": item["product_id"],
                    "product_name": item["product_name"] or "Custom Item",
                    "quantity": float(item["quantity"]),
                    "price": float(item["price"]),
                    "discount_percent": float(item["discount_percent"]),
                    "total": float(
                        item["quantity"]
                        * item["price"]
                        * (1 - item["discount_percent"] / 100)
                    ),
                }
                for item in resolved_items
                if item["quantity"] > 0
            ],
        }
    except HTTPException:
        raise
    except sqlite3.Error as error:
        raise HTTPException(status_code=500, detail="Unable to update the invoice.") from error
    finally:
        if connection is not None:
            connection.close()


def _print_invoice_with_existing_layout(invoice_id: str):
    """Reuse the desktop app's exact printer layout and ensure a Qt app exists."""
    connection = None
    try:
        connection = get_db_connection()
        connection.row_factory = sqlite3.Row
        sale = connection.execute(
            """
            SELECT s.*, COALESCE(c.name, s.customer_name, 'Walk-in Customer') AS resolved_customer_name,
                   COALESCE(c.phone, 'N/A') AS customer_phone
            FROM sales AS s
            LEFT JOIN customers AS c ON c.id = s.customer_id
            WHERE s.invoice_no = ?
            LIMIT 1
            """,
            (invoice_id,),
        ).fetchone()
        if sale is None:
            raise HTTPException(status_code=404, detail="Invoice not found.")

        item_rows = connection.execute(
            """
            SELECT COALESCE(p.name, si.item_name, 'Item') AS item_name,
                   si.quantity, si.unit_price, si.discount_percent, si.total
            FROM sale_items AS si
            LEFT JOIN products AS p ON p.id = si.product_id
            WHERE si.sale_id = ?
            ORDER BY si.id
            """,
            (sale["id"],),
        ).fetchall()
        config_path = Path(get_resource_path("config.json"))
        try:
            with config_path.open("r", encoding="utf-8") as config_file:
                settings = json.load(config_file)
        except (OSError, TypeError, ValueError):
            settings = {}

        print_type = str((sale["printed_format"] or sale["print_type"]) or "A5").strip().title()
        app = QApplication.instance() or QApplication(sys.argv)

        if print_type == "Thermal":
            from views.thermal_printer import print_thermal_receipt
            printer_name = str(settings.get("thermal_printer") or "").strip()
            print_thermal_receipt(
                {
                    "invoice_no": sale["invoice_no"],
                    "customer": sale["resolved_customer_name"],
                    "date": sale["created_at"],
                    "items": [
                        {
                            "name": row["item_name"],
                            "qty": float(row["quantity"] or 0),
                            "quantity": float(row["quantity"] or 0),
                            "price": float(row["unit_price"] or 0),
                            "unit_price": float(row["unit_price"] or 0),
                            "discount_percent": float(row["discount_percent"] or 0),
                            "disc_pct": float(row["discount_percent"] or 0),
                            "total": float(row["total"] or 0),
                        }
                        for row in item_rows
                    ],
                    "gross": float(sale["gross_total"] or 0),
                    "discount": float(sale["cart_discount"] or 0),
                    "net": float(sale["total_amount"] or sale["net_total"] or 0),
                    "paid_amount": float(sale["paid_amount"] or 0),
                    "balance_due": float(sale["credit_amount"] or 0),
                    "credit_amount": float(sale["credit_amount"] or 0),
                    "shop_info": {
                        "shop_name": settings.get("shop_name", ""),
                        "branch_location": settings.get("branch_name", ""),
                        "shop_address": settings.get("address", ""),
                        "shop_phone": settings.get("phone_numbers", ""),
                        "receipt_header_notes": settings.get("receipt_header", ""),
                        "receipt_footer_notes": settings.get("receipt_footer", ""),
                    },
                },
                printer_name=printer_name,
            )
            return {"status": "success", "invoice_id": sale["invoice_no"], "message": "Invoice sent to thermal printer."}

        from views.a5_invoice_printer import print_a5_invoice
        print_a5_invoice(
            {
                "invoice_no": sale["invoice_no"],
                "invoice_id": sale["invoice_no"],
                "customer_name": sale["resolved_customer_name"],
                "customer_phone": sale["customer_phone"],
                "cashier_name": sale["cashier_username"] or "API",
                "sale_type": sale["billing_mode"] or "Retail",
                "items": [
                    {
                        "name": row["item_name"],
                        "qty": float(row["quantity"] or 0),
                        "quantity": float(row["quantity"] or 0),
                        "price": float(row["unit_price"] or 0),
                        "unit_price": float(row["unit_price"] or 0),
                        "discount_percent": float(row["discount_percent"] or 0),
                        "disc_pct": float(row["discount_percent"] or 0),
                        "total": float(row["total"] or 0),
                    }
                    for row in item_rows
                ],
                "gross_total": float(sale["gross_total"] or 0),
                "cart_discount": float(sale["cart_discount"] or 0),
                "net_total": float(sale["total_amount"] or sale["net_total"] or 0),
                "paid_amount": float(sale["paid_amount"] or 0),
                "balance_due": float(sale["credit_amount"] or 0),
                "credit_amount": float(sale["credit_amount"] or 0),
                "shop_info": {
                    "shop_name": settings.get("shop_name", ""),
                    "branch_location": settings.get("branch_name", ""),
                    "shop_address": settings.get("address", ""),
                    "shop_phone": settings.get("phone_numbers", ""),
                    "receipt_header_notes": settings.get("receipt_header", ""),
                    "receipt_footer_notes": settings.get("receipt_footer", ""),
                },
            }
        )
        return {"status": "success", "invoice_id": sale["invoice_no"], "message": "Invoice sent to A5 printer."}
    except HTTPException:
        raise
    except Exception as error:
        raise HTTPException(status_code=503, detail="The invoice could not be printed.") from error
    finally:
        if connection is not None:
            connection.close()


@app.post("/api/print_receipt/{invoice_id}")
def print_receipt(invoice_id: str):
    """Print using the same desktop receipt layout as the main SuperPOS app."""
    return _print_invoice_with_existing_layout(invoice_id)


@app.post("/api/sales/{invoice_id}/print")
def print_sale(invoice_id: str):
    """Backward-compatible invoice print route using the existing desktop print layout."""
    return _print_invoice_with_existing_layout(invoice_id)
