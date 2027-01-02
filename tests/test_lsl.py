import importlib.util
import re
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

LSL_PATH = Path(__file__).resolve().parents[1] / "src" / "pred_brain" / "exp" / "lsl.py"


def load_lsl_module():
    fake_pylsl = MagicMock()
    with patch.dict(sys.modules, {"pylsl": fake_pylsl}):
        spec = importlib.util.spec_from_file_location("lsl_under_test", LSL_PATH)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return module, fake_pylsl


class LslTests(unittest.TestCase):
    def setUp(self):
        self.lsl, self.pylsl = load_lsl_module()

    def test_create_lsl_markers_outlet(self):
        outlet = self.lsl.create_lsl_markers_outlet(
            name="MyMarkers", source_id="src-1", channel_label="Event"
        )
        self.pylsl.StreamInfo.assert_called_once_with(
            name="MyMarkers",
            type="Markers",
            channel_count=1,
            channel_format="string",
            source_id="src-1",
        )
        self.assertIs(outlet, self.pylsl.StreamOutlet.return_value)

    def test_start_and_stop_lsl_audio_capture(self):
        fake_psychopy_logging = Mock()
        with (
            patch.dict(sys.modules, {"psychopy.logging": fake_psychopy_logging}),
            patch.object(self.lsl.subprocess, "Popen") as popen,
            self.assertLogs(self.lsl._logger, level="INFO") as start_logs,
        ):
            self.lsl.start_lsl_audio_capture(
                Path("AudioCaptureCLI.exe"),
                device=2,
                name="Mic",
                rate=48000,
                channels=1,
                format="Int16",
                ts_offset_us=500,
            )
        popen.assert_called_once_with(
            [
                "AudioCaptureCLI.exe",
                "--device",
                "2",
                "--name",
                "Mic",
                "--rate",
                "48000",
                "--channels",
                "1",
                "--format",
                "Int16",
                "--ts-offset-us",
                "500",
            ]
        )
        self.assertIn("Started LSL audio capture with command:", start_logs.output[0])
        fake_psychopy_logging.info.assert_called_once()

        # Graceful stop logs info.
        graceful_proc = Mock()
        graceful_proc.poll.return_value = None
        graceful_proc.wait.return_value = 0
        with (
            patch.dict(sys.modules, {"psychopy.logging": fake_psychopy_logging}),
            self.assertLogs(self.lsl._logger, level="INFO") as stop_logs,
        ):
            self.lsl.stop_lsl_audio_capture(graceful_proc, timeout=1.0)
        graceful_proc.terminate.assert_called_once()
        graceful_proc.kill.assert_not_called()
        self.assertIn("Stopped LSL audio capture.", stop_logs.output[0])

        # Already-exited process logs info and returns without terminating.
        exited_proc = Mock()
        exited_proc.poll.return_value = 0
        with self.assertLogs(self.lsl._logger, level="INFO") as exited_logs:
            self.lsl.stop_lsl_audio_capture(exited_proc, timeout=1.0)
        exited_proc.terminate.assert_not_called()
        self.assertIn("had already exited", exited_logs.output[0])

        # Timeout falls back to kill and logs warning.
        proc = Mock()
        proc.poll.return_value = None
        proc.wait.side_effect = [subprocess.TimeoutExpired("cmd", 1.0), 0]
        with (
            patch.dict(sys.modules, {"psychopy.logging": fake_psychopy_logging}),
            self.assertLogs(self.lsl._logger, level="WARNING") as kill_logs,
        ):
            self.lsl.stop_lsl_audio_capture(proc, timeout=1.0)
        proc.terminate.assert_called_once()
        proc.kill.assert_called_once()
        self.assertIn(
            "did not exit within 1 seconds; killed process.",
            kill_logs.output[0],
        )
        fake_psychopy_logging.warning.assert_called_once()

        with self.assertRaises(ValueError):
            self.lsl.stop_lsl_audio_capture(proc, timeout=0)

    def test_check_lsl_streams_exact_vs_regex_matching(self):
        stream = Mock()
        stream.name.return_value = "Neon Gaze 2"
        stream.type.return_value = "Gaze"
        self.pylsl.resolve_streams.return_value = [stream]

        # Plain string with space must match EXACTLY, not as a regex substring.
        ok, streams = self.lsl.check_lsl_streams({"name": "Neon Gaze"})
        self.assertFalse(ok)
        self.assertEqual(streams, [stream])

        ok, _ = self.lsl.check_lsl_streams({"name": "Neon Gaze 2", "type": "Gaze"})
        self.assertTrue(ok)

        # Compiled pattern matches as regex.
        ok, _ = self.lsl.check_lsl_streams({"name": re.compile(r"Neon Gaze \d+$")})
        self.assertTrue(ok)

        # Explicit regex=True enables regex matching for strings.
        ok, _ = self.lsl.check_lsl_streams({"name": r"Neon Gaze"}, regex=True)
        self.assertTrue(ok)

        with self.assertRaises(ValueError):
            self.lsl.check_lsl_streams({"name": "x"}, wait_time=-1)

    def test_lab_recorder_init_validation(self):
        with self.assertRaises(ValueError):
            self.lsl.LabRecorder(host="   ")
        with self.assertRaises(TypeError):
            self.lsl.LabRecorder(port=True)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            self.lsl.LabRecorder(port=0)
        with self.assertRaises(ValueError):
            self.lsl.LabRecorder(timeout=-1)

    def test_lab_recorder_launch_returns_none_when_already_running(self):
        recorder = self.lsl.LabRecorder(host="10.0.0.2", port=22345)
        conn = MagicMock()
        with (
            patch.object(
                self.lsl.socket, "create_connection", return_value=conn
            ) as create_conn,
            patch.object(self.lsl.subprocess, "Popen") as popen,
            self.assertLogs(self.lsl._logger, level="INFO") as launch_logs,
        ):
            result = recorder.launch("LabRecorder.exe")
        self.assertIsNone(result)
        self.assertIsNone(recorder.process)
        popen.assert_not_called()
        create_conn.assert_called_once_with(("10.0.0.2", 22345), timeout=0.5)
        self.assertIn(
            "LabRecorder is already available on 10.0.0.2:22345.",
            launch_logs.output[0],
        )

    def test_lab_recorder_launch_terminates_process_on_timeout(self):
        recorder = self.lsl.LabRecorder()
        proc = Mock()
        proc.poll.return_value = None
        with (
            patch.object(
                self.lsl.socket, "create_connection", side_effect=OSError("refused")
            ),
            patch.object(self.lsl.subprocess, "Popen", return_value=proc),
            patch.object(self.lsl.time, "monotonic", side_effect=[0.0, 0.0, 0.5, 1.0]),
            patch.object(self.lsl.time, "sleep"),
        ):
            with self.assertRaises(TimeoutError):
                recorder.launch("LabRecorder.exe", timeout=0.5)
        proc.terminate.assert_called_once()
        self.assertIsNone(recorder.process)

    def test_lab_recorder_commands_and_close(self):
        recorder = self.lsl.LabRecorder(host="127.0.0.1", port=22345, timeout=2.0)
        sock = MagicMock()
        sock.__enter__.return_value = sock

        with patch.object(
            self.lsl.socket, "create_connection", return_value=sock
        ) as create_conn:
            recorder.set_filename(root="data", filename="run1.xdf")
            recorder.update()
            recorder.stop_recording()

        create_conn.assert_called_with(("127.0.0.1", 22345), timeout=2.0)
        self.assertEqual(
            [c.args[0] for c in sock.sendall.call_args_list],
            [b"filename {root:data} {template:run1.xdf}\n", b"update\n", b"stop\n"],
        )

        sock.reset_mock()
        with (
            patch.object(recorder, "update") as update_mock,
            patch.object(self.lsl.socket, "create_connection", return_value=sock),
        ):
            recorder.start_recording(select_all_streams=False)
        update_mock.assert_not_called()
        sock.sendall.assert_called_once_with(b"start\n")

        sock.reset_mock()
        with (
            patch.object(recorder, "update") as update_mock,
            patch.object(self.lsl.socket, "create_connection", return_value=sock),
        ):
            recorder.start_recording(select_all_streams=True)
        update_mock.assert_called_once_with()
        self.assertEqual(
            [c.args[0] for c in sock.sendall.call_args_list],
            [b"select all\n", b"start\n"],
        )

        proc = Mock()
        proc.poll.return_value = None
        recorder.process = proc
        with self.assertLogs(self.lsl._logger, level="INFO") as close_logs:
            recorder.close(timeout=1.0)
        proc.terminate.assert_called_once()
        self.assertIsNone(recorder.process)
        self.assertIn("Closed LabRecorder process.", close_logs.output[0])


if __name__ == "__main__":
    unittest.main()
