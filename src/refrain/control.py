"""Local abstract control socket for JSON requests and replies."""

import hashlib
import json
import logging
import os

from PySide6.QtCore import QObject
from PySide6.QtNetwork import QLocalServer

log = logging.getLogger(__name__)

_runtime = os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
_namespace = hashlib.sha256(_runtime.encode()).hexdigest()[:16]
SOCKET_NAME = f"refrain-{_namespace}"
SOCKET_ADDRESS = f"\0{SOCKET_NAME}"


class ControlServer(QObject):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.handler = None
        self.server = QLocalServer(self)
        self.server.setSocketOptions(QLocalServer.SocketOption.AbstractNamespaceOption)
        if not self.server.listen(SOCKET_NAME):
            log.warning("Control socket failed: %s", self.server.errorString())
        self.server.newConnection.connect(self._on_connection)

    def _on_connection(self):
        while self.server.hasPendingConnections():
            sock = self.server.nextPendingConnection()
            sock.readyRead.connect(lambda sock=sock: self._read(sock))
            sock.disconnected.connect(sock.deleteLater)
            self._read(sock)

    def _read(self, sock):
        if not sock.canReadLine():
            return
        try:
            command = json.loads(bytes(sock.readLine()))
            if not isinstance(command, dict):
                raise TypeError("Expected a JSON command object")
            result = self.handler(command) if self.handler else None
            reply = result or {"ok": True}
        except Exception as exc:
            log.warning("Control command failed", exc_info=True)
            reply = {"error": str(exc)}
        sock.write(json.dumps(reply).encode() + b"\n")
        sock.disconnectFromServer()


def send_command(command):
    """Send a command and read its complete JSON reply."""
    import socket

    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(5)
        sock.connect(SOCKET_ADDRESS)
        sock.sendall(json.dumps(command).encode() + b"\n")
        with sock.makefile("rb") as response:
            line = response.readline()
        if not line.endswith(b"\n"):
            raise ConnectionError("Incomplete reply from Refrain")
        return line.decode().strip()
