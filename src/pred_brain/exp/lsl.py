"""Create LSL markers, manage audio capture, and control LabRecorder."""

from __future__ import annotations

import logging
import math
import re
import socket
import subprocess
import sys
import time
from numbers import Real
from pathlib import Path
from typing import Any, Literal

import pylsl

_logger = logging.getLogger(__name__)


def _log_info(message: str) -> None:
    """Log an info message to PsychoPy logging (if loaded) and stdlib logging."""
    psychopy_logging = sys.modules.get("psychopy.logging")
    if psychopy_logging is not None and hasattr(psychopy_logging, "info"):
        psychopy_logging.info(message)
    _logger.info(message)


def _log_warning(message: str) -> None:
    """Log a warning message to PsychoPy logging (if loaded) and stdlib logging."""
    psychopy_logging = sys.modules.get("psychopy.logging")
    if psychopy_logging is not None and hasattr(psychopy_logging, "warning"):
        psychopy_logging.warning(message)
    _logger.warning(message)


def _validate_timeout(
    value: float, name: str = "timeout", *, allow_zero: bool = False
) -> float:
    """Validate a timeout or wait duration."""
    if isinstance(value, bool) or not isinstance(value, Real):
        raise TypeError(f"{name} must be a real number, not {type(value).__name__}.")
    numeric = float(value)
    if not math.isfinite(numeric) or (numeric < 0 if allow_zero else numeric <= 0):
        qualifier = "non-negative" if allow_zero else "positive"
        raise ValueError(f"{name} must be a {qualifier} finite number of seconds.")
    return numeric


def create_lsl_markers_outlet(
    name: str = "ExperimentMarkers",
    source_id: str | None = None,
    channel_label: str = "ExperimentMarker",
) -> pylsl.StreamOutlet:
    """Create an LSL outlet for string-valued experiment markers.

    Parameters
    ----------
    name : str, default="ExperimentMarkers"
        Name of the LSL stream.
    source_id : str or None, default=None
        Source ID for the LSL stream. If ``None``, an ID based on the hostname
        is used.
    channel_label : str, default="ExperimentMarker"
        Label for the single channel in the LSL stream.

    Returns
    -------
    pylsl.StreamOutlet
        The created LSL outlet for sending experiment markers.
    """
    if source_id is None:
        source_id = f"{name}_{socket.gethostname()}"
    stream_info = pylsl.StreamInfo(
        name=name,
        type="Markers",
        channel_count=1,
        channel_format="string",
        source_id=source_id,
    )
    channels = stream_info.desc().append_child("channels")
    channel = channels.append_child("channel")
    channel.append_child_value("label", channel_label)
    channel.append_child_value("type", "Markers")
    channel.append_child_value("unit", "")
    _log_info(f"Created LSL markers outlet '{name}' (source_id='{source_id}').")
    return pylsl.StreamOutlet(stream_info)


def start_lsl_audio_capture(
    cli_path: str | Path,
    device: str | int | None = None,
    name: str | None = None,
    api: str | None = None,
    config: str | Path | None = None,
    rate: int | None = None,
    channels: int | None = None,
    format: Literal["Int16", "Int32", "Float"] | None = None,
    ts_offset_us: int | None = None,
) -> subprocess.Popen[bytes]:
    """Start LSL audio capture via ``AudioCaptureCLI`` and return the process.

    Omitted options are left to the configuration file or the CLI defaults.

    Parameters
    ----------
    cli_path : str or pathlib.Path
        Path to the ``AudioCaptureCLI`` executable.
    device : str, int, or None, default=None
        Device index (see ``--list``) or ID. If omitted, the configuration or
        CLI default is used.
    name : str or None, default=None
        LSL stream name. If omitted, the configuration or CLI default is used.
    api : str or None, default=None
        Capture API (see ``--list``). The CLI default is the first API with
        available devices.
    config : str, pathlib.Path, or None, default=None
        Path to a GUI ``.cfg`` file. Other options override its settings.
    rate : int or None, default=None
        Sample rate in Hz. The CLI default is device preferred.
    channels : int or None, default=None
        Channel count. The CLI default is device preferred.
    format : {"Int16", "Int32", "Float"} or None, default=None
        Audio format: ``"Int16"``, ``"Int32"``, or ``"Float"``. The CLI
        default is device preferred.
    ts_offset_us : int or None, default=None
        Number of microseconds to subtract from every timestamp to account for
        the device's measured input latency.

    Returns
    -------
    subprocess.Popen
        Process handle for the audio capture.
    """
    command = [str(cli_path)]

    if device is not None:
        command.extend(["--device", str(device)])
    if name is not None:
        command.extend(["--name", str(name)])
    if api is not None:
        command.extend(["--api", str(api)])
    if config is not None:
        command.extend(["--config", str(config)])
    if rate is not None:
        command.extend(["--rate", str(rate)])
    if channels is not None:
        command.extend(["--channels", str(channels)])
    if format is not None:
        command.extend(["--format", str(format)])
    if ts_offset_us is not None:
        command.extend(["--ts-offset-us", str(ts_offset_us)])

    process = subprocess.Popen(command)
    _log_info(
        f"Started LSL audio capture with command: {subprocess.list2cmdline(command)}."
    )
    return process


def stop_lsl_audio_capture(
    process: subprocess.Popen[Any], timeout: float = 5.0
) -> None:
    """Stop an LSL audio-capture process and wait for it to exit.

    On Windows, termination is forceful; it does not request a graceful
    shutdown from the audio-capture process. If the process does not exit
    within ``timeout`` seconds, it is killed.

    Parameters
    ----------
    process : subprocess.Popen
        Audio-capture process returned by :func:`start_lsl_audio_capture`.
    timeout : float, default=5.0
        Maximum number of seconds to wait for the process to exit after
        termination is requested.

    Raises
    ------
    TypeError
        If ``timeout`` is not a real number.
    ValueError
        If ``timeout`` is not positive and finite.
    """
    timeout = _validate_timeout(timeout)

    if process.poll() is not None:
        _log_info("LSL audio capture process had already exited.")
        return

    process.terminate()
    try:
        process.wait(timeout=timeout)
        _log_info("Stopped LSL audio capture.")
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()
        _log_warning(
            f"LSL audio capture did not exit within {timeout:g} seconds; "
            "killed process."
        )


def check_lsl_streams(
    stream_criteria: dict[str, Any] | list[dict[str, Any]],
    wait_time: float = 3.0,
    *,
    regex: bool = False,
) -> tuple[bool, list[pylsl.StreamInfo]]:
    """Check whether the specified LSL streams are available within the wait time.

    Parameters
    ----------
    stream_criteria : dict or list of dict
        One or more sets of stream attributes. All attributes in a dictionary
        must match the same stream. Values compiled with :func:`re.compile`
        are always matched with :meth:`re.Pattern.search` against string
        attributes. Plain string values are compared for exact equality unless
        ``regex=True``.
    wait_time : float, default=3.0
        Maximum number of seconds to wait for the stream(s) to become available.
    regex : bool, default=False
        If ``True``, string values in ``stream_criteria`` are treated as
        regular expressions and matched with :func:`re.search`.

    Returns
    -------
    all_active : bool
        ``True`` only if every criteria dictionary matches at least one stream;
        otherwise ``False``.
    active_streams : list of pylsl.StreamInfo
        List of currently active LSL streams as returned by
        ``pylsl.resolve_streams``.

    Raises
    ------
    TypeError
        If ``wait_time`` is not a real number or ``regex`` is not a Boolean.
    ValueError
        If ``wait_time`` is negative or non-finite.

    Examples
    --------
    >>> import re
    >>> # Check for a stream with an exact name and type
    >>> ok, streams = check_lsl_streams({"name": "MyEvents", "type": "Markers"})
    >>> # Check for a stream whose name ends with "Neon Gaze"
    >>> ok, streams = check_lsl_streams({"name": re.compile(r"Neon Gaze$")})
    """
    wait_time = _validate_timeout(wait_time, "wait_time", allow_zero=True)
    if not isinstance(regex, bool):
        raise TypeError(f"regex must be a Boolean, not {type(regex).__name__}.")

    active_streams = pylsl.resolve_streams(wait_time=wait_time)
    if isinstance(stream_criteria, dict):
        criteria_list = [stream_criteria]
    else:
        criteria_list = list(stream_criteria)

    for criteria in criteria_list:
        found = False
        for stream in active_streams:
            for key, value in criteria.items():
                attribute = getattr(stream, key)
                actual_value = attribute() if callable(attribute) else attribute
                if isinstance(value, re.Pattern):
                    if (
                        not isinstance(actual_value, str)
                        or value.search(actual_value) is None
                    ):
                        break
                    continue
                if regex and isinstance(value, str):
                    if (
                        not isinstance(actual_value, str)
                        or re.search(value, actual_value) is None
                    ):
                        break
                    continue
                if actual_value != value:
                    break
            else:
                found = True
                break
        if not found:
            _log_warning(f"LSL stream matching criteria {criteria} not found.")
            return False, active_streams
    _log_info("All requested LSL streams are active.")
    return True, active_streams


class LabRecorder:
    """Client for launching and remotely controlling LabRecorder over TCP.

    Parameters
    ----------
    host : str, default="localhost"
        Hostname where LabRecorder's remote-control server listens.
    port : int, default=22345
        TCP port configured for LabRecorder's remote-control server.
    timeout : float, default=5.0
        Default socket connection and send timeout in seconds for
        remote-control commands.

    Raises
    ------
    TypeError
        If ``host``, ``port``, or ``timeout`` has an invalid type.
    ValueError
        If ``host`` is empty, ``port`` is outside 1-65535, or ``timeout`` is
        not positive and finite.

    Examples
    --------
    .. code-block:: python

        from pred_brain.exp.lsl import LabRecorder

        recorder = LabRecorder()
        recorder.launch(r"LabRecorder\\LabRecorder.exe")
        recorder.set_filename(root="data", filename="sub-01_task-demo.xdf")
        recorder.update()
        recorder.start_recording()
        # ... run experiment ...
        recorder.stop_recording()
    """

    def __init__(
        self,
        host: str = "localhost",
        port: int = 22345,
        timeout: float = 5.0,
    ) -> None:
        if not isinstance(host, str):
            raise TypeError(f"host must be a string, not {type(host).__name__}.")
        host = host.strip()
        if not host:
            raise ValueError("host must be a non-empty string.")

        if isinstance(port, bool) or not isinstance(port, int):
            raise TypeError(f"port must be an integer, not {type(port).__name__}.")
        if not 1 <= port <= 65535:
            raise ValueError("port must be between 1 and 65535.")

        self.host = host
        self.port = port
        self.timeout = _validate_timeout(timeout)
        self.process: subprocess.Popen[bytes] | None = None

    def _send_command(self, command: str) -> None:
        """Send a single raw command string to LabRecorder's TCP server."""
        if command:
            with socket.create_connection(
                (self.host, self.port), timeout=self.timeout
            ) as sock:
                sock.settimeout(self.timeout)
                sock.sendall(command.encode())

    def is_available(self, timeout: float = 0.5) -> bool:
        """Return ``True`` if LabRecorder's remote-control server accepts connections.

        Parameters
        ----------
        timeout : float, default=0.5
            Connection probe timeout in seconds.

        Returns
        -------
        bool
            ``True`` when a TCP connection to ``host:port`` succeeds;
            otherwise ``False``.
        """
        probe_timeout = _validate_timeout(timeout)
        try:
            with socket.create_connection(
                (self.host, self.port), timeout=probe_timeout
            ):
                return True
        except OSError:
            return False

    def launch(
        self,
        lab_recorder_path: Path | str,
        config_path: Path | str | None = None,
        timeout: float = 60.0,
    ) -> subprocess.Popen[bytes] | None:
        """Launch LabRecorder and wait for its remote-control server.

        If a remote-control server is already available on ``host:port``,
        this method does not launch another instance and returns ``None``.

        Parameters
        ----------
        lab_recorder_path : pathlib.Path or str
            Path to the LabRecorder executable.
        config_path : pathlib.Path, str, or None, default=None
            Path to a LabRecorder configuration file. When provided, it is
            passed to the executable with the ``-c`` option.
        timeout : float, default=60.0
            Maximum number of seconds to wait for LabRecorder to become
            available.

        Returns
        -------
        subprocess.Popen or None
            Process handle for the newly launched LabRecorder instance, or
            ``None`` if a server was already listening on ``host:port``.

        Raises
        ------
        TypeError
            If ``timeout`` is not a real number.
        ValueError
            If ``timeout`` is not positive and finite.
        RuntimeError
            If LabRecorder exits before its remote-control server becomes
            available.
        TimeoutError
            If LabRecorder does not become available within ``timeout``
            seconds. The launched process is terminated before raising.

        Notes
        -----
        The LabRecorder configuration must enable the remote-control server on
        the configured port. Otherwise this method will time out.
        """
        timeout = _validate_timeout(timeout)

        if self.is_available():
            _log_info(f"LabRecorder is already available on {self.host}:{self.port}.")
            return None

        command = [str(lab_recorder_path)]
        if config_path is not None:
            command.extend(["-c", str(config_path)])

        recorder_process = subprocess.Popen(command)
        _log_info(
            f"Launching LabRecorder with command: {subprocess.list2cmdline(command)}."
        )

        deadline = time.monotonic() + timeout
        while True:
            # Detect an immediate startup failure, e.g. an invalid configuration.
            if recorder_process.poll() is not None:
                raise RuntimeError(
                    "LabRecorder exited during startup with return code "
                    f"{recorder_process.returncode}."
                )

            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break

            try:
                with socket.create_connection(
                    (self.host, self.port),
                    timeout=min(0.25, remaining),
                ):
                    self.process = recorder_process
                    _log_info(
                        f"LabRecorder launched and is available on "
                        f"{self.host}:{self.port}."
                    )
                    return recorder_process
            except OSError:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                time.sleep(min(0.1, remaining))

        # Avoid leaving an orphaned process running if startup timed out.
        if recorder_process.poll() is None:
            recorder_process.terminate()
            try:
                recorder_process.wait(timeout=5.0)
            except subprocess.TimeoutExpired:
                recorder_process.kill()
                recorder_process.wait()

        raise TimeoutError(
            f"LabRecorder did not become available on {self.host}:{self.port} "
            f"within {timeout:g} seconds."
        )

    def set_filename(
        self,
        root: str | Path | None = None,
        filename: str | None = None,
    ) -> None:
        """Configure LabRecorder's filename template through remote control.

        Parameters
        ----------
        root : str, pathlib.Path, or None, default=None
            Root directory for the recording files.
        filename : str or None, default=None
            Filename or filename template. If ``None``, the default BIDS
            template is unchanged.

        Raises
        ------
        OSError
            If a connection to the server cannot be established or the command
            cannot be sent.
        """
        filename_command = ""
        if root is not None:
            filename_command += f" {{root:{root}}}"
        if filename is not None:
            filename_command += f" {{template:{filename}}}"
        if filename_command:
            self._send_command(f"filename{filename_command}\n")
            _log_info(
                f"Set LabRecorder filename with command: filename{filename_command}."
            )

    def update(self) -> None:
        """Refresh LabRecorder's list of available LSL streams.

        Raises
        ------
        OSError
            If a connection to the server cannot be established or the command
            cannot be sent.
        """
        self._send_command("update\n")

    def start_recording(self, select_all_streams: bool = True) -> None:
        """Start an LSL recording through LabRecorder's remote-control server.

        When ``select_all_streams`` is ``True``, this method first sends
        ``update`` and ``select all`` commands so that all available streams
        are selected.

        Parameters
        ----------
        select_all_streams : bool, default=True
            Whether to refresh the stream list and select every available
            stream before starting the recording.

        Raises
        ------
        OSError
            If a connection to the server cannot be established or a command
            cannot be sent.
        """
        if select_all_streams:
            self.update()
        with socket.create_connection(
            (self.host, self.port), timeout=self.timeout
        ) as sock:
            sock.settimeout(self.timeout)
            if select_all_streams:
                sock.sendall(b"select all\n")
            sock.sendall(b"start\n")
            _log_info("Sent start command to LabRecorder.")

    def stop_recording(self) -> None:
        """Stop the active LSL recording through LabRecorder's remote-control server.

        Raises
        ------
        OSError
            If a connection to the server cannot be established or the command
            cannot be sent.
        """
        self._send_command("stop\n")
        _log_info("Sent stop command to LabRecorder.")

    def close(self, timeout: float = 5.0) -> None:
        """Terminate the LabRecorder process launched by this client, if running.

        If LabRecorder was already running before :meth:`launch` was called (or
        was never launched by this instance), this method does nothing.

        Parameters
        ----------
        timeout : float, default=5.0
            Maximum number of seconds to wait for the process to exit after
            termination is requested.

        Raises
        ------
        TypeError
            If ``timeout`` is not a real number.
        ValueError
            If ``timeout`` is not positive and finite.
        """
        timeout = _validate_timeout(timeout)
        if self.process is None:
            return
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=timeout)
                _log_info("Closed LabRecorder process.")
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
                _log_warning(
                    f"LabRecorder process did not exit within {timeout:g} seconds; "
                    "killed process."
                )
        self.process = None
