import subprocess
import unittest
from pathlib import Path


PLATFORM_HELPER = Path(__file__).parents[1] / "Scripts" / "platform.sh"
WIFI_AP_HELPER = Path(__file__).parents[1] / "Scripts" / "wifi-ap.sh"


class SupportedOsTests(unittest.TestCase):
    def test_bookworm_and_trixie_are_supported(self):
        for codename in ("bookworm", "trixie"):
            with self.subTest(codename=codename):
                result = subprocess.run(
                    ["sh", "-c", '. "$1"; youpi_supported_os "$2"', "sh", str(PLATFORM_HELPER), codename],
                    check=False,
                )
                self.assertEqual(result.returncode, 0)

    def test_other_os_codenames_are_rejected(self):
        result = subprocess.run(
            ["sh", "-c", '. "$1"; youpi_supported_os "$2"', "sh", str(PLATFORM_HELPER), "bullseye"],
            check=False,
        )
        self.assertNotEqual(result.returncode, 0)

    def test_existing_setup_ap_update_preserves_saved_wifi_secret(self):
        script = """
. "$1"
nmcli() {
    printf '%s\\n' "$@"
}
youpi_update_setup_ap_profile
"""
        result = subprocess.run(
            ["sh", "-c", script, "sh", str(WIFI_AP_HELPER)],
            check=True,
            capture_output=True,
            text=True,
        )
        arguments = result.stdout.splitlines()
        self.assertIn("connection", arguments)
        self.assertIn("modify", arguments)
        self.assertIn("YouPi-Setup", arguments)
        self.assertIn("ipv4.method", arguments)
        self.assertNotIn("wifi-sec.psk", arguments)


if __name__ == "__main__":
    unittest.main()
