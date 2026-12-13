import os
import subprocess
import sys

import pytest

import main


def test_windowed_stdio_redirects_startup_messages_to_log(tmp_path, monkeypatch):
    original_stdout = sys.stdout
    original_stderr = sys.stderr
    stream = None
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)

    try:
        main._configure_windowed_stdio()
        stream = sys.stdout
        assert stream is not None
        assert sys.stderr is stream
        print("windowed startup diagnostic")
        stream.flush()
    finally:
        if stream is None:
            stream = sys.stdout
        monkeypatch.setattr(sys, "stdout", original_stdout)
        monkeypatch.setattr(sys, "stderr", original_stderr)
        if stream is not None and stream not in (original_stdout, original_stderr):
            stream.close()

    log_path = tmp_path / "SuperPOS" / "logs" / "startup.log"
    assert "windowed startup diagnostic" in log_path.read_text(encoding="utf-8")


@pytest.mark.skipif(os.name != "nt", reason="Windows process creation flags")
def test_whatsapp_bridge_starts_without_a_console_window(tmp_path, monkeypatch):
    bridge_directory = tmp_path / "whatsapp_bridge"
    bridge_directory.mkdir()
    (bridge_directory / "server.js").write_text("", encoding="utf-8")
    node_executable = tmp_path / "node.exe"
    node_executable.write_bytes(b"")
    launch = {}

    class Process:
        def poll(self):
            return None

    def fake_popen(*args, **kwargs):
        launch["args"] = args
        launch["kwargs"] = kwargs
        return Process()

    monkeypatch.setattr(main, "bridge_process", None)
    monkeypatch.setattr(
        main, "_whatsapp_bridge_directory", lambda: str(bridge_directory)
    )
    monkeypatch.setattr(main, "_select_whatsapp_bridge_port", lambda: (3000, False))
    monkeypatch.setattr(
        main,
        "get_resource_path",
        lambda _path: str(node_executable),
    )
    monkeypatch.setattr(
        main,
        "_whatsapp_bridge_log_path",
        lambda: tmp_path / "logs" / "bridge.log",
    )
    monkeypatch.setattr(subprocess, "Popen", fake_popen)

    main.start_whatsapp_bridge()

    assert launch["kwargs"]["creationflags"] == subprocess.CREATE_NO_WINDOW
