import json
import unittest
from io import BytesIO
from unittest.mock import patch

from backend.spotify_catalog import SpotifyCatalogClient, SpotifyCatalogError


class SpotifyCatalogTests(unittest.TestCase):
    def test_artist_search_returns_exact_name_and_largest_image(self) -> None:
        token = {"access_token": "test-token", "expires_in": 3600}
        search = {
            "artists": {
                "items": [
                    {
                        "name": "Example Remix",
                        "images": [{"url": "https://images.example/small.jpg", "width": 64}],
                    },
                    {
                        "name": "Example Artist",
                        "images": [
                            {"url": "https://images.example/small.jpg", "width": 64},
                            {"url": "https://images.example/large.jpg", "width": 640},
                        ],
                        "external_urls": {
                            "spotify": "https://open.spotify.com/artist/example"
                        },
                    },
                ]
            }
        }

        with patch(
            "backend.spotify_catalog.urlopen",
            side_effect=[
                BytesIO(json.dumps(token).encode()),
                BytesIO(json.dumps(search).encode()),
            ],
        ) as request:
            result = SpotifyCatalogClient("id", "secret").find_artist("Example Artist")

        self.assertEqual(
            result,
            {
                "image_url": "https://images.example/large.jpg",
                "spotify_url": "https://open.spotify.com/artist/example",
            },
        )
        self.assertEqual(request.call_count, 2)

    def test_album_search_requires_exact_album_and_artist(self) -> None:
        token = {"access_token": "test-token", "expires_in": 3600}
        search = {
            "albums": {
                "items": [
                    {
                        "name": "Album",
                        "artists": [{"name": "Different Artist"}],
                        "images": [{"url": "https://images.example/wrong.jpg", "width": 300}],
                    },
                    {
                        "name": "Album",
                        "artists": [{"name": "Example Artist"}],
                        "images": [{"url": "https://images.example/cover.jpg", "width": 300}],
                        "release_date": "2020-01-01",
                        "external_urls": {
                            "spotify": "https://open.spotify.com/album/example"
                        },
                    },
                ]
            }
        }

        with patch(
            "backend.spotify_catalog.urlopen",
            side_effect=[
                BytesIO(json.dumps(token).encode()),
                BytesIO(json.dumps(search).encode()),
            ],
        ):
            result = SpotifyCatalogClient("id", "secret").find_album(
                "Album", "Example Artist"
            )

        self.assertEqual(
            result,
            {
                "image_url": "https://images.example/cover.jpg",
                "release_date": "2020-01-01",
                "spotify_url": "https://open.spotify.com/album/example",
            },
        )

    def test_artist_lookup_reports_spotify_rate_limit_and_retry_after(self) -> None:
        from urllib.error import HTTPError
        from email.message import Message

        token = {"access_token": "test-token", "expires_in": 3600}
        headers = Message()
        headers["Retry-After"] = "12"
        rate_limit = HTTPError(
            "https://api.spotify.com/v1/search",
            429,
            "Too Many Requests",
            headers,
            BytesIO(b""),
        )

        with patch(
            "backend.spotify_catalog.urlopen",
            side_effect=[BytesIO(json.dumps(token).encode()), rate_limit],
        ):
            with self.assertRaisesRegex(SpotifyCatalogError, "12 seconds"):
                SpotifyCatalogClient("id", "secret").find_artist("Example Artist")


if __name__ == "__main__":
    unittest.main()
