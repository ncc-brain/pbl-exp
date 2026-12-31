import importlib.util
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

PUPIL_LABS_PATH = (
    Path(__file__).resolve().parents[1] / "src" / "pred_brain" / "exp" / "pupil_labs.py"
)


def load_pupil_labs_module():
    fake_core = MagicMock()
    fake_gui = MagicMock()
    fake_logging = MagicMock()
    fake_psychopy = MagicMock(core=fake_core, gui=fake_gui, logging=fake_logging)
    fake_simple = MagicMock()
    fake_pl = MagicMock()
    fake_pl.realtime_api.simple = fake_simple

    modules = {
        "psychopy": fake_psychopy,
        "pupil_labs": fake_pl,
        "pupil_labs.realtime_api": fake_pl.realtime_api,
        "pupil_labs.realtime_api.simple": fake_simple,
    }
    with patch.dict(sys.modules, modules):
        spec = importlib.util.spec_from_file_location("pl_under_test", PUPIL_LABS_PATH)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return module, fake_core, fake_gui, fake_simple


class PupilLabsTests(unittest.TestCase):
    def setUp(self):
        self.pl, self.core, self.gui, self.simple = load_pupil_labs_module()

    def test_get_pupil_labs_device_validation(self):
        with self.assertRaises(ValueError):
            self.pl.get_pupil_labs_device(search_duration_seconds=0)
        with self.assertRaises(TypeError):
            self.pl.get_pupil_labs_device(n_offset_measurements=True)
        with self.assertRaises(ValueError):
            self.pl.get_pupil_labs_device(n_offset_measurements=0)

    def test_get_pupil_labs_device_cancel_quits(self):
        dlg = Mock(OK=False)
        self.gui.Dlg.return_value = dlg
        self.core.quit.side_effect = SystemExit(0)
        with self.assertRaises(SystemExit):
            self.pl.get_pupil_labs_device()
        self.core.quit.assert_called_once()

    def test_get_pupil_labs_device_closes_on_failed_offset_estimate(self):
        first_dlg = Mock(OK=True)
        first_dlg.show.return_value = ["Yes"]
        confirm_dlg = Mock(OK=True)
        self.gui.Dlg.side_effect = [first_dlg, confirm_dlg]

        device = Mock(
            version_glasses="2.1.0",
            module_serial="SN123",
            address="192.168.0.50",
            battery_state="OK",
            battery_level_percent=90,
        )
        device.estimate_time_offset.return_value = None
        self.simple.discover_devices.return_value = [device]

        with self.assertRaisesRegex(RuntimeError, "clock offset"):
            self.pl.get_pupil_labs_device()

        device.close.assert_called_once()

    def test_configure_template_validates_verify_or_post_upfront(self):
        device = Mock()
        with self.assertRaisesRegex(ValueError, "verify_or_post"):
            self.pl.configure_pupil_labs_template(
                device, "Recording", verify_or_post="invalid"
            )
        device.get_template.assert_not_called()
        device.close.assert_not_called()

    def test_configure_template_cancel_closes_device_and_quits(self):
        device = Mock()
        device.get_template.return_value = Mock(name="Wrong")
        device.get_template.return_value.name = "Wrong"
        self.gui.Dlg.return_value = Mock(OK=False)
        self.core.quit.side_effect = SystemExit(0)

        with self.assertRaises(SystemExit):
            self.pl.configure_pupil_labs_template(device, "Expected")
        device.close.assert_called_once()
        self.core.quit.assert_called_once()

    def test_send_event_to_pupil_labs_requires_offset_when_device_given(self):
        # No device -> safe no-op.
        self.pl.send_event_to_pupil_labs("onset", device=None, clock_offset_ns=None)

        # Device without offset -> ValueError instead of silent drop.
        device = Mock()
        with self.assertRaisesRegex(ValueError, "clock_offset_ns"):
            self.pl.send_event_to_pupil_labs("onset", device=device)
        device.send_event.assert_not_called()

        # Device with offset -> sends adjusted timestamp.
        with patch.object(self.pl, "time_ns", return_value=1_000_000):
            self.pl.send_event_to_pupil_labs(
                "onset", device=device, clock_offset_ns=250_000
            )
        device.send_event.assert_called_once_with(
            "onset", event_timestamp_unix_ns=750_000
        )


if __name__ == "__main__":
    unittest.main()
