"""Opt-in paired Swift UI / Qt test on an already booted disposable PM Duck QA simulator.

Run from the repo with PYTHONPATH=. and the chosen simulator UDID. The isolated
host can only execute local mock turns. The one-time credential is placed inside
the simulator app's container, consumed once and never printed or saved here.
"""

import json
import os
import subprocess
import sys
from pathlib import Path
from uuid import UUID

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--disable-gpu")
from windows.tests.test_duck import DuckDesktop


def run(udid):
    sim = str(UUID(udid)).upper()
    devices = json.loads(
        subprocess.check_output(["xcrun", "simctl", "list", "devices", "-j"])
    )
    if not any(
        d["udid"] == sim
        and d["state"] == "Booted"
        and d["name"].startswith("PM Duck QA")
        for entries in devices["devices"].values()
        for d in entries
    ):
        raise SystemExit("Use a dedicated booted PM Duck QA simulator.")
    path = subprocess.check_output(
        [
            "xcrun",
            "simctl",
            "get_app_container",
            sim,
            "com.virencore.ProtoMindRemote",
            "data",
        ],
        text=True,
    )
    folder = Path(path.strip()).resolve()
    if f"/CoreSimulator/Devices/{sim}/data/Containers/Data/Application/" not in str(
        folder
    ):
        raise SystemExit("Unexpected simulator path.")
    documents = folder / "Documents"
    if documents.is_symlink() or not documents.is_dir():
        raise SystemExit("Missing disposable app folder.")
    output = documents / "pm-duck-fixture.json"
    DuckDesktop.setUpClass()
    test = DuckDesktop("test_stream_across_real_loopback")
    try:
        test.setUp()
        test.host.open_home()
        key = test.store.home_id()
        test.store.update(key, title="Duck QA", draft="desktop draft")
        chat = test.store.chat(key)
        if chat.full or chat.model.provider != "mock" or chat.workspace:
            raise SystemExit("Mock home required.")
        test.enroll()
        test.remote.allow_duck(test.device, True)
        test.remote.share(chat, True)
        test.duck.set_style("duck")
        test.host.toggle_cube()
        data = dict(
            endpoint=f"http://127.0.0.1:{test.remote.http.server.serverPort()}",
            token=test.token,
            deviceID=test.device,
        )
        os.umask(0o077)
        with output.open("x") as stream:
            json.dump(data, stream)
        try:
            print("Fixture ready", flush=True)
            test.wait(lambda: test.duck.visitor, 120)
            test.wait(lambda: not test.duck.visitor, 60)
            test.assertTrue(test.duck.on_desktop)
            rows = test.store.messages(key)
            test.assertEqual([r["role"] for r in rows], ["user", "assistant"])
            test.assertEqual(rows[0]["text"], "Duck test message")
            test.assertEqual(rows[-1]["status"], "complete")
            test.assertEqual(test.store.chat(key).draft, "desktop draft")
            print(
                "Paired iPad sent one task, received a reply, returned the character and preserved the desktop draft."
            )
        finally:
            output.unlink(missing_ok=True)
    finally:
        test.doCleanups()


if __name__ == "__main__":
    run(sys.argv[1])
