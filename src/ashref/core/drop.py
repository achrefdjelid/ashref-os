"""How the island at the top of the screen moves: a drop that hangs from the edge, falls, and opens into what it has to show.

Everything is a spring that knows its answer for any moment, so a frame that comes late changes nothing about the movement, and a new goal takes
over from where the drop is, with the speed it has. No windows here: shell/island.py draws it, and the tests ask it for numbers."""
from __future__ import annotations

import math

BEAD = 18.0                       # the drop while it falls
FALL = 0.15                       # seconds until it opens
REACH = 26.0                      # how far it gets from the edge before the thread of water breaks


class Spring:
    """`response`: seconds it takes about, `damping`: 1 arrives without passing the mark, less goes a little past it."""
    __slots__ = ("at", "speed", "goal", "wide", "damping")

    def __init__(self, at: float = 0.0, response: float = 0.4, damping: float = 0.8):
        self.at, self.speed, self.goal = at, 0.0, at
        self.pace(response, damping)

    def pace(self, response: float, damping: float) -> None:
        self.wide, self.damping = 2 * math.pi / max(0.01, response), min(1.0, max(0.1, damping))

    def put(self, at: float) -> None:
        self.at, self.speed, self.goal = at, 0.0, at

    def step(self, dt: float) -> None:
        x, v, w, z = self.at - self.goal, self.speed, self.wide, self.damping
        if dt <= 0:
            return
        if z >= 1:
            k, e = v + w * x, math.exp(-w * dt)
            self.at, self.speed = self.goal + (x + k * dt) * e, (v - w * k * dt) * e
            return
        d = w * math.sqrt(1 - z * z)
        e, c, s = math.exp(-z * w * dt), math.cos(d * dt), math.sin(d * dt)
        k = (v + z * w * x) / d
        self.at = self.goal + e * (x * c + k * s)
        self.speed = e * (v * c - (z * w * k + d * x) * s)

    def rests(self, near: float = 0.05) -> bool:
        return abs(self.at - self.goal) < near and abs(self.speed) < near * 20


class Drop:
    """The outline: `w` by `h` around the middle, `y` from the edge. `wet` is the water that still ties it to the edge."""

    def __init__(self):
        self.w, self.h, self.y = Spring(0, 0.40, 0.76), Spring(0, 0.36, 0.80), Spring(-BEAD, 0.30, 0.72)
        self.wet, self.seen = Spring(0, 0.20, 1.0), Spring(0, 0.20, 1.0)              # seen: what is written in it
        self.side = Spring(0, 0.42, 0.74)                                          # 1: a second, small drop has parted from it
        self.state, self.gone, self.speed = "away", 0.0, 1.0                          # away, falling, open, leaving
        self.rest = (0.0, 0.0, 0.0)

    @property
    def springs(self):
        return self.w, self.h, self.y, self.wet, self.seen, self.side

    def show(self, w: float, h: float, y: float) -> None:
        self.rest = w, h, y
        if self.state == "away":
            for s, at in ((self.w, BEAD * 0.5), (self.h, BEAD * 0.5), (self.y, -BEAD), (self.wet, 1.0), (self.seen, 0.0), (self.side, 0.0)):
                s.put(at)
            self.state, self.gone = "falling", 0.0
            self.w.goal = self.h.goal = BEAD
            self.y.goal = y + 9
        elif self.state != "falling":
            self.open()

    def open(self) -> None:
        self.state = "open"
        w, h, y = self.rest
        grows = w * h >= self.w.at * self.h.at
        self.w.pace(0.42 if grows else 0.36, 0.74 if grows else 0.86)
        self.h.pace(0.38 if grows else 0.33, 0.78 if grows else 0.90)
        self.y.pace(0.34, 0.78)
        self.w.goal, self.h.goal, self.y.goal, self.wet.goal = w, h, y, 0.0

    def leave(self) -> None:
        if self.state in ("away", "leaving"):
            return
        self.state, self.gone = "leaving", 0.0
        self.w.pace(0.30, 0.95)
        self.h.pace(0.28, 0.95)
        self.w.goal = self.h.goal = BEAD
        self.seen.goal = self.side.goal = 0.0

    def jump(self) -> None:
        """For whoever has switched movement off."""
        if self.state == "leaving":
            self.state = "away"
        elif self.state == "falling":
            self.open()
        if self.state == "open":
            self.seen.goal = 1.0
        for s in self.springs:
            s.put(s.goal)

    def step(self, dt: float) -> bool:
        """False once nothing moves any more."""
        dt *= self.speed
        self.gone += dt
        if self.state == "falling" and self.gone >= FALL:
            self.open()
        elif self.state == "leaving" and self.w.at < BEAD * 2.4 and self.y.goal > -BEAD:
            self.y.pace(0.26, 1.0)
            self.y.goal, self.wet.goal = -BEAD * 1.6, 1.0
        elif self.state == "open" and not self.seen.goal and self.roomy():
            self.seen.goal = 1.0
        for s in self.springs:
            s.step(dt)
        if self.state == "leaving" and self.y.at + self.h.at < 0:
            self.state = "away"
            for s in self.springs:
                s.put(s.goal)
            return False
        if self.state == "open" and self.w.rests() and self.h.rests() and self.y.rests() and self.wet.rests(0.004) and self.seen.rests(0.004) and self.side.rests(0.002):
            for s in self.springs:
                s.put(s.goal)
            return False
        return self.state != "away"

    def roomy(self) -> bool:
        """Words come once there is room for them: cut off at both ends they would look like a fault."""
        w, h, _y = self.rest
        return self.w.at > 0.84 * w and self.h.at > 0.80 * h

    def thread(self) -> float:
        """Half the width of the water between the edge and the drop where it is thinnest; 0 when it has parted."""
        far = max(0.0, 1 - max(0.0, self.y.at) / REACH)
        return min(self.w.at / 2, 7.0) * max(0.0, min(1.0, self.wet.at)) * far

    def corner(self, most: float) -> float:
        return max(0.0, min(most, self.h.at / 2, self.w.at / 2))
