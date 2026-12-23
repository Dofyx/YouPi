import io
import importlib.util
import json
import subprocess
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


HELPER_PATH = Path(__file__).parents[1] / "Scripts" / "wifi-helper.py"
SPEC = importlib.util.spec_from_file_location("youpi_wifi_helper", HELPER_PATH)
wifi_helper = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(wifi_helper)


class WifiHelperTests(unittest.TestCase):
    def test_nmcli_escaped_ssids_keep_colons_in_one_field(self):
        self.assertEqual(
            wifi_helper.split_escaped_fields(r"Maison\:Etage:78:WPA2"),
            ["Maison:Etage", "78", "WPA2"],
        )

    def test_invalid_password_is_rejected_before_network_manager_is_called(self):
        with patch.object(wifi_helper, "run_nmcli") as run_nmcli:
            with self.assertRaises(ValueError):
                wifi_helper.connect("Maison", "court")
        run_nmcli.assert_not_called()

    def test_helper_reads_one_json_request_and_returns_json(self):
        output = io.StringIO()
        with patch("sys.stdin", io.StringIO('{"action":"unsupported"}')):
            with redirect_stdout(output):
                result = wifi_helper.main()
        self.assertEqual(result, 1)
        self.assertEqual(json.loads(output.getvalue())["ok"], False)

    def test_existing_wifi_profile_is_kept_until_new_network_activates(self):
        success = SimpleNamespace(stdout="")
        with patch.object(wifi_helper.secrets, "token_hex", return_value="abc12345"), patch.object(
            wifi_helper,
            "run_nmcli",
            side_effect=[
                SimpleNamespace(stdout="YouPi-WiFi\n"),
                success,
                success,
                success,
                success,
                success,
                success,
                success,
            ],
        ) as run_nmcli:
            wifi_helper.connect("Maison", "un-secret-123")

        calls = [call.args[0] for call in run_nmcli.call_args_list]
        activation_index = next(i for i, args in enumerate(calls) if args[:2] == ["connection", "up"])
        deletion_index = calls.index(["connection", "delete", "YouPi-WiFi"])
        self.assertEqual(
            calls[1][calls[1].index("connection.autoconnect") + 1],
            "no",
        )
        self.assertEqual(calls[3][3:5], ["connection.autoconnect", "yes"])
        self.assertLess(activation_index, deletion_index)
        self.assertEqual(calls[-1][3:5], ["connection.id", "YouPi-WiFi"])

    def test_failed_network_activation_preserves_previous_profile(self):
        failure = subprocess.CalledProcessError(1, ["nmcli"])
        with patch.object(wifi_helper.secrets, "token_hex", return_value="abc12345"), patch.object(
            wifi_helper,
            "run_nmcli",
            side_effect=[
                SimpleNamespace(stdout="YouPi-WiFi\n"),
                SimpleNamespace(stdout=""),
                failure,
                SimpleNamespace(stdout=""),
            ],
        ) as run_nmcli:
            with self.assertRaisesRegex(RuntimeError, "réseau a échoué.*n’ont pas été modifiés"):
                wifi_helper.connect("Maison", "un-secret-123")
        calls = [call.args[0] for call in run_nmcli.call_args_list]
        self.assertEqual(calls[-1], ["connection", "delete", "YouPi-WiFi-Pending-abc12345"])


if __name__ == "__main__":
    unittest.main()
