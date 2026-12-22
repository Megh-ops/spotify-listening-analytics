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
