from __future__ import annotations

from pathlib import Path

try:
    import winsound
except ImportError:  # pragma: no cover - non-Windows environments
    winsound = None


def play_sale_complete_sound() -> None:
    """Play a short non-blocking success chime after a receipt prints successfully."""
    try:
        if winsound is None:
            return

        sound_file = Path("assets/sounds/cash_register.wav")
        if sound_file.exists():
            winsound.PlaySound(str(sound_file), winsound.SND_FILENAME | winsound.SND_ASYNC)
        else:
            winsound.MessageBeep(winsound.MB_OK)
    except Exception as exc:  # pragma: no cover - OS / audio environment specific
        print(f"Sound play error: {exc}")
