import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from proto_mind.native_agent import AgentRun
from proto_mind.native_agent_contract import (
    WINDOWS_TOOLS,
    AgentContractError,
    build_agent_contract,
    validate_agent_contract,
)
from proto_mind.native_workspace_tools import COMPUTER_TOOLS
from windows.computer import target
from windows.input_driver import Driver, Frame, prepare
from windows.win32 import Window


class ScreenTests(unittest.TestCase):
    frame = Frame((67, 44, "test.exe"), (-1920, 0, 0, 1080), 960, 540)

    def test_dpi_and_origin(self):
        self.assertEqual(self.frame.screen(0, 0), (-1919, 1))
        self.assertEqual(self.frame.screen(959, 539), (-1, 1079))
        for expected in [(44, 54), (808, 14), (959, 539)]:
            self.assertEqual(self.frame.position(*self.frame.screen(*expected)), expected)
        self.assertEqual(self.frame.crop([31, 10, 140, 310]), (62, 20, 218, 600))
        with self.assertRaises(ValueError):
            self.frame.crop([5, 6, 4, 300])
        with self.assertRaises(ValueError):
            self.frame.screen(True, 8)
        with self.assertRaises(ValueError):
            self.frame.position(0, 0)

    def test_attention_uses_checked_screen_point_without_an_extra_input(self):
        driver = Driver()
        driver.frame = self.frame
        goal = self.frame.screen(55, 22)
        events = []
        action = prepare([dict(action="click", x=55, y=22)], self.frame)[0]
        with (patch.object(driver, "verify"), patch.object(driver, "pointer", return_value=goal),
              patch.object(driver, "move", side_effect=lambda p: events.append(("move", p))),
              patch.object(driver, "down", side_effect=lambda *_: events.append(("down",))),
              patch.object(driver, "up", side_effect=lambda: events.append(("up",)))):
            result = {}
            self.assertEqual(list(driver.perform(action, result, attention=lambda p: events.append(("watch", p)))), [42])
            self.assertEqual(events, [("move", goal), ("watch", goal), ("down",), ("up",)])
            self.assertEqual(result, {"ok": True})
        with patch.object(driver, "verify", side_effect=ValueError("revoked")):
            with self.assertRaises(ValueError):
                list(driver.perform(action, {}, attention=lambda p: self.fail("Unauthorized action moved the walker")))

    def test_invalid_batch_rejected_before_first_step(self):
        click = dict(action="click", x=55, y=22)
        for invalid in (
            dict(action="drag", x=1, y=1, x2=1000, y2=3),
            dict(action="type", text="\0"),
            dict(action="key", text="alt+unknown"),
            dict(action="mouse_up"),
            dict(action="wait", amount=31),
            dict(action="scroll", amount=0, direction="up"),
        ):
            with self.assertRaises(ValueError):
                prepare([click, invalid], self.frame)
        with self.assertRaises(ValueError):
            prepare([click], Frame(None, (0, 0, 2000, 2000), 2000, 2000))
        with self.assertRaises(ValueError):
            prepare([click], self.frame, True)
        self.assertEqual(
            prepare([dict(action="key", text="Ctrl+Shift+T")], self.frame)[0][1], ((17, 16, 84), 1)
        )
        self.assertEqual(len(prepare([click, click], self.frame)), 2)

    def test_ambiguity_and_focus(self):
        windows = [Window(i, 44, "test.exe", str(i), self.frame.rect) for i in (67, 68)]
        user = SimpleNamespace(GetForegroundWindow=lambda: 777)
        with (
            patch("windows.computer.windows", lambda: windows),
            patch("windows.computer.api", lambda: (user,)),
        ):
            self.assertEqual(target("68"), windows[1])
            with self.assertRaises(ValueError):
                target("test")
        driver = Driver()
        driver.frame = self.frame
        with (
            patch("windows.input_driver.api", lambda: (user,)),
            patch("windows.input_driver.checked", lambda ident: windows[0]),
        ):
            with self.assertRaises(ValueError):
                driver.verify()
            user.GetForegroundWindow = lambda: 67
            self.assertIs(driver.verify(), user)
            windows[0] = Window(67, 44, "test.exe", "67", (0, 20, 472, 454))
            with self.assertRaises(ValueError):
                driver.verify()

    def test_windows_scope(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            options = dict(model="fixture", reasoning_effort="medium", computer_use=False)
            for version in (1, 2):
                with self.assertRaises(AgentContractError):
                    build_agent_contract(root, **options, version=version, windows_tools=WINDOWS_TOOLS)
            with self.assertRaises(AgentContractError):
                build_agent_contract(root, **options, version=3, windows_tools=WINDOWS_TOOLS[:1])
            self.assertEqual(tuple(t["name"] for t in COMPUTER_TOOLS), WINDOWS_TOOLS)
            if os.name != "nt":
                with self.assertRaises(AgentContractError):
                    build_agent_contract(root, **options, version=3, windows_tools=WINDOWS_TOOLS)
                return
            frozen = build_agent_contract(root, **options, version=3, windows_tools=WINDOWS_TOOLS)
            event = []
            run = AgentRun(root, event.append, computer_use_available=True)
            run.attach_contract(frozen)
            run.record(
                dict(
                    id="1",
                    type="dynamicToolCall",
                    tool="pm_screen_capture",
                    success=True,
                    arguments={"app": "private-title"},
                    content="data:image/jpeg;base64,PAYLOAD",
                ),
                True,
            )
            self.assertTrue(run.receipt["screen_access_performed"])
            self.assertEqual(run.items["1"]["kind"], "computerUse")
            self.assertNotIn("PAYLOAD", json.dumps(event))
            self.assertNotIn("private-title", json.dumps(event))
            frozen["tools"]["workspace"]["windows_screen"].append("unknown")
            with self.assertRaises(AgentContractError):
                validate_agent_contract(frozen)
