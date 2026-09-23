from __future__ import annotations

import os
import socket
from typing import Iterable


def set_rtsp_capture_environment() -> None:
    """Force OpenCV to use TCP RTSP and a larger socket buffer for dual-router DVR setups."""
    os.environ["OPENCV_FFMPEG_CAPTURE_OPTIONS"] = "rtsp_transport;tcp|buffer_size;1024000"


def build_rtsp_candidates(ip: str, port: int, username: str, password: str, channel: int | str) -> list[str]:
    """Return Hikvision and Dahua/XMEye RTSP fallbacks for the selected channel."""
    user = (username or "admin").strip()
    password = str(password or "")
    channel_value = str(channel).strip()
    if not ip:
        return []

    candidates = [
        f"rtsp://{user}:{password}@{ip}:{port}/Streaming/Channels/{channel_value}02",
        f"rtsp://{user}:{password}@{ip}:{port}/cam/realmonitor?channel={channel_value}&subtype=1",
        f"rtsp://{user}:{password}@{ip}:{port}/cam/realmonitor?channel={channel_value}&subtype=0",
    ]
    seen: set[str] = set()
    ordered: list[str] = []
    for url in candidates:
        if url not in seen:
            seen.add(url)
            ordered.append(url)
    return ordered


def ping_dvr(ip: str, port: int = 554, timeout: float = 1.5) -> tuple[bool, str]:
    """Quick reachability test to detect router/subnet mismatch before opening the RTSP stream."""
    if not ip or not str(ip).strip():
        return False, "Camera IP missing."

    try:
        target_ip = str(ip).strip()
        sock = socket.create_connection((target_ip, int(port)), timeout=timeout)
        sock.close()
        return True, "DVR reachable"
    except (OSError, ValueError, TypeError):
        return False, "Camera IP unreachable across router subnet"
