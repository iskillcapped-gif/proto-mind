"""Run only against a fresh local profile with a fake provider and OS-assigned loopback port."""

import base64
import json
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from PySide6.QtWidgets import QApplication

from windows.design import setup
from windows.shell import Desktop
from windows.storage import Model, Profile, Store

app = QApplication([])
setup(app)
with TemporaryDirectory() as tmp:
    profile = Profile(Path(tmp).resolve() / "profile")
    profile.prepare()
    db = Store(profile)
    first = db.create(model=Model("mock"), title="Testing")
    db.create(model=Model("mock"), title="Hidden")
    for index in range(17):
        turn = db.begin(db.chat(first), "Question " + str(index))
        db.finish(first, turn, "complete", "Result" if index != 16 else "a" * 100000 + "Хвост")
    db.update(first, draft="Draft must stay")
    desktop = Desktop(db, testing=True)
    service = desktop.companion
    assert not service.active
    service.start("https://test-machine.test-net.ts.net", port=0)
    service.share(db.chat(first), True)
    service.pair()
    # Swap only the transport address for the test: no tunnel or VPN needed.
    packet = dict(
        version=1,
        endpoint=f"http://127.0.0.1:{service.http.server.serverPort()}",
        code=service.code,
        expiresAt=service.expires,
    )
    link = b"protomind-remote://pair#" + base64.urlsafe_b64encode(json.dumps(packet).encode()).rstrip(b"=")
    try:
        with subprocess.Popen([sys.argv[1]], stdin=subprocess.PIPE) as client:
            client.stdin.write(link + b"\n")
            client.stdin.close()
            end = time.monotonic() + 25
            while client.poll() is None:
                if time.monotonic() >= end:
                    client.kill()
                    raise TimeoutError("Client timeout")
                app.processEvents()
                if service.pending:
                    assert service.pending[1]["name"] == "Test Remote"
                    service.approve(service.pending[0])
                time.sleep(0.005)
            assert client.returncode == 0
        assert db.chat(first).draft == "Draft must stay" and len(db.chats()) == 3
    finally:
        desktop.close()
        db.close()
