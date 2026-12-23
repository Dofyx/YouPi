#!/usr/bin/python3

import json
import re
import subprocess
import sys


DEVICE = "wlan0"
CONNECTION_NAME = "YouPi-WiFi"


def run_nmcli(arguments, timeout=30):
    return subprocess.run(
        ["nmcli", *arguments],
        check=True,
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def split_escaped_fields(line):
    fields = []
    field = []
    escaped = False
    for character in line:
        if escaped:
            field.append(character)
            escaped = False
        elif character == "\\":
            escaped = True
        elif character == ":":
            fields.append("".join(field))
            field = []
        else:
            field.append(character)
    if escaped:
        field.append("\\")
    fields.append("".join(field))
    return fields


def scan():
    result = run_nmcli(
        ["-t", "--escape", "yes", "-f", "SSID,SIGNAL,SECURITY", "device", "wifi", "list",
         "ifname", DEVICE, "--rescan", "yes"],
        timeout=20,
    )
    networks = {}
    for line in result.stdout.splitlines():
        fields = split_escaped_fields(line)
        if len(fields) != 3 or not fields[0]:
            continue
        try:
            signal = int(fields[1])
        except ValueError:
            signal = 0
        network = {
            "ssid": fields[0],
            "signal": max(0, min(signal, 100)),
            "security": "" if fields[2] == "--" else fields[2],
        }
        networks[network["ssid"]] = network
    return sorted(networks.values(), key=lambda network: (-network["signal"], network["ssid"].casefold()))


def connect(ssid, password):
    if not isinstance(ssid, str) or not ssid.strip():
        raise ValueError("Nom de réseau Wi-Fi invalide.")
    try:
        ssid_length = len(ssid.encode("utf-8"))
    except UnicodeEncodeError as error:
        raise ValueError("Nom de réseau Wi-Fi invalide.") from error
    if ssid_length > 32:
        raise ValueError("Nom de réseau Wi-Fi invalide.")
    if not isinstance(password, str) or len(password) > 64 or any(ord(char) < 32 for char in password):
        raise ValueError("Mot de passe Wi-Fi invalide.")
    if password and not (8 <= len(password) <= 63 or (len(password) == 64 and re.fullmatch(r"[a-fA-F0-9]{64}", password))):
        raise ValueError("Le mot de passe Wi-Fi doit contenir 8 à 63 caractères.")
    existing = run_nmcli(["-t", "-f", "NAME", "connection", "show"])
    if CONNECTION_NAME in existing.stdout.splitlines():
        run_nmcli(["connection", "delete", CONNECTION_NAME])
    arguments = ["device", "wifi", "connect", ssid, "ifname", DEVICE, "name", CONNECTION_NAME]
    if password:
        arguments.extend(["password", password])
    run_nmcli(arguments, timeout=60)
    run_nmcli(["connection", "modify", CONNECTION_NAME, "connection.autoconnect-priority", "100"])
    run_nmcli(["connection", "modify", "YouPi-Setup", "connection.autoconnect-priority", "-100"])


def main():
    try:
        raw_payload = sys.stdin.read(4097)
        if len(raw_payload) > 4096:
            raise ValueError("Requête trop volumineuse.")
        payload = json.loads(raw_payload)
        if not isinstance(payload, dict):
            raise ValueError("Requête Wi-Fi invalide.")
        action = payload.get("action")
        if action == "scan":
            response = {"ok": True, "networks": scan()}
        elif action == "connect":
            connect(payload.get("ssid"), payload.get("password", ""))
            response = {
                "ok": True,
                "message": "Connexion enregistrée. Rejoignez le même réseau Wi-Fi que l’enceinte pour continuer.",
            }
        else:
            raise ValueError("Action Wi-Fi inconnue.")
    except (ValueError, json.JSONDecodeError) as error:
        response = {"ok": False, "error": str(error)}
    except subprocess.TimeoutExpired:
        response = {"ok": False, "error": "La configuration Wi-Fi a dépassé le délai autorisé."}
    except subprocess.CalledProcessError:
        response = {"ok": False, "error": "NetworkManager n’a pas pu appliquer cette configuration Wi-Fi."}
    except FileNotFoundError:
        response = {"ok": False, "error": "NetworkManager (nmcli) est introuvable."}
    print(json.dumps(response, ensure_ascii=False))
    return 0 if response["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
