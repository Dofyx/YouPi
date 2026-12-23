import json
import tempfile
import unittest
from pathlib import Path
import sqlite3
import time
from contextlib import closing
from unittest.mock import patch

from webflask.youpi import _search_youtube, create_app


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
        self.app = create_app(
            {
                "TESTING": True,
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
    def test_youtube_search_parses_ytdlp_metadata_without_shell(self, run):
        run.return_value.stdout = json.dumps(
            {
                "entries": [
                    {
                        "id": "AbCdEf12345",
                        "title": "Jazz live",
                        "duration": 120,
                        "thumbnail": "https://i.ytimg.com/vi/AbCdEf12345/hqdefault.jpg",
                    }
                ]
            }
        )
        results = _search_youtube("jazz live", "yt-dlp")
        self.assertEqual(results[0]["url"], "https://www.youtube.com/watch?v=AbCdEf12345")
        self.assertEqual(results[0]["duration"], 120)
        self.assertEqual(run.call_args.args[0][0:2], ["yt-dlp", "--no-warnings"])
        self.assertEqual(run.call_args.kwargs["check"], True)

    def test_search_add_reorder_and_remove_shared_queue(self):
        search = self.client.post("/api/search", json={"query": "jazz"})
        self.assertEqual(search.status_code, 200)
        self.assertEqual(search.json["results"][0]["title"], "Result for jazz")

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

    def test_queue_survives_application_restart_and_interface_is_served(self):
        track_id = self.add_track("Persistant", "AbCdEf12345")
        self.assertEqual(self.client.get("/").status_code, 200)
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
        response = self.client.post(
            "/api/wifi/connect",
            json={"ssid": "Maison", "password": "un-secret-123"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            self.wifi_calls[-1],
            {"action": "connect", "ssid": "Maison", "password": "un-secret-123"},
        )
        invalid = self.client.post(
            "/api/wifi/connect",
            json={"ssid": "Maison", "password": "court"},
        )
        self.assertEqual(invalid.status_code, 400)

    def test_playback_monitor_advances_when_a_track_finishes(self):
        first = self.add_track("Premier", "AbCdEf12345")
        second = self.add_track("Second", "ZyXwVu98765")
        self.client.post("/api/player/play")
        self.controller.playing = False
        database_path = self.app.config["DATABASE_PATH"]
        with closing(sqlite3.connect(database_path)) as db:
            db.execute("UPDATE player SET started_at = ? WHERE singleton = 1", (time.time() - 20,))
            db.commit()

        self.app.extensions["youpi_speaker"].monitor()
        state = self.client.get("/api/state").json
        self.assertEqual(state["current_id"], second)
        self.assertEqual(state["status"], "playing")
        self.assertEqual(
            self.controller.commands[-1],
            ("play", "https://www.youtube.com/watch?v=ZyXwVu98765"),
        )


if __name__ == "__main__":
    unittest.main()
