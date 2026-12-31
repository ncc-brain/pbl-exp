# Predictive Brain Lab Experiment Helpers

[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)
![Python Version](https://img.shields.io/badge/python-3.10%2B-blue)
[![PyPI - Version](https://img.shields.io/pypi/v/pbl-exp)](https://pypi.org/project/pbl-exp/)

Python helpers for running experiments at the Predictive Brain Lab in Bochum.

The package provides focused utilities for controlling lab hardware, recording
experimental events, and keeping device workflows consistent.

## Installation

Install the package from PyPI:

```bash
pip install pbl-exp
```

Requires Python 3.10 or newer.

## Documentation

See the [full documentation](https://ncc-brain.github.io/pbl-exp/) for API
references and complete examples.

## Modules and functionality

Public helper functions and client classes (`HueBridgeClient`, `LabRecorder`)
can be imported either from their submodule (e.g., `pred_brain.exp.lsl`) or
lazily from the top-level `pred_brain.exp` package.

### [`pupil_labs`](https://ncc-brain.github.io/pbl-exp/api/modules/pred_brain.exp.pupil_labs.html)

Supports connecting to and configuring a Pupil Labs eye tracker (such as Neon):

- Discover available devices and select one to connect to
- Verify the active recording template and optionally update its data
- Send timestamped events to the device (with [offset correction](https://pupil-labs.github.io/pl-realtime-api/dev/methods/simple/remote-control/#with-manual-clock-offset-correction))

### [`lsl`](https://ncc-brain.github.io/pbl-exp/api/modules/pred_brain.exp.lsl.html)

Provides helpers for Lab Streaming Layer (LSL), audio capture, and LabRecorder:

- Create an LSL string-marker outlet
- Start and stop `AudioCaptureCLI` streams
- Check whether one or more streams are available (exact or regex matching)
- Launch, configure, and control LabRecorder via `LabRecorder`

### [`markers`](https://ncc-brain.github.io/pbl-exp/api/modules/pred_brain.exp.markers.html)

Generates AprilTag and ArUco fiducial markers as PsychoPy stimuli, with optional automatic positioning around the display.

### [`hue`](https://ncc-brain.github.io/pbl-exp/api/modules/pred_brain.exp.hue.html)

Provides a small Philips Hue Bridge client for discovering and controlling
lights in the RUB GAFO Exploration Room.

The bundled mapping associates room locations such as `G1`, `H2`, and `R3`
with the corresponding Hue light resource IDs.

For example, turn every mapped light on, switch off H2 for three seconds, and
then restore it:

```python
from psychopy import core
from pred_brain.exp.hue import HueBridgeClient

hue = HueBridgeClient()
hue.set_all_lights(on=True)

try:
    hue.set_light("H2", on=False)
    core.wait(3)
finally:
    hue.set_light("H2", on=True)
```

The light locations in the room are shown below:

![Plan of the Hue light locations in the RUB GAFO Exploration Room](https://raw.githubusercontent.com/ncc-brain/pbl-exp/main/assets/lights.jpg)

### [`utils`](https://ncc-brain.github.io/pbl-exp/api/modules/pred_brain.exp.utils.html)

Provides general system utilities for running experiments:

- Connect a Windows machine to a saved Wi-Fi profile and wait until connected
