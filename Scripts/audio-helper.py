#!/usr/bin/python3

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path


CONFIG_PATH = Path("/etc/youpi/audio.env")
DEVICE_PATTERN = re.compile(
    r"^card (\d+): ([^,\[]+)(?:\[([^\]]*)\])?, device (\d+): (.+)$"
)


def parse_outputs(output):
    devices = []
    for line in output.splitlines():
        match = DEVICE_PATTERN.match(line.strip())
        if not match:
            continue
        card, card_id, card_label, device, device_details = match.groups()
        description = " ".join(
            value.strip(" []")
            for value in (card_id, card_label or "", device_details)
            if value and value.strip(" []")
        )
        card_reference = card_id.strip()
        if not re.fullmatch(r"[A-Za-z0-9_-]+", card_reference):
            card_reference = card
        lowered = description.casefold()
        if "hdmi" in lowered:
            kind = "HDMI"
        elif "usb" in lowered:
            kind = "USB"
        elif "headphone" in lowered or "jack" in lowered or "bcm2835" in lowered:
            kind = "Jack"
        else:
            kind = "Autre"
        devices.append(
            {
                "id": f"plughw:{card_reference},{device}",
                "label": f"{kind} — {description} (carte {card}, périphérique {device})",
                "kind": kind,
            }
        )
    return devices


def detect_outputs():
    environment = os.environ.copy()
    environment["LC_ALL"] = "C"
    try:
        result = subprocess.run(
            ["aplay", "-l"],
            check=False,
            capture_output=True,
            text=True,
            timeout=10,
            env=environment,
        )
    except FileNotFoundError as error:
        raise RuntimeError("alsa-utils (aplay) n’est pas installé.") from error
    except subprocess.TimeoutExpired as error:
        raise RuntimeError("La détection des sorties audio a dépassé le délai.") from error
    if result.returncode and "no soundcards found" not in (result.stdout + result.stderr).lower():
        detail = (result.stderr or result.stdout).strip().splitlines()
        raise RuntimeError(detail[-1][:200] if detail else "Impossible de détecter les sorties ALSA.")
    return parse_outputs(result.stdout)


def selected_device():
    try:
        for line in CONFIG_PATH.read_text(encoding="utf-8").splitlines():
            if line.startswith("YOUPI_ALSA_DEVICE="):
                return line.partition("=")[2].strip()
    except FileNotFoundError:
        pass
    return "default"


def write_selected(device):
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        dir=CONFIG_PATH.parent,
        prefix=".youpi-audio-",
        delete=False,
    ) as config:
        temporary_path = Path(config.name)
        config.write(f"YOUPI_ALSA_DEVICE={device}\n")
        config.flush()
        os.fsync(config.fileno())
    os.chmod(temporary_path, 0o644)
    os.replace(temporary_path, CONFIG_PATH)


def list_outputs():
    devices = detect_outputs()
    selected = selected_device()
    return {
        "ok": True,
        "outputs": devices,
        "selected": selected,
        "selected_available": any(device["id"] == selected for device in devices)
        if selected != "default"
        else bool(devices),
    }


def initialize():
    if not CONFIG_PATH.exists():
        write_selected("default")
    return list_outputs()


def set_output(device):
    if not isinstance(device, str):
        raise ValueError("Sortie audio invalide.")
    devices = detect_outputs()
    if device != "default" and device not in {output["id"] for output in devices}:
        raise ValueError("Cette sortie audio n’est plus détectée par ALSA.")

    previous = selected_device()
    write_selected(device)
    try:
        subprocess.run(
            ["systemctl", "restart", "youpi-player.service"],
            check=True,
            capture_output=True,
            text=True,
            timeout=30,
        )
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
        write_selected(previous)
        try:
            subprocess.run(
                ["systemctl", "restart", "youpi-player.service"],
                check=True,
                capture_output=True,
                text=True,
                timeout=30,
            )
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as restore_error:
            raise RuntimeError(
                "VLC n’a pas pu appliquer la sortie et son ancien réglage n’a pas pu être rétabli."
            ) from restore_error
        raise RuntimeError(
            "VLC n’a pas pu appliquer cette sortie audio; l’ancien réglage a été rétabli."
        ) from error
    return list_outputs()


def main():
    try:
        raw_payload = sys.stdin.read(1025)
        if len(raw_payload) > 1024:
            raise ValueError("Requête audio trop volumineuse.")
        payload = json.loads(raw_payload)
        if not isinstance(payload, dict):
            raise ValueError("Requête audio invalide.")
        action = payload.get("action")
        if action == "initialize":
            response = initialize()
        elif action == "list":
            response = list_outputs()
        elif action == "set":
            response = set_output(payload.get("device"))
        else:
            raise ValueError("Action audio inconnue.")
    except (ValueError, json.JSONDecodeError) as error:
        response = {"ok": False, "error": str(error)}
    except (RuntimeError, OSError) as error:
        response = {"ok": False, "error": str(error)}
    print(json.dumps(response, ensure_ascii=False))
    return 0 if response["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
