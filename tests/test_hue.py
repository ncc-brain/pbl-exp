import importlib.util
import os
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
TEST_KEY = "test-application-key"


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
        self.client = hue.HueBridgeClient(
            application_key=TEST_KEY,
            mapping_filepath=self.mapping_path,
        )

        self.wait = Mock()
        fake_psychopy = Mock(core=Mock(wait=self.wait))
        patcher = patch.dict(sys.modules, {"psychopy": fake_psychopy})
        patcher.start()
        self.addCleanup(patcher.stop)


class InitAndMappingTests(HueTestCase):
    def test_defaults_to_bundled_key_and_supports_env_var_overrides(self):
        with patch.dict(os.environ, {}, clear=True):
            client = hue.HueBridgeClient(mapping_filepath=self.mapping_path)
            self.assertEqual(client.application_key, hue.APPLICATION_KEY)
            self.assertEqual(client.bridge_url, f"https://{hue.BRIDGE_IP}")

        with patch.dict(
            os.environ,
            {
                "HUE_APPLICATION_KEY": "env-key",
                "HUE_BRIDGE_IP": "https://10.0.0.5/",
            },
            clear=True,
        ):
            client = hue.HueBridgeClient(mapping_filepath=self.mapping_path)
            self.assertEqual(client.application_key, "env-key")
            self.assertEqual(client.bridge_url, "https://10.0.0.5")

    def test_invalid_init_arguments(self):
        with self.assertRaises(ValueError):
            hue.HueBridgeClient(
                application_key="   ", mapping_filepath=self.mapping_path
            )
        with self.assertRaises(ValueError):
            hue.HueBridgeClient(
                bridge_ip="   ",
                application_key=TEST_KEY,
                mapping_filepath=self.mapping_path,
            )
        with self.assertRaises(TypeError):
            hue.HueBridgeClient(
                application_key=TEST_KEY,
                timeout=True,  # type: ignore[arg-type]
                mapping_filepath=self.mapping_path,
            )
        with self.assertRaises(ValueError):
            hue.HueBridgeClient(
                application_key=TEST_KEY,
                timeout=0,
                mapping_filepath=self.mapping_path,
            )

    def test_mapping_is_loaded_once_at_init(self):
        self.assertEqual(self.client.mapping, {"G1": "light-1", "H3": ""})
        with patch.object(hue, "_load_hue_mapping") as load:
            with patch.object(self.client, "_request", return_value={}):
                self.client.set_light("G1")
        load.assert_not_called()

    def test_default_mapping_is_loaded_relative_to_module(self):
        client = hue.HueBridgeClient(application_key=TEST_KEY)
        self.assertEqual(
            client.mapping,
            hue._load_hue_mapping(str(HUE_PATH.with_name("hue_mapping.csv"))),
        )

    def test_missing_and_malformed_mapping_file(self):
        with self.assertRaises(FileNotFoundError):
            hue.HueBridgeClient(
                application_key=TEST_KEY,
                mapping_filepath=self.mapping_path + ".missing",
            )

        with self.assertWarns(UserWarning):
            self.assertEqual(hue._load_hue_mapping(self.mapping_path + ".missing"), {})

        bad_csv = Path(self.tempdir.name) / "bad.csv"
        bad_csv.write_text("foo,bar\n1,2\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "location"):
            hue.HueBridgeClient(application_key=TEST_KEY, mapping_filepath=bad_csv)


class LightControlTests(HueTestCase):
    def test_turn_light_on_and_off_check_errors(self):
        with patch.object(self.client, "_request", return_value={"errors": ["boom"]}):
            with self.assertRaisesRegex(hue.HueBridgeError, "boom"):
                self.client.turn_light_on("light-1")
            with self.assertRaisesRegex(hue.HueBridgeError, "boom"):
                self.client.turn_light_off("light-1")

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

    def test_invalid_brightness_and_bool_rejected(self):
        with patch.object(self.client, "_request") as request:
            for kwargs in (
                dict(brightness=-1),
                dict(brightness=101),
                dict(brightness=float("nan")),
                dict(on=False, brightness=50),
            ):
                with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                    self.client.set_light("G1", **kwargs)
            with self.assertRaises(TypeError):
                self.client.set_light("G1", brightness=True)  # type: ignore[arg-type]
        request.assert_not_called()

    def test_set_all_lights_validates_upfront_even_with_no_mapped_ids(self):
        self.client.mapping = {"H3": ""}
        with patch.object(self.client, "_request") as request:
            with self.assertRaises(ValueError):
                self.client.set_all_lights(on=False, brightness=50)
        request.assert_not_called()

    def test_turn_light_on_for_rejects_bool_and_turns_off_on_interrupt(self):
        with self.assertRaises(TypeError):
            self.client.turn_light_on_for("G1", True)  # type: ignore[arg-type]

        self.wait.side_effect = KeyboardInterrupt
        with patch.object(self.client, "_request", return_value={}) as request:
            with self.assertRaises(KeyboardInterrupt):
                self.client.turn_light_on_for("G1", 1.5, brightness=75)
        self.assertEqual(
            request.call_args_list,
            [
                put({"on": {"on": True}, "dimming": {"brightness": 75.0}}),
                put({"on": {"on": False}}),
            ],
        )

    def test_interactive_mapping_can_write_to_custom_output_filepath(self):
        out_path = Path(self.tempdir.name) / "custom_mapping.csv"
        confirmation = Mock(OK=True)
        location = Mock(OK=True, data=[" h3 "])
        gui = Mock()
        gui.Dlg.side_effect = [confirmation, location]
        lights = [{"id": "light-2", "metadata": {"name": "Desk"}, "on": {"on": True}}]
        with (
            patch.dict(sys.modules, {"psychopy": Mock(gui=gui)}),
            patch.object(self.client, "get_bridge", return_value={}),
            patch.object(self.client, "list_lights", return_value=lights),
            patch.object(self.client, "turn_light_off"),
            patch.object(self.client, "turn_light_on"),
            patch("builtins.print"),
        ):
            self.client.map_lights_interactive(output_filepath=out_path)
        self.assertEqual(
            hue._load_hue_mapping(out_path), {"G1": "light-1", "H3": "light-2"}
        )


if __name__ == "__main__":
    unittest.main()
