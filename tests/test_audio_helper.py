import importlib.util
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


HELPER_PATH = Path(__file__).parents[1] / "Scripts" / "audio-helper.py"
SPEC = importlib.util.spec_from_file_location("youpi_audio_helper", HELPER_PATH)
audio_helper = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(audio_helper)


class AudioHelperTests(unittest.TestCase):
    def test_detected_devices_are_classified_with_alsa_ids(self):
        output = "\n".join(
            [
                "card 0: Headphones [bcm2835 Headphones], device 0: bcm2835 Headphones [bcm2835 Headphones]",
                "card 1: vc4hdmi [vc4-hdmi-0], device 0: MAI PCM i2s-hifi-0 [MAI PCM i2s-hifi-0]",
                "card 2: Device [USB Audio], device 0: USB Audio [USB Audio]",
            ]
        )
        devices = audio_helper.parse_outputs(output)
        self.assertEqual([device["kind"] for device in devices], ["Jack", "HDMI", "USB"])
        self.assertEqual(
            [device["id"] for device in devices],
            ["plughw:Headphones,0", "plughw:vc4hdmi,0", "plughw:Device,0"],
        )

    def test_missing_output_is_rejected_without_changing_configuration(self):
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / "audio.env"
            config.write_text("YOUPI_ALSA_DEVICE=default\n")
            with patch.object(audio_helper, "CONFIG_PATH", config), patch.object(
                audio_helper, "detect_outputs", return_value=[]
            ), patch.object(audio_helper.subprocess, "run") as run:
                with self.assertRaisesRegex(ValueError, "n’est plus détectée"):
                    audio_helper.set_output("plughw:1,0")
            self.assertEqual(config.read_text(), "YOUPI_ALSA_DEVICE=default\n")
            run.assert_not_called()

    def test_successful_output_change_restarts_player_and_returns_json_data(self):
        outputs = [
            {"id": "plughw:Headphones,0", "kind": "Jack", "label": "Jack — Pi"}
        ]
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / "audio.env"
            config.write_text("YOUPI_ALSA_DEVICE=default\n")
            with patch.object(audio_helper, "CONFIG_PATH", config), patch.object(
                audio_helper, "detect_outputs", return_value=outputs
            ), patch.object(
                audio_helper.subprocess,
                "run",
                return_value=subprocess.CompletedProcess(["systemctl"], 0),
            ) as run:
                result = audio_helper.set_output("plughw:Headphones,0")
            self.assertEqual(result["selected"], "plughw:Headphones,0")
            self.assertTrue(result["selected_available"])
            self.assertEqual(
                config.read_text(),
                "YOUPI_ALSA_DEVICE=plughw:Headphones,0\n",
            )
            run.assert_called_once_with(
                ["systemctl", "restart", "youpi-player.service"],
                check=True,
                capture_output=True,
                text=True,
                timeout=30,
            )

    def test_audio_restart_failure_restores_previous_output(self):
        outputs = [{"id": "plughw:0,0", "kind": "Jack", "label": "Jack — Pi"}]
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / "audio.env"
            config.write_text("YOUPI_ALSA_DEVICE=default\n")
            with patch.object(audio_helper, "CONFIG_PATH", config), patch.object(
                audio_helper, "detect_outputs", return_value=outputs
            ), patch.object(
                audio_helper.subprocess,
                "run",
                side_effect=[
                    subprocess.CalledProcessError(1, ["systemctl"]),
                    subprocess.CompletedProcess(["systemctl"], 0),
                ],
            ) as run:
                with self.assertRaisesRegex(RuntimeError, "ancien réglage a été rétabli"):
                    audio_helper.set_output("plughw:0,0")
            self.assertEqual(config.read_text(), "YOUPI_ALSA_DEVICE=default\n")
            self.assertEqual(run.call_count, 2)


if __name__ == "__main__":
    unittest.main()
