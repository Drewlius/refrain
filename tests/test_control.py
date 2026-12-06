"""Linux abstract control socket tests."""

import json
import os
import threading

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QTimer

from refrain import control


def test_second_server_does_not_disconnect_first(monkeypatch):
    app = QCoreApplication.instance() or QCoreApplication([])
    name = "refrain-test-second-server"
    monkeypatch.setattr(control, "SOCKET_NAME", name)
    monkeypatch.setattr(control, "SOCKET_ADDRESS", f"\0{name}")
    first = control.ControlServer()
    assert first.server.isListening()

    second = control.ControlServer()
    assert not second.server.isListening()
    assert first.server.isListening()

    responses = []
    client = threading.Thread(
        target=lambda: responses.append(control.send_command({"action": "test"}))
    )
    client.start()
    QTimer.singleShot(500, app.quit)
    app.exec()
    client.join(1)
    assert json.loads(responses[0]) == {"ok": True}
    first.server.close()
    second.server.close()
