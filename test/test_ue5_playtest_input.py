"""UE5 records inputs at the engine level, independent of OS keyboard APIs."""

import tempfile
import unittest

from engine_adapters.ue5 import UEClient


class UE5PlaytestInputTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.client = UEClient(work.name)
        self.addCleanup(self.client.close)
        result = self.client.project.create()
        self.assertTrue(result["ok"], result)

    def plan(self, steps, bindings=None, fps=20):
        plan = {"setup": {"action_bindings": bindings or {}}, "steps": steps,
                "recording": {"duration": 1, "fps": fps}}
        result = self.client.playtest.run(plan, dry_run=True)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["operation"], "playtest.run")
        return result["data"]

    def test_short_tap_gets_distinct_press_and_release_frames(self):
        data = self.plan([{"action": "jump", "duration_ms": 1}], {"jump": "SpaceBar"})
        self.assertEqual(data["target_frames"], 20)
        self.assertEqual(data["actions"], [{"kind": "key", "key": "SpaceBar", "start": 0, "release": 1}])
        self.assertEqual(data["expected_events"], 2)

    def test_held_key_wait_and_second_press(self):
        data = self.plan([{"action": "move", "key": "W", "duration_ms": 200},
                          {"action": "wait", "duration_ms": 100},
                          {"action": "move", "key": "W", "duration_ms": 200}])
        self.assertEqual([(a["start"], a["release"]) for a in data["actions"]], [(0, 3), (4, 5), (6, 9)])
        self.assertEqual(data["expected_events"], 4)

    def test_pointer_down_up_are_single_edges(self):
        for phase in ("mouse_down", "mouse_up", "mouse_move"):
            with self.subTest(phase=phase):
                data = self.plan([{"action": phase, "x": 0.5, "y": 0.5}])
                self.assertEqual(data["expected_events"], 1)

    def test_missing_binding_and_overflow_are_rejected(self):
        for steps in ([{"action": "jump"}], [{"action": "jump", "key": "SpaceBar", "duration_ms": 600}] * 2):
            with self.subTest(steps=steps):
                result = self.client.playtest.run({"steps": steps, "recording": {"duration": 1}}, dry_run=True)
                self.assertFalse(result["ok"])
                self.assertEqual(result["diagnostics"][0]["code"], "INVALID_ARGUMENT")
