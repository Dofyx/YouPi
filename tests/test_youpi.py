import json
import re
import socket
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
import sqlite3
import time
from contextlib import closing
from unittest.mock import Mock, patch
from werkzeug.security import check_password_hash, generate_password_hash

from webflask.youpi import (
    ApiError,
    VlcController,
    _SEARCH_CACHE,
    _SEARCH_CACHE_LOCK,
    SEARCH_CACHE_MAX_ENTRIES,
    _search_youtube_cached,
    _connect,
    _initialize_database,
    _audio_request,
    _search_youtube,
    _wifi_request,
    create_app,
)


class FakeController:
    def __init__(self):
        self.commands = []
        self.playing = False

    def play(self, url):
        self.commands.append(("play", url))
        self.playing = True

    def pause(self):
        self.commands.append(("pause",))
        self.playing = not self.playing

    def stop(self):
        self.commands.append(("stop",))
        self.playing = False

    def set_volume(self, volume):
        self.commands.append(("volume", volume))

    def is_playing(self):
        return self.playing


class YouPiApiTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.controller = FakeController()
        self.wifi_calls = []
        self.audio_calls = []
        self.app = create_app(
            {
                "TESTING": True,
                "SECRET_KEY": "test-only-session-key",
                "ADMIN_PASSWORD_HASH": generate_password_hash("test-admin-password"),
                "DATABASE_PATH": str(Path(self.directory.name) / "youpi.sqlite3"),
                "SEARCH_PROVIDER": lambda query: [
                    {
                        "url": "https://www.youtube.com/watch?v=AbCdEf12345",
                        "title": f"Result for {query}",
                        "thumbnail": "https://i.ytimg.com/vi/AbCdEf12345/hqdefault.jpg",
                        "duration": 125,
                    }
                ],
                "WIFI_REQUEST": lambda helper, payload: self.wifi_calls.append(payload)
                or {"networks": [], "message": "Connexion Wi-Fi enregistrée."},
                "AUDIO_REQUEST": lambda helper, payload: self.audio_calls.append(payload)
                or {
                    "ok": True,
                    "outputs": [{"id": "plughw:0,0", "kind": "Jack", "label": "Jack — Pi"}],
                    "selected": "plughw:0,0",
                    "selected_available": True,
                },
            },
            controller=self.controller,
        )
        self.client = self.app.test_client()

    def tearDown(self):
        self.directory.cleanup()

    def add_track(self, title, video_id):
        response = self.client.post(
            "/api/queue",
            json={
                "url": f"https://www.youtube.com/watch?v={video_id}",
                "title": title,
                "duration": 60,
            },
        )
        self.assertEqual(response.status_code, 201)
        return response.json["id"]

    @patch("webflask.youpi.subprocess.run")
    @patch("webflask.youpi.time.monotonic", side_effect=[100, 101, 102, 122, 123])
    def test_youtube_search_cache_is_bounded_by_ttl_and_returns_copies(self, monotonic, run):
        with _SEARCH_CACHE_LOCK:
            _SEARCH_CACHE.clear()
        run.return_value.stdout = json.dumps(
            {
                "entries": [
                    {
                        "id": "AbCdEf12345",
                        "title": "Local cached result",
                        "duration": 180,
                    }
                ]
            }
        )
        try:
            first = _search_youtube_cached("  jazz piano  ", "yt-dlp")
            first[0]["title"] = "mutated caller copy"
            second = _search_youtube_cached("jazz piano", "yt-dlp")

            self.assertEqual(run.call_count, 1)
            self.assertEqual(second[0]["title"], "Local cached result")
            self.assertEqual(second[0]["thumbnail"], "https://i.ytimg.com/vi/AbCdEf12345/hqdefault.jpg")

            third = _search_youtube_cached("jazz piano", "yt-dlp")
            self.assertEqual(run.call_count, 2)
            self.assertEqual(third[0]["title"], "Local cached result")
        finally:
            with _SEARCH_CACHE_LOCK:
                _SEARCH_CACHE.clear()

    @patch("webflask.youpi.subprocess.run")
    @patch("webflask.youpi.time.monotonic", return_value=100)
    def test_youtube_search_cache_evicts_old_queries(self, monotonic, run):
        with _SEARCH_CACHE_LOCK:
            _SEARCH_CACHE.clear()
        run.return_value.stdout = json.dumps({"entries": []})
        try:
            for index in range(SEARCH_CACHE_MAX_ENTRIES + 1):
                _search_youtube_cached(f"query {index}", "yt-dlp")
            with _SEARCH_CACHE_LOCK:
                self.assertEqual(len(_SEARCH_CACHE), SEARCH_CACHE_MAX_ENTRIES)
                self.assertNotIn(("yt-dlp", "query 0"), _SEARCH_CACHE)
                self.assertIn(("yt-dlp", f"query {SEARCH_CACHE_MAX_ENTRIES}"), _SEARCH_CACHE)
        finally:
            with _SEARCH_CACHE_LOCK:
                _SEARCH_CACHE.clear()

    def test_queue_state_ordering_uses_position_index(self):
        with closing(_connect(self.app.config["DATABASE_PATH"])) as db:
            plan = " ".join(
                row["detail"]
                for row in db.execute(
                    "EXPLAIN QUERY PLAN SELECT * FROM queue ORDER BY position, id"
                )
            )

        self.assertIn("USING INDEX queue_position_id_idx", plan)
        self.assertNotIn("TEMP B-TREE", plan)

    def login_admin(self):
        page = self.client.get("/admin/login")
        token = re.search(rb'name="csrf_token" value="([^"]+)"', page.data).group(1).decode()
        return self.client.post(
            "/admin/login",
            data={"csrf_token": token, "password": "test-admin-password"},
            follow_redirects=False,
        )

    @patch("webflask.youpi.subprocess.run")
    def test_youtube_search_parses_ytdlp_metadata_without_shell(self, run):
        run.return_value.stdout = json.dumps(
            {
                "entries": [
                    {
                        "id": "AbCdEf12345",
                        "title": "Jazz live",
                        "duration": 120,
                    }
                ]
            }
        )
        results = _search_youtube("jazz live", "yt-dlp")
        self.assertEqual(results[0]["url"], "https://www.youtube.com/watch?v=AbCdEf12345")
        self.assertEqual(results[0]["duration"], 120)
        self.assertEqual(
            results[0]["thumbnail"],
            "https://i.ytimg.com/vi/AbCdEf12345/hqdefault.jpg",
        )
        self.assertEqual(run.call_args.args[0][0:2], ["yt-dlp", "--no-warnings"])
        self.assertEqual(run.call_args.kwargs["check"], True)

    @patch("webflask.youpi.subprocess.run")
    def test_vlc_adds_long_stream_url_without_quotes_and_checks_playlist(self, run):
        stream_url = "https://audio.example.invalid/stream?" + "token=" + ("x" * 1400)
        run.return_value.stdout = stream_url + "\n"
        controller = VlcController(ytdlp_binary="yt-dlp")
        commands = []

        def fake_command(command):
            commands.append(command)
            if command == "playlist":
                return "|*1 - YouTube stream\r\n"
            return ""

        controller.command = fake_command
        controller.set_volume(60)
        controller.play("https://www.youtube.com/watch?v=AbCdEf12345")

        self.assertEqual(len(commands), 6)
        self.assertEqual(commands[:3], ["volume 154", "stop", "clear"])
        self.assertIn(f"add {stream_url}", commands)
        self.assertNotIn(f'add "{stream_url}"', commands)
        self.assertEqual(commands[-2:], ["playlist", "play"])

    @patch("webflask.youpi.subprocess.run")
    def test_vlc_waits_for_a_delayed_playlist_entry(self, run):
        stream_url = "https://audio.example.invalid/stream?token=long-signed-url"
        run.return_value.stdout = stream_url + "\n"
        controller = VlcController(ytdlp_binary="yt-dlp")
        controller.PLAYLIST_CONFIRM_TIMEOUT = 0.5
        controller.PLAYLIST_POLL_INTERVAL = 0.001
        commands = []
        playlist_responses = iter(
            [
                "+----[ Playlist - playlist ]\r\n+----[ End of playlist ]\r\n",
                "+----[ Playlist - playlist ]\r\n+----[ End of playlist ]\r\n",
                "+----[ Playlist - playlist ]\r\n|*42 - YouTube stream\r\n+----[ End of playlist ]\r\n",
            ]
        )

        def fake_command(command):
            commands.append(command)
            if command == "playlist":
                return next(playlist_responses)
            return ""

        controller.command = fake_command
        controller.play("https://www.youtube.com/watch?v=AbCdEf12345")

        self.assertEqual(commands.count("playlist"), 3)
        self.assertEqual(commands[-1], "play")

    @patch("webflask.youpi.subprocess.run")
    def test_vlc_rejects_telnet_add_without_exposing_signed_url(self, run):
        stream_url = "https://audio.example.invalid/stream?token=must-not-leak"
        run.return_value.stdout = stream_url + "\n"
        controller = VlcController(ytdlp_binary="yt-dlp")
        commands = []

        def fake_command(command):
            commands.append(command)
            if command.startswith("add "):
                return f"Error in `add {stream_url}' invalid URI\r\n>"
            return ""

        controller.command = fake_command
        with self.assertLogs("webflask.youpi", level="WARNING") as logs:
            with self.assertRaisesRegex(RuntimeError, "explicitement refusé") as error:
                controller.play("https://www.youtube.com/watch?v=AbCdEf12345")

        self.assertNotIn(stream_url, str(error.exception))
        self.assertNotIn("must-not-leak", "\n".join(logs.output))
        self.assertNotIn("playlist", commands)
        self.assertNotIn("play", commands)

    @patch("webflask.youpi.subprocess.run")
    def test_vlc_does_not_start_playback_when_playlist_add_was_rejected(self, run):
        stream_url = "https://audio.example.invalid/stream?token=long-signed-url"
        run.return_value.stdout = stream_url + "\n"
        controller = VlcController(ytdlp_binary="yt-dlp")
        controller.PLAYLIST_CONFIRM_TIMEOUT = 0.005
        controller.PLAYLIST_POLL_INTERVAL = 0.001
        commands = []

        def fake_command(command):
            commands.append(command)
            if command == "playlist":
                return "+----[ Playlist ]\r\n+----[ End of playlist ]\r\n"
            return ""

        controller.command = fake_command
        with self.assertRaisesRegex(RuntimeError, "VLC n'a pas confirmé le flux") as error:
            controller.play("https://www.youtube.com/watch?v=AbCdEf12345")
        self.assertNotIn("play", commands)
        self.assertNotIn(stream_url, str(error.exception))

    @patch("webflask.youpi.socket.create_connection")
    def test_vlc_telnet_waits_for_delayed_authentication_and_command_reply(self, connect):
        client_socket, server_socket = socket.socketpair()
        connect.return_value = client_socket
        server_errors = []
        password = "test-vlc-password"

        def read_line(sock):
            line = bytearray()
            while not line.endswith(b"\n"):
                chunk = sock.recv(256)
                if not chunk:
                    break
                line.extend(chunk)
            return bytes(line)

        def fake_vlc():
            try:
                server_socket.sendall(b"Password: ")
                self.assertEqual(read_line(server_socket), password.encode() + b"\n")
                time.sleep(0.35)
                server_socket.sendall(b"Welcome, Master\r\n> ")
                self.assertEqual(read_line(server_socket), b"playlist\n")
                time.sleep(0.35)
                server_socket.sendall(b"|*42 - YouTube stream\r\n> ")
            except Exception as error:
                server_errors.append(error)
            finally:
                server_socket.close()

        thread = threading.Thread(target=fake_vlc)
        thread.start()
        controller = VlcController()
        controller.password = password
        try:
            response = controller.command("playlist")
        finally:
            thread.join(timeout=2)
            client_socket.close()

        self.assertFalse(thread.is_alive())
        self.assertEqual(server_errors, [])
        self.assertIn("|*42 - YouTube stream", response)

    @patch("webflask.youpi.socket.create_connection")
    def test_vlc_telnet_rejection_and_unexpected_prompt_do_not_expose_secret(self, connect):
        password = "private-vlc-secret"

        def read_line(sock):
            line = bytearray()
            while not line.endswith(b"\n"):
                chunk = sock.recv(256)
                if not chunk:
                    break
                line.extend(chunk)
            return bytes(line)

        client_socket, server_socket = socket.socketpair()
        connect.return_value = client_socket
        server_errors = []

        def reject_password():
            try:
                server_socket.sendall(b"Password: ")
                server_errors.append(read_line(server_socket))
                server_socket.sendall(b"\r\nWrong password\r\nPassword: ")
            except Exception as error:
                server_errors.append(error)
            finally:
                server_socket.close()

        thread = threading.Thread(target=reject_password)
        thread.start()
        controller = VlcController()
        controller.password = password
        try:
            with self.assertRaisesRegex(RuntimeError, "VLC a rejeté le mot de passe Telnet") as error:
                controller.command("stop")
        finally:
            thread.join(timeout=2)
            client_socket.close()

        self.assertFalse(thread.is_alive())
        self.assertEqual(server_errors, [password.encode() + b"\n"])
        self.assertNotIn(password, str(error.exception))

        client_socket, server_socket = socket.socketpair()
        connect.return_value = client_socket
        server_socket.sendall(b"Username: ")
        server_socket.close()
        try:
            with self.assertRaisesRegex(RuntimeError, "n'a pas demandé son mot de passe") as error:
                controller.command("stop")
        finally:
            client_socket.close()
        self.assertNotIn(password, str(error.exception))
        self.assertNotIn("Username:", str(error.exception))

    @patch("webflask.youpi.subprocess.run")
    def test_vlc_serializes_a_play_sequence_against_a_concurrent_stop(self, run):
        run.return_value.stdout = "https://audio.example.invalid/stream\n"
        controller = VlcController(ytdlp_binary="yt-dlp")
        commands = []
        add_started = threading.Event()
        release_add = threading.Event()
        stop_started = threading.Event()
        errors = []

        def fake_command(command):
            commands.append(command)
            if command.startswith("add "):
                add_started.set()
                if not release_add.wait(timeout=2):
                    raise AssertionError("timed out waiting to release VLC add")
            if command == "playlist":
                return "|*1 - YouTube stream\r\n"
            return ""

        controller.command = fake_command

        def play():
            try:
                controller.play("https://www.youtube.com/watch?v=AbCdEf12345")
            except Exception as error:
                errors.append(error)

        def stop():
            stop_started.set()
            try:
                controller.stop()
            except Exception as error:
                errors.append(error)

        play_thread = threading.Thread(target=play)
        play_thread.start()
        self.assertTrue(add_started.wait(timeout=1))
        stop_thread = threading.Thread(target=stop)
        stop_thread.start()
        self.assertTrue(stop_started.wait(timeout=1))
        self.assertEqual(commands.count("stop"), 1)

        release_add.set()
        play_thread.join(timeout=2)
        stop_thread.join(timeout=2)

        self.assertFalse(play_thread.is_alive())
        self.assertFalse(stop_thread.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(commands[-1], "stop")

    def test_vlc_service_does_not_expose_telnet_password_in_command_line(self):
        root = Path(__file__).parents[1]
        service = (root / "Scripts" / "youpi-player.service").read_text()
        exec_start = next(line for line in service.splitlines() if line.startswith("ExecStart="))
        self.assertNotIn("password", exec_start.lower())
        self.assertNotIn("EnvironmentFile=/etc/youpi/player.env", service)
        self.assertIn("HOME=/var/lib/youpi", service)
        self.assertIn("XDG_CONFIG_HOME=/var/lib/youpi/.config", service)
        self.assertIn("EnvironmentFile=/etc/youpi/audio.env", service)
        self.assertIn("--alsa-audio-device=${YOUPI_ALSA_DEVICE}", service)
        web_service = (root / "Scripts" / "youpi.service").read_text()
        self.assertIn("Wants=youpi-player.service", web_service)
        self.assertNotIn("Requires=youpi-player.service", web_service)
        self.assertIn("AmbientCapabilities=CAP_NET_BIND_SERVICE", web_service)
        self.assertNotIn("NoNewPrivileges=true", web_service)
        self.assertNotIn("CapabilityBoundingSet=", web_service)
        self.assertIn("ReadWritePaths=/var/lib/youpi", web_service)
        self.assertNotIn("ReadWritePaths=/var/lib/youpi /etc/youpi", web_service)
        self.assertIn("EnvironmentFile=/etc/youpi/player.env", web_service)
        installer = (root / "Scripts" / "install.sh").read_text()
        self.assertIn("YOUPI_ADMIN_PASSWORD_HASH", installer)
        self.assertIn("chmod 600 /etc/youpi/admin.env", installer)
        self.assertIn("rm -f /var/lib/youpi/admin-password.hash", installer)
        self.assertIn("if [ -f /etc/youpi/player.env ]; then", installer)
        self.assertIn("sed -n 's/^YOUPI_VLC_PASSWORD=//p'", installer)
        self.assertIn("*[!A-Za-z0-9_-]*", installer)
        self.assertIn("install -d -o root -g root -m 755 /etc/youpi", installer)
        self.assertIn(
            'install -o root -g root -m 755 "$SCRIPT_DIR/wifi-helper.py"',
            installer,
        )
        self.assertIn(
            'install -o root -g root -m 755 "$SCRIPT_DIR/audio-helper.py"',
            installer,
        )
        self.assertIn('wifi-helper "", /usr/local/lib/youpi/audio-helper ""', installer)
        self.assertIn(
            'port=int(os.environ.get("YOUPI_PORT", "80"))',
            (root / "webflask" / "youpi.py").read_text(),
        )
        installer = (root / "Scripts" / "install.sh").read_text()
        self.assertIn("telnet-password=%s", installer)
        self.assertIn("/var/lib/youpi/.config/vlc/vlcrc", installer)

    def test_vlc_authentication_errors_are_returned_for_play_stop_and_clear(self):
        track_id = self.add_track("Premier", "AbCdEf12345")
        auth_error = "VLC a rejeté le mot de passe Telnet."
        self.controller.play = Mock(side_effect=RuntimeError(auth_error))

        play = self.client.post("/api/player/play")
        self.assertEqual(play.status_code, 502)
        self.assertEqual(play.json["error"], auth_error)

        self.controller.stop = Mock(side_effect=RuntimeError(auth_error))
        stop = self.client.post("/api/player/stop")
        clear = self.client.post("/api/queue/clear")

        self.assertEqual(stop.status_code, 502)
        self.assertEqual(stop.json["error"], auth_error)
        self.assertEqual(clear.status_code, 502)
        self.assertEqual(clear.json["error"], auth_error)
        self.assertEqual(
            [track["id"] for track in self.client.get("/api/state").json["queue"]],
            [track_id],
        )

    def test_search_add_reorder_and_remove_shared_queue(self):
        search = self.client.post("/api/search", json={"query": "jazz"})
        self.assertEqual(search.status_code, 200)
        self.assertEqual(search.json["results"][0]["title"], "Result for jazz")
        self.assertEqual(search.json["results"][0]["thumbnail"], "/api/thumbnail/AbCdEf12345")

        first = self.add_track("Premier", "AbCdEf12345")
        second = self.add_track("Second", "ZyXwVu98765")
        third = self.add_track("Troisième", "LmNoPq54321")
        moved = self.client.post(f"/api/queue/{first}/move", json={"position": 2})
        self.assertEqual(moved.status_code, 200)
        self.assertEqual(
            [track["id"] for track in self.client.get("/api/state").json["queue"]],
            [second, third, first],
        )

        removed = self.client.delete(f"/api/queue/{third}")
        self.assertEqual(removed.status_code, 200)
        self.assertEqual(
            [track["id"] for track in self.client.get("/api/state").json["queue"]],
            [second, first],
        )

    def test_clear_queue_stops_playback_and_resets_current_track(self):
        current = self.add_track("En cours", "AbCdEf12345")
        self.add_track("À suivre", "ZyXwVu98765")
        self.assertEqual(self.client.post("/api/player/play").status_code, 200)
        self.assertEqual(self.client.get("/api/state").json["current_id"], current)

        response = self.client.post("/api/queue/clear")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json, {"ok": True})
        state = self.client.get("/api/state").json
        self.assertEqual(state["queue"], [])
        self.assertIsNone(state["current_id"])
        self.assertEqual(state["status"], "stopped")
        self.assertEqual(self.controller.commands[-1], ("stop",))

    def test_clear_empty_queue_does_not_stop_the_controller(self):
        response = self.client.post("/api/queue/clear")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json, {"ok": True})
        self.assertEqual(self.controller.commands, [])

    def test_clear_queue_only_accepts_post_and_keeps_state_if_stop_fails(self):
        track_id = self.add_track("En cours", "AbCdEf12345")
        self.client.post("/api/player/play")

        self.assertEqual(self.client.get("/api/queue/clear").status_code, 405)
        self.controller.stop = Mock(side_effect=RuntimeError("Le lecteur est indisponible."))
        failed = self.client.post("/api/queue/clear")

        self.assertEqual(failed.status_code, 502)
        self.assertEqual(failed.json["error"], "Le lecteur est indisponible.")
        state = self.client.get("/api/state").json
        self.assertEqual([track["id"] for track in state["queue"]], [track_id])
        self.assertEqual(state["current_id"], track_id)
        self.assertEqual(state["status"], "playing")

    @patch("webflask.youpi.subprocess.run")
    def test_play_api_waits_for_a_delayed_playlist_entry(self, run):
        track_id = self.add_track("Delayed VLC entry", "AbCdEf12345")
        run.return_value.stdout = "https://audio.example.invalid/stream?token=hidden\n"
        controller = VlcController(ytdlp_binary="yt-dlp")
        controller.PLAYLIST_CONFIRM_TIMEOUT = 0.5
        controller.PLAYLIST_POLL_INTERVAL = 0.001
        controller.set_volume = lambda volume: None
        commands = []
        playlist_responses = iter(
            [
                "+----[ Playlist - playlist ]\r\n+----[ End of playlist ]\r\n",
                "|*42 - Delayed VLC entry\r\n",
            ]
        )

        def fake_command(command):
            commands.append(command)
            if command == "playlist":
                return next(playlist_responses)
            return ""

        controller.command = fake_command
        self.app.extensions["youpi_speaker"].controller = controller

        response = self.client.post("/api/player/play")

        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual(self.app.extensions["youpi_speaker"].state()["current_id"], track_id)
        self.assertEqual(commands.count("playlist"), 2)
        self.assertEqual(commands[-1], "play")

    def test_queue_survives_application_restart_and_interface_is_served(self):
        track_id = self.add_track("Persistant", "AbCdEf12345")
        page = self.client.get("/")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"/static/svg/youpi-mode-sombre.svg", page.data)
        self.assertIn(b"/static/svg/youpi-favicon-cercle.svg", page.data)
        self.assertIn(b'id="clear-queue"', page.data)
        self.assertIn(b"Vider la file", page.data)
        favicon = self.client.get("/static/svg/youpi-favicon-cercle.svg")
        wordmark = self.client.get("/static/svg/youpi-mode-sombre.svg")
        try:
            self.assertEqual(favicon.mimetype, "image/svg+xml")
            self.assertEqual(wordmark.mimetype, "image/svg+xml")
        finally:
            favicon.close()
            wordmark.close()
        restarted = create_app(
            {
                "TESTING": True,
                "DATABASE_PATH": self.app.config["DATABASE_PATH"],
            },
            controller=FakeController(),
        )
        state = restarted.test_client().get("/api/state").json
        self.assertEqual(state["queue"][0]["id"], track_id)
        self.assertEqual(state["queue"][0]["title"], "Persistant")

    def test_player_controls_and_volume_use_audio_controller(self):
        first = self.add_track("Premier", "AbCdEf12345")
        second = self.add_track("Second", "ZyXwVu98765")
        self.assertEqual(self.client.post("/api/player/play").status_code, 200)
        self.assertEqual(self.controller.commands[-1], ("play", "https://www.youtube.com/watch?v=AbCdEf12345"))
        self.assertEqual(self.client.post("/api/player/pause").status_code, 200)
        self.assertEqual(self.client.get("/api/state").json["status"], "paused")
        self.assertEqual(self.client.post("/api/player/pause").status_code, 200)
        self.assertEqual(self.client.get("/api/state").json["status"], "playing")
        self.assertEqual(self.client.post("/api/player/next").status_code, 200)
        self.assertEqual(self.client.get("/api/state").json["current_id"], second)
        self.assertEqual(self.client.post("/api/player/previous").status_code, 200)
        self.assertEqual(self.client.get("/api/state").json["current_id"], first)
        self.assertEqual(self.client.post("/api/volume", json={"volume": 73}).status_code, 200)
        self.assertEqual(self.client.get("/api/state").json["volume"], 73)
        self.assertEqual(self.client.post("/api/player/stop").status_code, 200)
        self.assertEqual(self.client.get("/api/state").json["status"], "stopped")

    def test_playback_elapsed_time_accumulates_and_freezes_when_paused(self):
        self.add_track("Premier", "AbCdEf12345")
        with patch("webflask.youpi.time.time", return_value=1000):
            self.assertEqual(self.client.post("/api/player/play").status_code, 200)
        with patch("webflask.youpi.time.time", return_value=1037):
            self.assertEqual(self.client.get("/api/state").json["elapsed_seconds"], 37)
        with patch("webflask.youpi.time.time", return_value=1042):
            self.assertEqual(self.client.post("/api/player/pause").status_code, 200)
        with patch("webflask.youpi.time.time", return_value=1100):
            self.assertEqual(self.client.get("/api/state").json["elapsed_seconds"], 42)
        with patch("webflask.youpi.time.time", return_value=2000):
            self.assertEqual(self.client.post("/api/player/pause").status_code, 200)
        with patch("webflask.youpi.time.time", return_value=2003):
            self.assertEqual(self.client.get("/api/state").json["elapsed_seconds"], 45)
        self.client.post("/api/player/stop")
        self.assertEqual(self.client.get("/api/state").json["elapsed_seconds"], 0)

    def test_playback_state_polling_does_not_send_commands_to_vlc(self):
        self.add_track("Premier", "AbCdEf12345")
        with patch("webflask.youpi.time.time", return_value=1000):
            self.assertEqual(self.client.post("/api/player/play").status_code, 200)
        player_commands = list(self.controller.commands)

        with patch("webflask.youpi.time.time", return_value=1012):
            response = self.client.get("/api/state")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["elapsed_seconds"], 12)
        self.assertEqual(self.controller.commands, player_commands)
        self.assertEqual(response.json["volume"], 60)

    def test_playback_monitor_counts_time_before_pause_after_resume(self):
        first = self.add_track("Premier", "AbCdEf12345")
        second = self.add_track("Second", "ZyXwVu98765")
        with patch("webflask.youpi.time.time", return_value=1000):
            self.assertEqual(self.client.post("/api/player/play").status_code, 200)
        with patch("webflask.youpi.time.time", return_value=1050):
            self.assertEqual(self.client.post("/api/player/pause").status_code, 200)
        with patch("webflask.youpi.time.time", return_value=2000):
            self.assertEqual(self.client.post("/api/player/pause").status_code, 200)
        self.controller.playing = False

        with patch("webflask.youpi.time.time", return_value=2010):
            stopped_track = self.app.extensions["youpi_speaker"].monitor()

        state = self.client.get("/api/state").json
        self.assertIsNone(stopped_track)
        self.assertEqual(state["current_id"], second)
        self.assertEqual(state["status"], "playing")
        self.assertNotEqual(state["current_id"], first)

    def test_existing_player_database_gets_elapsed_time_column(self):
        database_path = Path(self.directory.name) / "legacy.sqlite3"
        with closing(sqlite3.connect(database_path)) as db:
            db.execute(
                "CREATE TABLE player (singleton INTEGER PRIMARY KEY, current_id INTEGER, "
                "status TEXT NOT NULL DEFAULT 'stopped', volume INTEGER NOT NULL DEFAULT 60, "
                "started_at REAL NOT NULL DEFAULT 0)"
            )
            db.execute(
                "INSERT INTO player (singleton, status, volume, started_at) "
                "VALUES (1, 'stopped', 60, 0)"
            )
            db.commit()

        _initialize_database(database_path)

        with closing(sqlite3.connect(database_path)) as db:
            columns = {row[1] for row in db.execute("PRAGMA table_info(player)")}
            self.assertIn("elapsed_seconds", columns)
            self.assertEqual(
                db.execute("SELECT elapsed_seconds FROM player WHERE singleton = 1").fetchone()[0],
                0,
            )

    def test_player_start_surfaces_vlc_rejection_instead_of_reporting_success(self):
        self.add_track("Premier", "AbCdEf12345")

        def fail_to_play(url):
            raise RuntimeError("VLC n'a pas ajouté le flux à sa file.")

        self.controller.play = fail_to_play
        response = self.client.post("/api/player/play")
        self.assertEqual(response.status_code, 502)
        self.assertIn("VLC n'a pas ajouté le flux", response.json["error"])
        self.assertEqual(self.client.get("/api/state").json["status"], "stopped")

    def test_rejects_non_youtube_links_and_out_of_range_volume(self):
        response = self.client.post(
            "/api/queue",
            json={"url": "https://example.com/watch?v=AbCdEf12345", "title": "Bad link"},
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("YouTube", response.json["error"])
        self.assertEqual(
            self.client.post("/api/volume", json={"volume": 101}).status_code,
            400,
        )

    def test_wifi_configuration_is_forwarded_to_restricted_helper(self):
        self.login_admin()
        settings = self.client.get("/settings")
        csrf = re.search(rb'name="csrf-token" content="([^"]+)"', settings.data).group(1).decode()
        response = self.client.post(
            "/api/admin/wifi/connect",
            json={"ssid": "Maison", "password": "un-secret-123"},
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            self.wifi_calls[-1],
            {"action": "connect", "ssid": "Maison", "password": "un-secret-123"},
        )
        invalid = self.client.post(
            "/api/admin/wifi/connect",
            json={"ssid": "Maison", "password": "court"},
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(invalid.status_code, 400)

    def test_settings_and_wifi_routes_require_admin_login(self):
        self.assertEqual(self.client.get("/settings").status_code, 302)
        self.assertEqual(self.client.get("/api/admin/wifi/networks").status_code, 401)
        self.assertEqual(
            self.client.post("/api/admin/wifi/connect", json={"ssid": "Maison"}).status_code,
            401,
        )
        self.assertEqual(self.client.post("/api/admin/password", json={}).status_code, 401)
        self.assertEqual(self.login_admin().status_code, 302)
        self.assertEqual(self.client.get("/settings").status_code, 200)
        self.assertEqual(self.client.get("/api/admin/wifi/networks").status_code, 200)

    def test_admin_password_change_requires_csrf_and_rejects_bad_current_password(self):
        self.login_admin()
        settings = self.client.get("/settings")
        csrf = re.search(rb'name="csrf-token" content="([^"]+)"', settings.data).group(1).decode()
        payload = {
            "current_password": "wrong-admin-password",
            "new_password": "Une phrase robuste 2026",
            "confirmation": "Une phrase robuste 2026",
        }

        missing_csrf = self.client.post("/api/admin/password", json=payload)
        self.assertEqual(missing_csrf.status_code, 400)
        wrong_password = self.client.post(
            "/api/admin/password",
            json=payload,
            headers={"X-CSRF-Token": csrf},
        )

        self.assertEqual(wrong_password.status_code, 400)
        self.assertEqual(wrong_password.json, {"error": "Le mot de passe actuel est incorrect."})
        self.assertNotIn(payload["current_password"], wrong_password.get_data(as_text=True))
        self.assertFalse(Path(self.app.config["ADMIN_PASSWORD_HASH_PATH"]).exists())
        self.assertEqual(self.client.get("/api/admin/audio/outputs").status_code, 200)

    def test_admin_password_change_enforces_confirmation_and_policy(self):
        self.login_admin()
        settings = self.client.get("/settings")
        csrf = re.search(rb'name="csrf-token" content="([^"]+)"', settings.data).group(1).decode()
        invalid_payloads = [
            {
                "current_password": "test-admin-password",
                "new_password": "trop-court",
                "confirmation": "trop-court",
            },
            {
                "current_password": "test-admin-password",
                "new_password": "Une phrase robuste 2026",
                "confirmation": "Une autre phrase robuste",
            },
            {
                "current_password": "test-admin-password",
                "new_password": "Une phrase\nrobuste 2026",
                "confirmation": "Une phrase\nrobuste 2026",
            },
        ]

        for payload in invalid_payloads:
            with self.subTest(payload=payload):
                response = self.client.post(
                    "/api/admin/password",
                    json=payload,
                    headers={"X-CSRF-Token": csrf},
                )
                self.assertEqual(response.status_code, 400)
                self.assertNotIn(payload["new_password"], response.get_data(as_text=True))

        self.assertFalse(Path(self.app.config["ADMIN_PASSWORD_HASH_PATH"]).exists())

    def test_admin_password_change_stores_hash_invalidates_sessions_and_survives_restart(self):
        self.login_admin()
        settings = self.client.get("/settings")
        self.assertIn("Réglages".encode(), settings.data)
        self.assertIn("Mot de passe administrateur".encode(), settings.data)
        self.assertNotIn(b"Settings", settings.data)
        csrf = re.search(rb'name="csrf-token" content="([^"]+)"', settings.data).group(1).decode()
        old_hash = self.app.config["ADMIN_PASSWORD_HASH"]
        new_password = "Une phrase robuste été 2026"
        payload = {
            "current_password": "test-admin-password",
            "new_password": new_password,
            "confirmation": new_password,
        }
        with patch("webflask.youpi.subprocess.run") as run:
            response = self.client.post(
                "/api/admin/password",
                json=payload,
                headers={"X-CSRF-Token": csrf},
            )
        run.assert_not_called()

        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual(response.json, {"ok": True})
        response_text = response.get_data(as_text=True)
        self.assertNotIn(new_password, response_text)
        self.assertNotIn(payload["current_password"], response_text)
        password_hash_path = Path(self.app.config["ADMIN_PASSWORD_HASH_PATH"])
        stored_hash = password_hash_path.read_text(encoding="utf-8").strip()
        self.assertEqual(password_hash_path.stat().st_mode & 0o777, 0o600)
        self.assertNotIn(new_password, stored_hash)
        self.assertTrue(check_password_hash(stored_hash, new_password))
        self.assertEqual(self.app.config["ADMIN_PASSWORD_HASH"], stored_hash)

        self.assertEqual(self.client.get("/settings").status_code, 302)
        self.assertEqual(self.client.get("/api/admin/audio/outputs").status_code, 401)
        restarted = create_app(
            {
                "TESTING": True,
                "SECRET_KEY": self.app.config["SECRET_KEY"],
                "ADMIN_PASSWORD_HASH": old_hash,
                "DATABASE_PATH": self.app.config["DATABASE_PATH"],
                "AUDIO_REQUEST": lambda helper, payload: {"ok": True, "outputs": []},
            },
            controller=FakeController(),
        )
        client = restarted.test_client()
        login_page = client.get("/admin/login")
        token = re.search(rb'name="csrf_token" value="([^"]+)"', login_page.data).group(1).decode()
        wrong_password = client.post(
            "/admin/login",
            data={"csrf_token": token, "password": "test-admin-password"},
        )
        self.assertEqual(wrong_password.status_code, 401)
        new_login = client.post(
            "/admin/login",
            data={"csrf_token": token, "password": new_password},
        )
        self.assertEqual(new_login.status_code, 302)
        self.assertEqual(client.get("/settings").status_code, 200)
        self.assertEqual(client.get("/api/admin/audio/outputs").status_code, 200)

    def test_administration_stays_disabled_without_installed_credentials(self):
        app = create_app(
            {
                "TESTING": True,
                "DATABASE_PATH": str(Path(self.directory.name) / "unconfigured.sqlite3"),
                "SECRET_KEY": None,
                "ADMIN_PASSWORD_HASH": "",
            },
            controller=FakeController(),
        )
        client = app.test_client()
        self.assertEqual(client.get("/admin/login").status_code, 503)
        self.assertEqual(client.get("/settings").status_code, 503)
        self.assertEqual(client.get("/api/admin/audio/outputs").status_code, 503)

    def test_admin_login_rejects_bad_password_and_protects_posts_with_csrf(self):
        page = self.client.get("/admin/login")
        self.assertIn(b"Entrez votre mot de passe administrateur.", page.data)
        self.assertNotIn("affiché lors de l’installation".encode(), page.data)
        token = re.search(rb'name="csrf_token" value="([^"]+)"', page.data).group(1).decode()
        wrong = self.client.post(
            "/admin/login",
            data={"csrf_token": token, "password": "incorrect"},
        )
        self.assertEqual(wrong.status_code, 401)
        self.assertEqual(
            self.client.post("/admin/login", data={"password": "test-admin-password"}).status_code,
            400,
        )
        self.client.post(
            "/admin/login",
            data={"csrf_token": token, "password": "test-admin-password"},
        )
        self.assertEqual(
            self.client.post(
                "/api/admin/audio/output",
                json={"device": "plughw:0,0"},
            ).status_code,
            400,
        )

    def test_admin_can_list_and_apply_audio_output(self):
        self.login_admin()
        outputs = self.client.get("/api/admin/audio/outputs")
        self.assertEqual(outputs.status_code, 200)
        self.assertEqual(outputs.json["outputs"][0]["kind"], "Jack")
        page = self.client.get("/settings")
        csrf = re.search(rb'name="csrf-token" content="([^"]+)"', page.data).group(1).decode()
        applied = self.client.post(
            "/api/admin/audio/output",
            json={"device": "plughw:0,0"},
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(applied.status_code, 200)
        self.assertEqual(
            self.audio_calls[-1],
            {"action": "set", "device": "plughw:0,0"},
        )

    @patch("webflask.youpi.subprocess.run")
    def test_admin_audio_apply_returns_safe_helper_errors(self, run):
        self.login_admin()
        self.app.config["AUDIO_REQUEST"] = _audio_request
        run.return_value = subprocess.CompletedProcess(
            ["sudo"],
            1,
            stdout='{"ok":false,"error":"VLC n’a pas pu appliquer cette sortie audio."}',
            stderr="internal detail that must not be returned",
        )
        page = self.client.get("/settings")
        csrf = re.search(rb'name="csrf-token" content="([^"]+)"', page.data).group(1).decode()
        with self.assertLogs("webflask.youpi", level="ERROR") as logs:
            response = self.client.post(
                "/api/admin/audio/output",
                json={"device": "plughw:0,0"},
                headers={"X-CSRF-Token": csrf},
            )
        self.assertEqual(response.status_code, 502)
        self.assertEqual(
            response.json["error"],
            "VLC n’a pas pu appliquer cette sortie audio.",
        )
        self.assertNotIn("internal detail", response.get_data(as_text=True))
        self.assertIn("audio helper failed", logs.output[0])
        run.assert_called_once()

    @patch("webflask.youpi.subprocess.run")
    def test_sudo_helper_failures_return_safe_diagnostics_for_both_settings_apis(self, run):
        self.login_admin()
        self.app.config["WIFI_REQUEST"] = _wifi_request
        self.app.config["AUDIO_REQUEST"] = _audio_request
        run.side_effect = [
            subprocess.CompletedProcess(
                ["sudo"],
                1,
                stdout="",
                stderr='sudo: The "no new privileges" flag is set; hidden-wifi-secret',
            ),
            subprocess.CompletedProcess(
                ["sudo"],
                1,
                stdout="",
                stderr="sudo: a password is required; hidden-audio-secret",
            ),
        ]

        wifi = self.client.get("/api/admin/wifi/networks")
        audio = self.client.get("/api/admin/audio/outputs")
        self.assertEqual(wifi.status_code, 502)
        self.assertIn("NoNewPrivileges", wifi.json["error"])
        self.assertNotIn("hidden-wifi-secret", wifi.json["error"])
        self.assertEqual(audio.status_code, 502)
        self.assertIn("NOPASSWD", audio.json["error"])
        self.assertNotIn("hidden-audio-secret", audio.json["error"])
        self.assertEqual(run.call_args_list[0].args[0], ["sudo", "-n", self.app.config["WIFI_HELPER"]])
        self.assertEqual(run.call_args_list[1].args[0], ["sudo", "-n", self.app.config["AUDIO_HELPER"]])

    @patch("webflask.youpi.subprocess.run")
    def test_helper_error_redacts_wifi_password(self, run):
        run.return_value = subprocess.CompletedProcess(
            ["sudo"],
            1,
            stdout=json.dumps({"ok": False, "error": "failed for hidden-wifi-secret"}),
            stderr="",
        )
        with self.assertRaises(ApiError) as error:
            _wifi_request(
                self.app.config["WIFI_HELPER"],
                {"action": "connect", "ssid": "Maison", "password": "hidden-wifi-secret"},
            )
        self.assertIn("[masqué]", error.exception.message)
        self.assertNotIn("hidden-wifi-secret", error.exception.message)

    @patch("webflask.youpi.urlopen")
    def test_thumbnail_proxy_uses_video_id_and_returns_cacheable_image(self, open_url):
        upstream = Mock()
        upstream.headers.get_content_type.return_value = "image/jpeg"
        upstream.read.return_value = b"thumbnail"
        context = Mock()
        context.__enter__ = Mock(return_value=upstream)
        context.__exit__ = Mock(return_value=False)
        open_url.return_value = context

        response = self.client.get("/api/thumbnail/AbCdEf12345")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data, b"thumbnail")
        self.assertEqual(response.headers["Cache-Control"], "public, max-age=86400")
        self.assertEqual(
            open_url.call_args.args[0].full_url,
            "https://i.ytimg.com/vi/AbCdEf12345/hqdefault.jpg",
        )

    def test_playback_monitor_advances_when_a_track_finishes(self):
        first = self.add_track("Premier", "AbCdEf12345")
        second = self.add_track("Second", "ZyXwVu98765")
        self.client.post("/api/player/play")
        self.controller.playing = False
        database_path = self.app.config["DATABASE_PATH"]
        with closing(sqlite3.connect(database_path)) as db:
            db.execute("UPDATE player SET started_at = ? WHERE singleton = 1", (time.time() - 20,))
            db.commit()

        stopped_track = self.app.extensions["youpi_speaker"].monitor()
        state = self.client.get("/api/state").json
        self.assertEqual(stopped_track, "Premier")
        self.assertEqual(state["current_id"], second)
        self.assertEqual(state["status"], "playing")
        self.assertEqual(
            self.controller.commands[-1],
            ("play", "https://www.youtube.com/watch?v=ZyXwVu98765"),
        )


if __name__ == "__main__":
    unittest.main()
