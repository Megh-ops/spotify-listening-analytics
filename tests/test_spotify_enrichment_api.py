import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.app import app, spotify_enrichment
from backend.ingest import ingest_directory


class FakeCatalogClient:
    def find_artist(self, artist_name: str) -> dict[str, str]:
        return {
            "image_url": "https://images.example/artist.jpg",
            "spotify_url": "https://open.spotify.com/artist/example",
        }

    def find_album(self, album_name: str, artist_name: str) -> dict[str, str]:
        return {
            "image_url": "https://images.example/album.jpg",
            "release_date": "2020-01-01",
            "spotify_url": "https://open.spotify.com/album/example",
        }


class SpotifyEnrichmentApiTests(unittest.TestCase):
    def test_top_tracks_returns_play_count_ranking_and_filters_by_date(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            source = root / "input"
            source.mkdir()
            (source / "history.json").write_text(
                json.dumps(
                    [
                        {
                            "ts": "2025-01-15T12:00:00Z",
                            "trackName": "Alpha",
                            "artistName": "Artist A",
                            "msPlayed": 240000,
                        },
                        {
                            "ts": "2025-01-16T12:00:00Z",
                            "trackName": "Alpha",
                            "artistName": "Artist A",
                            "msPlayed": 240000,
                        },
                        {
                            "ts": "2025-01-17T12:00:00Z",
                            "trackName": "Beta",
                            "artistName": "Artist B",
                            "msPlayed": 2000000,
                        },
                        {
                            "ts": "2025-06-01T12:00:00Z",
                            "trackName": "Alpha",
                            "artistName": "Artist A",
                            "msPlayed": 240000,
                        },
                        {
                            "ts": "2025-01-18T12:00:00Z",
                            "episode_name": "Podcast Episode",
                            "episode_show_name": "Example Show",
                            "ms_played": 6000000,
                        },
                    ]
                ),
                encoding="utf-8",
            )
            database = root / "analytics.duckdb"
            ingest_directory(source, database)

            with (
                patch("backend.app.DB_PATH", database),
                TestClient(app) as client,
            ):
                response = client.get(
                    "/api/v1/analytics/top-tracks",
                    params={
                        "limit": 5,
                        "start_date": "2025-01-01",
                        "end_date": "2025-01-31",
                    },
                )
                hours_response = client.get(
                    "/api/v1/analytics/top-tracks",
                    params={
                        "limit": 5,
                        "start_date": "2025-01-01",
                        "end_date": "2025-01-31",
                        "sort_by": "listening_hours",
                    },
                )
                page_response = client.get(
                    "/api/v1/analytics/top-tracks",
                    params={
                        "limit": 1,
                        "offset": 1,
                        "start_date": "2025-01-01",
                        "end_date": "2025-01-31",
                    },
                )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(
            payload,
            [
                {
                    "track_name": "Alpha",
                    "artist_name": "Artist A",
                    "play_events": 2,
                    "listening_hours": 0.13,
                },
                {
                    "track_name": "Beta",
                    "artist_name": "Artist B",
                    "play_events": 1,
                    "listening_hours": 0.56,
                },
            ],
        )
        self.assertEqual(hours_response.status_code, 200)
        self.assertEqual(
            [track["track_name"] for track in hours_response.json()],
            ["Beta", "Alpha"],
        )
        self.assertEqual(page_response.status_code, 200)
        self.assertEqual(page_response.json()[0]["track_name"], "Beta")

    def test_top_tracks_groups_regex_version_variants_but_keeps_artists_separate(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            source = root / "input"
            source.mkdir()
            variants = [
                ("Orbit", "Artist A"),
                ("ORBIT (Remastered 2011)", "Artist A"),
                ("Orbit - Live", "Artist A"),
                ("Orbit [Radio Edit]", "Artist A"),
                ("Orbit (Remix) - Live", "Artist A"),
                ("Orbit!", "Artist A"),
                ("Orbit", "Artist B"),
            ]
            (source / "history.json").write_text(
                json.dumps(
                    [
                        {
                            "ts": f"2025-01-{index + 1:02d}T12:00:00Z",
                            "trackName": title,
                            "artistName": artist,
                            "msPlayed": 180000,
                        }
                        for index, (title, artist) in enumerate(variants)
                    ]
                ),
                encoding="utf-8",
            )
            database = root / "analytics.duckdb"
            ingest_directory(source, database)

            with (
                patch("backend.app.DB_PATH", database),
                TestClient(app) as client,
            ):
                response = client.get("/api/v1/analytics/top-tracks")

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(
            payload,
            [
                {
                    "track_name": "Orbit",
                    "artist_name": "Artist A",
                    "play_events": 6,
                    "listening_hours": 0.3,
                },
                {
                    "track_name": "Orbit",
                    "artist_name": "Artist B",
                    "play_events": 1,
                    "listening_hours": 0.05,
                },
            ],
        )

    def test_without_credentials_returns_disabled_state(self) -> None:
        with patch.dict(
            os.environ,
            {"SPOTIFY_CLIENT_ID": "", "SPOTIFY_CLIENT_SECRET": ""},
        ):
            result = spotify_enrichment()

        self.assertFalse(result["enabled"])
        self.assertEqual(result["artists"], [])
        self.assertIn("local .env", result["message"])

    def test_endpoint_returns_filtered_artist_and_album_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            source = root / "input"
            source.mkdir()
            (source / "history.json").write_text(
                json.dumps(
                    [
                        {
                            "ts": "2025-01-15T12:00:00Z",
                            "trackName": "Song",
                            "artistName": "Example Artist",
                            "albumName": "Example Album",
                            "msPlayed": 3600000,
                        }
                    ]
                ),
                encoding="utf-8",
            )
            database = root / "analytics.duckdb"
            ingest_directory(source, database)

            with (
                patch("backend.app.DB_PATH", database),
                patch.dict(
                    os.environ,
                    {
                        "SPOTIFY_CLIENT_ID": "test-id",
                        "SPOTIFY_CLIENT_SECRET": "test-secret",
                    },
                ),
                patch("backend.app._spotify_client", return_value=FakeCatalogClient()),
                TestClient(app) as client,
            ):
                response = client.get(
                    "/api/v1/spotify/enrichment",
                    params={
                        "limit": 1,
                        "start_date": "2025-01-01",
                        "end_date": "2025-01-31",
                    },
                )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload["enabled"])
        self.assertEqual(payload["artists"][0]["artist_name"], "Example Artist")
        self.assertEqual(
            payload["artists"][0]["image_url"],
            "https://images.example/artist.jpg",
        )
        self.assertEqual(payload["albums"][0]["album_name"], "Example Album")
        self.assertEqual(
            payload["albums"][0]["release_date"],
            "2020-01-01",
        )


if __name__ == "__main__":
    unittest.main()
