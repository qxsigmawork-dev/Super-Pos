import os
from pathlib import Path

PROGRAMDATA_DIR = os.environ.get("PROGRAMDATA") or r"C:\ProgramData"
DB_PATH = str(Path(PROGRAMDATA_DIR) / "SuperPOS Data" / "super_pos.db")

# Ensure the canonical app database directory exists as soon as the module loads.
Path(DB_PATH).parent.mkdir(parents=True, exist_ok=True)
