"""Connect to, configure, and interact with Pupil Labs eye trackers."""

from __future__ import annotations

import math
from numbers import Real
from time import time_ns
from typing import Any, Literal

from psychopy import core, gui, logging
from pupil_labs.realtime_api.simple import Device, discover_devices


def _parse_glasses_major_version(version_glasses: Any) -> int | None:
    """Return the integer major version from ``device.version_glasses``."""
    if version_glasses is None:
        return None
    if isinstance(version_glasses, bool):
        return None
    if isinstance(version_glasses, int):
        return version_glasses
    if isinstance(version_glasses, float):
        return int(version_glasses) if version_glasses.is_integer() else None
    if isinstance(version_glasses, str):
        first_part = version_glasses.strip().split(".", 1)[0]
        if first_part.isdigit():
            return int(first_part)
    return None


def get_pupil_labs_device(
    search_duration_seconds: float = 3.0,
    n_offset_measurements: int = 100,
) -> tuple[Device | None, int | None]:
    """Connect to a Pupil Labs eye tracker and estimate its clock offset.

    The user is first asked whether to connect to an eye tracker. If the user
    declines, the function returns ``(None, None)``.

    If the user chooses to connect, the function searches the network for
    available devices. A single device is selected automatically. If multiple
    devices are discovered, the user selects one by its IP address.

    If no device is discovered, the user can return to the initial
    configuration dialog and try again. Cancelling any dialog closes any open
    connections and terminates the PsychoPy experiment.

    Parameters
    ----------
    search_duration_seconds : float, default=3.0
        Number of seconds to search the network for Pupil Labs devices. Must
        be a positive finite number.
    n_offset_measurements : int, default=100
        Number of measurements used to estimate the clock offset between the
        computer and the selected device. Must be a positive integer.

    Returns
    -------
    device : Device or None
        The connected Pupil Labs device, or ``None`` if the user chooses not
        to connect to one.
    median_offset_ns : int or None
        The median estimated clock offset, in nanoseconds, or ``None`` if no
        device is used.

    Raises
    ------
    TypeError
        If ``search_duration_seconds`` or ``n_offset_measurements`` has an
        invalid type.
    ValueError
        If ``search_duration_seconds`` is not positive and finite,
        ``n_offset_measurements`` is less than 1, or the device reports an
        unsupported glasses version.
    RuntimeError
        If no glasses are connected to the companion device or if clock offset
        estimation fails.
    """
    if isinstance(search_duration_seconds, bool) or not isinstance(
        search_duration_seconds, Real
    ):
        raise TypeError(
            "search_duration_seconds must be a real number, "
            f"not {type(search_duration_seconds).__name__}."
        )
    search_duration_seconds = float(search_duration_seconds)
    if not math.isfinite(search_duration_seconds) or search_duration_seconds <= 0:
        raise ValueError(
            "search_duration_seconds must be a positive finite number of seconds."
        )

    if isinstance(n_offset_measurements, bool) or not isinstance(
        n_offset_measurements, int
    ):
        raise TypeError(
            "n_offset_measurements must be an integer, "
            f"not {type(n_offset_measurements).__name__}."
        )
    if n_offset_measurements < 1:
        raise ValueError("n_offset_measurements must be at least 1.")

    while True:  # Repeat configuration if no device is detected
        dlg = gui.Dlg(title="Pupil Labs eye tracker")
        dlg.addField(
            "Connect to a Pupil Labs eye tracker?",
            "Yes",
            choices=["Yes", "No"],
        )
        dlg_data = dlg.show()

        if not dlg.OK:
            core.quit()

        connect_pl = dlg_data[0] == "Yes"

        if not connect_pl:
            logging.info("Pupil Labs eye-tracker connection was not enabled.")
            return None, None

        # Search the network for available Pupil Labs devices.
        devices = discover_devices(search_duration_seconds=search_duration_seconds)

        if not devices:
            dlg = gui.Dlg(title="No Pupil Labs eye tracker detected")
            dlg.addText(
                f"A {search_duration_seconds:g}-second search did not detect "
                "a Pupil Labs eye tracker.\n\n"
                "Make sure the eye tracker is powered on and connected to the "
                "same network as this computer.\n\n"
                "Select OK to return to the setup dialog, or Cancel to exit."
            )
            dlg.show()

            if not dlg.OK:
                core.quit()

            continue

        if len(devices) == 1:
            # Select the only available device automatically.
            device = devices[0]

        else:
            # Ask the user to select one of the available devices.
            ip_addresses = [candidate.address for candidate in devices]

            dlg = gui.Dlg(title="Pupil Labs eye-tracker configuration")
            dlg.addText("Multiple Pupil Labs eye trackers were detected.")
            dlg.addField(
                "Select the device IP address:",
                choices=ip_addresses,
            )
            dlg_data = dlg.show()

            if not dlg.OK:
                for candidate in devices:
                    candidate.close()
                core.quit()

            selected_ip = dlg_data[0]
            device = next(
                candidate for candidate in devices if candidate.address == selected_ip
            )

            # Close connections to devices that were not selected.
            for candidate in devices:
                if candidate is not device:
                    candidate.close()

        # Identify the eye-tracker model and serial number.
        if device.version_glasses is None:
            device.close()
            raise RuntimeError("No Pupil Labs device is connected to the companion.")

        major_version = _parse_glasses_major_version(device.version_glasses)
        if major_version == 1:
            device_name = "Invisible"
            serial_number = device.serial_number_glasses
        elif major_version == 2:
            device_name = "Neon"
            serial_number = device.module_serial
        else:
            device.close()
            raise ValueError(
                f"Unsupported Pupil Labs device version: {device.version_glasses!r}."
            )

        # Display information about the selected device.
        dlg = gui.Dlg(title="Pupil Labs eye-tracker configuration")
        if len(devices) == 1:
            dlg.addText(
                "One Pupil Labs eye tracker was detected. "
                "The following device will be used:"
            )
        else:
            dlg.addText("The following Pupil Labs eye tracker was selected:")

        dlg.addText(f"\tDevice model: {device_name}")
        dlg.addText(f"\tSerial number: {serial_number}")
        dlg.addText(f"\tIP address: {device.address}")
        dlg.addText(
            f"\tBattery level: {device.battery_state} ({device.battery_level_percent}%)"
        )
        dlg.show()

        if not dlg.OK:
            device.close()
            core.quit()

        logging.info(
            f"Connected to Pupil Labs {device_name} at {device.address} "
            f"(serial number: {serial_number})."
        )

        # Estimate the clock offset using one set of measurements.
        try:
            time_echo_estimates = device.estimate_time_offset(n_offset_measurements)
        except Exception as error:
            device.close()
            raise RuntimeError(
                "Failed to estimate clock offset for the Pupil Labs device."
            ) from error

        if time_echo_estimates is None:
            device.close()
            raise RuntimeError(
                "Pupil Labs device did not return clock offset estimates."
            )

        median_offset_ns = round(time_echo_estimates.time_offset_ms.median * 1_000_000)
        offset_std_ns = round(time_echo_estimates.time_offset_ms.std * 1_000_000)

        logging.info(
            "Estimated Pupil Labs clock offset: "
            f"median={median_offset_ns} ns, "
            f"standard deviation={offset_std_ns} ns, "
            f"measurements={n_offset_measurements}."
        )

        return device, median_offset_ns


def configure_pupil_labs_template(
    device: Device | None,
    template_name: str,
    template_data: dict[str, Any] | None = None,
    verify_or_post: Literal["verify", "post"] = "verify",
) -> None:
    """Verify the active template and optionally verify or update its data.

    If another template is active, the user is prompted to select the
    requested template and retry. When ``template_data`` is provided, the
    function either checks its values against the active template or posts
    them, depending on ``verify_or_post``.

    Parameters
    ----------
    device : Device or None
        Connected Pupil Labs device. If ``None``, the function validates its
        arguments and returns without contacting a device.
    template_name : str
        Name of the template to verify.
    template_data : dict or None, default=None
        Template fields to verify or update. Every key must already exist in
        the active template data. If ``None``, no template data is checked
        or posted.
    verify_or_post : {"verify", "post"}, default="verify"
        ``"verify"`` to compare the supplied values with the active template,
        or ``"post"`` to update the active template with those values.

    Raises
    ------
    TypeError
        If ``template_name`` is not a string.
    KeyError
        If ``template_data`` contains a key that is absent from the active
        template data. The device is closed before the exception is raised.
    ValueError
        If ``template_name`` is empty, ``verify_or_post`` is not ``"verify"``
        or ``"post"``, or verification finds values that do not match. For a
        verification mismatch, the device is closed before the exception is
        raised.

    Notes
    -----
    Cancelling the template-selection dialog closes the device and quits
    PsychoPy. On success, the device remains open; the caller is responsible
    for closing it when it is no longer needed.
    """
    if not isinstance(template_name, str):
        raise TypeError(
            f"template_name must be a string, not {type(template_name).__name__}."
        )
    if not template_name.strip():
        raise ValueError("template_name must be a non-empty string.")
    if verify_or_post not in ("verify", "post"):
        raise ValueError(
            f"verify_or_post must be 'verify' or 'post', not {verify_or_post!r}."
        )

    if device is None:
        return

    while True:
        active_template = device.get_template()
        if active_template.name == template_name:
            logging.info(f"Pupil Labs template '{template_name}' is active.")
            break

        dlg = gui.Dlg("Template mismatch")
        dlg.addText(
            f"The active template is '{active_template.name}', not '{template_name}'.\n"
            f"Switch to the '{template_name}' template on the companion device and "
            "select OK to continue, or select Cancel to exit."
        )
        dlg.show()
        if not dlg.OK:
            device.close()
            core.quit()

    if template_data is not None:
        old_template_data = device.get_template_data()
        # Check if all keys in template_data exist in the old template data
        invalid_keys = [k for k in template_data if k not in old_template_data]
        if invalid_keys:
            device.close()
            raise KeyError(f"Unknown keys in template_data: {invalid_keys}.")
        if verify_or_post == "verify":
            # Gather all mismatch values
            mismatches = []
            for k, v in template_data.items():
                if old_template_data.get(k) != v:
                    mismatches.append((k, v, old_template_data.get(k)))
            if mismatches:
                device.close()
                mismatch_str = "\n".join(
                    f"  '{k}': expected {expected!r}, found {found!r}"
                    for k, expected, found in mismatches
                )
                raise ValueError(
                    f"Template data verification failed for the following keys:\n{mismatch_str}"
                )
            logging.info(
                f"Pupil Labs template '{template_name}' data verified successfully: "
                f"{template_data}."
            )
        else:
            logging.info(
                f"Pupil Labs template '{template_name}' data updated and posted: "
                f"{template_data}."
            )
            old_template_data.update(template_data)
            device.post_template_data(old_template_data)


def send_event_to_pupil_labs(
    event_string: str,
    device: Device | None = None,
    clock_offset_ns: int | None = None,
) -> None:
    """Send a timestamped event to a connected Pupil Labs eye tracker.

    The event timestamp is based on the computer's current Unix time and is
    adjusted by the estimated clock offset between the computer and the eye
    tracker. If ``device`` is ``None``, the function returns without sending
    an event.

    Parameters
    ----------
    event_string : str
        Description or label of the event.
    device : Device or None, default=None
        Connected Pupil Labs device. If ``None``, no event is sent.
    clock_offset_ns : int or None, default=None
        Estimated clock offset, in nanoseconds, to subtract from the computer's
        Unix timestamp. Required when ``device`` is not ``None``.

    Raises
    ------
    ValueError
        If ``device`` is provided but ``clock_offset_ns`` is ``None``.
    """
    if device is None:
        return

    if clock_offset_ns is None:
        raise ValueError("clock_offset_ns must be provided when device is not None.")

    device.send_event(
        event_string,
        event_timestamp_unix_ns=time_ns() - clock_offset_ns,
    )
