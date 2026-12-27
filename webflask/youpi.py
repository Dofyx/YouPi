#!/usr/bin/env python3

import json
import hmac
import logging
import os
import re
import secrets
import socket
import sqlite3
import subprocess
import threading
import time
import tempfile
import unicodedata
from collections import OrderedDict
from contextlib import closing
from functools import wraps
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlparse
from urllib.request import Request, urlopen

from flask import Flask, Response, jsonify, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash


DATABASE_PATH = os.environ.get(
    "YOUPI_DATABASE_PATH",
    os.path.expanduser("~/.local/share/youpi/youpi.sqlite3"),
)
YTDLP_BINARY = os.environ.get("YOUPI_YTDLP", "yt-dlp")
WIFI_HELPER = os.environ.get("YOUPI_WIFI_HELPER", "/usr/local/lib/youpi/wifi-helper")
ADMIN_PASSWORD_HASH = os.environ.get("YOUPI_ADMIN_PASSWORD_HASH", "")
ADMIN_SECRET_KEY = os.environ.get("YOUPI_SECRET_KEY")
ADMIN_AUDIO_HELPER = os.environ.get("YOUPI_AUDIO_HELPER", "/usr/local/lib/youpi/audio-helper")
YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be"}
SEARCH_CACHE_TTL = 20
SEARCH_CACHE_MAX_ENTRIES = 32
ADMIN_PASSWORD_MIN_LENGTH = 12
ADMIN_PASSWORD_MAX_LENGTH = 128
_SEARCH_CACHE = OrderedDict()
_SEARCH_CACHE_LOCK = threading.Lock()


class ApiError(Exception):
    def __init__(self, message, status=400):
        self.message = message
        self.status = status


def _connect(database_path):
    connection = sqlite3.connect(database_path, timeout=10)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def _initialize_database(database_path):
    os.makedirs(os.path.dirname(database_path), exist_ok=True)
    with closing(_connect(database_path)) as db:
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS queue (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                url TEXT NOT NULL,
                title TEXT NOT NULL,
                thumbnail TEXT,
                duration INTEGER NOT NULL DEFAULT 0,
                position INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS queue_position_id_idx ON queue(position, id);
            CREATE TABLE IF NOT EXISTS player (
                singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
                current_id INTEGER,
                status TEXT NOT NULL DEFAULT 'stopped',
                volume INTEGER NOT NULL DEFAULT 60,
                started_at REAL NOT NULL DEFAULT 0,
                elapsed_seconds INTEGER NOT NULL DEFAULT 0
            );
            INSERT OR IGNORE INTO player (singleton) VALUES (1);
            """
        )
        player_columns = {
            row["name"] for row in db.execute("PRAGMA table_info(player)").fetchall()
        }
        if "elapsed_seconds" not in player_columns:
            db.execute(
                "ALTER TABLE player ADD COLUMN elapsed_seconds INTEGER NOT NULL DEFAULT 0"
            )
        db.commit()


def _write_admin_password_hash(path, password_hash):
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_path = tempfile.mkstemp(
        prefix=".admin-password-",
        dir=destination.parent,
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as password_file:
            os.fchmod(password_file.fileno(), 0o600)
            password_file.write(password_hash + "\n")
            password_file.flush()
            os.fsync(password_file.fileno())
        os.replace(temporary_path, destination)
        directory_descriptor = os.open(destination.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory_descriptor)
        finally:
            os.close(directory_descriptor)
    finally:
        try:
            os.unlink(temporary_path)
        except FileNotFoundError:
            pass


def _secrets_match(first, second):
    return hmac.compare_digest(first.encode("utf-8"), second.encode("utf-8"))


def _youtube_url(value):
    if not isinstance(value, str) or len(value) > 2048:
        raise ApiError("Lien YouTube invalide.")
    parsed = urlparse(value.strip())
    try:
        port = parsed.port
    except ValueError as exc:
        raise ApiError("Lien YouTube invalide.") from exc
    if (
        parsed.scheme not in {"http", "https"}
        or (parsed.hostname or "").lower() not in YOUTUBE_HOSTS
        or parsed.username
        or parsed.password
        or port not in {None, 80, 443}
    ):
        raise ApiError("Seuls les liens YouTube sont acceptés.")
    return value.strip()


def _thumbnail_url(value):
    if not isinstance(value, str):
        return None
    parsed = urlparse(value)
    try:
        port = parsed.port
    except ValueError:
        return None
    if (
        parsed.scheme == "https"
        and parsed.hostname in {"i.ytimg.com", "img.youtube.com"}
        and port in {None, 443}
    ):
        return value
    return None


def _youtube_video_id(value):
    if not isinstance(value, str):
        return None
    parsed = urlparse(value)
    host = (parsed.hostname or "").lower()
    if host == "youtu.be":
        video_id = parsed.path.strip("/").split("/", 1)[0]
    elif host in YOUTUBE_HOSTS:
        if parsed.path == "/watch":
            video_id = parse_qs(parsed.query).get("v", [""])[0]
        else:
            parts = parsed.path.strip("/").split("/")
            video_id = parts[1] if len(parts) == 2 and parts[0] in {"embed", "shorts", "live"} else ""
    else:
        return None
    return video_id if re.fullmatch(r"[A-Za-z0-9_-]{6,20}", video_id) else None


def _thumbnail_path(value):
    video_id = _youtube_video_id(value)
    return f"/api/thumbnail/{video_id}" if video_id else None


def _duration(value):
    try:
        return max(0, min(int(value or 0), 86400))
    except (TypeError, ValueError, OverflowError):
        return 0


def _search_youtube(query, binary):
    query = query.strip() if isinstance(query, str) else ""
    if not query or len(query) > 200:
        raise ApiError("Saisissez une recherche de 1 à 200 caractères.")
    try:
        result = subprocess.run(
            [
                binary,
                "--no-warnings",
                "--flat-playlist",
                "--dump-single-json",
                "--playlist-end",
                "10",
                f"ytsearch10:{query}",
            ],
            check=True,
            capture_output=True,
            text=True,
            timeout=30,
        )
    except FileNotFoundError as exc:
        raise ApiError("yt-dlp n'est pas installé sur cette enceinte.", 503) from exc
    except subprocess.TimeoutExpired as exc:
        raise ApiError("La recherche YouTube a dépassé le délai autorisé.", 504) from exc
    except subprocess.CalledProcessError as exc:
        message = (exc.stderr or "").strip().splitlines()
        raise ApiError(
            message[-1][:240] if message else "La recherche YouTube a échoué.",
            502,
        ) from exc

    try:
        data = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise ApiError("Réponse de recherche YouTube illisible.", 502) from exc
    if not isinstance(data, dict):
        raise ApiError("Réponse de recherche YouTube illisible.", 502)

    results = []
    for entry in data.get("entries") or []:
        if not isinstance(entry, dict):
            continue
        video_id = entry.get("id")
        if not isinstance(video_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{6,20}", video_id):
            continue
        results.append(
            {
                "url": f"https://www.youtube.com/watch?v={video_id}",
                "title": str(entry.get("title") or "Vidéo YouTube")[:200],
                "thumbnail": _thumbnail_url(entry.get("thumbnail"))
                or f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
                "duration": _duration(entry.get("duration")),
            }
        )
    return results


def _search_youtube_cached(query, binary):
    query = query.strip() if isinstance(query, str) else ""
    if not query or len(query) > 200:
        raise ApiError("Saisissez une recherche de 1 à 200 caractères.")
    cache_key = (binary, query)
    now = time.monotonic()
    with _SEARCH_CACHE_LOCK:
        cached = _SEARCH_CACHE.get(cache_key)
        if cached:
            cached_at, results = cached
            if now - cached_at < SEARCH_CACHE_TTL:
                _SEARCH_CACHE.move_to_end(cache_key)
                return [dict(track) for track in results]
            del _SEARCH_CACHE[cache_key]

    results = _search_youtube(query, binary)
    with _SEARCH_CACHE_LOCK:
        _SEARCH_CACHE[cache_key] = (time.monotonic(), results)
        _SEARCH_CACHE.move_to_end(cache_key)
        while len(_SEARCH_CACHE) > SEARCH_CACHE_MAX_ENTRIES:
            _SEARCH_CACHE.popitem(last=False)
    return [dict(track) for track in results]


class VlcController:
    IAC = 255
    DO = 253
    DONT = 254
    WILL = 251
    WONT = 252
    SB = 250
    SE = 240
    PLAYLIST_CONFIRM_TIMEOUT = 2.0
    PLAYLIST_POLL_INTERVAL = 0.1

    def __init__(self, ytdlp_binary=None):
        self.host = os.environ.get("YOUPI_VLC_HOST", "127.0.0.1")
        self.port = int(os.environ.get("YOUPI_VLC_PORT", "5824"))
        self.password = os.environ.get("YOUPI_VLC_PASSWORD", "")
        self.ytdlp_binary = ytdlp_binary or YTDLP_BINARY
        self.timeout = 3
        self.command_lock = threading.RLock()

    @classmethod
    def _read_until_any(cls, sock, markers, timeout):
        sock.settimeout(timeout)
        raw = bytearray()
        received = bytearray()
        while not any(marker in received for marker in markers):
            chunk = sock.recv(4096)
            if not chunk:
                break
            raw.extend(chunk)
            while raw:
                if raw[0] != cls.IAC:
                    received.append(raw.pop(0))
                elif len(raw) < 2:
                    break
                elif raw[1] in {cls.DO, cls.DONT, cls.WILL, cls.WONT}:
                    if len(raw) < 3:
                        break
                    negotiation, option = raw[1], raw[2]
                    if negotiation == cls.DO:
                        sock.sendall(bytes((cls.IAC, cls.WONT, option)))
                    elif negotiation == cls.WILL:
                        sock.sendall(bytes((cls.IAC, cls.DONT, option)))
                    del raw[:3]
                elif raw[1] == cls.SB:
                    end = raw.find(bytes((cls.IAC, cls.SE)), 2)
                    if end < 0:
                        break
                    del raw[: end + 2]
                else:
                    if raw[1] == cls.IAC:
                        received.append(cls.IAC)
                    del raw[:2]
            if len(received) > 32768:
                break
        return bytes(received)

    @classmethod
    def _read_until(cls, sock, marker, timeout):
        return cls._read_until_any(sock, (marker,), timeout)

    def command(self, command):
        with self.command_lock:
            try:
                return self._command(command)
            except OSError as exc:
                raise RuntimeError("Le lecteur VLC est indisponible.") from exc

    def _command(self, command):
        if not self.password:
            raise RuntimeError("Le mot de passe Telnet de VLC est absent de la configuration du service.")
        with socket.create_connection((self.host, self.port), timeout=self.timeout) as sock:
            try:
                prompt = self._read_until_any(sock, (b"Password:", b"> "), self.timeout)
            except socket.timeout as exc:
                raise RuntimeError("VLC n'a pas présenté l'invite Telnet à temps.") from exc
            if b"Password:" not in prompt:
                raise RuntimeError("VLC n'a pas demandé son mot de passe Telnet.")
            sock.sendall(self.password.encode("utf-8") + b"\n")
            try:
                authenticated = self._read_until_any(
                    sock,
                    (b"Wrong password", b"Password:", b"> "),
                    self.timeout,
                )
            except socket.timeout as exc:
                raise RuntimeError(
                    "VLC n'a pas confirmé l'authentification Telnet; vérifiez la synchronisation "
                    "de sa configuration avec le service YouPi."
                ) from exc
            if b"Wrong password" in authenticated or b"Password:" in authenticated:
                raise RuntimeError(
                    "VLC a rejeté le mot de passe Telnet; relancez l'installation pour synchroniser "
                    "la configuration des services."
                )
            if b"> " not in authenticated:
                raise RuntimeError("VLC a présenté une réponse d'authentification inattendue.")
            sock.sendall(command.encode("utf-8") + b"\n")
            try:
                response = self._read_until(sock, b"> ", self.timeout)
            except socket.timeout as exc:
                raise RuntimeError("VLC n'a pas répondu à la commande Telnet.") from exc
            if b"> " not in response:
                raise RuntimeError("VLC a fermé Telnet sans confirmer la commande.")
            return response.decode("utf-8", errors="replace")

    def _wait_for_playlist_entry(self):
        deadline = time.monotonic() + self.PLAYLIST_CONFIRM_TIMEOUT
        while True:
            playlist = self.command("playlist")
            if re.search(r"^\|\s*\*?\d+\s+-\s+", playlist, re.MULTILINE):
                return playlist
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            time.sleep(min(self.PLAYLIST_POLL_INTERVAL, remaining))

    def play(self, url):
        with self.command_lock:
            self._play(url)

    def _play(self, url):
        try:
            result = subprocess.run(
                [
                    self.ytdlp_binary,
                    "--no-warnings",
                    "--no-playlist",
                    "--format",
                    "bestaudio/best",
                    "--get-url",
                    url,
                ],
                check=True,
                capture_output=True,
                text=True,
                timeout=45,
            )
        except FileNotFoundError as exc:
            raise RuntimeError("yt-dlp n'est pas installé sur cette enceinte.") from exc
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError("La préparation du flux YouTube a expiré.") from exc
        except subprocess.CalledProcessError as exc:
            message = (exc.stderr or "").strip().splitlines()
            raise RuntimeError(message[-1][:240] if message else "Impossible de lire ce titre.") from exc
        stream_url = next((line.strip() for line in result.stdout.splitlines() if line.strip()), None)
        if (
            not stream_url
            or urlparse(stream_url).scheme not in {"http", "https"}
            or any(character.isspace() or ord(character) < 33 for character in stream_url)
            or '"' in stream_url
        ):
            raise RuntimeError("yt-dlp n'a pas fourni de flux audio lisible.")
        self.command("stop")
        self.command("clear")
        # VLC's Lua Telnet `add` handler treats quotes as part of the URI.
        add_response = self.command(f"add {stream_url}")
        if re.search(r"(?m)^Error in `add(?:\s|`)", add_response):
            logging.getLogger(__name__).warning("VLC Telnet explicitly rejected a stream add command")
            raise RuntimeError("VLC a explicitement refusé l'ajout du flux via Telnet.")
        if self._wait_for_playlist_entry() is None:
            logging.getLogger(__name__).warning(
                "VLC did not confirm a playlist entry after a successful Telnet add response"
            )
            raise RuntimeError(
                "VLC n'a pas confirmé le flux dans sa playlist à temps. "
                "Consultez les erreurs d'ouverture du flux dans le journal VLC."
            )
        self.command("play")

    def pause(self):
        with self.command_lock:
            self.command("pause")

    def stop(self):
        with self.command_lock:
            self.command("stop")

    def set_volume(self, volume):
        with self.command_lock:
            self.command(f"volume {round(volume * 2.56)}")

    def is_playing(self):
        with self.command_lock:
            status = self.command("status").lower()
            return "state playing" in status or "( state playing )" in status


class Speaker:
    def __init__(self, database_path, controller):
        self.database_path = database_path
        self.controller = controller
        self.lock = threading.RLock()

    def state(self):
        with self.lock:
            with closing(_connect(self.database_path)) as db:
                player = db.execute("SELECT * FROM player WHERE singleton = 1").fetchone()
                queue = db.execute("SELECT * FROM queue ORDER BY position, id").fetchall()
            elapsed_seconds = player["elapsed_seconds"]
            if player["status"] == "playing" and player["started_at"] > 0:
                elapsed_seconds += max(0, int(time.time() - player["started_at"]))
            tracks = []
            for row in queue:
                track = dict(row)
                track["thumbnail"] = _thumbnail_path(track["url"])
                tracks.append(track)
            return {
                "queue": tracks,
                "current_id": player["current_id"],
                "status": player["status"],
                "volume": player["volume"],
                "elapsed_seconds": elapsed_seconds,
            }

    def _player(self):
        with closing(_connect(self.database_path)) as db:
            return db.execute("SELECT * FROM player WHERE singleton = 1").fetchone()

    def _track(self, track_id):
        with closing(_connect(self.database_path)) as db:
            return db.execute("SELECT * FROM queue WHERE id = ?", (track_id,)).fetchone()

    def _start(self, track_id):
        track = self._track(track_id)
        if track is None:
            raise ApiError("Ce titre n'est plus dans la file.", 404)
        self.controller.set_volume(self._player()["volume"])
        self.controller.play(track["url"])
        with closing(_connect(self.database_path)) as db:
            db.execute(
                "UPDATE player SET current_id = ?, status = 'playing', started_at = ?, "
                "elapsed_seconds = 0 WHERE singleton = 1",
                (track_id, time.time()),
            )
            db.commit()

    def play(self):
        with self.lock:
            player = self._player()
            if player["status"] == "paused":
                self.controller.pause()
                with closing(_connect(self.database_path)) as db:
                    db.execute(
                        "UPDATE player SET status = 'playing', started_at = ? WHERE singleton = 1",
                        (time.time(),),
                    )
                    db.commit()
                return
            if player["status"] == "playing":
                return
            track_id = player["current_id"]
            if track_id is None:
                with closing(_connect(self.database_path)) as db:
                    row = db.execute("SELECT id FROM queue ORDER BY position, id LIMIT 1").fetchone()
                track_id = row["id"] if row else None
            if track_id is None:
                raise ApiError("La file de lecture est vide.")
            self._start(track_id)

    def pause(self):
        with self.lock:
            player = self._player()
            if player["status"] not in {"playing", "paused"}:
                return
            self.controller.pause()
            with closing(_connect(self.database_path)) as db:
                if player["status"] == "playing":
                    elapsed_seconds = player["elapsed_seconds"] + max(
                        0, int(time.time() - player["started_at"])
                    )
                    db.execute(
                        "UPDATE player SET status = 'paused', started_at = 0, "
                        "elapsed_seconds = ? WHERE singleton = 1",
                        (elapsed_seconds,),
                    )
                else:
                    db.execute(
                        "UPDATE player SET status = 'playing', started_at = ? WHERE singleton = 1",
                        (time.time(),),
                    )
                db.commit()

    def stop(self):
        with self.lock:
            self.controller.stop()
            with closing(_connect(self.database_path)) as db:
                db.execute(
                    "UPDATE player SET status = 'stopped', started_at = 0, elapsed_seconds = 0 "
                    "WHERE singleton = 1"
                )
                db.commit()

    def next(self):
        with self.lock:
            player = self._player()
            with closing(_connect(self.database_path)) as db:
                queue = db.execute("SELECT id FROM queue ORDER BY position, id").fetchall()
            ids = [row["id"] for row in queue]
            if not ids:
                self.stop()
                with closing(_connect(self.database_path)) as db:
                    db.execute("UPDATE player SET current_id = NULL WHERE singleton = 1")
                    db.commit()
                return
            current_index = ids.index(player["current_id"]) if player["current_id"] in ids else -1
            if current_index + 1 >= len(ids):
                self.controller.stop()
                with closing(_connect(self.database_path)) as db:
                    db.execute(
                        "UPDATE player SET current_id = NULL, status = 'stopped', "
                        "started_at = 0, elapsed_seconds = 0 WHERE singleton = 1"
                    )
                    db.commit()
                return
            self._start(ids[current_index + 1])

    def previous(self):
        with self.lock:
            player = self._player()
            with closing(_connect(self.database_path)) as db:
                queue = db.execute("SELECT id FROM queue ORDER BY position, id").fetchall()
            ids = [row["id"] for row in queue]
            if not ids:
                raise ApiError("La file de lecture est vide.")
            current_index = ids.index(player["current_id"]) if player["current_id"] in ids else 0
            self._start(ids[max(0, current_index - 1)])

    def set_volume(self, volume):
        if isinstance(volume, bool) or not isinstance(volume, int) or not 0 <= volume <= 100:
            raise ApiError("Le volume doit être compris entre 0 et 100.")
        with self.lock:
            self.controller.set_volume(volume)
            with closing(_connect(self.database_path)) as db:
                db.execute("UPDATE player SET volume = ? WHERE singleton = 1", (volume,))
                db.commit()

    def remove(self, track_id):
        with self.lock:
            player = self._player()
            track = self._track(track_id)
            if track is None:
                raise ApiError("Ce titre n'est plus dans la file.", 404)
            was_current = player["current_id"] == track_id
            was_playing = player["status"] == "playing"
            if was_current:
                self.controller.stop()
            with closing(_connect(self.database_path)) as db:
                db.execute("DELETE FROM queue WHERE id = ?", (track_id,))
                rows = db.execute("SELECT id FROM queue ORDER BY position, id").fetchall()
                has_remaining_tracks = bool(rows)
                db.executemany(
                    "UPDATE queue SET position = ? WHERE id = ?",
                    [(position, row["id"]) for position, row in enumerate(rows)],
                )
                if was_current:
                    db.execute(
                        "UPDATE player SET current_id = NULL, status = 'stopped', "
                        "started_at = 0, elapsed_seconds = 0 WHERE singleton = 1"
                    )
                db.commit()
            if was_current and was_playing and has_remaining_tracks:
                self.play()

    def clear_queue(self):
        with self.lock:
            with closing(_connect(self.database_path)) as db:
                if db.execute("SELECT 1 FROM queue LIMIT 1").fetchone() is None:
                    return
                self.controller.stop()
                db.execute("DELETE FROM queue")
                db.execute(
                    "UPDATE player SET current_id = NULL, status = 'stopped', started_at = 0, "
                    "elapsed_seconds = 0 WHERE singleton = 1"
                )
                db.commit()

    def move(self, track_id, target):
        with self.lock:
            with closing(_connect(self.database_path)) as db:
                rows = db.execute("SELECT id FROM queue ORDER BY position, id").fetchall()
                ids = [row["id"] for row in rows]
                if track_id not in ids:
                    raise ApiError("Ce titre n'est plus dans la file.", 404)
                if isinstance(target, bool) or not isinstance(target, int) or not 0 <= target < len(ids):
                    raise ApiError("Position de file invalide.")
                ids.remove(track_id)
                ids.insert(target, track_id)
                db.executemany(
                    "UPDATE queue SET position = ? WHERE id = ?",
                    [(position, item_id) for position, item_id in enumerate(ids)],
                )
                db.commit()

    def monitor(self):
        player = self._player()
        if player["status"] != "playing":
            return None
        elapsed = player["elapsed_seconds"] + max(
            0, time.time() - player["started_at"]
        )
        if elapsed < 15:
            return None
        if not self.controller.is_playing():
            track = self._track(player["current_id"])
            ended_as_expected = (
                track is not None
                and track["duration"] > 0
                and elapsed >= track["duration"] - 3
            )
            self.next()
            return None if ended_as_expected else (track["title"] if track else "titre inconnu")
        return None


def _helper_diagnostic(stderr, returncode):
    detail = (stderr or "").casefold()
    if returncode == 0:
        return "le helper n’a pas renvoyé de JSON valide; consulter journalctl -u youpi"
    diagnostics = (
        ("no new privileges", "systemd NoNewPrivileges empêche sudo d’élever ses droits"),
        ("not allowed to execute", "la règle sudoers n’autorise pas ce helper pour le service youpi"),
        ("password is required", "sudo refuse la commande; vérifier la règle NOPASSWD"),
        ("effective uid is not 0", "sudo ne peut pas obtenir les droits root"),
        ("read-only file system", "le bac à sable systemd bloque l’écriture de /etc/youpi"),
        ("owned by uid", "les helpers doivent appartenir à root et être exécutables"),
        ("not a regular file", "le chemin du helper ne désigne pas un fichier exécutable valide"),
        ("permission denied", "permissions insuffisantes; vérifier sudoers et les modes des helpers"),
        ("operation not permitted", "les permissions ou contraintes systemd bloquent l’opération"),
        ("no such file or directory", "helper ou commande manquante; vérifier l’installation et les chemins"),
    )
    for marker, message in diagnostics:
        if marker in detail:
            return message
    return f"échec du helper (code {returncode}); consulter journalctl -u youpi"


def _redact_helper_message(message, payload):
    for key in ("password", "ssid"):
        value = payload.get(key)
        if isinstance(value, str) and value and (key != "ssid" or len(value) >= 4):
            message = message.replace(value, "[masqué]")
    return message


def _privileged_request(helper, payload, label, timeout):
    try:
        result = subprocess.run(
            ["sudo", "-n", helper],
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except FileNotFoundError as exc:
        logging.getLogger(__name__).error("%s helper command not found", label)
        raise ApiError(
            f"sudo ou le helper {label} est introuvable; relancer l’installation.",
            503,
        ) from exc
    except PermissionError as exc:
        logging.getLogger(__name__).error("%s helper could not be executed", label)
        raise ApiError(f"Impossible d’exécuter le helper {label}; vérifier ses permissions.", 503) from exc
    except subprocess.TimeoutExpired as exc:
        logging.getLogger(__name__).error("%s helper timed out", label)
        raise ApiError(f"Le helper {label} a dépassé le délai autorisé.", 504) from exc
    try:
        response = json.loads(result.stdout)
    except (json.JSONDecodeError, TypeError):
        response = None
    if not isinstance(response, dict) or result.returncode or not response.get("ok"):
        if isinstance(response, dict) and response.get("error"):
            message = _redact_helper_message(str(response["error"])[:240], payload)
        else:
            message = _helper_diagnostic(result.stderr, result.returncode)
        logging.getLogger(__name__).error("%s helper failed: %s", label, message)
        raise ApiError(message, 502)
    return response


def _wifi_request(helper, payload):
    return _privileged_request(helper, payload, "Wi-Fi", 70)


def _audio_request(helper, payload):
    return _privileged_request(helper, payload, "audio", 40)


def create_app(config=None, controller=None):
    app = Flask(__name__)
    app.config.from_mapping(
        DATABASE_PATH=DATABASE_PATH,
        YTDLP_BINARY=YTDLP_BINARY,
        WIFI_HELPER=WIFI_HELPER,
        AUDIO_HELPER=ADMIN_AUDIO_HELPER,
        ADMIN_PASSWORD_HASH=ADMIN_PASSWORD_HASH,
        ADMIN_PASSWORD_HASH_PATH=None,
        ADMIN_AUTH_EPOCH=secrets.token_urlsafe(32),
        SECRET_KEY=ADMIN_SECRET_KEY,
        START_MONITOR=os.environ.get("YOUPI_START_MONITOR") == "1",
        WIFI_REQUEST=_wifi_request,
        AUDIO_REQUEST=_audio_request,
        SEARCH_PROVIDER=None,
    )
    if config:
        app.config.update(config)
    if not app.config["ADMIN_PASSWORD_HASH_PATH"]:
        app.config["ADMIN_PASSWORD_HASH_PATH"] = str(
            Path(app.config["DATABASE_PATH"]).resolve().parent / "admin-password.hash"
        )
    try:
        stored_admin_password_hash = Path(
            app.config["ADMIN_PASSWORD_HASH_PATH"]
        ).read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        pass
    else:
        if not stored_admin_password_hash:
            raise RuntimeError("Le fichier de mot de passe administrateur est vide.")
        app.config["ADMIN_PASSWORD_HASH"] = stored_admin_password_hash
    app.secret_key = app.config["SECRET_KEY"]
    app.config.update(
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
    )
    _initialize_database(app.config["DATABASE_PATH"])
    speaker = Speaker(
        app.config["DATABASE_PATH"],
        controller or VlcController(app.config["YTDLP_BINARY"]),
    )
    app.extensions["youpi_speaker"] = speaker

    @app.errorhandler(ApiError)
    def handle_api_error(error):
        return jsonify({"error": error.message}), error.status

    @app.errorhandler(RuntimeError)
    def handle_playback_error(error):
        return jsonify({"error": str(error)}), 502

    @app.before_request
    def protect_admin_posts():
        if request.method != "POST" or not (
            request.path.startswith("/api/admin/")
            or request.endpoint in {"admin_login", "admin_logout"}
        ):
            return None
        if not app.secret_key:
            raise ApiError("L’accès administrateur n’est pas configuré.", 503)
        if request.path.startswith("/api/admin/") and not session.get("admin_authenticated"):
            raise ApiError("Authentification administrateur requise.", 401)
        expected = session.get("csrf_token", "")
        supplied = (
            request.headers.get("X-CSRF-Token", "")
            if request.path.startswith("/api/admin/")
            else request.form.get("csrf_token", "")
        )
        if not expected or not hmac.compare_digest(expected, supplied):
            raise ApiError("La session a expiré. Rechargez la page puis réessayez.", 400)
        return None

    def admin_page_required(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if not app.secret_key or not app.config["ADMIN_PASSWORD_HASH"]:
                raise ApiError("L’accès administrateur n’est pas configuré.", 503)
            if (
                not session.get("admin_authenticated")
                or session.get("admin_auth_epoch") != app.config["ADMIN_AUTH_EPOCH"]
            ):
                return redirect(url_for("admin_login"))
            return view(*args, **kwargs)

        return wrapped

    def admin_api_required(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if not app.secret_key or not app.config["ADMIN_PASSWORD_HASH"]:
                raise ApiError("L’accès administrateur n’est pas configuré.", 503)
            if (
                not session.get("admin_authenticated")
                or session.get("admin_auth_epoch") != app.config["ADMIN_AUTH_EPOCH"]
            ):
                raise ApiError("Authentification administrateur requise.", 401)
            return view(*args, **kwargs)

        return wrapped

    @app.route("/")
    def index():
        return render_template("index.html")

    @app.route("/admin/login", methods=["GET", "POST"])
    def admin_login():
        if not app.secret_key or not app.config["ADMIN_PASSWORD_HASH"]:
            return "Accès administrateur non configuré.", 503
        if (
            session.get("admin_authenticated")
            and session.get("admin_auth_epoch") == app.config["ADMIN_AUTH_EPOCH"]
            and request.method == "GET"
        ):
            return redirect(url_for("settings"))
        if request.method == "POST":
            password = request.form.get("password", "")
            if not check_password_hash(app.config["ADMIN_PASSWORD_HASH"], password):
                return render_template(
                    "admin_login.html",
                    csrf_token=session.get("csrf_token", ""),
                    error="Mot de passe incorrect.",
                ), 401
            session.clear()
            session["admin_authenticated"] = True
            session["admin_auth_epoch"] = app.config["ADMIN_AUTH_EPOCH"]
            session["csrf_token"] = secrets.token_urlsafe(32)
            return redirect(url_for("settings"))
        session.setdefault("csrf_token", secrets.token_urlsafe(32))
        return render_template("admin_login.html", csrf_token=session["csrf_token"], error="")

    @app.route("/admin/logout", methods=["POST"])
    def admin_logout():
        session.clear()
        return redirect(url_for("index"))

    @app.route("/settings")
    @admin_page_required
    def settings():
        return render_template("settings.html", csrf_token=session["csrf_token"])

    @app.route("/api/admin/password", methods=["POST"])
    @admin_api_required
    def change_admin_password():
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            raise ApiError("Requête de changement de mot de passe invalide.")
        current_password = data.get("current_password")
        new_password = data.get("new_password")
        confirmation = data.get("confirmation")
        if (
            not isinstance(current_password, str)
            or not current_password
            or len(current_password) > ADMIN_PASSWORD_MAX_LENGTH
            or any(unicodedata.category(character) == "Cc" for character in current_password)
        ):
            raise ApiError("Saisissez le mot de passe actuel.")
        if not check_password_hash(app.config["ADMIN_PASSWORD_HASH"], current_password):
            raise ApiError("Le mot de passe actuel est incorrect.")
        if not isinstance(new_password, str) or not isinstance(confirmation, str):
            raise ApiError("Saisissez et confirmez le nouveau mot de passe.")
        if not _secrets_match(new_password, confirmation):
            raise ApiError("La confirmation ne correspond pas au nouveau mot de passe.")
        if (
            not ADMIN_PASSWORD_MIN_LENGTH <= len(new_password) <= ADMIN_PASSWORD_MAX_LENGTH
            or not new_password.strip()
            or any(unicodedata.category(character) == "Cc" for character in new_password)
        ):
            raise ApiError(
                f"Le nouveau mot de passe doit contenir de {ADMIN_PASSWORD_MIN_LENGTH} "
                f"à {ADMIN_PASSWORD_MAX_LENGTH} caractères, sans caractère de contrôle."
            )
        if _secrets_match(current_password, new_password):
            raise ApiError("Le nouveau mot de passe doit être différent de l’actuel.")

        password_hash = generate_password_hash(
            new_password,
            method="pbkdf2:sha256:600000",
        )
        _write_admin_password_hash(
            app.config["ADMIN_PASSWORD_HASH_PATH"],
            password_hash,
        )
        app.config["ADMIN_PASSWORD_HASH"] = password_hash
        app.config["ADMIN_AUTH_EPOCH"] = secrets.token_urlsafe(32)
        session.clear()
        return jsonify({"ok": True})

    @app.route("/api/thumbnail/<video_id>")
    def youtube_thumbnail(video_id):
        if not re.fullmatch(r"[A-Za-z0-9_-]{6,20}", video_id):
            raise ApiError("Miniature YouTube invalide.", 404)
        image_request = Request(
            f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
            headers={"User-Agent": "YouPi/1.0"},
        )
        try:
            with urlopen(image_request, timeout=5) as response:
                content_type = response.headers.get_content_type()
                image = response.read(4 * 1024 * 1024 + 1)
        except (HTTPError, URLError, TimeoutError) as exc:
            raise ApiError("La miniature YouTube est momentanément indisponible.", 502) from exc
        if content_type != "image/jpeg" or len(image) > 4 * 1024 * 1024:
            raise ApiError("Réponse de miniature YouTube invalide.", 502)
        return Response(
            image,
            mimetype=content_type,
            headers={"Cache-Control": "public, max-age=86400"},
        )

    @app.route("/api/state")
    def get_state():
        return jsonify(speaker.state())

    @app.route("/api/search", methods=["POST"])
    def search():
        data = request.get_json(silent=True) or {}
        provider = app.config["SEARCH_PROVIDER"]
        results = (
            provider(data.get("query"))
            if provider
            else _search_youtube_cached(data.get("query"), app.config["YTDLP_BINARY"])
        )
        for track in results:
            track["thumbnail"] = _thumbnail_path(track.get("url"))
        return jsonify({"results": results})

    @app.route("/api/queue", methods=["POST"])
    def add_to_queue():
        data = request.get_json(silent=True) or {}
        url = _youtube_url(data.get("url"))
        title = data.get("title")
        if not isinstance(title, str) or not title.strip():
            raise ApiError("Le titre est obligatoire.")
        thumbnail = _thumbnail_url(data.get("thumbnail"))
        duration = data.get("duration", 0)
        if isinstance(duration, bool) or not isinstance(duration, int) or not 0 <= duration <= 86400:
            duration = 0
        with closing(_connect(app.config["DATABASE_PATH"])) as db:
            position = db.execute("SELECT COALESCE(MAX(position), -1) + 1 FROM queue").fetchone()[0]
            cursor = db.execute(
                "INSERT INTO queue (url, title, thumbnail, duration, position) VALUES (?, ?, ?, ?, ?)",
                (url, title.strip()[:200], thumbnail, duration, position),
            )
            db.commit()
            track_id = cursor.lastrowid
        return jsonify({"id": track_id}), 201

    @app.route("/api/queue/clear", methods=["POST"])
    def clear_queue():
        speaker.clear_queue()
        return jsonify({"ok": True})

    @app.route("/api/queue/<int:track_id>", methods=["DELETE"])
    def remove_from_queue(track_id):
        speaker.remove(track_id)
        return jsonify({"ok": True})

    @app.route("/api/queue/<int:track_id>/move", methods=["POST"])
    def move_in_queue(track_id):
        data = request.get_json(silent=True) or {}
        speaker.move(track_id, data.get("position"))
        return jsonify({"ok": True})

    @app.route("/api/player/<action>", methods=["POST"])
    def player_action(action):
        actions = {
            "play": speaker.play,
            "pause": speaker.pause,
            "stop": speaker.stop,
            "next": speaker.next,
            "previous": speaker.previous,
        }
        if action not in actions:
            raise ApiError("Commande de lecture inconnue.", 404)
        actions[action]()
        return jsonify({"ok": True})

    @app.route("/api/volume", methods=["POST"])
    def set_volume():
        data = request.get_json(silent=True) or {}
        speaker.set_volume(data.get("volume"))
        return jsonify({"ok": True})

    @app.route("/api/admin/wifi/networks")
    @admin_api_required
    def wifi_networks():
        result = app.config["WIFI_REQUEST"](app.config["WIFI_HELPER"], {"action": "scan"})
        return jsonify({"networks": result.get("networks", [])})

    @app.route("/api/admin/wifi/connect", methods=["POST"])
    @admin_api_required
    def wifi_connect():
        data = request.get_json(silent=True) or {}
        ssid = data.get("ssid")
        password = data.get("password", "")
        if not isinstance(ssid, str) or not ssid.strip():
            raise ApiError("Nom de réseau Wi-Fi invalide.")
        try:
            ssid_length = len(ssid.encode("utf-8"))
        except UnicodeEncodeError as exc:
            raise ApiError("Nom de réseau Wi-Fi invalide.") from exc
        if ssid_length > 32:
            raise ApiError("Nom de réseau Wi-Fi invalide.")
        if not isinstance(password, str) or len(password) > 64 or any(ord(char) < 32 for char in password):
            raise ApiError("Mot de passe Wi-Fi invalide.")
        if password and not (
            8 <= len(password) <= 63
            or (len(password) == 64 and re.fullmatch(r"[a-fA-F0-9]{64}", password))
        ):
            raise ApiError("Le mot de passe Wi-Fi doit contenir au moins 8 caractères.")
        result = app.config["WIFI_REQUEST"](
            app.config["WIFI_HELPER"],
            {"action": "connect", "ssid": ssid.strip(), "password": password},
        )
        return jsonify({"ok": True, "message": result.get("message", "Réseau Wi-Fi configuré.")})

    @app.route("/api/admin/audio/outputs")
    @admin_api_required
    def audio_outputs():
        return jsonify(
            app.config["AUDIO_REQUEST"](app.config["AUDIO_HELPER"], {"action": "list"})
        )

    @app.route("/api/admin/audio/output", methods=["POST"])
    @admin_api_required
    def set_audio_output():
        data = request.get_json(silent=True) or {}
        device = data.get("device")
        if not isinstance(device, str) or len(device) > 32:
            raise ApiError("Sortie audio invalide.")
        result = app.config["AUDIO_REQUEST"](
            app.config["AUDIO_HELPER"],
            {"action": "set", "device": device},
        )
        return jsonify(result)

    if app.config["START_MONITOR"]:
        def watch_playback():
            while True:
                time.sleep(3)
                try:
                    stopped_track = speaker.monitor()
                    if stopped_track:
                        app.logger.warning(
                            "VLC stopped before reporting playback complete for %r; "
                            "check the VLC input and audio-output logs",
                            stopped_track,
                        )
                except Exception:
                    app.logger.exception("Échec du suivi de lecture VLC")

        threading.Thread(target=watch_playback, daemon=True, name="youpi-playback-monitor").start()
    return app


app = create_app()


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("YOUPI_PORT", "80")), debug=False, threaded=True)
