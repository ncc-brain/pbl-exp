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
            "location,resource_id\nG1,light-1\nH3,   \n", encoding="utf-8"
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
        with patch.object(hue, "_load_hue_mapping") as load:
            with patch.object(self.client, "_request", return_value={}):
                self.client.set_light("G1")
        load.assert_not_called()

    def test_default_mapping_is_loaded_relative_to_module(self):
        client = hue.HueBridgeClient()
        self.assertEqual(
            client.mapping,
            hue._load_hue_mapping(str(HUE_PATH.with_name("hue_mapping.csv"))),
        )

    def test_missing_mapping_file(self):
        with self.assertRaises(FileNotFoundError):
            hue.HueBridgeClient(mapping_filepath=self.mapping_path + ".missing")

    def test_load_hue_mapping_default_remains_permissive(self):
        with patch("builtins.print"):
            self.assertEqual(hue._load_hue_mapping(self.mapping_path + ".missing"), {})


class RenameLightTests(HueTestCase):
    def test_renames_light_with_trimmed_name(self):
        response = {"data": [{"rid": "light-1"}], "errors": []}
        with patch.object(self.client, "_request", return_value=response) as request:
            result = self.client.rename_light("light-1", "  Desk light  ")
        self.assertIs(result, response)
        request.assert_called_once_with(
            "PUT", LIGHT_URL, payload={"metadata": {"name": "Desk light"}}
        )

    def test_empty_name_does_not_send_request(self):
        with patch.object(self.client, "_request") as request:
            with self.assertRaises(ValueError):
                self.client.rename_light("light-1", "  ")
        request.assert_not_called()

    def test_bridge_errors_are_reported(self):
        with patch.object(self.client, "_request", return_value={"errors": ["failed"]}):
            with self.assertRaisesRegex(hue.HueBridgeError, "failed"):
                self.client.rename_light("light-1", "Desk")

    def test_rename_mapped_lights_skips_empty_ids(self):
        self.client.mapping["K1"] = "light-2"
        with patch.object(self.client, "_request", return_value={}) as request:
            renamed = self.client.rename_mapped_lights()
        self.assertEqual(renamed, ["G1", "K1"])
        self.assertEqual(
            request.call_args_list,
            [
                call("PUT", LIGHT_URL, payload={"metadata": {"name": "G1"}}),
                call(
                    "PUT",
                    "/resource/light/light-2",
                    payload={"metadata": {"name": "K1"}},
                ),
            ],
        )

    def test_rename_mapped_lights_reports_errors_after_attempting_all(self):
        self.client.mapping[""] = "light-bad-name"
        self.client.mapping["K1"] = "light-2"
        with patch.object(
            self.client, "_request", side_effect=[{"errors": ["failed"]}, {}]
        ) as request:
            with self.assertRaises(hue.HueBridgeError) as error:
                self.client.rename_mapped_lights()
        self.assertIn("G1", str(error.exception))
        self.assertIn("Light name cannot be empty", str(error.exception))
        self.assertEqual(request.call_count, 2)
        self.assertEqual(request.call_args_list[-1].args[1], "/resource/light/light-2")

    def test_rename_mapped_lights_with_no_ids(self):
        self.client.mapping = {"H3": ""}
        with patch.object(self.client, "_request") as request:
            self.assertEqual(self.client.rename_mapped_lights(), [])
        request.assert_not_called()


class InteractiveWorkflowTests(HueTestCase):
    def test_discovery_uses_existing_client(self):
        with (
            patch.object(self.client, "get_bridge", return_value={}) as bridge,
            patch.object(
                self.client, "start_device_discovery", return_value={}
            ) as start,
            patch.object(
                self.client, "wait_for_discovery", return_value={"lastscan": "done"}
            ) as wait,
            patch.object(self.client, "list_lights", return_value=[]) as lights,
            patch("builtins.print"),
        ):
            self.client.discover_and_list_lights()
        bridge.assert_called_once_with()
        start.assert_called_once_with()
        wait.assert_called_once_with()
        lights.assert_called_once_with()

    def test_interactive_mapping_updates_configured_file_and_client(self):
        confirmation = Mock(OK=True)
        location = Mock(OK=True, data=[" h3 "])
        gui = Mock()
        gui.Dlg.side_effect = [confirmation, location]
        lights = [{"id": "light-2", "metadata": {"name": "Desk"}, "on": {"on": True}}]
        with (
            patch.dict(sys.modules, {"psychopy": Mock(gui=gui)}),
            patch.object(self.client, "get_bridge", return_value={}),
            patch.object(self.client, "list_lights", return_value=lights),
            patch.object(self.client, "turn_light_off") as turn_off,
            patch.object(self.client, "turn_light_on") as turn_on,
            patch("builtins.print"),
        ):
            self.client.map_lights_interactive()
        turn_off.assert_called_once_with("light-2")
        turn_on.assert_called_once_with("light-2")
        self.assertEqual(self.client.mapping, {"G1": "light-1", "H3": "light-2"})
        self.assertEqual(hue._load_hue_mapping(self.mapping_path), self.client.mapping)

    def test_cancelled_mapping_does_not_change_file_or_client(self):
        original = Path(self.mapping_path).read_text(encoding="utf-8")
        gui = Mock()
        gui.Dlg.return_value = Mock(OK=False)
        with (
            patch.dict(sys.modules, {"psychopy": Mock(gui=gui)}),
            patch.object(self.client, "get_bridge") as bridge,
            patch("builtins.print"),
        ):
            self.client.map_lights_interactive()
        bridge.assert_not_called()
        self.assertEqual(self.client.mapping, {"G1": "light-1", "H3": ""})
        self.assertEqual(Path(self.mapping_path).read_text(encoding="utf-8"), original)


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
