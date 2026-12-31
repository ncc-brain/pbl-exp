"""Helper functions for running experiments at the Predictive Brain Lab."""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .hue import HueBridgeClient
    from .lsl import (
        LabRecorder,
        check_lsl_streams,
        create_lsl_markers_outlet,
        start_lsl_audio_capture,
        stop_lsl_audio_capture,
    )
    from .markers import create_fiducial_marker_stimuli
    from .pupil_labs import (
        configure_pupil_labs_template,
        get_pupil_labs_device,
        send_event_to_pupil_labs,
    )
    from .utils import connect_saved_wifi

_EXPORTS: dict[str, str] = {
    "HueBridgeClient": ".hue",
    "LabRecorder": ".lsl",
    "check_lsl_streams": ".lsl",
    "configure_pupil_labs_template": ".pupil_labs",
    "connect_saved_wifi": ".utils",
    "create_fiducial_marker_stimuli": ".markers",
    "create_lsl_markers_outlet": ".lsl",
    "get_pupil_labs_device": ".pupil_labs",
    "send_event_to_pupil_labs": ".pupil_labs",
    "start_lsl_audio_capture": ".lsl",
    "stop_lsl_audio_capture": ".lsl",
}

__all__ = [
    "HueBridgeClient",
    "LabRecorder",
    "check_lsl_streams",
    "configure_pupil_labs_template",
    "connect_saved_wifi",
    "create_fiducial_marker_stimuli",
    "create_lsl_markers_outlet",
    "get_pupil_labs_device",
    "send_event_to_pupil_labs",
    "start_lsl_audio_capture",
    "stop_lsl_audio_capture",
]


def __getattr__(name: str) -> Any:
    module_name = _EXPORTS.get(name)
    if module_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module = import_module(module_name, __name__)
    value = getattr(module, name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))
