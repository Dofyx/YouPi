import subprocess
import unittest
from pathlib import Path


PLATFORM_HELPER = Path(__file__).parents[1] / "Scripts" / "platform.sh"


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


if __name__ == "__main__":
    unittest.main()
