# Repository Guide for AI Coding Agents

This guide documents the architecture, conventions, and hard-won gotchas for
working on `pbl-exp` (`pred_brain.exp`), the Predictive Brain Lab (Bochum)
experiment helper package.

## 1. Purpose and Runtime Context

- **Internal lab package**: Designed for running psychology and neuroscience
  experiments at the Predictive Brain Lab (Bochum).
- **Target environment**: Python 3.10+ on Windows lab machines (including
  IT-managed Windows 11 24H2+ where Location Services may be disabled and OS
  locale may be English or German). CI runs on `ubuntu-latest`.
- **Intentional lab defaults**: Lab-specific defaults in `hue.py` (`BRIDGE_IP`,
  `APPLICATION_KEY`, and bundled `hue_mapping.csv`) are intentionally kept
  hardcoded so `HueBridgeClient()` works out of the box in the lab, while still
  supporting overrides via arguments or environment variables (`HUE_BRIDGE_IP`,
  `HUE_APPLICATION_KEY`). Do not remove the hardcoded default key.

## 2. Package Layout and Public API Rules

```text
src/pred_brain/exp/
├── __init__.py        # PEP 562 lazy re-exports (__getattr__ / __dir__)
├── hue.py             # HueBridgeClient, HueBridgeError (stdlib-only)
├── hue_mapping.csv    # Bundled room light mapping (package data)
├── lsl.py             # LabRecorder client + LSL marker/stream/audio helpers
├── markers.py         # AprilTag / ArUco PsychoPy stimulus generator
├── pupil_labs.py      # Pupil Labs discovery, template, and event helpers
└── utils.py           # Windows Native Wi-Fi helper (stdlib-only)
tests/                 # Stdlib unittest suite (runs without hardware/deps)
docs/                  # Sphinx + numpydoc + MyST documentation
examples/              # End-to-end PsychoPy + Pupil Labs + LSL example
```

### API Design Conventions

- **Lazy top-level exports only**: Never add eager submodule imports to
  `src/pred_brain/exp/__init__.py`. Register top-level exports in `_EXPORTS`,
  `TYPE_CHECKING`, and `__all__` so importing lightweight modules (`hue`,
  `utils`) never loads `psychopy`, `cv2`, `pylsl`, or `pupil_labs`.
- **Keep top-level namespace focused**: Re-export primary public functions and
  client classes (`HueBridgeClient`, `LabRecorder`) from `pred_brain.exp`. Keep
  exception classes (like `HueBridgeError`) and module constants public in
  their defining submodule rather than at package root.
- **Client classes vs. flat functions**: Group stateful multi-operation
  hardware or service controls into a client class (`HueBridgeClient`,
  `LabRecorder`) instead of repeating connection arguments across many
  functions.
- **Domain-qualified standalone names**: Top-level functions must be
  unambiguous without their module name (e.g., `create_lsl_markers_outlet`,
  `start_lsl_audio_capture`, `create_fiducial_marker_stimuli`,
  `connect_saved_wifi`).
- **Preserve upstream conventions**: Keep method names aligned with the
  underlying tool when established (e.g., `LabRecorder.update()` matches
  LabRecorder's TCP `update` command).

## 3. Coding, Typing, and Rigor Standards

- Start every module with a concise module docstring and
  `from __future__ import annotations`.
- Provide complete type annotations on all public functions and methods
  (`str | Path`, `Literal[...]`, explicit return types).
- **Validate arguments up front** before dialogs, network calls, hardware
  commands, or expensive work:
  - Reject `bool` for numeric/int arguments (`isinstance(x, bool)` is `True`
    for `int`/`Real`).
  - Validate durations and timeouts with `math.isfinite(x)` and `x > 0` (or
    `>= 0` when zero is valid).
  - Use `time.monotonic()` deadlines and bound polling sleeps with
    `min(poll_interval, remaining)`.
  - Always pass explicit timeouts to TCP sockets (`socket.create_connection`)
    and `subprocess.run`.
- **Dialog cancellation behavior**: When an experimenter cancels a PsychoPy
  setup dialog (as in `pupil_labs.py`), close any open device connections and
  call `psychopy.core.quit()` directly. Do not add `quit_on_cancel` flags.
- **Resource cleanup**: Always release handles, devices, and processes on
  errors or timeouts (`try ... finally` for `WlanCloseHandle`/`WlanFreeMemory`
  and Hue timed lights; `device.close()` if `estimate_time_offset` fails or
  returns `None`; terminate spawned `LabRecorder` on startup timeout).
- **LSL stream matching**: In `check_lsl_streams`, plain `str` values match
  **exactly** (never infer regex from `re.escape(value) != value`, which breaks
  on spaces, hyphens, and dots). Use `re.Pattern` (`re.compile(...)`) or
  explicit `regex=True` for regular expressions.

## 4. Platform and Dependency Gotchas

- **Windows 11 24H2+ Wi-Fi and Location permission**:
  - `netsh wlan show interfaces` and `WlanQueryInterface` are blocked when
    Windows Location Services are disabled (common on IT-managed machines).
  - `utils.py` uses `wlanapi.dll` + `iphlpapi.dll` (`WlanEnumInterfaces`,
    `WlanSetProfilePosition`, `WlanDisconnect`, `WlanConnect`,
    `ConvertInterfaceGuidToLuid`, `ConvertInterfaceLuidToAlias`) with explicit
    64-bit `argtypes`/`restype` and `from_buffer_copy` before `WlanFreeMemory`.
  - Active connection polling uses PowerShell
    `Get-NetConnectionProfile | Where-Object { $_.InterfaceAlias -eq '...' }`
    with `[Console]::OutputEncoding = [System.Text.Encoding]::UTF8`.
  - **PowerShell exit-code trap**: Do **not** pass `-InterfaceAlias '...'` with
    `-ErrorAction SilentlyContinue` to `Get-NetConnectionProfile`—when the
    interface is disconnected, PowerShell sets `$? = $false` and exits with
    code `1` even with `SilentlyContinue`.
- **OpenCV dependency**:
  - Depend on `opencv-python>=4.7` (which includes `cv2.aruco` in core
    `objdetect` and matches PsychoPy's dependency).
  - **Never** depend on `opencv-contrib-python` alongside `psychopy`: both
    write into `site-packages/cv2` and conflict.
- **Cross-platform imports**: Access Windows-only helpers (`ctypes.WinDLL`,
  `ctypes.FormatError`) dynamically via `getattr(ctypes, ...)` so modules
  import cleanly on Linux/macOS CI.
- **Logging without forced PsychoPy imports**:
  - Stdlib-only modules (`hue.py`, `utils.py`) use
    `logging.getLogger(__name__)`.
  - `lsl.py` forwards to `sys.modules.get("psychopy.logging")` when PsychoPy is
    loaded and also logs to stdlib `logging`.
  - Always specify `encoding="utf-8"` when reading or writing CSV or text files
    (Windows defaults to locale encodings like `cp1252`).

## 5. Tone and Style for Logs, Warnings, Errors, and Dialogs

Keep all user-facing messages consistent, formal, concise, and neutral:

- **No exclamation marks or casual/personal phrasing**.
- **Complete sentences ending in `.`** (except multi-line headers ending in
  `:\n...` or external OS/API error details appended after `: `).
- **Validation errors**: Unquoted parameter names, explicit type/constraint:
  - `f"{name} must be a real number, not {type(value).__name__}."`
  - `f"verify_or_post must be 'verify' or 'post', not {verify_or_post!r}."`
- **Runtime values** (stream names, file paths, keys, interfaces, SSIDs):
  single-quoted (`'{value}'` or `{value!r}`).
- **PsychoPy dialogs**: Consistent `"Select OK to ..., or Cancel to exit."`
  phrasing.

## 6. Documentation and Sphinx Rules

- Use **NumPy-style docstrings** (`Parameters`, `Returns`, `Raises`, `Notes`)
  on all public functions, classes, and methods. CI builds Sphinx with `-W`
  (warnings are errors).
- When adding, removing, or renaming public APIs, update all of:
  1. `src/pred_brain/exp/__init__.py`
  2. `docs/api/index.rst` and `docs/api/modules/pred_brain.exp.<module>.rst`
  3. `README.md`
  4. `examples/psychopy_pupil_labs_lsl.py` (if affected)
- **Sphinx autosummary pitfall**: Running `sphinx-build` regenerates
  `docs/api/modules/*.rst` from `docs/_templates/autosummary/module.rst`, which
  can drop trailing newlines or change BOM/line endings and trip
  `end-of-file-fixer` in `pre-commit`. Always inspect
  `git diff docs/api/modules/` after building docs and ensure UTF-8 without BOM
  and a final newline.

## 7. Testing, Linting, and Git Workflow

- **Zero-dependency test suite**: All tests in `tests/` use stdlib `unittest`
  and load modules via `importlib.util.spec_from_file_location` with mocked
  runtime dependencies (`psychopy`, `cv2`, `numpy`, `pylsl`, `pupil_labs`) so
  CI (`ubuntu-latest`) runs tests with plain Python 3.12.
- **NumPy reload trap in tests**: Never allow `patch.dict(sys.modules, ...)` to
  import real `numpy` and then evict it on exit—C-extension
  `numpy._core._multiarray_umath` cannot be loaded twice in one process. Stub
  `numpy` explicitly inside `patch.dict` for isolated tests (see
  `tests/test_markers.py`).
- **Required checks before committing**:

  ```bash
  python -m unittest discover -s tests -v
  ruff check --extend-select I src tests examples docs/conf.py
  ruff format --check src tests examples docs/conf.py
  sphinx-build -E -W --keep-going -b html docs docs/_build/html
  pre-commit run --all-files
  ```

- **Commits**: Group changes into logical commits and let `pre-commit` hooks
  pass. Do not add a user `Signed-off-by:` trailer (do not pass `-s` to
  `git commit`). When code is generated or edited with the help of an AI agent,
  include a `Co-authored-by:` trailer attributing the specific agent/harness by
  name (e.g., `Co-authored-by: Antigravity <antigravity@google.com>` when
  running in Antigravity, or the corresponding trailer for Copilot, Gemini CLI,
  Claude, etc.).
