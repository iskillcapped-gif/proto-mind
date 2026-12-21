"""Click-through desktop companion. Coordinates live only in this process.

The agent's authorized driver reports physical screen pixels. Browser widgets,
the cube and this overlay use Qt logical positions. Never move the cursor or
read another screen here. Only normalized gait values reach the local canvas.
"""

from __future__ import annotations

import math
import random
import time
from dataclasses import dataclass

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QCursor, QGuiApplication
from PySide6.QtWidgets import QWidget

WIDTH, HEIGHT = 106, 112


def logical_point(point, displays):
    """Windows keeps native screen origins when scaling Qt desktop sizes."""
    x, y = point
    for rect, ratio in displays:
        if not math.isfinite(ratio) or ratio <= 0:
            continue
        local_x, local_y = (x - rect.x()) / ratio, (y - rect.y()) / ratio
        if 0 <= local_x < rect.width() and 0 <= local_y < rect.height():
            return QPointF(rect.x() + local_x, rect.y() + local_y)
    return None


def distance(a, b):
    return math.hypot(a.x() - b.x(), a.y() - b.y())


def footprint(point):
    return QRectF(point.x() - WIDTH / 2, point.y() - HEIGHT / 2, WIDTH, HEIGHT)


@dataclass(frozen=True)
class Display:
    frame: QRectF
    usable: QRectF

    @property
    def inset(self):
        dx = min(self.usable.width() / 2, WIDTH / 2 + 7)
        dy = min(self.usable.height() / 2, HEIGHT / 2 + 6)
        return self.usable.adjusted(dx, dy, -dx, -dy)

    def fit(self, point):
        r = self.inset
        return QPointF(
            max(r.left(), min(r.right(), point.x())),
            max(r.top(), min(r.bottom(), point.y())),
        )

    def beside(self, target, origin, avoid, pointer):
        # Prefer the near side and leave room for the pointer, Stop and cube.
        offsets = [
            (-106, 34),
            (106, 34),
            (-106, -40),
            (106, -40),
            (0, 112),
            (0, -112),
            (-95, 99),
            (95, 99),
            (-95, -99),
            (95, -99),
            (-139, 0),
            (139, 0),
            (0, 133),
            (0, -133),
        ]
        result = self.fit(target)
        best = math.inf

        def consider(p, bias):
            nonlocal best, result
            p = self.fit(p)
            area = footprint(p).adjusted(-8, -8, 8, 8)
            gap = distance(p, target)
            score = bias + abs(gap - 110)
            if origin is not None:
                score += distance(origin, p) * 0.12
            if gap < 92 or area.contains(target):
                score += 50_000
            if any(area.intersects(o) for o in avoid):
                score += 5_000
            if area.contains(pointer):
                score += 1_000
            if score < best:
                best, result = score, p

        for i, (dx, dy) in enumerate(offsets):
            consider(target + QPointF(dx, dy), i * 3)
        if best >= 1000:
            # At a screen corner, clamping can put every nearby perch inside
            # the cube. Try the nearest points just beyond each obstacle.
            x, y = target.x(), target.y()
            xs = [x, x - 106, x + 106, self.inset.left(), self.inset.right()]
            ys = [y, y - 112, y + 112, self.inset.top(), self.inset.bottom()]
            for obstacle in avoid:
                xs += [
                    obstacle.left() - WIDTH / 2 - 14,
                    obstacle.right() + WIDTH / 2 + 14,
                ]
                ys += [
                    obstacle.top() - HEIGHT / 2 - 14,
                    obstacle.bottom() + HEIGHT / 2 + 14,
                ]
            for x in xs:
                for y in ys:
                    consider(QPointF(x, y), 50)
        return result


@dataclass(frozen=True)
class Leg:
    start: QPointF
    end: QPointF
    time: float
    duration: float
    phase: float
    turns: float
    height: float
    flight: float
    face: float
    skate: bool


@dataclass(frozen=True)
class Focus:
    turn: str
    point: QPointF
    until: float
    stop_bar: QRectF | None


class Trail:
    def __init__(self):
        self.center = self.leg = self.focus = self.last_screen = None
        self.gait = {}
        self.exploring = self.following = self.go_home = False
        self.next_walk = 0
        self.arrival = None
        self.landings = self.rest_until = 0
        self.next_ride = True

    @property
    def destination(self):
        return self.leg.end if self.leg else self.center

    def attend(self, point, turn, now, stop_bar=None):
        if turn and point is not None and math.isfinite(point.x() + point.y()):
            self.focus = Focus(turn, point, now + 4.2, stop_bar)

    def release(self, turn):
        if self.focus and self.focus.turn == turn:
            self.focus = None

    def recall(self, now):
        self.focus = None
        self.next_walk = now + 25
        self.go_home = True

    def move(self, point, now, quick, reduced):
        start = self.center
        d = distance(start, point)
        if reduced or d < 1.5:
            self.center, self.leg, self.gait = point, None, {}
            return
        if self.leg and distance(self.leg.end, point) < 2:
            return
        duration = min(1.02, 0.22 + d / 1150) if quick else min(4.8, 0.38 + d / 152)
        airborne = min(1, max(0, (d / duration - 215) / 290))
        level = not quick and d >= 280 and abs(point.y() - start.y()) < 5
        skate = level and self.next_ride
        if level:
            self.next_ride = not self.next_ride
        self.leg = Leg(
            start,
            point,
            now,
            duration,
            self.gait.get("stride", 0),
            min(d / 72, duration * 2.25),
            min(82, d * 0.11) * airborne,
            airborne,
            (point.x() - start.x()) / d,
            skate,
        )

    def advance(self, now, reduced, display):
        leg = self.leg
        if not leg:
            return
        t = min(1, max(0, (now - leg.time) / leg.duration))
        if t >= 1 or reduced:
            self.center, self.leg, self.gait = display.fit(leg.end), None, {}
            return
        edge = 0.16
        ramp = min(t, 1 - t)
        progress = ramp * ramp / (2 * edge) if ramp < edge else ramp - edge / 2
        u = progress / (1 - edge) if t <= 0.5 else 1 - progress / (1 - edge)
        pace = min(1, ramp / edge)
        self.center = display.fit(
            leg.start
            + (leg.end - leg.start) * u
            - QPointF(0, leg.height * 4 * u * (1 - u))
        )
        self.gait = {
            "stride": leg.phase + u * leg.turns * math.tau,
            "pace": pace,
            "flight": leg.flight * pace,
            "face": leg.face,
            "ride": pace if leg.skate else 0,
        }

    def update(
        self,
        now,
        displays,
        core,
        pointer,
        *,
        idle,
        resting,
        wander,
        reduced,
        performing=False,
        roll=random.random,
    ):
        if not displays:
            self.__init__()
            return
        if self.focus and (
            resting
            or now >= self.focus.until
            or not any(s.frame.contains(self.focus.point) for s in displays)
        ):
            self.focus = None
        anchor = core.center() if core else None
        home_screen = next(
            (s for s in displays if anchor is not None and s.frame.contains(anchor)),
            displays[0],
        )
        display = next(
            (s for s in displays if self.focus and s.frame.contains(self.focus.point)),
            home_screen,
        )
        r = display.inset
        avoid = [core] if core else []
        if self.focus and self.focus.stop_bar:
            avoid.append(self.focus.stop_bar)
        home = (
            display.beside(anchor, None, avoid, anchor)
            if anchor is not None and display.frame.contains(anchor)
            else r.bottomRight()
        )
        changed = display.usable != self.last_screen
        if changed:
            self.last_screen = display.usable
            self.center = display.fit(self.center) if self.center is not None else home
            self.next_walk = now + 1.5
            self.leg, self.gait, self.exploring = None, {}, False
        on_stroll = self.exploring and self.leg is not None
        self.advance(now, reduced, display)
        point = self.center
        free = idle and wander and not (reduced or resting or performing or self.focus or self.go_home)
        if not free or changed or now >= self.rest_until:
            self.arrival = None
        if on_stroll and not self.leg and free:
            interludes = ("wave", "tracks", "bubble", "tail", "ruffle", "dance", "heart", "firefly")
            if self.landings % 2 == 0:
                self.arrival = interludes[self.landings // 2 % len(interludes)]
                self.rest_until = now + 6
            self.landings += 1
        if resting:
            self.leg, self.gait, self.go_home = None, {}, False
            self.next_walk = now + 8
            return
        if self.focus:
            target = self.focus.point
            spot = self.destination
            if (
                self.following
                and not changed
                and 94 <= distance(spot, target) <= 158
                and not any(o.intersects(footprint(spot)) for o in avoid)
            ):
                return
            self.move(display.beside(target, point, avoid, pointer), now, True, reduced)
            self.exploring, self.following, self.go_home = False, True, False
            return
        allowed = idle and wander and not reduced
        if (performing and allowed and not self.go_home and not self.following
                and not any(o.intersects(footprint(point)) for o in avoid)):
            self.leg, self.gait = None, {}
            self.next_walk = max(self.next_walk, now + 5)
            return
        if (
            self.following
            or self.go_home
            or (self.exploring and not allowed)
            or changed
            or (not self.exploring and distance(self.destination, home) > 2)
            or any(o.intersects(footprint(self.destination)) for o in avoid)
        ):
            self.arrival = None
            self.move(home, now, True, reduced)
            if self.following or self.exploring:
                self.next_walk = now + 12
            self.exploring = self.following = self.go_home = False
        if not allowed:
            self.next_walk = max(self.next_walk, now + 5)
            return
        if now < self.next_walk or self.leg or self.arrival:
            return
        self.next_walk = now + 19 + 20 * roll()
        edge_x = r.left() if point.x() < r.center().x() else r.right()
        for _ in range(6):
            step = 160 + 380 * roll()
            direction = -1 if roll() < 0.5 else 1
            dest = display.fit(QPointF(point.x() + direction * step, r.bottom()))
            if point.y() < r.bottom() - 126:
                dest = display.fit(QPointF(edge_x, min(r.bottom(), point.y() + step)))
            if (
                distance(point, dest) > 98
                and distance(pointer, dest) > 125
                and not any(o.intersects(footprint(dest)) for o in avoid)
            ):
                self.exploring = True
                self.move(dest, now, abs(point.y() - dest.y()) > 130, False)
                break


class DuckWalk(QWidget):
    def __init__(self, duck):
        from windows.duck import DuckPicture

        super().__init__(
            None,
            # A Tool can still be made active by Qt on show. Like the
            # night bubble, use a no-activate top level with input passthrough.
            Qt.ToolTip
            | Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.WindowDoesNotAcceptFocus
            | Qt.WindowTransparentForInput
            | Qt.NoDropShadowWindowHint,
        )
        self.duck = duck
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_QuitOnClose, False)
        self.setFocusPolicy(Qt.NoFocus)
        self.setFixedSize(WIDTH, HEIGHT)
        self.trail = Trail()
        self.idle = True
        self.performing = False
        self.timer = QTimer(self, interval=100, timerType=Qt.PreciseTimer)
        self.timer.timeout.connect(self.tick)
        self.picture = DuckPicture(duck, compact=True, parent=self)
        self.picture.setGeometry(self.rect())
        self.picture.motion = self.pose
        self.picture.broken.connect(self.failed)
        self.tick()

    def failed(self):
        if self.duck.walk is self:
            self.duck.set_walking(False)

    def stop(self):
        self.timer.stop()
        self.picture.motion = None
        self.picture.timer.stop()
        self.hide()
        self.deleteLater()

    def pose(self, row):
        self.idle = row["mood"] == "idle" and not row["jobs"]
        self.performing = bool(row.get("gesture"))
        if (self.idle and not self.performing and self.trail.arrival
                and not self.trail.focus and not self.trail.leg):
            row["gesture"] = self.trail.arrival
        point = self.trail.center
        if point is None:
            return
        if self.trail.focus:
            aim = self.trail.focus.point
        elif self.trail.leg:
            aim = self.trail.destination
        else:
            aim = QCursor.pos()
        span = 96 if self.trail.focus else 168
        row["x"] = math.tanh((aim.x() - point.x()) / span)
        row["y"] = math.tanh((aim.y() - point.y() + 10) / span)
        row.update(self.trail.gait)

    def recall(self):
        self.trail.recall(time.monotonic())
        self.tick()

    def screen_action(self, point, turn, frame, bar):
        if point is None and frame is not None and frame.window:
            point = (frame.rect[2] - 18, frame.rect[3] - 28)
        if point is None:
            return
        logical = logical_point(
            point,
            ((s.geometry(), s.devicePixelRatio()) for s in QGuiApplication.screens()),
        )
        if logical is not None:
            self.trail.attend(
                logical,
                turn,
                time.monotonic(),
                QRectF(bar.frameGeometry()) if bar.isVisible() else None,
            )
            self.tick()

    def browser_action(self, view, marker, turn):
        if not view.isVisible() or view.window().isMinimized() or view.size().isEmpty():
            return
        point = QPoint(
            round(marker[0] * view.width()), round(marker[1] * view.height())
        )
        if view.visibleRegion().contains(point):
            self.trail.attend(QPointF(view.mapToGlobal(point)), turn, time.monotonic())
            self.tick()

    def tick(self):
        if not self.duck.can_travel():
            self.hide()
            return
        cube = self.duck.host.cube
        displays = [
            Display(QRectF(s.geometry()), QRectF(s.availableGeometry()))
            for s in QGuiApplication.screens()
        ]
        core = QRectF(cube.frameGeometry()) if cube.isVisible() else None
        pointer = QCursor.pos()
        self.trail.update(
            time.monotonic(),
            displays,
            core,
            QPointF(pointer),
            idle=self.idle and not self.duck.host.voice_active(),
            resting=self.duck.resting,
            wander=self.duck.wander,
            reduced=self.duck.reduced,
            performing=self.performing,
        )
        if self.trail.center is None:
            self.hide()
        else:
            origin = footprint(self.trail.center).topLeft().toPoint()
            if origin != self.pos():
                self.move(origin)
            if not self.isVisible():
                self.show()
            alpha = (
                0.22
                if self.frameGeometry().adjusted(-3, -3, 3, 3).contains(pointer)
                or (core and core.intersects(footprint(self.trail.center)))
                else 1
            )
            if abs(self.windowOpacity() - alpha) > 0.01:
                self.setWindowOpacity(alpha)
        rate = 16 if self.trail.leg else 240 if self.duck.resting else 100
        if not self.timer.isActive() or self.timer.interval() != rate:
            self.timer.start(rate)
