"""Local control socket: lets the MCP server drive the app's play queue.

MPRIS cannot express "play this playlist in this order", so the app also
listens on a Unix socket in the runtime directory. One JSON command per
line, single-line JSON ack.
"""

import json
import logging
import os

from PySide6.QtCore import QObject, Signal
from PySide6.QtNetwork import QLocalServer

log = logging.getLogger(__name__)

SOCKET_PATH = os.path.join(
    os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}"), "refrain.sock"
)


class ControlServer(QObject):
    command = Signal(dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.server = QLocalServer(self)
        QLocalServer.removeServer(SOCKET_PATH)
        if not self.server.listen(SOCKET_PATH):
            log.warning("Control socket failed: %s", self.server.errorString())
        self.server.newConnection.connect(self._on_connection)

    def _on_connection(self):
        sock = self.server.nextPendingConnection()
        sock.readyRead.connect(lambda: self._read(sock))

    def _read(self, sock):
        data = bytes(sock.readAll()).decode()
        for line in data.strip().splitlines():
            try:
                self.command.emit(json.loads(line))
            except (ValueError, TypeError):
                log.warning("Bad control command: %r", line)
        sock.write(b'{"ok": true}\n')
        sock.flush()
        sock.disconnectFromServer()


def send_command(command):
    """Client side (used by the MCP server, no Qt required)."""
    import socket

    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(5)
        sock.connect(SOCKET_PATH)
        sock.sendall(json.dumps(command).encode() + b"\n")
        return sock.recv(4096).decode().strip()
