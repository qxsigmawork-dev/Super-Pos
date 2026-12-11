"""Small, privacy-safe diagnostics for label printer geometry."""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import tempfile
from typing import Any


def write_label_print_diagnostic(**values: Any) -> str:
    """Append one structured geometry record to the user's temp log directory."""
    log_path = Path(tempfile.gettempdir()) / "SuperPOS" / "logs" / "label_print_diagnostics.jsonl"
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        record = {
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            **values,
        }
        with log_path.open("a", encoding="utf-8") as log_file:
            log_file.write(json.dumps(record, ensure_ascii=False, default=str) + os.linesep)
        return str(log_path)
    except OSError:
        return ""
