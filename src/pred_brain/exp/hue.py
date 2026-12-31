"""Minimal Philips Hue Bridge client.

The bridge connection, light listing, and light control use API v2.
Light discovery uses the legacy API v1 endpoint because the v2 device
resource endpoint is not the light-search command.

Endpoints:

* ``GET /clip/v2/resource/bridge`` verifies the bridge connection.
* ``POST /api/<application_key>/lights`` starts light discovery (API v1).
* ``GET /api/<application_key>/lights/new`` returns the latest discovery
  result (API v1).
* ``GET /clip/v2/resource/light`` lists lights (API v2).
"""

from __future__ import annotations

import csv
import json
import logging
import math
import os
import ssl
import time
import warnings
from numbers import Real
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

APPLICATION_KEY = "193x0n5CVFz5E1FaYdaMFlZoFzf78vx5fI0klDEa"
BRIDGE_IP = "192.168.0.100"
BRIDGE_IP_ENV_VAR = "HUE_BRIDGE_IP"
APPLICATION_KEY_ENV_VAR = "HUE_APPLICATION_KEY"
VERIFY_TLS = False
REQUEST_TIMEOUT_SECONDS = 10.0

logger = logging.getLogger(__name__)


class HueBridgeError(RuntimeError):
    """Raised when the Hue Bridge cannot be contacted or rejects a request."""


def _validate_positive_finite(value: float, name: str) -> float:
    """Validate that ``value`` is a positive finite real number (not ``bool``)."""
    if isinstance(value, bool) or not isinstance(value, Real):
        raise TypeError(f"{name} must be a real number, not {type(value).__name__}.")
    numeric = float(value)
    if not math.isfinite(numeric) or numeric <= 0:
        raise ValueError(f"{name} must be a positive finite number of seconds.")
    return numeric


def _validate_light_settings(on: bool, brightness: float | None) -> float | None:
    """Validate light power and optional brightness percentage."""
    if not isinstance(on, bool):
        raise TypeError(f"on must be a Boolean, not {type(on).__name__}.")

    if brightness is None:
        return None

    if isinstance(brightness, bool) or not isinstance(brightness, Real):
        raise TypeError(
            f"brightness must be a real number or None, not {type(brightness).__name__}."
        )
    if not on:
        raise ValueError("brightness can only be set when on is True.")

    numeric_brightness = float(brightness)
    if not math.isfinite(numeric_brightness) or not 0 <= numeric_brightness <= 100:
        raise ValueError("brightness must be between 0 and 100 (percent).")
    return numeric_brightness


class HueBridgeClient:
    """Client for discovering and controlling Philips Hue lights.

    The location-to-resource-ID mapping is loaded when the client is created,
    by default from ``hue_mapping.csv`` next to this module. Pass
    ``mapping_filepath`` to load a different CSV. The file must have
    ``location`` and ``resource_id`` columns; values are stripped of surrounding
    whitespace, and an empty resource ID indicates an unmapped location.

    Examples
    --------
    Control lights by their locations in the mapping:

    .. code-block:: python

        from pred_brain.exp.hue import HueBridgeClient

        hue = HueBridgeClient()
        hue.set_light("G1")  # turn on
        hue.set_light("G1", brightness=40)  # on at 40 percent
        hue.set_light("G1", on=False)  # turn off
        hue.turn_light_on_for("G1", 2.0, brightness=80)  # blocking; then off
        hue.set_all_lights(on=False)  # turn off every mapped light

    See :meth:`set_light`, :meth:`set_all_lights`, and
    :meth:`turn_light_on_for` for control behavior and return values.
    """

    def __init__(
        self,
        bridge_ip: str | None = None,
        application_key: str | None = None,
        verify_tls: bool = VERIFY_TLS,
        timeout: float = REQUEST_TIMEOUT_SECONDS,
        mapping_filepath: str | Path | None = None,
    ) -> None:
        """Create a Hue Bridge client.

        The location-to-resource-ID mapping is loaded once here, from
        ``mapping_filepath`` or by default the ``hue_mapping.csv`` next to this
        module. A missing file raises ``FileNotFoundError``.

        Parameters
        ----------
        bridge_ip : str or None, default=None
            Bridge IP address, with or without an ``http(s)://`` prefix. If
            ``None``, the ``HUE_BRIDGE_IP`` environment variable is used,
            falling back to :data:`BRIDGE_IP`.
        application_key : str or None, default=None
            Hue application key used to authenticate requests. If ``None``,
            the ``HUE_APPLICATION_KEY`` environment variable is used, falling
            back to :data:`APPLICATION_KEY`.
        verify_tls : bool, default=VERIFY_TLS
            Whether to validate the bridge's TLS certificate.
        timeout : float, default=REQUEST_TIMEOUT_SECONDS
            Request timeout in seconds. Must be a positive finite number.
        mapping_filepath : str, pathlib.Path, or None, default=None
            CSV path with ``location`` and ``resource_id`` columns. If omitted,
            uses the package's bundled ``hue_mapping.csv``.

        Raises
        ------
        TypeError
            If ``bridge_ip``, ``application_key``, ``verify_tls``, or
            ``timeout`` has an invalid type.
        ValueError
            If ``bridge_ip`` or ``application_key`` is missing/empty, if
            ``timeout`` is not positive and finite, or if the mapping CSV is
            missing required columns.
        FileNotFoundError
            If the selected mapping CSV does not exist.
        """
        if bridge_ip is None:
            bridge_ip = os.environ.get(BRIDGE_IP_ENV_VAR, BRIDGE_IP)
        if not isinstance(bridge_ip, str):
            raise TypeError(
                f"bridge_ip must be a string or None, not {type(bridge_ip).__name__}."
            )
        bridge_ip = (
            bridge_ip.strip()
            .removeprefix("https://")
            .removeprefix("http://")
            .rstrip("/")
        )
        if not bridge_ip:
            raise ValueError("bridge_ip must be a non-empty string.")

        if application_key is None:
            application_key = os.environ.get(APPLICATION_KEY_ENV_VAR, APPLICATION_KEY)
        if not isinstance(application_key, str):
            raise TypeError(
                "application_key must be a string or None, "
                f"not {type(application_key).__name__}."
            )
        application_key = application_key.strip()
        if not application_key:
            raise ValueError("application_key must be a non-empty string.")

        if not isinstance(verify_tls, bool):
            raise TypeError(
                f"verify_tls must be a Boolean, not {type(verify_tls).__name__}."
            )

        self.bridge_url = f"https://{bridge_ip}"
        self.base_url = f"{self.bridge_url}/clip/v2"
        self.application_key = application_key
        self.timeout = _validate_positive_finite(timeout, "timeout")

        # Hue Bridge certificates are usually not publicly trusted.
        self.ssl_context = (
            ssl.create_default_context()
            if verify_tls
            else ssl._create_unverified_context()
        )

        if mapping_filepath is None:
            mapping_path = Path(__file__).with_name("hue_mapping.csv")
        else:
            mapping_path = Path(mapping_filepath)
        self.mapping_filepath = str(mapping_path.resolve())
        self.mapping = _load_hue_mapping(self.mapping_filepath, missing_ok=False)

    def _request(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Send one request to the Hue v2 API and return its JSON response."""
        url = f"{self.base_url}/{path.lstrip('/')}"

        headers = {
            "hue-application-key": self.application_key,
            "Accept": "application/json",
        }

        data = None
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"

        request = Request(
            url,
            data=data,
            headers=headers,
            method=method.upper(),
        )

        try:
            with urlopen(
                request,
                timeout=self.timeout,
                context=self.ssl_context,
            ) as response:
                body = response.read().decode("utf-8")

        except HTTPError as error:
            error_body = error.read().decode("utf-8", errors="replace")
            raise HueBridgeError(
                f"Hue API returned HTTP {error.code}: {error_body}"
            ) from error

        except URLError as error:
            raise HueBridgeError(
                f"Could not reach Hue Bridge at {self.base_url}: {error.reason}"
            ) from error

        except TimeoutError as error:
            raise HueBridgeError(
                f"Timed out while connecting to Hue Bridge at {self.base_url}."
            ) from error

        try:
            return json.loads(body) if body else {}
        except json.JSONDecodeError as error:
            raise HueBridgeError(
                f"Hue Bridge returned invalid JSON: {body!r}"
            ) from error

    def _request_v1(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
    ) -> Any:
        """Send a request to the legacy Hue API v1 endpoint.

        API v1 identifies the application in the URL rather than in the
        ``hue-application-key`` request header used by API v2.
        """
        url = f"{self.bridge_url}/api/{self.application_key}/{path.lstrip('/')}"
        headers = {"Accept": "application/json"}

        data = None
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"

        request = Request(
            url,
            data=data,
            headers=headers,
            method=method.upper(),
        )

        try:
            with urlopen(
                request,
                timeout=self.timeout,
                context=self.ssl_context,
            ) as response:
                body = response.read().decode("utf-8")

        except HTTPError as error:
            error_body = error.read().decode("utf-8", errors="replace")
            raise HueBridgeError(
                f"Hue API v1 returned HTTP {error.code}: {error_body}"
            ) from error

        except URLError as error:
            raise HueBridgeError(
                f"Could not reach Hue Bridge at {self.bridge_url}: {error.reason}"
            ) from error

        except TimeoutError as error:
            raise HueBridgeError(
                f"Timed out while connecting to Hue Bridge at {self.bridge_url}."
            ) from error

        try:
            result = json.loads(body) if body else {}
        except json.JSONDecodeError as error:
            raise HueBridgeError(
                f"Hue Bridge returned invalid API v1 JSON: {body!r}"
            ) from error

        # Hue API v1 often reports application-level errors in a JSON body
        # with HTTP 200, so check for those explicitly.
        if isinstance(result, list):
            errors = [
                item["error"]
                for item in result
                if isinstance(item, dict) and "error" in item
            ]
            if errors:
                raise HueBridgeError(f"Hue API v1 error: {errors}")
        elif isinstance(result, dict) and "error" in result:
            raise HueBridgeError(f"Hue API v1 error: {result['error']}")

        return result

    def get_bridge(self) -> dict[str, Any]:
        """Request the Hue v2 bridge resource.

        If this returns successfully, the bridge is reachable and the
        application key was accepted.

        Returns
        -------
        dict of str to Any
            JSON response returned by ``GET /clip/v2/resource/bridge``.

        Raises
        ------
        HueBridgeError
            If the bridge cannot be reached or rejects the request.
        """
        return self._request("GET", "/resource/bridge")

    def is_connected(self) -> bool:
        """Return ``True`` only if the bridge is reachable and accepts the key.

        Returns
        -------
        bool
            ``True`` when :meth:`get_bridge` succeeds; otherwise ``False``.
        """
        try:
            self.get_bridge()
            return True
        except HueBridgeError:
            return False

    def start_device_discovery(self) -> Any:
        """Start searching for new lights through the Hue API v1 endpoint.

        The discovery command is ``POST /api/<application_key>/lights``.
        Ensure that the bulbs are powered on and ready to be paired.

        Returns
        -------
        Any
            Parsed JSON response returned by the bridge.

        Raises
        ------
        HueBridgeError
            If the bridge request fails or returns an API v1 error.
        """
        return self._request_v1("POST", "/lights")

    def get_new_lights(self) -> dict[str, Any]:
        """Return the latest API v1 light-discovery result.

        While discovery is running, the response's ``lastscan`` field is
        usually ``"active"``. Once complete, it contains the scan timestamp
        and any newly discovered lights.

        Returns
        -------
        dict of str to Any
            JSON mapping returned by ``GET /api/<application_key>/lights/new``.

        Raises
        ------
        HueBridgeError
            If the request fails or the bridge returns a non-dictionary body.
        """
        response = self._request_v1("GET", "/lights/new")
        if not isinstance(response, dict):
            raise HueBridgeError(f"Unexpected response from /lights/new: {response!r}")
        return response

    def wait_for_discovery(
        self,
        timeout: float = 100.0,
        poll_interval: float = 2.0,
    ) -> dict[str, Any]:
        """Wait until the bridge reports that light discovery has finished.

        Parameters
        ----------
        timeout : float, default=100.0
            Maximum number of seconds to wait for discovery to complete.
        poll_interval : float, default=2.0
            Interval in seconds between status polls.

        Returns
        -------
        dict of str to Any
            Final discovery response returned by :meth:`get_new_lights`.

        Raises
        ------
        TypeError
            If ``timeout`` or ``poll_interval`` is not a real number.
        ValueError
            If ``timeout`` or ``poll_interval`` is not positive and finite.
        HueBridgeError
            If a bridge request fails or discovery does not finish in time.
        """
        timeout = _validate_positive_finite(timeout, "timeout")
        poll_interval = _validate_positive_finite(poll_interval, "poll_interval")

        deadline = time.monotonic() + timeout
        while True:
            result = self.get_new_lights()
            if result.get("lastscan") != "active":
                return result

            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise HueBridgeError(
                    f"Light discovery did not finish within {timeout:g} seconds."
                )
            time.sleep(min(poll_interval, remaining))

    def list_lights(self) -> list[dict[str, Any]]:
        """Return all Hue v2 light resources currently known by the bridge.

        The returned list can include old/disconnected lights until those
        devices are explicitly deleted from the bridge.

        Returns
        -------
        list of dict
            Light resource dictionaries from ``response["data"]``.

        Raises
        ------
        HueBridgeError
            If the bridge request fails.
        """
        response = self._request("GET", "/resource/light")
        return response.get("data", [])

    def rename_light(self, light_id: str, name: str) -> dict[str, Any]:
        """Rename a Hue v2 light resource by its resource ID.

        Leading and trailing whitespace is removed from ``name``.

        Parameters
        ----------
        light_id : str
            Hue v2 light resource ID.
        name : str
            New light name.

        Returns
        -------
        dict of str to Any
            JSON response returned by the bridge.

        Raises
        ------
        ValueError
            If ``name`` is empty after stripping whitespace.
        HueBridgeError
            If the bridge request fails or reports an error.
        """
        name = name.strip()
        if not name:
            raise ValueError("name must be a non-empty string.")

        response = self._request(
            "PUT",
            f"/resource/light/{light_id}",
            payload={"metadata": {"name": name}},
        )
        if response.get("errors"):
            raise HueBridgeError(f"Hue API error renaming light: {response['errors']}")
        return response

    def rename_mapped_lights(self) -> list[str]:
        """Rename mapped lights to their location names.

        Locations without a resource ID are skipped. All other entries are
        attempted, and the bridge determines whether each resource ID is valid.
        Failures are reported together after the remaining entries are tried.

        Returns
        -------
        list of str
            Locations whose lights were successfully renamed.

        Raises
        ------
        HueBridgeError
            If one or more names are invalid or bridge requests fail.
        """
        renamed = []
        errors = []
        for location, light_id in self.mapping.items():
            if not light_id:
                continue
            try:
                self.rename_light(light_id, location)
            except (HueBridgeError, ValueError) as error:
                errors.append(f"{location!r}: {error}")
            else:
                renamed.append(location)
        if errors:
            raise HueBridgeError(
                f"Failed to rename {len(errors)} light(s): " + "; ".join(errors)
            )
        return renamed

    def turn_light_on(self, light_id: str) -> dict[str, Any]:
        """Turn on a light by its resource ID.

        Parameters
        ----------
        light_id : str
            Hue v2 light resource ID.

        Returns
        -------
        dict of str to Any
            JSON response returned by the bridge.

        Raises
        ------
        HueBridgeError
            If the bridge request fails or reports an API error.
        """
        response = self._request(
            "PUT",
            f"/resource/light/{light_id}",
            payload={"on": {"on": True}},
        )
        if response.get("errors"):
            raise HueBridgeError(
                f"Hue API error turning light on: {response['errors']}"
            )
        return response

    def turn_light_off(self, light_id: str) -> dict[str, Any]:
        """Turn off a light by its resource ID.

        Parameters
        ----------
        light_id : str
            Hue v2 light resource ID.

        Returns
        -------
        dict of str to Any
            JSON response returned by the bridge.

        Raises
        ------
        HueBridgeError
            If the bridge request fails or reports an API error.
        """
        response = self._request(
            "PUT",
            f"/resource/light/{light_id}",
            payload={"on": {"on": False}},
        )
        if response.get("errors"):
            raise HueBridgeError(
                f"Hue API error turning light off: {response['errors']}"
            )
        return response

    def _set_light(
        self,
        light_id: str,
        on: bool,
        brightness: float | None,
    ) -> None:
        """Send an on/off and optional brightness (percent) command."""
        numeric_brightness = _validate_light_settings(on, brightness)

        payload: dict[str, Any] = {"on": {"on": on}}
        if numeric_brightness is not None:
            payload["dimming"] = {"brightness": numeric_brightness}

        response = self._request("PUT", f"/resource/light/{light_id}", payload=payload)
        if response.get("errors"):
            raise HueBridgeError(f"Hue API error setting light: {response['errors']}")

    def _resolve_light_id(self, location: str, stacklevel: int) -> str | None:
        """Return the resource ID for a location, or None (with a warning) if empty."""
        if location not in self.mapping:
            raise KeyError(f"Location {location!r} not found in Hue mapping.")
        light_id = self.mapping[location]
        if not light_id:
            warnings.warn(
                f"Location {location!r} has no Hue light resource ID.",
                UserWarning,
                stacklevel=stacklevel,
            )
            return None
        return light_id

    def set_light(
        self,
        location: str,
        on: bool = True,
        brightness: float | None = None,
    ) -> bool:
        """Turn a light on or off by location, optionally at a brightness.

        Parameters
        ----------
        location : str
            Location key in the loaded mapping.
        on : bool, default=True
            Whether to turn the light on or off.
        brightness : float or None, default=None
            Brightness percentage from 0 to 100. Requires ``on=True``; Hue
            treats 0 as the dimmest setting, not off. If omitted, the current
            brightness is kept.

        Returns
        -------
        bool
            ``True`` if the command was accepted by the bridge; ``False`` if
            the location has no resource ID.

        Raises
        ------
        KeyError
            If ``location`` is not in the mapping.
        TypeError
            If ``on`` or ``brightness`` has an invalid type.
        ValueError
            If ``brightness`` is outside 0-100 or is provided with ``on=False``.
        HueBridgeError
            If the bridge request fails.
        """
        numeric_brightness = _validate_light_settings(on, brightness)
        light_id = self._resolve_light_id(location, stacklevel=3)
        if light_id is None:
            return False
        self._set_light(light_id, on, numeric_brightness)
        return True

    def set_all_lights(
        self,
        on: bool = True,
        brightness: float | None = None,
    ) -> list[str]:
        """Turn every mapped light on or off, optionally at a brightness.

        Parameters
        ----------
        on : bool, default=True
            Whether to turn the lights on or off.
        brightness : float or None, default=None
            Brightness percentage from 0 to 100, as in :meth:`set_light`.

        Returns
        -------
        list of str
            Locations for which a command succeeded.

        Raises
        ------
        TypeError
            If ``on`` or ``brightness`` has an invalid type.
        ValueError
            If ``brightness`` is outside 0-100 or is provided with ``on=False``.
        HueBridgeError
            If one or more bridge requests fail.
        """
        numeric_brightness = _validate_light_settings(on, brightness)
        commanded = []
        errors = []
        for location, light_id in self.mapping.items():
            if not light_id:
                continue
            try:
                self._set_light(light_id, on, numeric_brightness)
            except HueBridgeError as error:
                errors.append(f"{location}: {error}")
            else:
                commanded.append(location)
        if errors:
            raise HueBridgeError(
                f"Failed to set {len(errors)} light(s): " + "; ".join(errors)
            )
        return commanded

    def turn_light_on_for(
        self,
        location: str,
        duration: float,
        brightness: float | None = None,
    ) -> bool:
        """Turn on a light by location, wait ``duration`` seconds, then turn it off.

        This function blocks for the duration. The light is turned off even if
        the wait is interrupted.

        Parameters
        ----------
        location : str
            Location key in the loaded mapping.
        duration : float
            Positive finite wait time in seconds.
        brightness : float or None, default=None
            Brightness percentage from 0 to 100, as in :meth:`set_light`.

        Returns
        -------
        bool
            ``True`` if the light was controlled; ``False`` (with a
            ``UserWarning``) if the location has no resource ID.

        Raises
        ------
        KeyError
            If ``location`` is not in the mapping.
        TypeError
            If ``duration`` or ``brightness`` has an invalid type.
        ValueError
            If ``duration`` is not positive and finite, or ``brightness`` is
            invalid.
        HueBridgeError
            If a bridge request fails.
        """
        duration = _validate_positive_finite(duration, "duration")
        numeric_brightness = _validate_light_settings(True, brightness)

        light_id = self._resolve_light_id(location, stacklevel=3)
        if light_id is None:
            return False

        from psychopy import core

        self._set_light(light_id, True, numeric_brightness)
        try:
            core.wait(duration)
        finally:
            self._set_light(light_id, False, None)
        return True

    def discover_and_list_lights(self) -> None:
        """Discover and print the lights known by this client's bridge.

        Discovery waits for the bridge to finish scanning. Connection and
        discovery errors are printed.
        """
        # 1. Confirm connection
        print("Checking bridge connection...")
        try:
            bridge_response = self.get_bridge()
            bridge_data = bridge_response.get("data", [])
            print("Connected to Hue Bridge.")

            if bridge_data:
                print(f"Bridge ID: {bridge_data[0].get('id')}")
        except HueBridgeError as error:
            print(f"Connection failed: {error}")
            return

        # 2. Begin discovery and wait for the bridge to finish scanning
        print("\nStarting device discovery...")
        try:
            discovery_response = self.start_device_discovery()
            print(json.dumps(discovery_response, indent=2))

            print("\nWaiting for the bridge to finish searching...")
            discovery_result = self.wait_for_discovery()
            newly_found = {
                key: value
                for key, value in discovery_result.items()
                if key != "lastscan"
            }
            print(f"Discovery finished. Newly found lights: {len(newly_found)}")
            if newly_found:
                print(json.dumps(newly_found, indent=2))

        except HueBridgeError as error:
            print(f"Device discovery failed: {error}")
            return

        # 3. List all lights currently known
        print("\nListing lights...")
        try:
            lights = self.list_lights()

            if not lights:
                print("No lights found.")
                return

            for light in lights:
                metadata = light.get("metadata", {})
                name = metadata.get("name", "Unnamed light")
                light_id = light.get("id")
                is_on = light.get("on", {}).get("on")

                print(f"- {name}")
                print(f"  Light resource ID: {light_id}")
                print(f"  On: {is_on}")

        except HueBridgeError as error:
            print(f"Could not list lights: {error}")

    def map_lights_interactive(
        self,
        output_filepath: str | Path | None = None,
    ) -> None:
        """Map currently-on lights to locations using PsychoPy dialogs.

        Lights are turned off one at a time for identification and then turned
        back on. Accepted mappings are saved to ``output_filepath`` (or this
        client's configured mapping CSV) and reflected in its in-memory
        mapping.

        Parameters
        ----------
        output_filepath : str, pathlib.Path, or None, default=None
            Destination CSV path for saving updated mappings. If ``None``,
            writes to ``self.mapping_filepath``.
        """
        from psychopy import gui

        dlg = gui.Dlg(title="Hue Bridge connection")
        dlg.addText("Select OK to start light mapping.")
        dlg.addText(
            "Each light will be turned off one at a time.\n"
            "Enter the location ID for the light that turned off "
            "(according to the room light map)."
        )
        dlg.show()

        if not dlg.OK:
            print("Light mapping cancelled by user.")
            return

        # Verify connection
        print("Checking bridge connection...")
        try:
            self.get_bridge()
            print("Connected to Hue Bridge.")
        except HueBridgeError as error:
            print(f"Connection failed: {error}")
            return

        csv_filepath = (
            str(Path(output_filepath).resolve())
            if output_filepath is not None
            else self.mapping_filepath
        )
        mapping = self.mapping.copy()

        # List all lights
        print("\nListing lights...")
        try:
            lights = self.list_lights()

            if not lights:
                print("No lights found.")
                return

            # Filter lights that are currently on
            lights_on = [
                light for light in lights if light.get("on", {}).get("on") is True
            ]

            if not lights_on:
                print("No lights are currently on.")
                return

            print(f"Found {len(lights_on)} lights that are on.")

            # Process each light that is on
            for idx, light in enumerate(lights_on, 1):
                metadata = light.get("metadata", {})
                name = metadata.get("name", "Unnamed light")
                resource_id = light.get("id")

                print(f"\n[{idx}/{len(lights_on)}] Processing light: {name}")
                print(f"  Resource ID: {resource_id}")

                # Turn off the light
                print("  Turning off...")
                try:
                    self.turn_light_off(resource_id)
                except HueBridgeError as error:
                    print(f"  Error turning off light: {error}")
                    continue

                # Ask user for the light ID
                dlg_input = gui.Dlg(title=f"Light {idx}/{len(lights_on)}: {name}")
                dlg_input.addText(
                    f"Light '{name}' (ID: {resource_id}) is currently off."
                )
                dlg_input.addText(
                    "Enter the location ID for this light (e.g., G1, G2, H1):"
                )
                dlg_input.addField("Location ID:", "")
                dlg_input.show()

                if not dlg_input.OK:
                    print("  Cancelled by user. Turning light back on...")
                    try:
                        self.turn_light_on(resource_id)
                    except HueBridgeError as error:
                        print(f"  Error turning on light: {error}")
                    continue

                location_id = dlg_input.data[0].strip().upper()

                # Update the mapping
                if location_id in mapping:
                    mapping[location_id] = resource_id
                    print(f"  Updated mapping: {location_id} -> {resource_id}.")
                else:
                    print(
                        f"  Warning: Location ID '{location_id}' was not found in the "
                        "existing mapping; adding a new entry."
                    )
                    mapping[location_id] = resource_id

                # Save the updated mapping
                _save_hue_mapping(csv_filepath, mapping)
                self.mapping = mapping.copy()
                self.mapping_filepath = csv_filepath
                print(f"  Mapping saved to '{csv_filepath}'.")

                # Turn the light back on
                print("  Turning light back on...")
                try:
                    self.turn_light_on(resource_id)
                except HueBridgeError as error:
                    print(f"  Error turning on light: {error}")

            print("\nLight mapping completed.")

        except HueBridgeError as error:
            print(f"Could not list lights: {error}")
            return


def _load_hue_mapping(
    filepath: str | Path, *, missing_ok: bool = True
) -> dict[str, str]:
    """Load a location-to-resource-ID mapping from a CSV file."""
    mapping: dict[str, str] = {}
    try:
        with open(filepath, "r", encoding="utf-8", newline="") as f:
            reader = csv.DictReader(f)
            if reader.fieldnames is None or not {
                "location",
                "resource_id",
            }.issubset(reader.fieldnames):
                raise ValueError(
                    "Hue mapping CSV must contain 'location' and 'resource_id' columns."
                )
            for row in reader:
                if not any(value and value.strip() for value in row.values()):
                    continue
                location = (row.get("location") or "").strip()
                resource_id = (row.get("resource_id") or "").strip()
                mapping[location] = resource_id
    except FileNotFoundError:
        if not missing_ok:
            raise
        warnings.warn(
            f"Hue mapping file {filepath!r} not found; using empty mapping.",
            UserWarning,
            stacklevel=2,
        )
        logger.warning("Hue mapping file %r not found; using empty mapping.", filepath)
    return mapping


def _save_hue_mapping(filepath: str | Path, mapping: dict[str, str]) -> None:
    """Save a location-to-resource-ID mapping to a CSV file."""
    with open(filepath, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["location", "resource_id"])
        writer.writeheader()
        for location, resource_id in mapping.items():
            writer.writerow({"location": location, "resource_id": resource_id})
