"""Read-only REST API for the local listening-history warehouse."""

from __future__ import annotations

import os
import re
import unicodedata
from contextlib import asynccontextmanager
from datetime import date, datetime, time, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, AsyncGenerator, Literal

import duckdb
from fastapi import FastAPI, HTTPException, Query
from dotenv import load_dotenv

from backend.ingest import DEFAULT_DB_PATH, ensure_schema
from backend.spotify_catalog import SpotifyCatalogClient, SpotifyCatalogError

load_dotenv()
DB_PATH = Path(os.environ.get("LISTENING_DB_PATH", str(DEFAULT_DB_PATH))).expanduser()


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncGenerator[None, None]:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with duckdb.connect(str(DB_PATH)) as connection:
        connection.execute("SET TimeZone = 'UTC'")
        ensure_schema(connection)
    yield


app = FastAPI(
    title="Listening History Analytics API",
    description=(
        "Local, read-only analytics for Spotify-style streaming history. "
        "Raw IP addresses are never returned by this API."
    ),
    version="0.1.0",
    lifespan=lifespan,
)


def _connect(read_only: bool = True) -> duckdb.DuckDBPyConnection:
    if not DB_PATH.exists():
        raise HTTPException(
            status_code=503,
            detail=f"Analytics database not found at {DB_PATH}. Run the ingest command first.",
        )
    try:
        connection = duckdb.connect(str(DB_PATH), read_only=read_only)
        connection.execute("SET TimeZone = 'UTC'")
        return connection
    except duckdb.Error as error:
        raise HTTPException(status_code=503, detail=f"Could not open database: {error}") from error


def _where_dates(
    start_date: date | None, end_date: date | None
) -> tuple[str, list[datetime]]:
    if start_date and end_date and end_date < start_date:
        raise HTTPException(status_code=422, detail="end_date must be on or after start_date.")
    conditions: list[str] = []
    params: list[datetime] = []
    if start_date:
        conditions.append("played_at >= ?")
        params.append(datetime.combine(start_date, time.min, tzinfo=timezone.utc))
    if end_date:
        conditions.append("played_at < ?")
        params.append(
            datetime.combine(end_date + timedelta(days=1), time.min, tzinfo=timezone.utc)
        )
    return (" WHERE " + " AND ".join(conditions) if conditions else ""), params


def _records(
    sql: str,
    params: list[Any] | None = None,
) -> list[dict[str, Any]]:
    with _connect() as connection:
        result = connection.execute(sql, params or [])
        columns = [column[0] for column in result.description]
        return [dict(zip(columns, row)) for row in result.fetchall()]


_TRACK_VERSION_LABEL = (
    r"(?:live(?:\s+version)?|remix|remaster(?:ed)?(?:\s+\d{4})?"
    r"|\d{4}\s+remaster(?:ed)?|radio\s+edit)"
)
_TRACK_VERSION_SUFFIX = re.compile(
    rf"\s*(?:\({_TRACK_VERSION_LABEL}\)|\[{_TRACK_VERSION_LABEL}\]"
    rf"|[-\u2013\u2014]\s*{_TRACK_VERSION_LABEL})\s*$",
    re.IGNORECASE,
)


def _normalise_track_title(title: str) -> tuple[str, str, bool]:
    """Return a display title, matching key, and whether a version suffix was removed."""
    display_title = unicodedata.normalize("NFKC", title).strip()
    base_title = display_title
    while True:
        shortened_title = _TRACK_VERSION_SUFFIX.sub("", base_title).strip()
        if shortened_title == base_title:
            break
        base_title = shortened_title

    match_title = re.sub(r"[^\w\s]", "", base_title, flags=re.UNICODE)
    match_key = " ".join(match_title.casefold().split())
    if not match_key:
        match_key = " ".join(display_title.casefold().split())
    return base_title or display_title, match_key, base_title != display_title


def _apply_date_filter(
    sql: str, start_date: date | None, end_date: date | None
) -> tuple[str, list[datetime]]:
    where, params = _where_dates(start_date, end_date)
    if where:
        sql += where
    return sql, params


@app.get("/api/v1/health")
def health() -> dict[str, Any]:
    records = _records("SELECT COUNT(*) AS event_count FROM events")
    return {"ok": True, "event_count": records[0]["event_count"]}


@app.get("/api/v1/summary")
def summary(
    start_date: date | None = None,
    end_date: date | None = None,
) -> dict[str, Any]:
    sql = """
        SELECT
            COUNT(*) AS play_events,
            COUNT(DISTINCT artist_name) AS unique_artists,
            COUNT(DISTINCT content_uri) AS unique_items,
            ROUND(COALESCE(SUM(ms_played), 0) / 3600000.0, 2) AS listening_hours,
            MIN(played_at) AS first_played_at,
            MAX(played_at) AS last_played_at
        FROM events
    """
    sql, params = _apply_date_filter(sql, start_date, end_date)
    return _records(sql, params)[0]


@app.get("/api/v1/analytics/yearly")
def yearly(
    start_date: date | None = None,
    end_date: date | None = None,
) -> list[dict[str, Any]]:
    sql = """
        SELECT
            YEAR(played_at) AS year,
            COUNT(*) AS play_events,
            ROUND(COALESCE(SUM(ms_played), 0) / 3600000.0, 2) AS listening_hours,
            COUNT(DISTINCT content_uri) AS unique_items,
            COUNT(DISTINCT artist_name) AS unique_artists
        FROM events
    """
    sql, params = _apply_date_filter(sql, start_date, end_date)
    sql += " GROUP BY year ORDER BY year"
    return _records(sql, params)


@app.get("/api/v1/analytics/top-artists")
def top_artists(
    limit: int = Query(default=20, ge=1, le=100),
    start_date: date | None = None,
    end_date: date | None = None,
) -> list[dict[str, Any]]:
    sql = """
        SELECT
            artist_name,
            COUNT(*) AS play_events,
            ROUND(COALESCE(SUM(ms_played), 0) / 3600000.0, 2) AS listening_hours,
            COUNT(DISTINCT content_uri) AS unique_items
        FROM events
        WHERE artist_name IS NOT NULL
    """
    date_where, params = _where_dates(start_date, end_date)
    if date_where:
        sql += " AND " + date_where.removeprefix(" WHERE ")
    sql += " GROUP BY artist_name ORDER BY listening_hours DESC, play_events DESC LIMIT ?"
    params.append(limit)
    return _records(sql, params)


@app.get("/api/v1/analytics/top-tracks")
def top_tracks(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    sort_by: Literal["play_events", "listening_hours"] = "play_events",
    start_date: date | None = None,
    end_date: date | None = None,
) -> list[dict[str, Any]]:
    sql = """
        SELECT
            content_name AS track_name,
            artist_name,
            COUNT(*) AS play_events,
            COALESCE(SUM(ms_played), 0) AS total_ms_played
        FROM events
        WHERE content_type = 'track' AND content_name IS NOT NULL
    """
    date_where, params = _where_dates(start_date, end_date)
    if date_where:
        sql += " AND " + date_where.removeprefix(" WHERE ")
    sql += " GROUP BY content_name, artist_name ORDER BY play_events DESC, track_name, artist_name"

    grouped_tracks: dict[tuple[str, str], dict[str, Any]] = {}
    for row in _records(sql, params):
        display_title, title_key, removed_version = _normalise_track_title(row["track_name"])
        artist_name = row["artist_name"] or "Unknown artist"
        artist_key = " ".join(
            unicodedata.normalize("NFKC", artist_name).casefold().split()
        )
        key = (title_key, artist_key)
        punctuation_count = sum(
            not character.isalnum() and not character.isspace()
            for character in display_title
        )
        display_rank = (
            removed_version,
            punctuation_count,
            -row["play_events"],
            display_title.casefold(),
            display_title,
        )
        track = grouped_tracks.get(key)
        if track is None:
            track = {
                "track_name": display_title,
                "artist_name": artist_name,
                "play_events": 0,
                "total_ms_played": 0,
                "_display_rank": display_rank,
            }
            grouped_tracks[key] = track
        elif display_rank < track["_display_rank"]:
            track["track_name"] = display_title
            track["_display_rank"] = display_rank
        track["play_events"] += row["play_events"]
        track["total_ms_played"] += row["total_ms_played"]

    if sort_by == "listening_hours":
        ordered_tracks = sorted(
            grouped_tracks.values(),
            key=lambda track: (
                -track["total_ms_played"],
                -track["play_events"],
                track["track_name"].casefold(),
                track["artist_name"].casefold(),
            ),
        )
    else:
        ordered_tracks = sorted(
            grouped_tracks.values(),
            key=lambda track: (
                -track["play_events"],
                -track["total_ms_played"],
                track["track_name"].casefold(),
                track["artist_name"].casefold(),
            ),
        )
    return [
        {
            "track_name": track["track_name"],
            "artist_name": track["artist_name"],
            "play_events": track["play_events"],
            "listening_hours": round(track["total_ms_played"] / 3600000.0, 2),
        }
        for track in ordered_tracks[offset : offset + limit]
    ]


@app.get("/api/v1/analytics/by-country")
def by_country(
    start_date: date | None = None,
    end_date: date | None = None,
) -> list[dict[str, Any]]:
    sql = """
        SELECT
            COALESCE(country, 'Unknown') AS country,
            COUNT(*) AS play_events,
            ROUND(COALESCE(SUM(ms_played), 0) / 3600000.0, 2) AS listening_hours,
            COUNT(DISTINCT artist_name) AS unique_artists
        FROM events
    """
    sql, params = _apply_date_filter(sql, start_date, end_date)
    sql += " GROUP BY country ORDER BY play_events DESC"
    return _records(sql, params)


@app.get("/api/v1/analytics/by-device")
def by_device(
    start_date: date | None = None,
    end_date: date | None = None,
) -> list[dict[str, Any]]:
    sql = """
        SELECT
            COALESCE(device, 'Unknown') AS device,
            COUNT(*) AS play_events,
            ROUND(COALESCE(SUM(ms_played), 0) / 3600000.0, 2) AS listening_hours,
            COUNT(DISTINCT artist_name) AS unique_artists
        FROM events
    """
    sql, params = _apply_date_filter(sql, start_date, end_date)
    sql += " GROUP BY device ORDER BY play_events DESC"
    return _records(sql, params)


@app.get("/api/v1/analytics/by-location-period")
def by_location_period(
    start_date: date | None = None,
    end_date: date | None = None,
) -> list[dict[str, Any]]:
    sql = """
        SELECT
            COALESCE(location_period, 'Unassigned') AS location_period,
            COUNT(*) AS play_events,
            ROUND(COALESCE(SUM(ms_played), 0) / 3600000.0, 2) AS listening_hours,
            COUNT(DISTINCT artist_name) AS unique_artists
        FROM events
    """
    sql, params = _apply_date_filter(sql, start_date, end_date)
    sql += " GROUP BY location_period ORDER BY play_events DESC"
    return _records(sql, params)


@app.get("/api/v1/analytics/by-ip-city")
def by_ip_city(
    start_date: date | None = None,
    end_date: date | None = None,
) -> list[dict[str, Any]]:
    sql = """
        SELECT
            COALESCE(ip_city, 'Unknown') AS city,
            COALESCE(ip_region, 'Unknown') AS region,
            COUNT(*) AS play_events,
            ROUND(COALESCE(SUM(ms_played), 0) / 3600000.0, 2) AS listening_hours,
            COUNT(DISTINCT artist_name) AS unique_artists
        FROM events
        WHERE ip_city IS NOT NULL
    """
    date_where, params = _where_dates(start_date, end_date)
    if date_where:
        sql += " AND " + date_where.removeprefix(" WHERE ")
    sql += " GROUP BY city, region ORDER BY play_events DESC"
    return _records(sql, params)


@lru_cache(maxsize=1)
def _spotify_client(client_id: str, client_secret: str) -> SpotifyCatalogClient:
    return SpotifyCatalogClient(client_id, client_secret)


@app.get("/api/v1/spotify/enrichment")
def spotify_enrichment(
    limit: int = Query(default=8, ge=1, le=10),
    start_date: date | None = None,
    end_date: date | None = None,
) -> dict[str, Any]:
    client_id = os.environ.get("SPOTIFY_CLIENT_ID", "").strip()
    client_secret = os.environ.get("SPOTIFY_CLIENT_SECRET", "").strip()
    if not client_id or not client_secret:
        return {
            "enabled": False,
            "message": (
                "Add SPOTIFY_CLIENT_ID and SPOTIFY_CLIENT_SECRET to your local .env "
                "file, then restart the API to show Spotify artwork."
            ),
            "artists": [],
            "albums": [],
        }

    artist_sql = """
        SELECT
            artist_name,
            COUNT(*) AS play_events,
            ROUND(COALESCE(SUM(ms_played), 0) / 3600000.0, 2) AS listening_hours
        FROM events
        WHERE artist_name IS NOT NULL AND TRIM(artist_name) <> ''
    """
    date_where, artist_params = _where_dates(start_date, end_date)
    if date_where:
        artist_sql += " AND " + date_where.removeprefix(" WHERE ")
    artist_sql += (
        " GROUP BY artist_name ORDER BY listening_hours DESC, play_events DESC LIMIT ?"
    )
    artist_params.append(limit)

    album_sql = """
        SELECT
            album_name,
            artist_name,
            COUNT(*) AS play_events,
            ROUND(COALESCE(SUM(ms_played), 0) / 3600000.0, 2) AS listening_hours
        FROM events
        WHERE album_name IS NOT NULL AND TRIM(album_name) <> ''
            AND artist_name IS NOT NULL AND TRIM(artist_name) <> ''
    """
    date_where, album_params = _where_dates(start_date, end_date)
    if date_where:
        album_sql += " AND " + date_where.removeprefix(" WHERE ")
    album_sql += (
        " GROUP BY album_name, artist_name "
        "ORDER BY listening_hours DESC, play_events DESC LIMIT ?"
    )
    album_params.append(limit)

    artists = _records(artist_sql, artist_params)
    albums = _records(album_sql, album_params)
    client = _spotify_client(client_id, client_secret)
    try:
        enriched_artists = [
            {
                **row,
                **(client.find_artist(row["artist_name"]) or {}),
            }
            for row in artists
        ]
        enriched_albums = [
            {
                **row,
                **(client.find_album(row["album_name"], row["artist_name"]) or {}),
            }
            for row in albums
        ]
    except SpotifyCatalogError as error:
        raise HTTPException(
            status_code=502,
            detail=f"Spotify catalog lookup failed: {error}",
        ) from error

    return {
        "enabled": True,
        "message": None,
        "artists": enriched_artists,
        "albums": enriched_albums,
    }


@app.get("/api/v1/events")
def events(
    start_date: date | None = None,
    end_date: date | None = None,
    limit: int = Query(default=5000, ge=1, le=10000),
    offset: int = Query(default=0, ge=0),
) -> list[dict[str, Any]]:
    sql = """
        SELECT
            played_at,
            content_name,
            content_type,
            artist_name,
            album_name,
            content_uri,
            ms_played,
            country,
            device,
            skipped,
            reason_start,
            reason_end,
            location_period,
            ip_city,
            ip_region
        FROM events
    """
    sql, params = _apply_date_filter(sql, start_date, end_date)
    sql += " ORDER BY played_at LIMIT ? OFFSET ?"
    params.extend((limit, offset))
    return _records(sql, params)
