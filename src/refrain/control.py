"""Local abstract control socket: lets MCP drive the running app.

Linux abstract sockets have no filesystem entry to delete or leave stale. One
JSON command per line, single-line JSON ack.
"""

import hashlib
import json
import logging
import os

from PySide6.QtCore import QObject, Signal
from PySide6.QtNetwork import QLocalServer

log = logging.getLogger(__name__)

_runtime = os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
_namespace = hashlib.sha256(_runtime.encode()).hexdigest()[:16]
SOCKET_NAME = f"refrain-{_namespace}"
SOCKET_ADDRESS = f"\0{SOCKET_NAME}"


class ControlServer(QObject):
    command = Signal(dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.server = QLocalServer(self)
        self.server.setSocketOptions(QLocalServer.SocketOption.AbstractNamespaceOption)
        if not self.server.listen(SOCKET_NAME):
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
        sock.connect(SOCKET_ADDRESS)
        sock.sendall(json.dumps(command).encode() + b"\n")
        return sock.recv(4096).decode().strip()
