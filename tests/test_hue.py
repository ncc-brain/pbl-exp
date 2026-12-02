import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, call, patch

HUE_PATH = Path(__file__).resolve().parents[1] / "src" / "pred_brain" / "exp" / "hue.py"
spec = importlib.util.spec_from_file_location("hue", HUE_PATH)
assert spec is not None and spec.loader is not None
hue = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hue)

LIGHT_URL = "/resource/light/light-1"


def put(payload):
    return call("PUT", LIGHT_URL, payload=payload)


class HueTestCase(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        self.mapping_path = str(Path(self.tempdir.name) / "mapping.csv")
        Path(self.mapping_path).write_text(
            "location, resource_id\nG1,light-1\nH3,   \n", encoding="utf-8"
        )
        self.client = hue.HueBridgeClient(mapping_filepath=self.mapping_path)

        # Stand-in so the tests do not need PsychoPy installed.
        self.wait = Mock()
        fake_psychopy = Mock(core=Mock(wait=self.wait))
        patcher = patch.dict(sys.modules, {"psychopy": fake_psychopy})
        patcher.start()
        self.addCleanup(patcher.stop)


class MappingTests(HueTestCase):
    def test_mapping_is_loaded_once_at_init(self):
        self.assertEqual(self.client.mapping, {"G1": "light-1", "H3": ""})
        with patch.object(hue, "load_hue_mapping") as load:
            with patch.object(self.client, "_request", return_value={}):
                self.client.set_light("G1")
        load.assert_not_called()

    def test_default_mapping_is_loaded_relative_to_module(self):
        client = hue.HueBridgeClient()
        self.assertEqual(
            client.mapping,
            hue.load_hue_mapping(str(HUE_PATH.with_name("hue_mapping.csv"))),
        )

    def test_missing_mapping_file(self):
        with self.assertRaises(FileNotFoundError):
            hue.HueBridgeClient(mapping_filepath=self.mapping_path + ".missing")

    def test_load_hue_mapping_default_remains_permissive(self):
        with patch("builtins.print"):
            self.assertEqual(hue.load_hue_mapping(self.mapping_path + ".missing"), {})


class SetLightTests(HueTestCase):
    def test_set_light_on_off_and_brightness(self):
        cases = [
            (dict(), {"on": {"on": True}}),
            (dict(on=False), {"on": {"on": False}}),
            (
                dict(brightness=40),
                {"on": {"on": True}, "dimming": {"brightness": 40.0}},
            ),
        ]
        for kwargs, payload in cases:
            with self.subTest(kwargs=kwargs):
                with patch.object(self.client, "_request", return_value={}) as request:
                    result = self.client.set_light("G1", **kwargs)
                self.assertTrue(result)
                self.assertEqual(request.call_args_list, [put(payload)])

    def test_invalid_brightness(self):
        with patch.object(self.client, "_request") as request:
            for kwargs in (
                dict(brightness=-1),
                dict(brightness=101),
                dict(brightness=float("nan")),
                dict(on=False, brightness=50),
            ):
                with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                    self.client.set_light("G1", **kwargs)
        request.assert_not_called()

    def test_unknown_and_empty_locations(self):
        with patch.object(self.client, "_request") as request:
            with self.assertRaises(KeyError):
                self.client.set_light("missing")
            with self.assertWarnsRegex(UserWarning, "H3"):
                self.assertFalse(self.client.set_light("H3"))
            with self.assertWarnsRegex(UserWarning, "H3"):
                self.assertFalse(self.client.turn_light_on_for("H3", 1))
        request.assert_not_called()

    def test_bridge_errors_are_reported(self):
        with patch.object(self.client, "_request", return_value={"errors": ["x"]}):
            with self.assertRaises(hue.HueBridgeError):
                self.client.set_light("G1")

    def test_set_all_lights_skips_empty_ids(self):
        self.client.mapping["K1"] = "light-2"
        with patch.object(self.client, "_request", return_value={}) as request:
            result = self.client.set_all_lights(brightness=20)
        self.assertEqual(result, ["G1", "K1"])
        payload = {"on": {"on": True}, "dimming": {"brightness": 20.0}}
        self.assertEqual(
            request.call_args_list,
            [put(payload), call("PUT", "/resource/light/light-2", payload=payload)],
        )

    def test_set_all_lights_off_and_invalid_brightness(self):
        with patch.object(self.client, "_request", return_value={}) as request:
            self.client.set_all_lights(on=False)
            self.assertEqual(request.call_args_list, [put({"on": {"on": False}})])
            with self.assertRaises(ValueError):
                self.client.set_all_lights(on=False, brightness=50)

    def test_set_all_lights_attempts_all_then_reports_failures(self):
        self.client.mapping["K1"] = "light-2"
        responses = [{"errors": ["x"]}, {}]
        with patch.object(self.client, "_request", side_effect=responses) as request:
            with self.assertRaisesRegex(hue.HueBridgeError, "G1"):
                self.client.set_all_lights()
        self.assertEqual(request.call_count, 2)


class TimedLightTests(HueTestCase):
    def test_turns_on_with_brightness_waits_then_off(self):
        operations = Mock()
        with patch.object(self.client, "_request", return_value={}) as request:
            operations.attach_mock(request, "request")
            operations.attach_mock(self.wait, "wait")
            result = self.client.turn_light_on_for("G1", 2.5, brightness=80)

        self.assertTrue(result)
        self.assertEqual(
            operations.mock_calls,
            [
                call.request(
                    "PUT",
                    LIGHT_URL,
                    payload={"on": {"on": True}, "dimming": {"brightness": 80.0}},
                ),
                call.wait(2.5),
                call.request("PUT", LIGHT_URL, payload={"on": {"on": False}}),
            ],
        )

    def test_invalid_duration(self):
        with patch.object(self.client, "_request") as request:
            for duration in (0, -1, float("nan"), float("inf")):
                with self.subTest(duration=duration), self.assertRaises(ValueError):
                    self.client.turn_light_on_for("G1", duration)
        request.assert_not_called()

    def test_off_is_attempted_when_wait_is_interrupted(self):
        self.wait.side_effect = KeyboardInterrupt
        with patch.object(self.client, "_request", return_value={}) as request:
            with self.assertRaises(KeyboardInterrupt):
                self.client.turn_light_on_for("G1", 1)
        self.assertEqual(request.call_args_list[-1], put({"on": {"on": False}}))

    def test_off_error_is_reported(self):
        with patch.object(
            self.client, "_request", side_effect=[{}, {"errors": ["off failed"]}]
        ):
            with self.assertRaises(hue.HueBridgeError):
                self.client.turn_light_on_for("G1", 1)


if __name__ == "__main__":
    unittest.main()
