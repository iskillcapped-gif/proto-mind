"""A second launcher can only ask the locked profile to show its windows."""

import hashlib
import os
import time

from PySide6.QtNetwork import QLocalServer, QLocalSocket


def endpoint(profile):
    value = os.path.normcase(str(profile.root.resolve()))
    return "VIRENCORE-PM-" + hashlib.sha256(value.encode("utf8")).hexdigest()[:40]


def reveal(profile):
    # A second launch may race creation of the first window.
    deadline = time.monotonic() + 2.5
    while time.monotonic() < deadline:
        client = QLocalSocket()
        client.connectToServer(endpoint(profile))
        if client.waitForConnected(140):
            client.disconnectFromServer()
            return True
        client.abort()
        time.sleep(0.08)
    return False


def listen(owner, profile, show):
    """There are no commands, paths or arguments to parse on the channel."""
    server = QLocalServer(owner)
    server.setSocketOptions(QLocalServer.UserAccessOption)
    server.setMaxPendingConnections(2)

    def incoming():
        while server.hasPendingConnections():
            client = server.nextPendingConnection()
            client.abort()
            client.deleteLater()
        show()

    server.newConnection.connect(incoming)
    server.listen(endpoint(profile))
    return server
