"""Run local YouPi request benchmarks without contacting YouTube."""

import json
import statistics
import sys
import tempfile
import time
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from webflask.youpi import _SEARCH_CACHE, _SEARCH_CACHE_LOCK, _connect, create_app


def measure_requests(client, path, count=350, warmup=50):
    samples = []
    payload_size = 0
    for index in range(count):
        started = time.perf_counter_ns()
        response = client.get(path)
        elapsed_ms = (time.perf_counter_ns() - started) / 1_000_000
        if response.status_code != 200:
            raise RuntimeError(f"{path} returned HTTP {response.status_code}")
        payload_size = len(response.data)
        if index >= warmup:
            samples.append(elapsed_ms)
    samples.sort()
    return (
        f"median={statistics.median(samples):.3f}ms "
        f"p95={samples[int(0.95 * len(samples)) - 1]:.3f}ms "
        f"payload={payload_size}B"
    )


def main():
    with tempfile.TemporaryDirectory() as directory:
        app = create_app(
            {
                "TESTING": True,
                "START_MONITOR": False,
                "DATABASE_PATH": str(Path(directory) / "benchmark.sqlite3"),
            }
        )
        with closing(_connect(app.config["DATABASE_PATH"])) as db:
            db.executemany(
                "INSERT INTO queue (url, title, thumbnail, duration, position) "
                "VALUES (?, ?, ?, ?, ?)",
                [
                    (
                        f"https://www.youtube.com/watch?v=AbCdEf{index:06d}",
                        f"Track {index}",
                        None,
                        180,
                        index,
                    )
                    for index in range(100)
                ],
            )
            db.commit()

        client = app.test_client()
        for path in ("/", "/static/app.js", "/static/style.css", "/api/state"):
            print(f"{path}: {measure_requests(client, path)}")

        search_output = json.dumps(
            {"entries": [{"id": "AbCdEf12345", "title": "Local benchmark", "duration": 180}]}
        )
        with _SEARCH_CACHE_LOCK:
            _SEARCH_CACHE.clear()
        with patch("webflask.youpi.subprocess.run") as run:
            run.return_value.stdout = search_output
            cold_samples = []
            for _ in range(100):
                with _SEARCH_CACHE_LOCK:
                    _SEARCH_CACHE.clear()
                started = time.perf_counter_ns()
                response = client.post("/api/search", json={"query": "local benchmark"})
                elapsed_ms = (time.perf_counter_ns() - started) / 1_000_000
                if response.status_code != 200:
                    raise RuntimeError(f"Search returned HTTP {response.status_code}")
                cold_samples.append(elapsed_ms)
            cold_spawn_count = run.call_count

            with _SEARCH_CACHE_LOCK:
                _SEARCH_CACHE.clear()
            first = client.post("/api/search", json={"query": "local benchmark"})
            if first.status_code != 200:
                raise RuntimeError(f"Search returned HTTP {first.status_code}")
            warm_start_spawn_count = run.call_count
            warm_samples = []
            for _ in range(350):
                started = time.perf_counter_ns()
                response = client.post("/api/search", json={"query": "local benchmark"})
                elapsed_ms = (time.perf_counter_ns() - started) / 1_000_000
                if response.status_code != 200:
                    raise RuntimeError(f"Search returned HTTP {response.status_code}")
                warm_samples.append(elapsed_ms)
            warm_spawn_count = run.call_count - warm_start_spawn_count
        cold_samples.sort()
        warm_samples.sort()
        print(
            "local search without cache: "
            f"median={statistics.median(cold_samples):.3f}ms "
            f"p95={cold_samples[int(0.95 * len(cold_samples)) - 1]:.3f}ms "
            f"yt-dlp process spawns={cold_spawn_count}/{len(cold_samples)}; "
            "cached search: "
            f"warm median={statistics.median(warm_samples):.3f}ms "
            f"p95={warm_samples[int(0.95 * len(warm_samples)) - 1]:.3f}ms "
            f"yt-dlp process spawns={warm_spawn_count}/{len(warm_samples)} "
            "(mocked locally; no network access)"
        )
        with _SEARCH_CACHE_LOCK:
            _SEARCH_CACHE.clear()


if __name__ == "__main__":
    main()
