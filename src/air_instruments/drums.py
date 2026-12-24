"""Two-dimensional air drum kit. Positions are fractions of the mirrored image."""
from collections import deque
from math import hypot
from contextlib import ExitStack
from time import monotonic

import cv2
import pygame

from .audio import initialize_audio, make_percussion
from .tracking import HandTrackingEngine, open_camera

KIT = ("hihat_closed", "snare", "high_tom", "low_tom", "crash")
LABELS = ("HI-HAT", "SNARE", "TOM 1", "TOM 2", "CRASH")
HEIGHTS = (.48, .72, .56, .68, .43)
COLORS = ((80, 75, 255), (255, 175, 50))
WINDOW = "Air Drums"


class Strokes:
    def __init__(self):
        self.history = {}

    def update(self, points, now, levels):
        hits = []
        previous, self.history = self.history, {}
        for key, (x, y) in points.items():
            px, py, last, armed = previous.get(key, (x, y, now, set()))
            dt = now - last
            if not 0 < dt <= .14 or abs(x - px) > .23:
                armed = set()
            for i, line in enumerate(levels):
                if y < line - .05:
                    armed.add(i)
                elif y >= line and i in armed:
                    armed.remove(i)
                    if py < line and (y - py) / dt >= .45:
                        # Interpolate the crossing even if we skipped the whole pad.
                        at = px + (x - px) * (line - py) / (y - py)
                        if abs(at - (i + .5) / len(levels)) <= .094:
                            hits.append((i, min(1., .22 + (y - py) / dt / 3)))
                            armed.clear()
                            break
            self.history[key] = x, y, now, armed
        return hits


def stick_points(frame):
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    red = (cv2.inRange(hsv, (0, 135, 90), (9, 255, 255)) |
           cv2.inRange(hsv, (170, 135, 90), (179, 255, 255)))
    blue = cv2.inRange(hsv, (98, 120, 75), (132, 255, 255))
    h, w = frame.shape[:2]
    points = {}
    for key, mask in enumerate((red, blue)):
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        for blob in sorted(contours, key=cv2.contourArea, reverse=True):
            m = cv2.moments(blob)
            if .00008 < m["m00"] / (w * h) < .016:
                points[key] = m["m10"] / m["m00"] / w, m["m01"] / m["m00"] / h
                break
    return points


class HandStrokes:
    """Match by location across label flips, and measure speed over a short swing."""
    lift = .035
    max_gap = .135

    def __init__(self):
        self.history = {}
        self.ready = {}

    def reset(self):
        self.history.clear()
        self.ready.clear()

    def _assign(self, detections):
        # At most two hands. Choose the lower-cost of the two possible mappings.
        def cost(mapping):
            total = 0
            for key, (x, y) in mapping.items():
                if key not in self.history:
                    total += .36
                else:
                    px, py, _ = self.history[key][-1]
                    total += hypot(x - px, y - py)
            return total

        flipped = {1 - key: point for key, point in detections.items()}
        return min((detections, flipped), key=cost)

    def update(self, detections, now, levels):
        for key, samples in list(self.history.items()):
            if not 0 < now - samples[-1][2] <= self.max_gap:
                del self.history[key]
        points = self._assign(detections)
        self.ready.clear()
        hits = []
        for key, (x, y) in points.items():
            samples = self.history.setdefault(key, deque(maxlen=24))
            if samples:
                px, py, last = samples[-1]
                if abs(x - px) > .20 or abs(y - py) > .38:
                    samples.clear()
            while samples and now - samples[0][2] > .20:
                samples.popleft()
            if samples:
                px, py, last = samples[-1]
                for i, line in enumerate(levels):
                    if not py < line <= y:
                        continue
                    at = px + (x - px) * (line - py) / (y - py)
                    if abs(at - (i + .5) / len(levels)) > .094:
                        continue
                    # Use an earlier high point even if the player slowed at impact.
                    speed = max(((y - sy) / (now - t) for _, sy, t in samples
                                 if sy <= line - self.lift), default=0)
                    if speed >= .24:
                        hits.append((i, min(1., .30 + speed / 3)))
                        samples.clear()
                    break
            samples.append((x, y, now))
            i = int(x * len(levels))
            if 0 <= i < len(levels) and abs(x - (i + .5) / len(levels)) <= .094:
                if y < levels[i] and any(sy <= levels[i] - self.lift for _, sy, _ in samples):
                    self.ready[key] = i
        return points, hits


def hand_points(result, fingertip=False):
    points = {}
    for landmarks, labels in zip(result.hand_landmarks, result.handedness):
        # A curled finger moves its tip even when the palm is still.
        anchors = [landmarks[i] for i in ((8,) if fingertip else (0, 5, 9, 13, 17))]
        key = labels[0].index
        if key in points:
            key = 1 - key
        points[key] = (sum(p.x for p in anchors) / len(anchors),
                       sum(p.y for p in anchors) / len(anchors))
    return points


def draw(frame, points, sticks, levels, flashes, now, ready=(), fingertip=False):
    h, w = frame.shape[:2]
    font = cv2.FONT_HERSHEY_SIMPLEX
    dark = (33, 23, 20)
    white = (246, 248, 252)
    cv2.rectangle(frame, (0, 0), (w, 52), dark, -1)
    mode = "STICKS   /   Red + blue tips" if sticks else ("HANDS / Fingertips" if fingertip else "HANDS / Palms")
    cv2.putText(frame, mode, (14, 21), font, .54, white, 1, cv2.LINE_AA)
    cv2.putText(frame, f"{len(points)}/2 tracked", (w - 118, 21), font, .45, white, 1)
    help_text = "Strike down across a line, then lift. Drag a pad up or down."
    if not sticks:
        help_text = ("Lift dot above dashes, then swing through solid line. F: palm/tip"
                     if points else "Show your palms to the camera. Keep wrists and fingers in view.")
    cv2.putText(frame, help_text,
                (14, 42), font, .43, (205, 210, 215), 1, cv2.LINE_AA)
    for i, name in enumerate(LABELS):
        x, y = int(w * (i + .5) / len(KIT)), int(h * levels[i])
        r = int(.094 * w)
        accent = (100, 213, 255) if i in (0, 4) else (193, 239, 92)
        lit = now < flashes[i]
        if not sticks:
            guide = round((levels[i] - HandStrokes.lift) * h)
            for start in range(x-r, x+r, 12):
                cv2.line(frame, (start, guide), (min(start+6, x+r), guide), white, 2)
            if i in ready:
                cv2.rectangle(frame, (x-31, guide-22), (x+31, guide-3), dark, -1)
                cv2.putText(frame, "READY", (x-24, guide-8), font, .45, accent, 1, cv2.LINE_AA)
        cv2.ellipse(frame, (x, y+17), (r, 20), 0, 0, 360, accent if lit else dark, -1)
        cv2.line(frame, (x-r, y), (x+r, y), white if lit else accent, 4)
        width = cv2.getTextSize(name, font, .46, 1)[0][0]
        cv2.putText(frame, name, (x-width//2, y+23), font, .46,
                    dark if lit else white, 1, cv2.LINE_AA)
    for key, (x, y) in points.items():
        center = int(w*x), int(h*y)
        cv2.circle(frame, center, 10, white, 2)
        cv2.circle(frame, center, 8, COLORS[key], -1)
    cv2.rectangle(frame, (0, h-30), (w, h), dark, -1)
    cv2.putText(frame, "H Hands    S Sticks    Space Kick    R Reset pads    Q Quit",
                (14, h-10), font, .46, white, 1, cv2.LINE_AA)


def run_drums():
    initialize_audio()
    sounds = [make_percussion(name) for name in KIT]
    kick = make_percussion("kick")
    levels = list(HEIGHTS)
    flashes = [0.] * len(KIT)
    strokes = Strokes()
    hands = HandStrokes()
    fingertip = False
    sticks = False
    dragging = None

    def mouse(event, x, y, flags, data):
        nonlocal dragging
        if event == cv2.EVENT_LBUTTONDOWN:
            i = int(x / w * len(KIT))
            if 0 <= i < len(KIT) and abs(y - levels[i]*h - 16) <= 24:
                dragging = i
        if dragging is not None:
            levels[dragging] = min(.81, max(.25, (y-16)/h))
            strokes.history.clear()
            hands.reset()
        if event == cv2.EVENT_LBUTTONUP:
            dragging = None

    with ExitStack() as stack:
        tracker = stack.enter_context(HandTrackingEngine(max_hands=2, confidence=.40))
        camera = open_camera()
        stack.callback(camera.release)
        cv2.namedWindow(WINDOW)
        stack.callback(cv2.destroyAllWindows)
        w, h = 640, 480
        cv2.setMouseCallback(WINDOW, mouse)
        while True:
            ok, frame = camera.read()
            if not ok:
                raise RuntimeError("Lost webcam input.")
            now = monotonic()
            frame = cv2.flip(frame, 1)
            h, w = frame.shape[:2]
            if sticks:
                points = stick_points(frame)
                hits = strokes.update(points if dragging is None else {}, now, levels)
            else:
                result = tracker.detect(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
                points = hand_points(result, fingertip)
                hits = []
                if dragging is None:
                    points, hits = hands.update(points, now, levels)
            for i, volume in hits:
                channel = sounds[i].play()
                if channel is not None:
                    channel.set_volume(volume)
                flashes[i] = now + .13
            draw(frame, points, sticks, levels, flashes, now, hands.ready.values(), fingertip)
            cv2.imshow(WINDOW, frame)
            key = cv2.waitKey(1) & 255
            if key in (27, ord("q"), ord("Q")) or cv2.getWindowProperty(WINDOW, cv2.WND_PROP_VISIBLE) < 1:
                return
            if key == 32:
                kick.play()
            elif chr(key).lower() in ("h", "s", "r", "f"):
                strokes.history.clear()
                hands.reset()
                if chr(key).lower() == "f":
                    sticks = False
                    fingertip = not fingertip
                elif chr(key).lower() == "r":
                    levels[:] = HEIGHTS
                else:
                    sticks = chr(key).lower() == "s"
