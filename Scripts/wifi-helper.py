#!/usr/bin/python3

import json
import re
import secrets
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
    temporary_name = f"{CONNECTION_NAME}-Pending-{secrets.token_hex(4)}"
    arguments = [
        "connection", "add", "type", "wifi", "ifname", DEVICE,
        "con-name", temporary_name, "ssid", ssid,
        "connection.autoconnect", "no",
    ]
    if password:
        arguments.extend(["wifi-sec.key-mgmt", "wpa-psk", "wifi-sec.psk", password])
    run_nmcli(arguments)
    try:
        run_nmcli(["connection", "up", temporary_name, "ifname", DEVICE], timeout=60)
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
        try:
            run_nmcli(["connection", "delete", temporary_name])
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as cleanup_error:
            raise RuntimeError(
                "La connexion au nouveau réseau a échoué. Le Wi-Fi enregistré et le point d’accès "
                "n’ont pas été modifiés; un profil temporaire inutilisé reste à nettoyer."
            ) from cleanup_error
        raise RuntimeError(
            "La connexion au nouveau réseau a échoué. Le Wi-Fi enregistré et le point d’accès n’ont pas été modifiés."
        )

    try:
        run_nmcli(
            [
                "connection", "modify", temporary_name,
                "connection.autoconnect", "yes",
                "connection.autoconnect-priority", "100",
            ]
        )
        if CONNECTION_NAME in existing.stdout.splitlines():
            run_nmcli(
                ["connection", "modify", CONNECTION_NAME, "connection.autoconnect-priority", "-50"]
            )
            run_nmcli(["connection", "delete", CONNECTION_NAME])
        if "YouPi-Setup" in existing.stdout.splitlines():
            run_nmcli(
                ["connection", "modify", "YouPi-Setup", "connection.autoconnect-priority", "-100"]
            )
        run_nmcli(
            [
                "connection", "modify", temporary_name,
                "connection.id", CONNECTION_NAME,
                "connection.autoconnect-priority", "100",
            ]
        )
    except subprocess.CalledProcessError as error:
        raise RuntimeError(
            "Le Wi-Fi est connecté, mais NetworkManager n’a pas pu finaliser le profil permanent. "
            "La connexion active temporaire est conservée pour éviter de perdre l’accès."
        ) from error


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
        if payload.get("action") == "scan":
            message = "NetworkManager n’a pas pu rechercher les réseaux. Vérifiez le service et l’interface wlan0."
        else:
            message = (
                "NetworkManager n’a pas pu enregistrer ce Wi-Fi. Vérifiez le mot de passe, la sécurité "
                "et la disponibilité du réseau; le profil précédent n’a pas été supprimé avant le test."
            )
        response = {"ok": False, "error": message}
    except RuntimeError as error:
        response = {"ok": False, "error": str(error)}
    except FileNotFoundError:
        response = {"ok": False, "error": "NetworkManager (nmcli) est introuvable."}
    print(json.dumps(response, ensure_ascii=False))
    return 0 if response["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
