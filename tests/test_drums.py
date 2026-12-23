import unittest
from types import SimpleNamespace

import cv2
import numpy as np

from air_instruments.drums import HEIGHTS, HandStrokes, Strokes, hand_points, stick_points


class DrumTests(unittest.TestCase):
    def setUp(self):
        self.s = Strokes()

    def test_rebound_and_velocity(self):
        def move(y, t):
            return self.s.update({0: (.3, y)}, t, HEIGHTS)
        self.assertFalse(move(.63, 0))
        soft = move(.73, .1)
        self.assertEqual(soft[0][0], 1)
        self.assertFalse(move(.71, .13))
        self.assertFalse(move(.76, .16))
        self.assertFalse(move(.61, .21))
        self.assertGreater(move(.78, .25)[0][1], soft[0][1])

    def test_missing_and_slow(self):
        for t, y in enumerate([.66, .69, .73]):
            self.assertFalse(self.s.update({0: (.3, y)}, t * .1, HEIGHTS))
        self.s.update({0: (.3, .55)}, .3, HEIGHTS)
        self.s.update({}, .32, HEIGHTS)
        self.assertFalse(self.s.update({0: (.3, .8)}, .35, HEIGHTS))

    def test_coloured_sticks(self):
        for t, y in [(0, 150), (.05, 250)]:
            frame = np.zeros((480, 640, 3), np.uint8)
            cv2.circle(frame, (64, y), 9, (0, 0, 255), -1)
            cv2.circle(frame, (576, y), 9, (255, 0, 0), -1)
            hits = self.s.update(stick_points(frame), t, HEIGHTS)
        self.assertEqual([pad for pad, volume in hits], [0, 4])

    def test_hands_reordered(self):
        def hands(keys, y):
            return hand_points(SimpleNamespace(
                hand_landmarks=[[SimpleNamespace(x=.3 + k*.4, y=y)]*21 for k in keys],
                handedness=[[SimpleNamespace(index=k)] for k in keys]))
        self.s.update(hands([0, 1], .55), 0, HEIGHTS)
        hits = self.s.update(hands([1, 0], .8), .08, HEIGHTS)
        self.assertEqual(sorted(i for i, v in hits), [1, 3])


class BareHandTests(unittest.TestCase):
    def setUp(self):
        self.s = HandStrokes()

    def move(self, t, y, key=0):
        return self.s.update({key: (.3, y)}, t, HEIGHTS)[1]

    def test_short_gap_and_label_flip(self):
        self.move(0, .65)
        self.assertEqual(self.s.ready, {0: 1})
        self.s.update({}, .04, HEIGHTS)
        self.assertEqual(self.s.ready, {})
        self.assertEqual(self.move(.09, .74, 1)[0][0], 1)

    def test_stale_track_and_reset(self):
        self.move(0, .63)
        self.assertFalse(self.move(.25, .74))
        self.move(.30, .62)
        self.s.reset()
        self.assertFalse(self.move(.34, .76))

    def test_decelerating_swing_and_rearm(self):
        self.move(0, .67)
        self.move(.06, .718)
        self.assertEqual(len(self.move(.10, .724)), 1)
        self.assertFalse(self.move(.14, .711))
        self.assertFalse(self.move(.18, .74))
        self.move(.22, .66)
        self.assertEqual(len(self.move(.26, .75)), 1)

    def test_no_drift_hits(self):
        for i in range(21):
            self.assertFalse(self.move(i*.04, .65 + .004*i))

    def test_simultaneous_swapped_labels(self):
        self.s.update({0: (.3, .6), 1: (.7, .57)}, 0, HEIGHTS)
        _, hits = self.s.update({1: (.3, .78), 0: (.7, .74)}, .08, HEIGHTS)
        self.assertEqual(sorted(i for i, v in hits), [1, 3])

    def test_finger_curl_does_not_move_palm(self):
        hand = [SimpleNamespace(x=.3, y=.6) for _ in range(21)]
        data = SimpleNamespace(hand_landmarks=[hand], handedness=[[SimpleNamespace(index=0)]])
        before = hand_points(data)
        hand[8].y = .8
        self.assertEqual(before, hand_points(data))
        self.assertEqual(hand_points(data, fingertip=True)[0][1], .8)
