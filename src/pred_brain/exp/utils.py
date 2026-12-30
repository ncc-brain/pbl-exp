"""General utility helpers for running experiments."""

from __future__ import annotations

import ctypes
import math
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from numbers import Real

__all__ = ["connect_saved_wifi"]

_POLL_INTERVAL_SECONDS = 0.5
_WLAN_API_VERSION = 2
_WLAN_MAX_NAME_LENGTH = 256
_NDIS_IF_MAX_STRING_SIZE = 256
_WLAN_CONNECTION_MODE_PROFILE = 0
_DOT11_BSS_TYPE_ANY = 3


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_uint32),
        ("Data2", ctypes.c_uint16),
        ("Data3", ctypes.c_uint16),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class _WLAN_INTERFACE_INFO(ctypes.Structure):
    _fields_ = [
        ("InterfaceGuid", _GUID),
        ("strInterfaceDescription", ctypes.c_wchar * _WLAN_MAX_NAME_LENGTH),
        ("isState", ctypes.c_uint32),
    ]


class _WLAN_INTERFACE_INFO_LIST(ctypes.Structure):
    _fields_ = [
        ("dwNumberOfItems", ctypes.c_uint32),
        ("dwIndex", ctypes.c_uint32),
        ("InterfaceInfo", _WLAN_INTERFACE_INFO * 1),
    ]


class _WLAN_CONNECTION_PARAMETERS(ctypes.Structure):
    _fields_ = [
        ("wlanConnectionMode", ctypes.c_uint32),
        ("strProfile", ctypes.c_wchar_p),
        ("pDot11Ssid", ctypes.c_void_p),
        ("pDesiredBssidList", ctypes.c_void_p),
        ("dot11BssType", ctypes.c_uint32),
        ("dwFlags", ctypes.c_uint32),
    ]


def _format_win32_error(error_code: int) -> str:
    """Format a Win32 error code as a readable message."""
    format_error = getattr(ctypes, "FormatError", None)
    if callable(format_error):
        details = format_error(error_code).strip()
        if details:
            return details
    return f"error code {error_code}"


def _check_wlan_result(func_name: str, result: int) -> None:
    """Raise ``RuntimeError`` if a Native Wi-Fi API call returned an error."""
    if result != 0:
        details = _format_win32_error(result)
        raise RuntimeError(f"{func_name} failed with Windows error {result}: {details}")


def _load_wlan_dlls():
    """Load and configure ``wlanapi.dll`` and ``iphlpapi.dll``."""
    windll = getattr(ctypes, "WinDLL", None)
    if windll is None:
        raise RuntimeError("Windows DLL loading is not available on this platform.")

    wlanapi = windll("wlanapi")
    iphlpapi = windll("iphlpapi")

    wlanapi.WlanOpenHandle.argtypes = [
        ctypes.c_uint32,
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_uint32),
        ctypes.POINTER(ctypes.c_void_p),
    ]
    wlanapi.WlanOpenHandle.restype = ctypes.c_uint32

    wlanapi.WlanCloseHandle.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    wlanapi.WlanCloseHandle.restype = ctypes.c_uint32

    wlanapi.WlanFreeMemory.argtypes = [ctypes.c_void_p]
    wlanapi.WlanFreeMemory.restype = None

    wlanapi.WlanEnumInterfaces.argtypes = [
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_void_p),
    ]
    wlanapi.WlanEnumInterfaces.restype = ctypes.c_uint32

    wlanapi.WlanSetProfilePosition.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(_GUID),
        ctypes.c_wchar_p,
        ctypes.c_uint32,
        ctypes.c_void_p,
    ]
    wlanapi.WlanSetProfilePosition.restype = ctypes.c_uint32

    wlanapi.WlanDisconnect.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(_GUID),
        ctypes.c_void_p,
    ]
    wlanapi.WlanDisconnect.restype = ctypes.c_uint32

    wlanapi.WlanConnect.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(_GUID),
        ctypes.POINTER(_WLAN_CONNECTION_PARAMETERS),
        ctypes.c_void_p,
    ]
    wlanapi.WlanConnect.restype = ctypes.c_uint32

    iphlpapi.ConvertInterfaceGuidToLuid.argtypes = [
        ctypes.POINTER(_GUID),
        ctypes.POINTER(ctypes.c_uint64),
    ]
    iphlpapi.ConvertInterfaceGuidToLuid.restype = ctypes.c_uint32

    iphlpapi.ConvertInterfaceLuidToAlias.argtypes = [
        ctypes.POINTER(ctypes.c_uint64),
        ctypes.c_wchar_p,
        ctypes.c_size_t,
    ]
    iphlpapi.ConvertInterfaceLuidToAlias.restype = ctypes.c_uint32

    return wlanapi, iphlpapi


@contextmanager
def _open_wlan_handle(wlanapi) -> Iterator[ctypes.c_void_p]:
    """Open a Native Wi-Fi client handle and close it on exit."""
    negotiated_version = ctypes.c_uint32()
    handle = ctypes.c_void_p()
    _check_wlan_result(
        "WlanOpenHandle",
        wlanapi.WlanOpenHandle(
            _WLAN_API_VERSION,
            None,
            ctypes.byref(negotiated_version),
            ctypes.byref(handle),
        ),
    )
    try:
        yield handle
    finally:
        wlanapi.WlanCloseHandle(handle, None)


def _interface_alias(iphlpapi, guid: _GUID, fallback: str) -> str:
    """Resolve a network interface GUID to its Windows alias (e.g., ``'Wi-Fi'``)."""
    luid = ctypes.c_uint64()
    if iphlpapi.ConvertInterfaceGuidToLuid(ctypes.byref(guid), ctypes.byref(luid)) != 0:
        return fallback

    alias_buffer = ctypes.create_unicode_buffer(_NDIS_IF_MAX_STRING_SIZE + 1)
    if (
        iphlpapi.ConvertInterfaceLuidToAlias(
            ctypes.byref(luid), alias_buffer, len(alias_buffer)
        )
        != 0
    ):
        return fallback

    return alias_buffer.value or fallback


def _list_wifi_interfaces(wlanapi, iphlpapi, handle) -> list[tuple[_GUID, str]]:
    """Return ``(guid, alias)`` pairs for available Windows WLAN interfaces."""
    list_ptr = ctypes.c_void_p()
    _check_wlan_result(
        "WlanEnumInterfaces",
        wlanapi.WlanEnumInterfaces(handle, None, ctypes.byref(list_ptr)),
    )
    if not list_ptr.value:
        return []

    try:
        iface_list = _WLAN_INTERFACE_INFO_LIST.from_address(list_ptr.value)
        count = iface_list.dwNumberOfItems
        if count == 0:
            return []

        items = (_WLAN_INTERFACE_INFO * count).from_address(
            ctypes.addressof(iface_list.InterfaceInfo)
        )
        interfaces: list[tuple[_GUID, str]] = []
        for item in items:
            guid_copy = _GUID.from_buffer_copy(item.InterfaceGuid)
            alias = _interface_alias(iphlpapi, guid_copy, item.strInterfaceDescription)
            interfaces.append((guid_copy, alias))
        return interfaces
    finally:
        wlanapi.WlanFreeMemory(list_ptr)


def _resolve_wifi_interface(
    wlanapi,
    iphlpapi,
    handle,
    interface: str | None,
) -> tuple[_GUID, str]:
    """Select the target WLAN interface ``(guid, alias)``."""
    interfaces = _list_wifi_interfaces(wlanapi, iphlpapi, handle)
    if not interfaces:
        raise RuntimeError("No Wi-Fi interface found.")

    if interface is None:
        return interfaces[0]

    for guid, alias in interfaces:
        if alias == interface:
            return guid, alias

    target = interface.casefold()
    for guid, alias in interfaces:
        if alias.casefold() == target:
            return guid, alias

    available = ", ".join(repr(alias) for _, alias in interfaces)
    raise RuntimeError(
        f"Wi-Fi interface '{interface}' not found. Available interfaces: {available}."
    )


def _connected_profile_names(interface: str) -> list[str]:
    """Return active Windows network profile names on ``interface``."""
    escaped = interface.replace("'", "''")
    command = (
        "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
        "Get-NetConnectionProfile | "
        f"Where-Object {{ $_.InterfaceAlias -eq '{escaped}' }} | "
        "Select-Object -ExpandProperty Name"
    )
    try:
        result = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                command,
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=True,
        )
    except FileNotFoundError as error:
        raise RuntimeError("PowerShell is not available on this system.") from error
    except subprocess.CalledProcessError as error:
        details = (error.stderr or error.stdout or "").strip()
        message = f"Failed to query active network profile for interface '{interface}'"
        if details:
            message = f"{message}\n{details}"
        raise RuntimeError(message) from error

    return [line.strip() for line in result.stdout.splitlines() if line.strip()]


def _is_connected_to_ssid(interface: str, ssid: str) -> bool:
    """Return ``True`` if ``interface`` has an active profile named ``ssid``."""
    return ssid in _connected_profile_names(interface)


def connect_saved_wifi(
    ssid: str,
    interface: str | None = None,
    timeout: float = 15.0,
) -> None:
    """Connect to a saved Windows Wi-Fi profile and wait until connected.

    The saved profile matching ``ssid`` is assigned the highest auto-connect
    priority on the selected wireless interface via the Windows Native Wi-Fi
    API (``wlanapi.dll``). If the interface already has an active Windows
    network profile named ``ssid``, the function returns immediately.
    Otherwise, it disconnects the interface, initiates a connection to
    ``ssid``, and polls ``Get-NetConnectionProfile`` until Windows reports an
    active network profile matching ``ssid``.

    Parameters
    ----------
    ssid : str
        Name (SSID) of a saved Wi-Fi profile on this machine.
    interface : str or None, default=None
        Alias of the Windows wireless interface (for example, ``"Wi-Fi"`` or
        ``"WLAN"``). If ``None``, the first wireless interface reported by
        ``WlanEnumInterfaces`` is used.
    timeout : float, default=15.0
        Maximum number of seconds to wait for the wireless interface to
        connect to ``ssid``. Must be a positive finite number.

    Raises
    ------
    RuntimeError
        If called on a non-Windows platform, if no matching wireless interface
        is found, if a Windows Native Wi-Fi API call fails (for example, when
        no saved profile matches ``ssid``), or if querying the active network
        profile fails.
    TypeError
        If ``ssid``, ``interface``, or ``timeout`` has an invalid type.
    ValueError
        If ``ssid`` or ``interface`` is empty, or if ``timeout`` is not a
        positive finite number.
    TimeoutError
        If the interface does not report a connection to ``ssid`` within
        ``timeout`` seconds.

    Notes
    -----
    This function is Windows-only and requires an existing saved Wi-Fi profile
    whose profile name matches ``ssid``.

    Unlike ``netsh wlan show interfaces``, interface discovery uses
    ``WlanEnumInterfaces`` and connection polling uses PowerShell's
    ``Get-NetConnectionProfile`` (backed by the Windows Network List Manager),
    avoiding BSSID/radio queries that require Windows Location permission on
    Windows 11 24H2+. Connection status relies on the Windows network profile
    name matching ``ssid`` (the default for Wi-Fi networks).
    """
    if sys.platform != "win32":
        raise RuntimeError("connect_saved_wifi is only supported on Windows.")

    if not isinstance(ssid, str):
        raise TypeError(f"ssid must be a string, not {type(ssid).__name__}.")
    if not ssid.strip():
        raise ValueError("ssid must be a non-empty string.")

    if interface is not None:
        if not isinstance(interface, str):
            raise TypeError(
                f"interface must be a string or None, not {type(interface).__name__}."
            )
        interface = interface.strip()
        if not interface:
            raise ValueError("interface must be a non-empty string or None.")

    if isinstance(timeout, bool) or not isinstance(timeout, Real):
        raise TypeError(f"timeout must be a real number, not {type(timeout).__name__}.")
    timeout = float(timeout)
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("timeout must be a positive finite number of seconds.")

    wlanapi, iphlpapi = _load_wlan_dlls()
    with _open_wlan_handle(wlanapi) as handle:
        guid, iface = _resolve_wifi_interface(wlanapi, iphlpapi, handle, interface)

        # Give this saved profile highest auto-connect priority (0-indexed).
        _check_wlan_result(
            "WlanSetProfilePosition",
            wlanapi.WlanSetProfilePosition(
                handle,
                ctypes.byref(guid),
                ssid,
                0,
                None,
            ),
        )

        # Already connected to the target SSID?
        if _is_connected_to_ssid(iface, ssid):
            return

        # Ignore errors when the interface is already disconnected.
        wlanapi.WlanDisconnect(handle, ctypes.byref(guid), None)

        params = _WLAN_CONNECTION_PARAMETERS(
            wlanConnectionMode=_WLAN_CONNECTION_MODE_PROFILE,
            strProfile=ssid,
            pDot11Ssid=None,
            pDesiredBssidList=None,
            dot11BssType=_DOT11_BSS_TYPE_ANY,
            dwFlags=0,
        )
        _check_wlan_result(
            "WlanConnect",
            wlanapi.WlanConnect(
                handle,
                ctypes.byref(guid),
                ctypes.byref(params),
                None,
            ),
        )

    # Wait until Windows reports an active network profile matching the SSID.
    deadline = time.monotonic() + timeout
    while True:
        if _is_connected_to_ssid(iface, ssid):
            return
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        time.sleep(min(_POLL_INTERVAL_SECONDS, remaining))

    raise TimeoutError(
        f"Failed to connect to '{ssid}' on '{iface}' within {timeout:g} seconds."
    )
