import io
import importlib.util
import json
import unittest
from contextlib import redirect_stdout
from pathlib import Path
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


if __name__ == "__main__":
    unittest.main()
