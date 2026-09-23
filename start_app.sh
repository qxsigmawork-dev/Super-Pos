#!/usr/bin/env bash
# ========================================================
# SuperPOS Startup Script
# Standalone shell script that enters the virtual environment
# and executes main.py.
# ========================================================

# Navigate to script directory
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

# Detect virtual environment (.venv or venv) for Unix/Linux/macOS or Git Bash
VENV_DIR=""
ACTIVATE_SCRIPT=""

if [ -f "$SCRIPT_DIR/.venv/bin/activate" ]; then
    VENV_DIR="$SCRIPT_DIR/.venv"
    ACTIVATE_SCRIPT="$VENV_DIR/bin/activate"
elif [ -f "$SCRIPT_DIR/venv/bin/activate" ]; then
    VENV_DIR="$SCRIPT_DIR/venv"
    ACTIVATE_SCRIPT="$VENV_DIR/bin/activate"
elif [ -f "$SCRIPT_DIR/.venv/Scripts/activate" ]; then
    VENV_DIR="$SCRIPT_DIR/.venv"
    ACTIVATE_SCRIPT="$VENV_DIR/Scripts/activate"
elif [ -f "$SCRIPT_DIR/venv/Scripts/activate" ]; then
    VENV_DIR="$SCRIPT_DIR/venv"
    ACTIVATE_SCRIPT="$VENV_DIR/Scripts/activate"
fi

if [ -z "$ACTIVATE_SCRIPT" ]; then
    echo ""
    echo "========================================================"
    echo "ERROR: Python virtual environment was not found!"
    echo "Looked for:"
    echo "  - $SCRIPT_DIR/.venv/bin/activate (or Scripts/activate)"
    echo "  - $SCRIPT_DIR/venv/bin/activate (or Scripts/activate)"
    echo ""
    echo "Please make sure the virtual environment exists before running."
    echo "========================================================"
    echo ""
    exit 1
fi

echo "Activating virtual environment: $VENV_DIR"
# shellcheck disable=SC1090
source "$ACTIVATE_SCRIPT"

echo "Starting SuperPOS (main.py)..."
python main.py "$@"
APP_EXIT_CODE=$?

if [ $APP_EXIT_CODE -ne 0 ]; then
    echo ""
    echo "========================================================"
    echo "SuperPOS exited with error code $APP_EXIT_CODE."
    echo "========================================================"
fi

exit $APP_EXIT_CODE
