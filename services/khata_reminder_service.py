"""Background scheduler for automatic WhatsApp Khata payment reminders."""

from __future__ import annotations

import logging
import sqlite3
from datetime import datetime
from string import Formatter

from PySide6.QtCore import QObject, QThread, QTimer

from services.whatsapp_service import _log, format_pakistan_phone
from utils.db_path_resolver import get_db_connection
from utils.khata_reminders import (
    DEFAULT_KHATA_REMINDER_SETTINGS,
    ensure_khata_reminder_schema,
    reminder_is_due,
    setting_is_enabled,
)
from utils.whatsapp_bridge_client import whatsapp_bridge_url

try:
    import requests
except ImportError:
    requests = None


_ACTIVE_REMINDER_WORKERS: set["KhataReminderWorker"] = set()
_REMINDER_CHECK_INTERVAL_MS = 60 * 60 * 1000
_INITIAL_REMINDER_CHECK_DELAY_MS = 20 * 1000


class KhataReminderWorker(QThread):
    """Read due Khata accounts and send reminders without blocking Qt."""

    def run(self) -> None:
        if requests is None:
            _log("Automatic Khata reminders skipped: requests is unavailable.", logging.ERROR)
            return

        connection = None
        try:
            connection = get_db_connection()
            connection.row_factory = sqlite3.Row
            ensure_khata_reminder_schema(connection)
            settings = self._load_settings(connection)
            if not setting_is_enabled(settings["auto_khata_reminder_enabled"]):
                return

            try:
                response = requests.get(whatsapp_bridge_url("status"), timeout=5)
                response.raise_for_status()
                status_payload = response.json()
                if not isinstance(status_payload, dict):
                    raise ValueError("Bridge status response is not a JSON object.")
                bridge_status = status_payload.get("status")
            except (requests.RequestException, ValueError) as error:
                _log(
                    f"Automatic Khata reminders skipped: WhatsApp bridge status "
                    f"is unavailable ({error}).",
                    logging.WARNING,
                )
                return

            if bridge_status != "connected":
                _log(
                    f"Automatic Khata reminders skipped: WhatsApp bridge status is "
                    f"{bridge_status or 'unknown'}.",
                    logging.WARNING,
                )
                return

            now = datetime.now().astimezone()
            customers = connection.execute(
                """
                SELECT c.id, c.name, c.phone, c.reminder_interval_days,
                       c.last_reminder_sent_at,
                       COALESCE(c.opening_balance, 0)
                           + COALESCE(SUM(l.debit - l.credit), 0) AS balance
                FROM customers AS c
                LEFT JOIN customer_ledger AS l ON l.customer_id = c.id
                WHERE COALESCE(c.is_khata, 1) = 1
                  AND COALESCE(c.auto_reminder_enabled, 0) = 1
                GROUP BY c.id, c.name, c.phone, c.reminder_interval_days,
                         c.last_reminder_sent_at, c.opening_balance
                HAVING balance > 0
                ORDER BY c.id
                """
            ).fetchall()

            global_interval = self._parse_interval(
                settings["default_khata_reminder_days"], default=7
            )
            shop_name = connection.execute(
                "SELECT value FROM app_settings WHERE key = 'shop_name'"
            ).fetchone()
            shop_name = str(shop_name[0] or "").strip() if shop_name else ""
            shop_name = shop_name or "Business Name"
            template = settings["khata_reminder_template"]

            due_count = 0
            sent_count = 0
            for customer in customers:
                if self.isInterruptionRequested():
                    _log("Automatic Khata reminder check stopped during application shutdown.")
                    return

                interval = self._parse_interval(
                    customer["reminder_interval_days"],
                    default=global_interval,
                )
                if not reminder_is_due(
                    customer["last_reminder_sent_at"], now, interval
                ):
                    continue
                due_count += 1
                phone = format_pakistan_phone(customer["phone"])
                if not phone:
                    _log(
                        f"Automatic Khata reminder skipped for customer "
                        f"id={customer['id']}: invalid or missing phone number.",
                        logging.WARNING,
                    )
                    continue

                try:
                    message = self._format_message(
                        template,
                        customer_name=str(customer["name"] or "Customer"),
                        balance=float(customer["balance"]),
                        shop_name=shop_name,
                    )
                    if not message:
                        raise ValueError("The configured message template is empty.")
                except (KeyError, ValueError) as error:
                    _log(
                        f"Automatic Khata reminder skipped for customer "
                        f"id={customer['id']}: invalid message template ({error}).",
                        logging.ERROR,
                    )
                    continue

                try:
                    response = requests.post(
                        whatsapp_bridge_url("send-message"),
                        json={"number": phone, "message": message},
                        timeout=10,
                    )
                    response.raise_for_status()
                    result = response.json()
                    if not isinstance(result, dict):
                        raise ValueError("WhatsApp bridge response is not a JSON object.")
                    if result.get("status") != "success":
                        raise RuntimeError(
                            result.get("message", "Bridge rejected the reminder.")
                        )
                except (requests.RequestException, ValueError, RuntimeError) as error:
                    _log(
                        f"Automatic Khata reminder failed for customer "
                        f"id={customer['id']}: {error}.",
                        logging.ERROR,
                    )
                    continue

                sent_at = datetime.now().astimezone().isoformat(timespec="seconds")
                connection.execute(
                    """
                    UPDATE customers
                    SET last_reminder_sent_at = ?
                    WHERE id = ? AND COALESCE(auto_reminder_enabled, 0) = 1
                    """,
                    (sent_at, customer["id"]),
                )
                connection.commit()
                sent_count += 1
                _log(
                    f"Automatic Khata reminder sent for customer id={customer['id']} "
                    f"(balance Rs {float(customer['balance']):,.2f})."
                )

            if due_count == 0:
                _log("Automatic Khata reminder check completed; no customers are due.")
            else:
                _log(
                    f"Automatic Khata reminder check completed: "
                    f"{sent_count}/{due_count} due reminder(s) sent."
                )
        except (sqlite3.Error, OSError) as error:
            _log(f"Automatic Khata reminder check failed: {error}.", logging.ERROR)
        finally:
            if connection is not None:
                connection.close()

    @staticmethod
    def _load_settings(connection: sqlite3.Connection) -> dict[str, str]:
        values = dict(DEFAULT_KHATA_REMINDER_SETTINGS)
        rows = connection.execute(
            """
            SELECT key, value FROM app_settings
            WHERE key IN (
                'auto_khata_reminder_enabled',
                'default_khata_reminder_days',
                'khata_reminder_template'
            )
            """
        ).fetchall()
        values.update({str(row["key"]): str(row["value"] or "") for row in rows})
        return values

    @staticmethod
    def _parse_interval(value: object, default: int) -> int:
        try:
            interval = int(value or 0)
        except (TypeError, ValueError):
            interval = 0
        if interval <= 0:
            return default
        return min(90, max(1, interval))

    @staticmethod
    def _format_message(
        template: str,
        *,
        customer_name: str,
        balance: float,
        shop_name: str,
    ) -> str:
        values = {
            "customer_name": customer_name,
            "balance": f"{balance:,.2f}",
            "shop_name": shop_name,
        }
        allowed = set(values)
        for _literal, field_name, _format_spec, _conversion in Formatter().parse(template):
            if field_name and field_name not in allowed:
                raise KeyError(field_name)
        return template.format_map(values).strip()


class KhataReminderScheduler(QObject):
    """Run the reminder worker at startup and once per hour."""

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._worker: KhataReminderWorker | None = None
        self._timer = QTimer(self)
        self._timer.setInterval(_REMINDER_CHECK_INTERVAL_MS)
        self._timer.timeout.connect(self.run_check)
        self._timer.start()
        QTimer.singleShot(_INITIAL_REMINDER_CHECK_DELAY_MS, self.run_check)

    def run_check(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            return

        worker = KhataReminderWorker()
        self._worker = worker
        _ACTIVE_REMINDER_WORKERS.add(worker)
        worker.finished.connect(self._worker_finished)
        worker.finished.connect(lambda worker=worker: _ACTIVE_REMINDER_WORKERS.discard(worker))
        worker.finished.connect(worker.deleteLater)
        worker.start()

    def _worker_finished(self) -> None:
        self._worker = None

    def stop(self) -> None:
        self._timer.stop()
        if self._worker is not None and self._worker.isRunning():
            self._worker.requestInterruption()
