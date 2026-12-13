from __future__ import annotations

import sqlite3

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDateEdit,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QHeaderView,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from db_helper import DB_PATH
from services.internal_accounts import (
    TRANSACTION_TYPES,
    account_rows,
    add_account_transaction,
    current_account_balance,
    ensure_internal_accounts_schema,
)
from services.recycle_bin import soft_delete
from utils.delete_protection import require_delete_pin


class InternalAccountsWindow(QWidget):
    """Manage owner, staff, partner, and cash accounts with running ledgers."""

    def __init__(self, db_manager=None, parent=None):
        super().__init__(parent)
        self.db = db_manager
        self.connection = db_manager.connection if db_manager is not None else sqlite3.connect(DB_PATH)
        self.connection.row_factory = sqlite3.Row
        self._owns_connection = db_manager is None
        ensure_internal_accounts_schema(self.connection)
        self.selected_account_id: int | None = None
        self.setWindowTitle("Internal Accounts / Cash & Staff Ledger")
        self.resize(1240, 760)
        self._build_ui()
        self.load_accounts()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        self.summary_label = QLabel("Account balances include opening balances and all ledger movements.")
        root.addWidget(self.summary_label)

        columns = QHBoxLayout()
        account_group = QGroupBox("Accounts")
        account_layout = QVBoxLayout(account_group)
        self.accounts_table = QTableWidget(0, 5)
        self.accounts_table.setHorizontalHeaderLabels(
            ["ID", "Person / Account", "Role / Type", "Opening Balance", "Current Balance"]
        )
        self.accounts_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.accounts_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.accounts_table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.accounts_table.setHorizontalScrollMode(QTableWidget.ScrollMode.ScrollPerPixel)
        self.accounts_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.accounts_table.horizontalHeader().setMinimumSectionSize(55)
        for column, width in enumerate((55, 220, 165, 205, 205)):
            self.accounts_table.setColumnWidth(column, width)
        self.accounts_table.itemSelectionChanged.connect(self._select_account)
        account_layout.addWidget(self.accounts_table)

        account_form_group = QGroupBox("Create / Update Account")
        account_form = QFormLayout(account_form_group)
        self.account_name_input = QLineEdit()
        self.account_type_input = QComboBox()
        self.account_type_input.addItems(
            ["Owner", "Main Cash", "Son / Apprentice", "Staff", "Partner", "Other"]
        )
        self.opening_balance_input = QDoubleSpinBox()
        self.opening_balance_input.setRange(-99_999_999, 99_999_999)
        self.opening_balance_input.setDecimals(2)
        self.opening_balance_input.setPrefix("Rs. ")
        account_form.addRow("Name:", self.account_name_input)
        account_form.addRow("Role / Type:", self.account_type_input)
        account_form.addRow("Opening Balance:", self.opening_balance_input)
        account_buttons = QHBoxLayout()
        save_account = QPushButton("Save Account")
        save_account.clicked.connect(self._save_account)
        clear_form = QPushButton("Clear")
        clear_form.clicked.connect(self._clear_account_form)
        account_buttons.addWidget(save_account)
        account_buttons.addWidget(clear_form)
        account_form.addRow(account_buttons)
        delete_account = QPushButton("Move Account to Recycle Bin")
        delete_account.setMinimumHeight(36)
        delete_account.clicked.connect(self._delete_account)
        account_form.addRow(delete_account)
        account_layout.addWidget(account_form_group)

        ledger_group = QGroupBox("Selected Account Ledger")
        ledger_layout = QVBoxLayout(ledger_group)
        self.ledger_balance_label = QLabel("Select an account to see its ledger.")
        ledger_layout.addWidget(self.ledger_balance_label)
        self.ledger_table = QTableWidget(0, 8)
        self.ledger_table.setHorizontalHeaderLabels(
            ["ID", "Date", "Transaction", "Party", "Notes / Remarks", "Debit", "Credit", "Balance"]
        )
        self.ledger_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.ledger_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.ledger_table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.ledger_table.setHorizontalScrollMode(QTableWidget.ScrollMode.ScrollPerPixel)
        self.ledger_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.ledger_table.horizontalHeader().setMinimumSectionSize(55)
        for column, width in enumerate((55, 160, 205, 145, 230, 105, 105, 125)):
            self.ledger_table.setColumnWidth(column, width)
        ledger_layout.addWidget(self.ledger_table)

        entry_group = QGroupBox("Record Cash, Salary, Advance, or Settlement")
        entry_form = QFormLayout(entry_group)
        self.transaction_type_input = QComboBox()
        self.transaction_type_input.addItems(TRANSACTION_TYPES)
        self.transaction_amount_input = QDoubleSpinBox()
        self.transaction_amount_input.setRange(0, 99_999_999)
        self.transaction_amount_input.setDecimals(2)
        self.transaction_amount_input.setPrefix("Rs. ")
        self.transaction_party_input = QLineEdit()
        self.transaction_party_input.setPlaceholderText("Customer, vendor, staff, or source")
        self.transaction_notes_input = QLineEdit()
        self.transaction_notes_input.setPlaceholderText("Remarks, salary period, or settlement detail")
        self.transaction_date_input = QDateEdit(calendarPopup=True, date=QDate.currentDate())
        self.transaction_date_input.setDisplayFormat("yyyy-MM-dd")
        entry_form.addRow("Transaction:", self.transaction_type_input)
        entry_form.addRow("Amount:", self.transaction_amount_input)
        entry_form.addRow("Party / Source:", self.transaction_party_input)
        entry_form.addRow("Notes:", self.transaction_notes_input)
        entry_form.addRow("Date:", self.transaction_date_input)
        entry_buttons = QHBoxLayout()
        add_entry = QPushButton("Post Ledger Entry")
        add_entry.setMinimumWidth(150)
        add_entry.setMinimumHeight(36)
        add_entry.clicked.connect(self._add_transaction)
        delete_entry = QPushButton("Move Entry to Recycle Bin")
        delete_entry.setMinimumWidth(185)
        delete_entry.setMinimumHeight(36)
        delete_entry.clicked.connect(self._delete_ledger_entry)
        entry_buttons.addWidget(add_entry)
        entry_buttons.addWidget(delete_entry)
        entry_form.addRow(entry_buttons)
        ledger_layout.addWidget(entry_group)

        columns.addWidget(account_group, 1)
        columns.addWidget(ledger_group, 2)
        root.addLayout(columns)

    def load_accounts(self) -> None:
        self.accounts_table.setRowCount(0)
        accounts = account_rows(self.connection)
        total = 0.0
        for account in accounts:
            row = self.accounts_table.rowCount()
            self.accounts_table.insertRow(row)
            total += account["balance"]
            values = (
                account["id"],
                account["name"],
                account["account_type"],
                account["opening_balance"],
                account["balance"],
            )
            for col, value in enumerate(values):
                text = f"{float(value):,.2f}" if col in (3, 4) else str(value)
                self.accounts_table.setItem(row, col, QTableWidgetItem(text))
        self.summary_label.setText(
            f"{len(accounts)} account(s) | Combined current balance: Rs. {total:,.2f}"
        )
        if self.selected_account_id is not None:
            self.load_ledger()

    def _select_account(self) -> None:
        selected = self.accounts_table.selectedItems()
        if not selected:
            return
        self.selected_account_id = int(self.accounts_table.item(selected[0].row(), 0).text())
        row = self.connection.execute(
            "SELECT name, account_type, opening_balance FROM internal_accounts WHERE id = ?",
            (self.selected_account_id,),
        ).fetchone()
        if row is not None:
            self.account_name_input.setText(row["name"])
            self.account_type_input.setCurrentText(row["account_type"])
            self.opening_balance_input.setValue(float(row["opening_balance"] or 0))
        self.load_ledger()

    def load_ledger(self) -> None:
        if self.selected_account_id is None:
            return
        rows = self.connection.execute(
            """
            SELECT id, transaction_date, transaction_type, party, notes, debit, credit
            FROM internal_account_ledger WHERE account_id = ?
            ORDER BY transaction_date, id
            """,
            (self.selected_account_id,),
        ).fetchall()
        self.ledger_table.setRowCount(0)
        account = self.connection.execute(
            "SELECT opening_balance FROM internal_accounts WHERE id = ?",
            (self.selected_account_id,),
        ).fetchone()
        if account is None:
            self.ledger_balance_label.setText("Select an account to see its ledger.")
            return
        balance = float(account["opening_balance"] or 0)
        for data in rows:
            balance += float(data["credit"] or 0) - float(data["debit"] or 0)
            row = self.ledger_table.rowCount()
            self.ledger_table.insertRow(row)
            values = [
                data["id"],
                data["transaction_date"],
                data["transaction_type"],
                data["party"],
                data["notes"],
                data["debit"],
                data["credit"],
                balance,
            ]
            for col, value in enumerate(values):
                text = f"{float(value):,.2f}" if col >= 5 else str(value or "")
                item = QTableWidgetItem(text)
                if col == 0:
                    item.setData(Qt.ItemDataRole.UserRole, int(data["id"]))
                self.ledger_table.setItem(row, col, item)
        current_balance = current_account_balance(self.connection, self.selected_account_id)
        self.ledger_balance_label.setText(
            f"Current balance: Rs. {current_balance:,.2f} "
            "(salary/receipts increase balance; advances, payments, and deductions reduce it)"
        )

    def _save_account(self) -> None:
        name = self.account_name_input.text().strip()
        if not name:
            QMessageBox.warning(self, "Account Name Required", "Enter a person or account name.")
            return
        try:
            with self.connection:
                if self.selected_account_id is None:
                    cursor = self.connection.execute(
                        """
                        INSERT INTO internal_accounts(name, account_type, opening_balance)
                        VALUES (?, ?, ?)
                        """,
                        (name, self.account_type_input.currentText(), self.opening_balance_input.value()),
                    )
                    self.selected_account_id = int(cursor.lastrowid)
                else:
                    self.connection.execute(
                        """
                        UPDATE internal_accounts SET name = ?, account_type = ?, opening_balance = ?
                        WHERE id = ?
                        """,
                        (
                            name,
                            self.account_type_input.currentText(),
                            self.opening_balance_input.value(),
                            self.selected_account_id,
                        ),
                    )
            self.load_accounts()
        except sqlite3.Error as error:
            QMessageBox.critical(self, "Account Error", f"Could not save account.\n{error}")

    def _add_transaction(self) -> None:
        if self.selected_account_id is None:
            QMessageBox.warning(self, "Select Account", "Select an account before posting a ledger entry.")
            return
        date = self.transaction_date_input.date().toString("yyyy-MM-dd")
        try:
            with self.connection:
                add_account_transaction(
                    self.connection,
                    self.selected_account_id,
                    self.transaction_type_input.currentText(),
                    self.transaction_amount_input.value(),
                    party=self.transaction_party_input.text(),
                    notes=self.transaction_notes_input.text(),
                    transaction_date=date,
                )
            self.transaction_amount_input.setValue(0)
            self.transaction_party_input.clear()
            self.transaction_notes_input.clear()
            self.load_accounts()
            self.load_ledger()
        except (sqlite3.Error, ValueError) as error:
            QMessageBox.critical(self, "Ledger Entry Error", f"Could not post ledger entry.\n{error}")

    def _delete_account(self) -> None:
        if self.selected_account_id is None:
            QMessageBox.warning(self, "Select Account", "Select an account to move to the Recycle Bin.")
            return
        account = self.connection.execute(
            "SELECT name FROM internal_accounts WHERE id = ?", (self.selected_account_id,)
        ).fetchone()
        if account is None:
            return
        if QMessageBox.question(
            self,
            "Move Account to Recycle Bin",
            f"Move '{account['name']}' and its ledger to the 30-day Recycle Bin?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        ) != QMessageBox.StandardButton.Yes:
            return
        if not require_delete_pin(self, self._get_db_manager()):
            return
        try:
            soft_delete(
                self.connection,
                entity_type="Internal account",
                table="internal_accounts",
                record_id=self.selected_account_id,
                summary=str(account["name"]),
                child_tables=(("internal_account_ledger", "account_id"),),
            )
            self.selected_account_id = None
            self._clear_account_form()
            self.load_accounts()
            self.ledger_table.setRowCount(0)
        except (sqlite3.Error, ValueError, LookupError) as error:
            QMessageBox.critical(self, "Delete Error", f"Could not move account to Recycle Bin.\n{error}")

    def _delete_ledger_entry(self) -> None:
        if self.selected_account_id is None or self.ledger_table.currentRow() < 0:
            QMessageBox.warning(self, "Select Entry", "Select an account ledger entry first.")
            return
        row = self.ledger_table.currentRow()
        entry_id = int(self.ledger_table.item(row, 0).data(Qt.ItemDataRole.UserRole))
        summary = " - ".join(
            self.ledger_table.item(row, col).text() for col in (2, 3, 4) if self.ledger_table.item(row, col)
        )
        if QMessageBox.question(
            self,
            "Move Ledger Entry to Recycle Bin",
            "Move this account ledger entry to the 30-day Recycle Bin?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        ) != QMessageBox.StandardButton.Yes:
            return
        if not require_delete_pin(self, self._get_db_manager()):
            return
        try:
            soft_delete(
                self.connection,
                entity_type="Account ledger entry",
                table="internal_account_ledger",
                record_id=entry_id,
                summary=summary,
            )
            self.load_accounts()
            self.load_ledger()
        except (sqlite3.Error, ValueError, LookupError) as error:
            QMessageBox.critical(self, "Delete Error", f"Could not move ledger entry to Recycle Bin.\n{error}")

    def _get_db_manager(self):
        if self.db is not None:
            return self.db
        from database.db_manager import DatabaseManager
        self.db = DatabaseManager(connection=self.connection)
        return self.db

    def _clear_account_form(self) -> None:
        self.accounts_table.clearSelection()
        self.selected_account_id = None
        self.account_name_input.clear()
        self.account_type_input.setCurrentIndex(0)
        self.opening_balance_input.setValue(0)
        self.ledger_table.setRowCount(0)
        self.ledger_balance_label.setText("Select an account to see its ledger.")

    def closeEvent(self, event) -> None:
        if self._owns_connection:
            self.connection.close()
        super().closeEvent(event)
