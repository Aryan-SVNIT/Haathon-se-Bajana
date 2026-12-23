import unittest
from types import SimpleNamespace

import cv2
import numpy as np

from air_instruments.drums import HEIGHTS, Strokes, hand_points, stick_points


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
