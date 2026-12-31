import ctypes
import importlib.util
import subprocess
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

UTILS_PATH = (
    Path(__file__).resolve().parents[1] / "src" / "pred_brain" / "exp" / "utils.py"
)
spec = importlib.util.spec_from_file_location("utils", UTILS_PATH)
assert spec is not None and spec.loader is not None
utils = importlib.util.module_from_spec(spec)
spec.loader.exec_module(utils)


def completed(stdout: str = "", stderr: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(
        args=["powershell"],
        returncode=0,
        stdout=stdout,
        stderr=stderr,
    )


def make_guid(data1: int = 1) -> utils._GUID:
    return utils._GUID(Data1=data1, Data2=2, Data3=3)


def make_fake_wlanapi() -> MagicMock:
    wlanapi = MagicMock()

    def open_handle(_version, _reserved, negotiated_ptr, handle_ptr):
        negotiated_ptr._obj.value = 2
        handle_ptr._obj.value = 0x1234
        return 0

    wlanapi.WlanOpenHandle.side_effect = open_handle
    wlanapi.WlanCloseHandle.return_value = 0
    wlanapi.WlanSetProfilePosition.return_value = 0
    wlanapi.WlanDisconnect.return_value = 0
    wlanapi.WlanConnect.return_value = 0
    return wlanapi


class HelperTests(unittest.TestCase):
    def test_connected_profile_names_parses_output_and_passes_timeout(self):
        with patch.object(
            utils.subprocess, "run", return_value=completed("LabWiFi\n\n")
        ) as run_mock:
            names = utils._connected_profile_names("Wi-Fi", timeout=3.5)

        self.assertEqual(names, ["LabWiFi"])
        cmd = run_mock.call_args.args[0]
        self.assertEqual(cmd[0], "powershell")
        self.assertIn("$_.InterfaceAlias -eq 'Wi-Fi'", cmd[-1])
        self.assertEqual(run_mock.call_args.kwargs["timeout"], 3.5)

    def test_connected_profile_names_escapes_single_quotes(self):
        with patch.object(
            utils.subprocess, "run", return_value=completed("")
        ) as run_mock:
            self.assertEqual(utils._connected_profile_names("Bob's Wi-Fi"), [])

        cmd = run_mock.call_args.args[0]
        self.assertIn("$_.InterfaceAlias -eq 'Bob''s Wi-Fi'", cmd[-1])

    def test_connected_profile_names_wraps_subprocess_error(self):
        err = subprocess.CalledProcessError(
            returncode=1,
            cmd=["powershell"],
            output="",
            stderr="CIM access denied",
        )
        with patch.object(utils.subprocess, "run", side_effect=err):
            with self.assertRaisesRegex(RuntimeError, "CIM access denied"):
                utils._connected_profile_names("Wi-Fi")

    def test_resolve_wifi_interface_default_and_case_insensitive_match(self):
        interfaces = [(make_guid(1), "Wi-Fi"), (make_guid(2), "WLAN")]
        with patch.object(utils, "_list_wifi_interfaces", return_value=interfaces):
            guid, alias = utils._resolve_wifi_interface(None, None, None, None)
            self.assertEqual((guid.Data1, alias), (1, "Wi-Fi"))

            guid, alias = utils._resolve_wifi_interface(None, None, None, "wlan")
            self.assertEqual((guid.Data1, alias), (2, "WLAN"))

            with self.assertRaisesRegex(RuntimeError, "not found"):
                utils._resolve_wifi_interface(None, None, None, "Missing")

    def test_resolve_wifi_interface_raises_when_none_present(self):
        with patch.object(utils, "_list_wifi_interfaces", return_value=[]):
            with self.assertRaisesRegex(RuntimeError, "No Wi-Fi interface found"):
                utils._resolve_wifi_interface(None, None, None, None)

    def test_check_wlan_result_raises_on_nonzero(self):
        with self.assertRaisesRegex(RuntimeError, "WlanConnect failed.*5"):
            utils._check_wlan_result("WlanConnect", 5)


class ConnectSavedWifiTests(unittest.TestCase):
    def setUp(self):
        platform_patcher = patch.object(utils.sys, "platform", "win32")
        platform_patcher.start()
        self.addCleanup(platform_patcher.stop)

    def test_non_windows_platform_raises(self):
        with patch.object(utils.sys, "platform", "linux"):
            with self.assertRaisesRegex(RuntimeError, "only supported on Windows"):
                utils.connect_saved_wifi("LabWiFi")

    def test_argument_validation(self):
        with patch.object(utils, "_load_wlan_dlls") as load_mock:
            for invalid_ssid in ("", "   "):
                with self.subTest(ssid=invalid_ssid), self.assertRaises(ValueError):
                    utils.connect_saved_wifi(invalid_ssid)
            with self.assertRaises(TypeError):
                utils.connect_saved_wifi(123)  # type: ignore[arg-type]

            for invalid_iface in ("", "   "):
                with (
                    self.subTest(interface=invalid_iface),
                    self.assertRaises(ValueError),
                ):
                    utils.connect_saved_wifi("LabWiFi", interface=invalid_iface)
            with self.assertRaises(TypeError):
                utils.connect_saved_wifi("LabWiFi", interface=123)  # type: ignore[arg-type]

            for invalid_profile in ("", "   "):
                with (
                    self.subTest(profile_name=invalid_profile),
                    self.assertRaises(ValueError),
                ):
                    utils.connect_saved_wifi("LabWiFi", profile_name=invalid_profile)
            with self.assertRaises(TypeError):
                utils.connect_saved_wifi("LabWiFi", profile_name=123)  # type: ignore[arg-type]

            for invalid_timeout in (0, -1, float("nan"), float("inf")):
                with (
                    self.subTest(timeout=invalid_timeout),
                    self.assertRaises(ValueError),
                ):
                    utils.connect_saved_wifi("LabWiFi", timeout=invalid_timeout)
            for invalid_timeout_type in (True, "15"):
                with (
                    self.subTest(timeout=invalid_timeout_type),
                    self.assertRaises(TypeError),
                ):
                    utils.connect_saved_wifi("LabWiFi", timeout=invalid_timeout_type)  # type: ignore[arg-type]

        load_mock.assert_not_called()

    def test_already_connected_sets_priority_and_returns(self):
        wlanapi = make_fake_wlanapi()
        iphlpapi = MagicMock()
        guid = make_guid(7)

        with (
            patch.object(utils, "_load_wlan_dlls", return_value=(wlanapi, iphlpapi)),
            patch.object(
                utils, "_list_wifi_interfaces", return_value=[(guid, "Wi-Fi")]
            ),
            patch.object(
                utils, "_connected_profile_names", return_value=["LabWiFi 2"]
            ) as profile_mock,
        ):
            utils.connect_saved_wifi("LabWiFi", profile_name="LabWiFi 2")

        wlanapi.WlanSetProfilePosition.assert_called_once()
        set_args = wlanapi.WlanSetProfilePosition.call_args.args
        self.assertEqual(set_args[2], "LabWiFi 2")
        self.assertEqual(set_args[3], 0)
        wlanapi.WlanDisconnect.assert_not_called()
        wlanapi.WlanConnect.assert_not_called()
        wlanapi.WlanCloseHandle.assert_called_once()
        profile_mock.assert_called_once_with("Wi-Fi", timeout=15.0)

    def test_disconnects_connects_and_polls_until_connected(self):
        wlanapi = make_fake_wlanapi()
        iphlpapi = MagicMock()
        guid = make_guid(9)
        captured_params = {}

        def capture_connect(_handle, _guid_ptr, params_ptr, _reserved):
            params = params_ptr._obj
            captured_params["mode"] = params.wlanConnectionMode
            captured_params["profile"] = params.strProfile
            captured_params["bss_type"] = params.dot11BssType
            captured_params["flags"] = params.dwFlags
            return 0

        wlanapi.WlanConnect.side_effect = capture_connect
        wlanapi.WlanDisconnect.return_value = 1168  # ignored when disconnected

        with (
            patch.object(utils, "_load_wlan_dlls", return_value=(wlanapi, iphlpapi)),
            patch.object(utils, "_list_wifi_interfaces", return_value=[(guid, "WLAN")]),
            patch.object(
                utils,
                "_connected_profile_names",
                side_effect=[
                    [],
                    subprocess.TimeoutExpired("powershell", 1.0),
                    ["LabWiFi"],
                ],
            ) as profile_mock,
            patch.object(utils.time, "monotonic", side_effect=[0.0, 0.0, 0.5, 0.5]),
            patch.object(utils.time, "sleep") as sleep_mock,
        ):
            utils.connect_saved_wifi("LabWiFi", interface=" WLAN ", timeout=5.0)

        self.assertEqual(
            captured_params,
            {
                "mode": utils._WLAN_CONNECTION_MODE_PROFILE,
                "profile": "LabWiFi",
                "bss_type": utils._DOT11_BSS_TYPE_ANY,
                "flags": 0,
            },
        )
        wlanapi.WlanDisconnect.assert_called_once()
        wlanapi.WlanConnect.assert_called_once()
        wlanapi.WlanCloseHandle.assert_called_once()
        self.assertEqual(profile_mock.call_count, 3)
        sleep_mock.assert_called_once_with(0.5)

    def test_timeout_raises_timeout_error(self):
        wlanapi = make_fake_wlanapi()
        iphlpapi = MagicMock()
        guid = make_guid(1)

        with (
            patch.object(utils, "_load_wlan_dlls", return_value=(wlanapi, iphlpapi)),
            patch.object(
                utils, "_list_wifi_interfaces", return_value=[(guid, "Wi-Fi")]
            ),
            patch.object(utils, "_connected_profile_names", return_value=[]),
            patch.object(
                utils.time, "monotonic", side_effect=[10.0, 10.0, 10.1, 10.2, 10.3]
            ),
            patch.object(utils.time, "sleep") as sleep_mock,
        ):
            with self.assertRaisesRegex(TimeoutError, "LabWiFi"):
                utils.connect_saved_wifi("LabWiFi", interface="Wi-Fi", timeout=0.3)

        sleep_mock.assert_called_once()
        self.assertAlmostEqual(sleep_mock.call_args.args[0], 0.2)
        wlanapi.WlanCloseHandle.assert_called_once()

    def test_wlan_error_closes_handle_and_raises_runtime_error(self):
        wlanapi = make_fake_wlanapi()
        iphlpapi = MagicMock()
        guid = make_guid(1)
        wlanapi.WlanSetProfilePosition.return_value = 1168

        with (
            patch.object(utils, "_load_wlan_dlls", return_value=(wlanapi, iphlpapi)),
            patch.object(
                utils, "_list_wifi_interfaces", return_value=[(guid, "Wi-Fi")]
            ),
        ):
            with self.assertRaisesRegex(RuntimeError, "WlanSetProfilePosition.*1168"):
                utils.connect_saved_wifi("MissingProfile")

        wlanapi.WlanCloseHandle.assert_called_once()
        wlanapi.WlanConnect.assert_not_called()

    def test_list_wifi_interfaces_reads_and_frees_buffer(self):
        info = utils._WLAN_INTERFACE_INFO(
            InterfaceGuid=make_guid(42),
            strInterfaceDescription="Intel Wi-Fi",
            isState=0,
        )
        raw_list = utils._WLAN_INTERFACE_INFO_LIST(
            dwNumberOfItems=1,
            dwIndex=0,
            InterfaceInfo=(utils._WLAN_INTERFACE_INFO * 1)(info),
        )
        wlanapi = MagicMock()

        def fake_enum(_handle, _reserved, out_ptr):
            out_ptr._obj.value = ctypes.addressof(raw_list)
            return 0

        wlanapi.WlanEnumInterfaces.side_effect = fake_enum
        iphlpapi = MagicMock()
        iphlpapi.ConvertInterfaceGuidToLuid.return_value = 0

        def fake_to_alias(_luid_ptr, buf, _length):
            buf.value = "Wi-Fi"
            return 0

        iphlpapi.ConvertInterfaceLuidToAlias.side_effect = fake_to_alias

        interfaces = utils._list_wifi_interfaces(wlanapi, iphlpapi, ctypes.c_void_p(1))
        self.assertEqual(len(interfaces), 1)
        self.assertEqual(interfaces[0][0].Data1, 42)
        self.assertEqual(interfaces[0][1], "Wi-Fi")
        wlanapi.WlanFreeMemory.assert_called_once()


if __name__ == "__main__":
    unittest.main()
