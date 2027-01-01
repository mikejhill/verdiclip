"""Single-instance guard and message passing to the running instance."""

from __future__ import annotations

import getpass
import json
import logging
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Final

from PySide6.QtCore import QCoreApplication, QDir, QLockFile, QObject, QTimer, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket

from verdiclip.platform.windows import let_pipe_server_take_foreground

logger = logging.getLogger(__name__)

CONNECT_TIMEOUT_MS: Final = 500
# The running instance answers each message. Leaving before it has read one can
# lose the message on Windows, and it reads late while it starts or opens images
ACKNOWLEDGED: Final = b"ok\n"
ACK_TIMEOUT_S: Final = 30.0
ACK_POLL_MS: Final = 1000
# How long a launch waits for the one that claimed the role to take its message.
# Explorer starts one process per selected file, all at once
CLAIM_TIMEOUT_S: Final = 30.0
CLAIM_RETRY_MS: Final = 50
# Forwarded instead of files to ask for an editor window with no image
NEW_WINDOW_ARGUMENT: Final = "--new-window"


class SingleInstance(QObject):
    """Ensure one tray instance per user; later launches forward their request."""

    message_received = Signal(list)  # list[str]: the forwarded arguments

    def __init__(self, name: str | None = None) -> None:
        super().__init__()
        self._name = name or f"VerdiClip-{getpass.getuser()}"
        self._server: QLocalServer | None = None
        # Messages already answered, delivered one per event loop turn so that
        # opening one file doesn't hold up the answers to the others
        self._pending: list[list[str]] = []
        self._delivery = QTimer(self)
        self._delivery.timeout.connect(self._deliver_next)
        self._lock = QLockFile(str(Path(QDir.tempPath()) / f"{self._name}.lock"))
        # Held for as long as the app runs; only a dead owner makes it stale
        self._lock.setStaleLockTime(0)

    @property
    def name(self) -> str:
        """Return the local socket name."""
        return self._name

    def forward_or_claim(
        self, arguments: Sequence[str], timeout_s: float = CLAIM_TIMEOUT_S
    ) -> bool:
        """Forward ``arguments``, or claim the primary role; True if forwarded.

        Of several launches at once, exactly one claims the role. The others
        keep trying to reach it while it starts. A launch that can reach
        nobody within ``timeout_s`` starts anyway rather than do nothing.
        """
        deadline = time.monotonic() + timeout_s
        while not self.forward(arguments):
            if self._lock.tryLock(CLAIM_RETRY_MS):
                return False
            if self._lock.error() is not QLockFile.LockError.LockFailedError:
                logger.warning("Could not create the instance lock; starting anyway")
                return False
            if time.monotonic() >= deadline:
                logger.warning("The running instance did not answer; starting anyway")
                return False
        return True

    def forward(self, arguments: Sequence[str]) -> bool:
        """Send ``arguments`` to a running instance; True if one received them."""
        socket = QLocalSocket()
        socket.connectToServer(self._name)
        if not socket.waitForConnected(CONNECT_TIMEOUT_MS):
            return False
        # Before sending: the instance shows its window as soon as it reads this
        if not let_pipe_server_take_foreground(int(socket.socketDescriptor())):
            logger.debug("The running instance may not be able to come to the front")
        socket.write(json.dumps(list(arguments)).encode("utf-8") + b"\n")
        socket.flush()
        deadline = time.monotonic() + ACK_TIMEOUT_S
        while not socket.bytesAvailable() and not socket.waitForReadyRead(ACK_POLL_MS):
            if socket.state() == QLocalSocket.LocalSocketState.UnconnectedState:
                return False  # It quit without reading the message
            if self._owner_never_answers():
                break
            if time.monotonic() >= deadline:
                logger.warning("The running instance did not confirm the message")
                break
        socket.disconnectFromServer()
        return True

    def _owner_never_answers(self) -> bool:
        """Return whether the running instance predates answers and the lock.

        It reads a message once the sender disconnects, so don't keep it waiting.
        """
        if not self._lock.tryLock(0):
            return False
        self._lock.unlock()
        return True

    def listen(self) -> bool:
        """Become the primary instance; return False if the name is unavailable."""
        QLocalServer.removeServer(self._name)
        server = QLocalServer(self)
        if not server.listen(self._name):
            logger.warning(
                "Could not listen on %s: %s", self._name, server.errorString()
            )
            return False
        server.newConnection.connect(self._on_connection)
        self._server = server
        return True

    def close(self) -> None:
        """Stop listening and give up the primary role."""
        if self._server is not None:
            self._server.close()
            self._server = None
        self._delivery.stop()
        self._pending.clear()
        self._lock.unlock()

    def _on_connection(self) -> None:
        """Read each forwarded message as it arrives."""
        server = self._server
        if server is None:
            return
        while server.hasPendingConnections():
            socket = server.nextPendingConnection()
            # Windows pipe callbacks can still be queued after disconnection. Keep
            # the client alive until DeferredDelete even if its server is destroyed
            # immediately after receipt. Never pump a nested event loop to drain it.
            socket.setParent(QCoreApplication.instance())
            socket.disconnected.connect(lambda s=socket: self._on_gone(s))
            socket.readyRead.connect(lambda s=socket: self._on_ready(s))
            # It may have arrived, or gone, before the signals were connected
            self._on_ready(socket)
            if socket.state() == QLocalSocket.LocalSocketState.UnconnectedState:
                self._on_gone(socket)

    def _on_ready(self, socket: QLocalSocket) -> None:
        """Answer and read a message once all of it has arrived."""
        if not socket.canReadLine():
            return
        self._read(socket)
        socket.write(ACKNOWLEDGED)
        socket.flush()

    def _on_gone(self, socket: QLocalSocket) -> None:
        """Retire a sender, first reading what an older version left unterminated."""
        if socket.bytesAvailable():
            self._read(socket)
        socket.deleteLater()

    def _read(self, socket: QLocalSocket) -> None:
        """Decode a forwarded argument list and queue it for delivery."""
        payload = bytes(socket.readAll().data()).decode("utf-8", errors="replace")
        try:
            decoded: object = json.loads(payload)
        except json.JSONDecodeError:
            logger.warning("Ignoring malformed instance message")
            return
        if isinstance(decoded, list):
            self._pending.append([str(item) for item in decoded])
            self._delivery.start(0)

    def _deliver_next(self) -> None:
        """Hand over the oldest message."""
        arguments = self._pending.pop(0)
        if not self._pending:
            self._delivery.stop()
        self.message_received.emit(arguments)
