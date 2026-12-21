"""Disposable profiles and an isolated PM Remote client. No provider or audio device is touched."""

import json
import os
import secrets
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from uuid import uuid4

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QEventLoop, QPoint, QPointF, QRectF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import QApplication

from windows.duck import GESTURES, Behavior, DuckOptions, screen_gaze
from windows.duck_walk import Display, Trail, distance, footprint, logical_point
from windows.private_http import Refused
from windows.shell import Desktop
from windows.storage import Profile, Store, encode
from windows.tests.qt_lifetime import dispose


class DuckMoods(unittest.TestCase):
    def test_skate_then_wave_and_yield_to_a_task(self):
        screen = Display(QRectF(0, 0, 1440, 920), QRectF(0, 40, 1440, 810))
        trail = Trail()
        def sample(t, performing=False, reduced=False):
            trail.update(t, [screen], None, QPointF(270, 431), idle=True, resting=False, wander=True,
                         reduced=reduced, performing=performing, roll=lambda: .4)
        sample(0); sample(1.8); sample(2.6)
        self.assertGreater(trail.gait["ride"], .9)
        self.assertEqual(trail.gait["flight"], 0)
        sample(5)
        self.assertEqual(trail.arrival,"wave")
        sample(5.5, performing=True)
        self.assertIsNone(trail.arrival)
        self.assertIsNone(trail.leg)
        trail.attend(QPointF(600,240),"action",5.7)
        sample(5.7); sample(5.9)
        self.assertEqual(trail.gait["ride"],0)
        self.assertIsNone(trail.arrival)
        sample(6.1, reduced=True)
        self.assertIsNone(trail.leg)
        self.assertFalse(trail.gait)

    def test_walk_routes_priorities_and_displays(self):
        main = Display(QRectF(0, 0, 1440, 920), QRectF(0, 40, 1440, 810))
        left = Display(QRectF(-1280, -300, 1280, 800), QRectF(-1240, -266, 1240, 766))
        core = QRectF(1240, 336, 136, 124)
        cursor = QPointF(230, 408)
        trail = Trail()

        def tick(t, idle=True, wander=True, asleep=False, reduced=False, displays=(main, left)):
            trail.update(t, displays, core, cursor, idle=idle, resting=asleep,
                         wander=wander, reduced=reduced, roll=lambda: .25)

        tick(0)
        home = trail.center
        self.assertTrue(main.usable.contains(footprint(home)))
        self.assertFalse(core.intersects(footprint(home)))
        tick(1.6)
        tick(1.9)
        self.assertIsNotNone(trail.leg)
        self.assertNotEqual(trail.center, home)
        self.assertGreater(trail.gait["pace"], 0)
        aim = QPointF(190, 530)
        trail.attend(aim, "voice", 1.9)
        tick(1.9, False)
        tick(2.2, False)
        self.assertGreater(trail.gait["flight"], 0)
        self.assertLess(trail.gait["face"], 0)
        tick(3.1, False)
        first = trail.center
        self.assertTrue(92 <= distance(first, aim) <= 158)
        self.assertIsNone(trail.leg)
        trail.attend(aim + QPointF(3, 0), "typed", 3.2)
        trail.release("voice")
        tick(3.3, False)
        self.assertEqual(trail.focus.turn, "typed")
        self.assertIsNone(trail.leg)
        self.assertEqual(trail.center, first)
        trail.attend(QPointF(-712, -130), "second", 3.4)
        tick(3.41, False)
        self.assertTrue(left.usable.contains(footprint(trail.center)))
        self.assertTrue(left.usable.contains(footprint(trail.destination)))
        tick(3.45, False, displays=(main,))
        self.assertIsNone(trail.focus)
        self.assertTrue(main.usable.contains(footprint(trail.center)))
        tick(6)
        tick(45, wander=False)
        self.assertEqual(trail.center, home)
        self.assertIsNone(trail.leg)
        trail.attend(QPointF(float("nan"), 0), "bad", 45)
        self.assertIsNone(trail.focus)
        trail.attend(aim, "brief", 46)
        tick(46, False, wander=False, reduced=True)
        self.assertIsNone(trail.leg)
        self.assertEqual(trail.gait, {})
        self.assertNotEqual(trail.center, home)
        tick(51, reduced=True)
        self.assertIsNone(trail.focus)
        self.assertEqual(trail.center, home)
        tick(91, asleep=True)
        tick(120, asleep=True)
        self.assertIsNone(trail.leg)
        tick(150)
        tick(150.3)
        trail.recall(150.4)
        tick(150.4)
        tick(153)
        self.assertIsNone(trail.leg)
        self.assertEqual(trail.center, home)
        for screen in (main, left):
            rect = screen.frame
            for x in (rect.left()+1, rect.center().x(), rect.right()-1):
                for y in (rect.top()+1, rect.center().y(), rect.bottom()-1):
                    aim = QPointF(x, y)
                    spot = screen.beside(aim, home, [core], aim)
                    self.assertTrue(screen.usable.contains(footprint(spot)))
                    self.assertGreaterEqual(distance(aim, spot), 92)
                    self.assertFalse(core.intersects(footprint(spot)))

    def test_walk_avoids_a_cube_near_an_action_in_any_corner(self):
        rect = QRectF(0, 0, 1340, 810)
        display = Display(rect, rect)
        for x in (1, 1339):
            for y in (1, 809):
                target = QPointF(x, y)
                core = QRectF(46 if x == 1 else 1158, 0 if y == 1 else 686, 136, 124)
                p = display.beside(target, rect.center(), [core], target)
                self.assertTrue(rect.contains(footprint(p)))
                self.assertFalse(core.intersects(footprint(p)))
                self.assertGreaterEqual(distance(p,target), 92)

    def test_walk_mixed_dpi_and_stop_bar(self):
        displays = [(QRectF(0, 0, 1920, 1080), 1), (QRectF(-2560, -220, 1280, 720), 2)]
        self.assertEqual(logical_point((-640, 80), displays), QPointF(-1600, -70))
        self.assertEqual(logical_point((0, 200), displays), QPointF(0, 200))
        self.assertIsNone(logical_point((-3000, 200), displays))
        screen = Display(displays[0][0], QRectF(0, 0, 1920, 1040))
        stop = QRectF(760, 970, 400, 52)
        target = QPointF(927, 982)
        point = screen.beside(target, None, [stop], target)
        self.assertFalse(stop.intersects(footprint(point)))

    def test_desk_and_sleep(self):
        self.assertLess(screen_gaze("below", 0.3, 0.4)[1], 0)
        self.assertLess(screen_gaze("right", 0.9, 0.3)[0], 0)
        self.assertGreater(screen_gaze("left", 0.2, 0.9)[0], 0)
        state = Behavior(0)
        gaze = (0.2, -0.4)

        def mood(n, **kwargs):
            return state.pose(n, gaze, False, **kwargs)["mood"]

        self.assertEqual(mood(1), "idle")
        self.assertEqual(mood(8), "idle")
        self.assertEqual(mood(17), "idle")
        self.assertEqual(mood(18, idle=0.2), "idle")
        state.action("sleeping", 19)
        self.assertEqual(mood(24), "sleeping")
        self.assertEqual(mood(25, jobs=2), "working")
        self.assertEqual(mood(46, jobs=3, waiting=True), "waiting")
        self.assertEqual(mood(60, jobs=3, voice="listening"), "listening")
        self.assertEqual(
            state.pose(61, gaze, False, voice="speaking", volume=10)["level"], 1
        )
        self.assertEqual(mood(75, voice="speaking"), "speaking")
        state.action("night", 80)
        self.assertEqual(mood(82), "night")
        self.assertEqual(mood(92), "sleeping")
        state.action("happy", 93)
        self.assertEqual(mood(94), "happy")
        self.assertEqual(mood(95), "idle")
        self.assertEqual(state.pose(96, (50, -33), False, jobs=80)["jobs"], 9)

    def test_day_night_and_stationary_input(self):
        for night, rate in [(False, 1), (True, 2)]:
            state = Behavior(0)
            for t, mood, action in [
                (119.99, "idle", None),
                (120, "idle", "look"),
                (132, "idle", None),
                (149, "idle", "glasses"),
                (182, "idle", "stretch"),
                (214, "idle", "shrimp"),
                (299.99, "idle", None),
                (300, "sleepy", "yawn"),
                (323, "sleepy", "nod"),
                (599.99, "sleepy", None),
                (600, "sleeping", None),
            ]:
                pose = state.pose(t / rate, (0, 0), False, night=night, idle=t / rate)
                self.assertEqual((pose["mood"], pose.get("gesture")), (mood, action))
                self.assertEqual(pose["event"], 0)
            for invalid in [float("nan"), float("inf"), -1]:
                self.assertEqual(
                    state.pose(640, (0, 0), False, idle=invalid)["mood"], "sleeping"
                )
            self.assertEqual(state.pose(650, (0, 0), False, idle=0.03)["mood"], "idle")
            self.assertAlmostEqual(state.quiet, 0.03)
            for i in range(1, 40):
                pose = state.pose(650 + 55 * i, (0, 0), False, night=night, idle=0.08)
                self.assertEqual(pose["mood"], "idle")
                self.assertNotIn("gesture", pose)
        state = Behavior(0)
        state.pose(110, (0, 0), False)
        self.assertNotIn("gesture", state.pose(111, (0, 0), False, night=True))
        self.assertEqual(state.pose(115, (0, 0), False, night=True)["gesture"], "look")
        self.assertEqual(state.pose(355, (0, 0), False, night=True)["mood"], "sleeping")
        self.assertEqual(state.pose(360, (0, 0), False)["mood"], "sleeping")

    def test_manual_sleep_antics_and_priority(self):
        state = Behavior(0)
        state.action("sleeping", 1)
        self.assertEqual(state.pose(700, (0, 0), True, idle=0)["mood"], "sleeping")
        self.assertEqual(state.pose(702, (0, 0), False, jobs=1)["mood"], "working")
        state.action("sleeping", 703)
        self.assertEqual(state.pose(704, (0, 0), False, jobs=1)["mood"], "working")
        state.action("night", 710)
        self.assertEqual(state.pose(711, (0, 0), True)["mood"], "night")
        self.assertEqual(state.pose(721, (0, 0), False)["mood"], "sleeping")
        self.assertEqual(state.pose(722, (0, 0), False, idle=0.01)["mood"], "idle")
        for i, gesture in enumerate(GESTURES):
            t = 730 + 10 * i
            state.play(gesture, t)
            first = state.pose(t, (0, 0), False)
            self.assertEqual(first["gesture"], gesture)
            state.play(gesture, t + 1)
            second = state.pose(t + 2, (0, 0), True)
            self.assertNotEqual(first["event"], second["event"])
            self.assertEqual(second["gesture"], gesture)
            self.assertNotIn(
                "gesture", state.pose(t + 3, (0, 0), False, voice="listening")
            )
            self.assertNotIn("gesture", state.pose(t + 4, (0, 0), False))
        with self.assertRaises(ValueError):
            state.play("file", 900)
        state.play("nod", 910)
        self.assertNotIn("gesture", state.pose(916, (0, 0), False))
        self.assertIn("gesture", state.pose(1030, (0, 0), False))
        self.assertNotIn("gesture", state.pose(1031, (0, 0), False, idle=0.05))


class DuckDesktop(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not QApplication.instance():
            QApplication.setAttribute(Qt.AA_ShareOpenGLContexts)
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        profile = Profile(Path(folder.name).resolve() / "profile")
        profile.prepare()
        store = self.store = Store(profile)
        self.addCleanup(store.close)
        store.set("default_model", dict(provider="mock"))
        self.host = Desktop(store, testing=True)
        self.addCleanup(self.close)
        self.host.start()
        self.remote = self.host.companion
        self.duck = self.host.duck

    def close(self):
        self.host.close()
        dispose(self.host)

    def wait(self, done, limit=14):
        start = time.monotonic()
        while time.monotonic() < start + limit:
            self.app.processEvents(QEventLoop.AllEvents, 20)
            if done():
                return
            time.sleep(0.009)
        self.fail("Timed out waiting for Duck")

    def enroll(self):
        self.remote.start("https://test.example.ts.net", port=0)
        self.remote.pair()
        self.token = secrets.token_hex(32)
        self.auth = "Bearer " + self.token
        self.device = str(uuid4())
        body = encode(
            dict(
                version=1,
                code=self.remote.code,
                deviceID=self.device,
                name="Disposable iPad",
                token=self.token,
            )
        ).encode()
        self.remote.enroll(body)
        self.remote.approve(self.device)

    def test_night_greeting_and_manual_preview_are_independent(self):
        self.duck.set_style("duck")
        for hour in (0, 3, 4, 5, 12, 23):
            self.duck.action("idle", False)
            self.duck.project(hour)
            self.assertEqual(self.duck.sample()["mood"] == "night", hour < 5)
        self.duck.set_bedtime(False)
        self.duck.project(3)
        self.assertNotEqual(self.duck.sample()["mood"], "night")
        self.duck.action("night", False)
        self.assertEqual(self.duck.sample()["mood"], "night")
        self.assertIsNone(self.duck.speaker)
        self.assertIsNone(self.duck.chime)

    def test_stroll_is_click_through_and_yields_to_tablet(self):
        self.assertFalse(self.duck.walking)
        self.assertIsNone(self.duck.walk)
        self.host.toggle_cube()
        cube = self.host.cube
        before = cube.geometry()
        self.duck.set_wander(False)
        self.duck.set_walking(True)
        walk = self.duck.walk
        self.wait(lambda: walk.picture.loaded and walk.picture.last)
        self.assertTrue(self.store.get("duck.walking"))
        self.assertFalse(self.store.get("duck.wander"))
        self.assertFalse(self.duck.on_desktop)
        self.assertTrue(walk.isVisible())
        self.assertTrue(walk.windowFlags() & Qt.WindowTransparentForInput)
        self.assertTrue(walk.windowFlags() & Qt.WindowDoesNotAcceptFocus)
        self.assertTrue(walk.testAttribute(Qt.WA_ShowWithoutActivating))
        self.assertTrue(walk.testAttribute(Qt.WA_TransparentForMouseEvents))
        self.assertFalse(walk.isActiveWindow())
        start = walk.pos()
        aim = QPointF(125, 160)
        walk.screen_action((125, 160), "turn", None, cube)
        self.wait(lambda: walk.picture.last.get("pace", 0) > 0)
        self.wait(lambda: walk.trail.leg is None)
        self.assertNotEqual(walk.pos(), start)
        self.assertEqual(cube.geometry(), before)
        self.assertFalse(walk.geometry().contains(aim.toPoint()))
        self.assertFalse(set(self.duck.sample("left")) & {"face", "stride", "pace", "flight", "turn"})
        walk.browser_action(cube, (.5, .5), "web-turn")
        location = cube.mapToGlobal(QPoint(round(cube.width()/2), round(cube.height()/2)))
        self.assertEqual(walk.trail.focus.point, QPointF(location))
        self.assertEqual(walk.trail.focus.turn, "web-turn")
        self.duck.recall()
        self.assertIsNone(walk.trail.focus)
        self.duck.depart("Disposable iPad")
        self.assertTrue(walk.isHidden())
        self.assertIsNone(self.duck.walk)
        self.duck.return_home()
        self.assertIsNotNone(self.duck.walk)
        self.duck.session_change(0x02B1, 7)
        self.assertIsNone(self.duck.walk)
        self.duck.session_change(0x02B1, 8)
        self.assertIsNotNone(self.duck.walk)
        self.duck.set_walking(False)
        self.assertIsNone(self.duck.walk)
        self.assertEqual(self.duck.style, "cube")
        self.assertFalse(self.duck.present)
        self.assertEqual(cube.geometry(), before)

    def test_controls_render_actual_canvas_and_move_back(self):
        self.assertEqual(self.duck.style, "cube")
        self.assertEqual(self.duck.sound, "silent")
        panel = DuckOptions(self.host)
        self.addCleanup(dispose, panel)
        panel.resize(450, 550)
        panel.show()
        panel.styles.setCurrentIndex(2)
        self.assertEqual(self.store.get("duck.style"), "duck")
        self.host.toggle_cube()
        cube = self.host.cube
        self.wait(lambda: cube.picture and cube.picture.loaded and cube.picture.last)
        self.wait(lambda: panel.preview.loaded and panel.preview.last)
        self.assertFalse(cube.picture.dead)
        self.assertTrue(cube.picture.surface.profile.isOffTheRecord())
        self.assertTrue(cube.picture.testAttribute(Qt.WA_TransparentForMouseEvents))
        self.assertEqual(cube.picture.geometry(), cube.area)
        probe = []
        cube.picture.surface.page.runJavaScript(
            "!!window.PMDuck && !!document.querySelector('#pm-duck-night.mini') && document.querySelector('canvas').width>0",
            0,
            probe.append,
        )
        self.wait(lambda: probe)
        self.assertTrue(probe[0])
        if where := os.environ.get("PM_COLORS_GALLERY"):
            folder = Path(where)
            folder.mkdir(exist_ok=True, parents=True)
            cube.grab().save(str(folder / "windows-duck.png"))
        self.duck.project(3)
        self.wait(lambda: cube.picture.last["mood"] == "night")
        self.wait(lambda: self.duck.message and self.duck.message.isVisible())
        self.assertTrue(
            self.duck.message.testAttribute(Qt.WA_TransparentForMouseEvents)
        )
        self.duck.pat()
        self.assertIsNone(self.duck.message)
        self.wait(lambda: cube.picture.last["mood"] == "happy")
        self.assertIsNone(self.duck.speaker)
        self.assertIsNone(self.duck.chime)
        self.duck.depart("Pad")
        self.assertTrue(cube.picture.isHidden())
        self.assertEqual(self.duck.visitor, "Pad")
        self.duck.return_home()
        self.assertTrue(cube.picture.isVisible())
        self.host.toggle_cube()
        self.assertFalse(cube.isVisible())
        self.assertFalse(cube.picture.timer.isActive())
        panel.styles.setCurrentIndex(1)
        self.assertEqual(self.duck.style, "sphere")
        panel.styles.setCurrentIndex(0)
        self.assertEqual(self.duck.style, "cube")

    def test_wheel_wakes_without_moving_or_swallowing_scroll(self):
        self.assertFalse(self.duck.observing_scroll)
        self.duck.set_style("duck")
        self.assertTrue(self.duck.observing_scroll)
        view = self.host.panes[0].chat.view
        bar = view.verticalScrollBar()
        bar.setRange(0, 1000)
        bar.setValue(500)
        state = self.duck.behavior = Behavior(time.monotonic() - 700)
        self.assertEqual(
            state.pose(time.monotonic(), (0, 0), False)["mood"], "sleeping"
        )
        wheel = QWheelEvent(
            QPointF(5, 5),
            QPointF(5, 5),
            QPoint(),
            QPoint(0, -120),
            Qt.NoButton,
            Qt.NoModifier,
            Qt.ScrollPhase.NoScrollPhase,
            False,
        )
        self.app.sendEvent(view.viewport(), wheel)
        self.assertNotEqual(bar.value(), 500)
        self.assertEqual(state.pose(time.monotonic(), (0, 0), False)["mood"], "idle")
        self.duck.set_style("cube")
        self.assertFalse(self.duck.observing_scroll)

    def test_antics_menu_park_and_wake(self):
        self.duck.set_style("duck")
        self.host.toggle_cube()
        pic = self.host.cube.picture
        self.wait(lambda: pic and pic.loaded and pic.last)
        menu = self.duck.gesture_menu(pic)
        hat=menu.actions()[0]
        self.assertTrue(hat.isCheckable())
        old=self.duck.holiday_hat
        hat.trigger()
        self.wait(lambda: bool(pic.last.get("hat")) != old)
        self.assertEqual(self.duck.store.get("duck.hat"),not old)
        hat.trigger()
        actions=[a for a in menu.actions() if not a.isSeparator() and not a.isCheckable()]
        self.assertEqual(len(actions),len(GESTURES))
        for gesture, action in zip(GESTURES,actions):
            action.trigger()
            self.wait(lambda key=gesture: pic.last.get("gesture") == key)
        self.duck.action("sleeping", False)
        self.wait(lambda: pic.parked and not pic.writing)
        self.assertTrue(pic.last["paused"])
        self.assertGreater(pic.timer.interval(), 100)
        self.duck.play("shrimp")
        self.wait(lambda: not pic.parked and pic.last.get("gesture") == "shrimp")
        self.assertFalse(pic.last["paused"])
        self.assertFalse(pic.dead)

    def test_same_named_home_across_models_and_ordinary_chats(self):
        self.duck.set_style("duck")
        self.host.open_home()
        home = self.store.home_id()
        self.assertTrue(home)
        self.assertTrue(self.host.tasks.duck_active())
        self.duck.set_style("cube")
        self.assertFalse(self.host.tasks.duck_active())
        self.assertEqual(home, self.store.home_id())
        self.duck.set_style("duck")
        self.host.open_home()
        self.assertEqual(home, self.store.home_id())
        self.assertFalse(self.store.messages(home))

    def test_permission_is_per_device_and_stream_has_no_chat_data(self):
        self.enroll()
        url = "/v1/duck?seat=left"
        with self.assertRaises(Refused):
            self.remote.handle("GET", url, "", b"")
        with self.assertRaises(Refused):
            self.remote.handle("GET", url, self.auth, b"")
        self.remote.allow_duck(self.device, True)
        with self.assertRaises(Refused):
            self.remote.handle("GET", "/v1/duck?seat=other", self.auth, b"")
        self.assertFalse(
            self.remote.handle("GET", "/v1/chats", self.auth, b"")[1]["chats"]
        )
        first = self.remote.handle("GET", url, self.auth, b"")[1]
        second = self.remote.handle("GET", url, self.auth, b"")[1]
        first.close()
        self.assertIsNone(first.sample())
        self.assertEqual(self.duck.visitor, "Disposable iPad")
        frame = second.sample()
        self.assertEqual(
            set(frame), {"version", "mood", "x", "y", "jobs", "event", "level"}
        )
        self.assertGreater(frame["x"], 0)
        self.duck.play("glasses")
        pose = second.sample()
        self.assertEqual(pose["gesture"], "glasses")
        self.assertEqual(set(pose), set(frame) | {"gesture"})
        self.duck.play("tail")
        turn = second.sample()
        self.assertEqual(set(turn), set(frame) | {"extraGesture"})
        self.assertEqual(turn["extraGesture"],"tail")
        self.assertLess(len(encode(pose)), 500)
        self.remote.allow_duck(self.device, False)
        self.assertIsNone(second.sample())
        self.assertIsNone(self.duck.visitor)
        self.remote.allow_duck(self.device, True)
        third = self.remote.handle("GET", url, self.auth, b"")[1]
        self.remote.revoke(self.device)
        self.assertIsNone(third.sample())
        self.assertFalse(self.duck.visitor)

    def test_lock_closes_and_binds_a_new_visit(self):
        self.enroll()
        self.remote.allow_duck(self.device, True)
        url = "/v1/duck?seat=right"
        feed = self.remote.handle("GET", url, self.auth, b"")[1]
        self.duck.session_change(0x02B1, 7)
        self.assertIsNone(feed.sample())
        self.assertIsNone(self.duck.visitor)
        with self.assertRaises(Refused):
            self.remote.handle("GET", url, self.auth, b"")
        self.duck.session_change(0x02B1, 8)
        current = self.remote.handle("GET", url, self.auth, b"")[1]
        self.assertLess(current.sample()["x"], 0)
        self.assertIsNone(feed.sample())
        current.close()

    def test_stream_across_real_loopback(self):
        self.enroll()
        self.duck.set_style("duck")
        self.remote.allow_duck(self.device, True)
        port = self.remote.http.server.serverPort()

        def connection():
            conn = HTTPConnection("127.0.0.1", port, timeout=5)
            conn.request(
                "GET",
                "/v1/duck?seat=below",
                headers={"Authorization": self.auth, "Accept": "text/event-stream"},
            )
            response = conn.getresponse()

            def event():
                item = response.readline(512)
                self.assertTrue(item.startswith(b"data: "))
                self.assertEqual(response.readline(4), b"\n")
                return json.loads(item[6:])

            try:
                self.assertEqual(response.status, 200)
                self.assertEqual(
                    response.getheader("Content-Type"), "text/event-stream"
                )
                self.assertEqual(
                    response.getheader("Cache-Control"), "no-store, no-transform"
                )
                first = event()
                end = time.monotonic() + 4
                while time.monotonic() < end:
                    row = event()
                    if row["mood"] == "night":
                        return first, row
                self.fail("Missing action")
            finally:
                response.close()
                conn.close()

        with ThreadPoolExecutor(max_workers=1) as pool:
            result = pool.submit(connection)
            self.wait(lambda: self.duck.visitor is not None)
            self.duck.project(3)
            self.wait(result.done)
            first, second = result.result()
            self.assertEqual(first["mood"], "idle")
            self.assertLess(first["y"], 0)
            self.assertEqual(second["mood"], "night")
        self.wait(lambda: self.duck.visitor is None)
        self.assertTrue(self.duck.on_desktop)
        self.assertFalse(self.remote.http.streams)

    def test_duck_voice_panel_and_fold_preserve_access(self):
        from unittest.mock import Mock, patch

        from windows.language_packs import PACKS
        from windows.local_voice import LocalVoice
        from windows.voice import VoicePanel

        self.duck.set_style("duck")
        dialog = self.host.voice = VoicePanel(
            self.host, self.host.active_chat(), demo=True
        )
        dialog.show()
        self.wait(lambda: dialog.duck_picture and dialog.duck_picture.loaded)
        try:
            self.assertTrue(dialog.orb.isHidden())
            self.assertTrue(dialog.duck_picture.isVisible())
            dialog.show_phase("speaking")
            dialog.orb.meter(0.86)
            self.assertEqual(self.duck.sample()["mood"], "speaking")
            dialog.walk_button.click()
            active = self.duck.walk
            self.wait(lambda: active.picture.loaded and active.picture.last)
            self.assertEqual(active.picture.last["mood"], "speaking")
            self.assertTrue(dialog.duck_picture.isHidden())
            self.assertTrue(dialog.orb.isVisible())
            dialog.walk_button.click()
            self.assertFalse(self.duck.walking)
            self.assertIsNone(self.duck.walk)
            self.assertTrue(dialog.duck_picture.isVisible())
            with patch("windows.local_voice.Speaker", return_value=Mock()):
                call = LocalVoice(
                    self.host, self.host.active_chat(), dialog, "en", PACKS["en"]
                )
                levels = []
                call.meter.connect(levels.append)
                call.state = "speaking"
                call.spoken_word("hello", 0, 0, 5)
                self.assertAlmostEqual(levels[-1], 0.65)
                call.state = "paused"
                call.spoken_word("later", 0, 0, 5)
                self.assertEqual(len(levels), 1)
                call.close()
            dialog.collapse()
            self.wait(lambda: self.host.cube.picture and self.host.cube.picture.loaded)
            self.assertTrue(self.host.cube.picture.isVisible())
            self.assertTrue(all(b.isVisible() for b in self.host.cube.call_controls))
            dialog.restore()
            self.assertTrue(dialog.isVisible())
            self.assertFalse(self.host.cube.isVisible())
            self.duck.depart("Tablet")
            self.assertFalse(dialog.duck_picture.isVisible())
            self.assertFalse(dialog.orb.isHidden())
            self.duck.return_home()
            self.assertFalse(dialog.duck_picture.isHidden())
        finally:
            dialog.close()
            self.host.voice = None

    def test_read_aloud_and_studio_finish(self):
        self.duck.set_style("duck")
        self.host.reader = SimpleNamespace(busy=True)
        try:
            self.duck.reading_word("sample", 0, 0, 5)
            pose = self.duck.sample()
            self.assertEqual(pose["mood"], "speaking")
            self.assertGreater(pose["level"], 0)
            self.host.reader.busy = False
            self.assertEqual(self.duck.sample()["level"], 0)
        finally:
            self.host.reader = None
        self.host.studio.complete(
            self.host.active_chat(), {"status": "ready", "output": "test"}
        )
        self.assertEqual(self.duck.sample()["mood"], "happy")

    def test_voice_mouth_and_active_tasks(self):
        self.duck.set_style("duck")
        self.host.voice = SimpleNamespace(
            phase="speaking",
            closed=False,
            pending=False,
            orb=SimpleNamespace(level=0.8, stamp=time.monotonic()),
        )
        try:
            sample = self.duck.sample()
            self.assertEqual(sample["mood"], "speaking")
            self.assertGreater(sample["level"], 0.1)
            self.host.voice.phase = "paused"
            self.assertEqual(self.duck.sample()["mood"], "muted")
            self.assertEqual(self.duck.sample()["level"], 0)
        finally:
            self.host.voice = None
