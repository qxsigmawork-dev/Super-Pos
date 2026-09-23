from __future__ import annotations

from typing import Any

from PySide6.QtCore import QObject, Signal

from database.db_manager import DatabaseManager
from utils.db_path_resolver import get_db_connection


class AIAnalyticsWorker(QObject):
    """Background demand-analytics worker for high and slow sales snapshots."""

    finished = Signal(dict)
    error = Signal(str)

    def __init__(self):
        super().__init__()

    def run(self) -> None:
        try:
            conn = get_db_connection()
            try:
                manager = DatabaseManager(connection=conn)
                snapshot = manager.get_product_demand_snapshot(limit=6)
                self.finished.emit(snapshot)
            finally:
                conn.close()
        except Exception as exc:  # pragma: no cover - runtime failure path
            self.error.emit(f"Analytics unavailable: {exc}")
