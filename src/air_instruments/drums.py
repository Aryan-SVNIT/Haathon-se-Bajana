"""Two-dimensional air drum kit. Positions are fractions of the mirrored image."""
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


def hand_points(result):
    points = {}
    for landmarks, labels in zip(result.hand_landmarks, result.handedness):
        tip = landmarks[8]
        key = labels[0].index
        if key in points:
            key = 1 - key
        points[key] = tip.x, tip.y
    return points


def draw(frame, points, sticks, levels, flashes, now):
    h, w = frame.shape[:2]
    font = cv2.FONT_HERSHEY_SIMPLEX
    dark = (33, 23, 20)
    white = (246, 248, 252)
    cv2.rectangle(frame, (0, 0), (w, 52), dark, -1)
    mode = "STICKS   /   Red + blue tips" if sticks else "HANDS   /   Index fingertips"
    cv2.putText(frame, mode, (14, 21), font, .54, white, 1, cv2.LINE_AA)
    cv2.putText(frame, f"{len(points)}/2 tracked", (w - 118, 21), font, .45, white, 1)
    cv2.putText(frame, "Strike down across a line, then lift. Drag a pad up or down.",
                (14, 42), font, .43, (205, 210, 215), 1, cv2.LINE_AA)
    for i, name in enumerate(LABELS):
        x, y = int(w * (i + .5) / len(KIT)), int(h * levels[i])
        r = int(.094 * w)
        accent = (100, 213, 255) if i in (0, 4) else (193, 239, 92)
        lit = now < flashes[i]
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
        if event == cv2.EVENT_LBUTTONUP:
            dragging = None

    with ExitStack() as stack:
        tracker = stack.enter_context(HandTrackingEngine(max_hands=2))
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
            else:
                points = hand_points(tracker.detect(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)))
            for i, volume in strokes.update(points if dragging is None else {}, now, levels):
                channel = sounds[i].play()
                if channel is not None:
                    channel.set_volume(volume)
                flashes[i] = now + .13
            draw(frame, points, sticks, levels, flashes, now)
            cv2.imshow(WINDOW, frame)
            key = cv2.waitKey(1) & 255
            if key in (27, ord("q"), ord("Q")) or cv2.getWindowProperty(WINDOW, cv2.WND_PROP_VISIBLE) < 1:
                return
            if key == 32:
                kick.play()
            elif chr(key).lower() in ("h", "s", "r"):
                strokes.history.clear()
                if chr(key).lower() == "r":
                    levels[:] = HEIGHTS
                else:
                    sticks = chr(key).lower() == "s"
