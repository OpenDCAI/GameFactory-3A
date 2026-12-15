"""UE5 records inputs at the engine level, independent of OS keyboard APIs."""

import unittest

from engine_adapters.common.playtest import input_plan
from engine_adapters.ue5.playtest.client import _expected_events, _plan


class UE5PlaytestInputTests(unittest.TestCase):
    def plan(self, steps, bindings=None, fps=20):
        request = input_plan({"setup": {"action_bindings": bindings or {}}, "steps": steps})
        return _plan(request["scenario"], 1, fps)

    def test_short_tap_gets_distinct_press_and_release_frames(self):
        actions, frames = self.plan([{"action": "jump", "duration_ms": 1}], {"jump": "SpaceBar"})
        self.assertEqual(frames, 20)
        self.assertEqual(actions, [{"kind": "key", "key": "SpaceBar", "start": 0, "release": 1}])
        self.assertEqual(_expected_events(actions), 2)

    def test_held_key_wait_and_second_press(self):
        actions, _ = self.plan([{"action": "move", "key": "W", "duration_ms": 200},
                                {"action": "wait", "duration_ms": 100},
                                {"action": "move", "key": "W", "duration_ms": 200}])
        self.assertEqual([(a["start"], a["release"]) for a in actions], [(0, 3), (4, 5), (6, 9)])
        self.assertEqual(_expected_events(actions), 4)

    def test_pointer_down_up_are_single_edges(self):
        for phase in ("mouse_down", "mouse_up", "mouse_move"):
            with self.subTest(phase=phase):
                actions, _ = self.plan([{"action": phase, "x": 0.5, "y": 0.5}])
                self.assertEqual(_expected_events(actions), 1)

    def test_missing_binding_and_overflow_are_rejected(self):
        with self.assertRaises(ValueError):
            self.plan([{"action": "jump"}])
        with self.assertRaises(ValueError):
            self.plan([{"action": "jump", "key": "SpaceBar", "duration_ms": 600}] * 2)
