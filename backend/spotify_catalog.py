"""Small, cached Spotify Web API client for public catalog artwork."""

from __future__ import annotations

import base64
import json
import time
from functools import lru_cache
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

TOKEN_URL = "https://accounts.spotify.com/api/token"
API_BASE_URL = "https://api.spotify.com/v1"


class SpotifyCatalogError(RuntimeError):
    """A safe-to-display error from Spotify catalog lookup."""


class SpotifyCatalogClient:
    def __init__(self, client_id: str, client_secret: str) -> None:
        self._client_id = client_id
        self._client_secret = client_secret
        self._access_token: str | None = None
        self._token_expires_at = 0.0

    def _get_access_token(self) -> str:
        if self._access_token and time.monotonic() < self._token_expires_at - 60:
            return self._access_token

        credentials = base64.b64encode(
            f"{self._client_id}:{self._client_secret}".encode("utf-8")
        ).decode("ascii")
        request = Request(
            TOKEN_URL,
            data=b"grant_type=client_credentials",
            headers={
                "Authorization": f"Basic {credentials}",
                "Content-Type": "application/x-www-form-urlencoded",
            },
            method="POST",
        )
        try:
            with urlopen(request, timeout=15) as response:
                token_data = json.loads(response.read().decode("utf-8"))
        except HTTPError as error:
            if error.code == 401:
                raise SpotifyCatalogError(
                    "Spotify rejected the app credentials. Check the client ID "
                    "and secret in .env."
                ) from error
            raise SpotifyCatalogError(
                f"Spotify token request returned HTTP {error.code}."
            ) from error
        except URLError as error:
            raise SpotifyCatalogError(
                f"Could not reach Spotify's token service: {error.reason}."
            ) from error
        except (json.JSONDecodeError, UnicodeDecodeError) as error:
            raise SpotifyCatalogError(
                "Spotify returned an invalid token response."
            ) from error

        if not isinstance(token_data, dict):
            raise SpotifyCatalogError("Spotify's token response was incomplete.")
        token = token_data.get("access_token")
        expires_in = token_data.get("expires_in")
        if not isinstance(token, str) or not isinstance(expires_in, (int, float)):
            raise SpotifyCatalogError("Spotify's token response was incomplete.")
        self._access_token = token
        self._token_expires_at = time.monotonic() + expires_in
        return token

    def _search(self, params: dict[str, str]) -> dict[str, Any]:
        request = Request(
            f"{API_BASE_URL}/search?{urlencode(params)}",
            headers={"Authorization": f"Bearer {self._get_access_token()}"},
        )
        try:
            with urlopen(request, timeout=15) as response:
                result = json.loads(response.read().decode("utf-8"))
        except HTTPError as error:
            if error.code == 429:
                retry_after = error.headers.get("Retry-After")
                wait = (
                    f" Try again after {retry_after} seconds."
                    if retry_after
                    else " Try again later."
                )
                raise SpotifyCatalogError(
                    f"Spotify rate-limited the catalog request.{wait}"
                ) from error
            if error.code == 401:
                self._access_token = None
                raise SpotifyCatalogError(
                    "Spotify rejected the current access token. Try again, and restart "
                    "the API if it continues."
                ) from error
            if error.code == 403:
                raise SpotifyCatalogError(
                    "Spotify denied catalog access for this developer app."
                ) from error
            raise SpotifyCatalogError(
                f"Spotify catalog request returned HTTP {error.code}."
            ) from error
        except URLError as error:
            raise SpotifyCatalogError(
                f"Could not reach Spotify's catalog service: {error.reason}."
            ) from error
        except (json.JSONDecodeError, UnicodeDecodeError) as error:
            raise SpotifyCatalogError(
                "Spotify returned an invalid catalog response."
            ) from error

        if not isinstance(result, dict):
            raise SpotifyCatalogError("Spotify returned an unexpected catalog response.")
        return result

    @staticmethod
    def _image_url(item: dict[str, Any]) -> str | None:
        images = item.get("images", [])
        if not isinstance(images, list):
            return None
        valid_images = [
            image
            for image in images
            if isinstance(image, dict) and isinstance(image.get("url"), str)
        ]
        if not valid_images:
            return None
        largest = max(valid_images, key=lambda image: image.get("width") or 0)
        return largest["url"]

    @staticmethod
    def _spotify_url(item: dict[str, Any]) -> str | None:
        urls = item.get("external_urls")
        if isinstance(urls, dict) and isinstance(urls.get("spotify"), str):
            return urls["spotify"]
        return None

    @lru_cache(maxsize=256)
    def find_artist(self, artist_name: str) -> dict[str, Any] | None:
        response = self._search(
            {"q": f"artist:{artist_name}", "type": "artist", "limit": "10"}
        )
        artist_results = response.get("artists")
        artists = (
            artist_results.get("items", [])
            if isinstance(artist_results, dict)
            else []
        )
        if not isinstance(artists, list):
            artists = []
        match = next(
            (
                artist
                for artist in artists
                if isinstance(artist, dict)
                and isinstance(artist.get("name"), str)
                and artist["name"].casefold() == artist_name.casefold()
            ),
            None,
        )
        if match is None:
            return None
        return {
            "image_url": self._image_url(match),
            "spotify_url": self._spotify_url(match),
        }

    @lru_cache(maxsize=256)
    def find_album(self, album_name: str, artist_name: str) -> dict[str, Any] | None:
        response = self._search(
            {
                "q": f"album:{album_name} artist:{artist_name}",
                "type": "album",
                "limit": "10",
            }
        )
        album_results = response.get("albums")
        albums = (
            album_results.get("items", [])
            if isinstance(album_results, dict)
            else []
        )
        if not isinstance(albums, list):
            albums = []
        match = next(
            (
                album
                for album in albums
                if isinstance(album, dict)
                and isinstance(album.get("name"), str)
                and album["name"].casefold() == album_name.casefold()
                and any(
                    isinstance(artist, dict)
                    and isinstance(artist.get("name"), str)
                    and artist["name"].casefold() == artist_name.casefold()
                    for artist in (
                        album.get("artists")
                        if isinstance(album.get("artists"), list)
                        else []
                    )
                )
            ),
            None,
        )
        if match is None:
            return None
        return {
            "image_url": self._image_url(match),
            "release_date": match.get("release_date"),
            "spotify_url": self._spotify_url(match),
        }
