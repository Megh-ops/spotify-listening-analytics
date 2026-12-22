"""Import Spotify-style streaming-history JSON into a local DuckDB database."""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import duckdb

LOGGER = logging.getLogger(__name__)
PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB_PATH = PROJECT_ROOT / "data" / "analytics.duckdb"

TABLE_SCHEMA = """
    event_id VARCHAR PRIMARY KEY,
    played_at TIMESTAMPTZ,
    content_name VARCHAR,
    content_type VARCHAR,
    artist_name VARCHAR,
    album_name VARCHAR,
    content_uri VARCHAR,
    ms_played BIGINT,
    country VARCHAR,
    device VARCHAR,
    skipped BOOLEAN,
    reason_start VARCHAR,
    reason_end VARCHAR,
    location_period VARCHAR,
    ip_city VARCHAR,
    ip_region VARCHAR,
    source_file VARCHAR
"""

TIMESTAMP_KEYS = ("ts", "endTime", "end_time", "played_at", "timestamp")
NAME_KEYS = (
    "master_metadata_track_name",
    "trackName",
    "track_name",
    "episode_name",
    "episodeName",
    "audiobook_title",
    "audiobookTitle",
    "title",
)
ARTIST_KEYS = (
    "master_metadata_album_artist_name",
    "artistName",
    "artist_name",
    "episode_show_name",
    "show_name",
    "showName",
)
ALBUM_KEYS = ("master_metadata_album_album_name", "albumName", "album_name")
URI_KEYS = (
    "spotify_track_uri",
    "trackUri",
    "track_uri",
    "spotify_episode_uri",
    "episode_uri",
    "audiobook_uri",
)
IP_KEYS = ("ip_addr", "ipAddress", "ip_address")


def ensure_schema(connection: duckdb.DuckDBPyConnection) -> None:
    """Create the analytics table when the database is new."""
    connection.execute(f"CREATE TABLE IF NOT EXISTS events ({TABLE_SCHEMA})")


def _first_value(record: dict[str, Any], keys: tuple[str, ...]) -> Any:
    for key in keys:
        value = record.get(key)
        if value is not None and value != "":
            return value
    return None


def _as_text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    text = str(value).strip()
    return text or None


def _as_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(float(value))
    except (TypeError, ValueError, OverflowError):
        return None


def _as_bool(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return bool(value)
    normalized = str(value).strip().lower()
    if normalized in {"true", "1", "yes"}:
        return True
    if normalized in {"false", "0", "no"}:
        return False
    return None


def _parse_timestamp(value: Any, naive_timezone: ZoneInfo) -> datetime | None:
    if value is None:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=naive_timezone)
    return parsed.astimezone(timezone.utc)


def _load_records(path: Path) -> list[dict[str, Any]]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(f"Could not read valid JSON from {path}: {error}") from error

    if isinstance(payload, list):
        records = payload
    elif isinstance(payload, dict):
        records = None
        for key in ("items", "data", "events", "streaming_history", "playbacks"):
            candidate = payload.get(key)
            if isinstance(candidate, list):
                records = candidate
                break
        if records is None and any(key in payload for key in TIMESTAMP_KEYS):
            records = [payload]
        if records is None:
            raise ValueError(
                f"{path} is JSON, but does not contain a recognized list of "
                "streaming records or a single timestamped record."
            )
    else:
        raise ValueError(f"{path} must contain a JSON array or object.")

    if not all(isinstance(record, dict) for record in records):
        raise ValueError(f"{path} contains entries that are not JSON objects.")
    return records


def _load_location_periods(path: Path | None) -> list[dict[str, Any]]:
    if path is None:
        return []
    try:
        periods = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(f"Could not read location periods from {path}: {error}") from error
    if not isinstance(periods, list):
        raise ValueError("The location-periods file must contain a JSON array.")

    validated: list[dict[str, Any]] = []
    for index, period in enumerate(periods):
        if not isinstance(period, dict):
            raise ValueError(f"Location period {index} must be a JSON object.")
        try:
            label = str(period["location"]).strip()
            start = date.fromisoformat(str(period["start"]))
            end = date.fromisoformat(str(period["end"]))
        except (KeyError, ValueError) as error:
            raise ValueError(
                f"Location period {index} needs location, start and end values "
                "using YYYY-MM-DD dates."
            ) from error
        if not label or end < start:
            raise ValueError(f"Location period {index} has an invalid label or date range.")
        validated.append({"location": label, "start": start, "end": end})
    return validated


def _period_label(
    played_at: datetime | None, periods: list[dict[str, Any]]
) -> str | None:
    if played_at is None:
        return None
    played_on = played_at.date()
    for period in periods:
        if period["start"] <= played_on <= period["end"]:
            return period["location"]
    return None


def _lookup_ip_location(reader: Any, ip_address: str | None) -> tuple[str | None, str | None]:
    if reader is None or not ip_address:
        return None, None
    from geoip2.errors import AddressNotFoundError

    try:
        response = reader.city(ip_address)
    except (AddressNotFoundError, ValueError, OSError):
        return None, None
    city = response.city.name
    region = response.subdivisions.most_specific.name
    return city, region


def _normalise_record(
    record: dict[str, Any],
    source_file: str,
    row_number: int,
    location_periods: list[dict[str, Any]],
    geoip_reader: Any,
    naive_timezone: ZoneInfo,
) -> tuple[Any, ...] | None:
    content_name = _as_text(_first_value(record, NAME_KEYS))
    artist_name = _as_text(_first_value(record, ARTIST_KEYS))
    content_uri = _as_text(_first_value(record, URI_KEYS))
    if not content_name and not content_uri:
        return None

    played_at = _parse_timestamp(_first_value(record, TIMESTAMP_KEYS), naive_timezone)
    content_type = "track"
    if record.get("episode_name") or record.get("episodeName"):
        content_type = "episode"
    elif record.get("audiobook_title") or record.get("audiobookTitle"):
        content_type = "audiobook"

    device = _first_value(record, ("platform", "device", "device_name"))
    if isinstance(device, dict):
        device = device.get("name") or device.get("model") or device
    country = _as_text(_first_value(record, ("conn_country", "country", "country_code")))
    if country:
        country = country.upper()

    ip_address = None
    if geoip_reader is not None:
        ip_address = _as_text(_first_value(record, IP_KEYS))
    ip_city, ip_region = _lookup_ip_location(geoip_reader, ip_address)

    event = {
        "played_at": played_at.isoformat() if played_at else None,
        "content_name": content_name,
        "content_type": content_type,
        "artist_name": artist_name,
        "album_name": _as_text(_first_value(record, ALBUM_KEYS)),
        "content_uri": content_uri,
        "ms_played": _as_int(_first_value(record, ("ms_played", "msPlayed", "duration_ms"))),
        "country": country,
        "device": _as_text(device),
        "skipped": _as_bool(record.get("skipped")),
        "reason_start": _as_text(record.get("reason_start") or record.get("reasonStart")),
        "reason_end": _as_text(record.get("reason_end") or record.get("reasonEnd")),
        "location_period": _period_label(played_at, location_periods),
        "ip_city": ip_city,
        "ip_region": ip_region,
        "source_file": source_file,
    }
    fingerprint = json.dumps(event, sort_keys=True, ensure_ascii=False, default=str)
    event_id = hashlib.sha256(
        f"{source_file}:{row_number}:{fingerprint}".encode("utf-8")
    ).hexdigest()

    return (
        event_id,
        played_at,
        event["content_name"],
        event["content_type"],
        event["artist_name"],
        event["album_name"],
        event["content_uri"],
        event["ms_played"],
        event["country"],
        event["device"],
        event["skipped"],
        event["reason_start"],
        event["reason_end"],
        event["location_period"],
        event["ip_city"],
        event["ip_region"],
        source_file,
    )


def ingest_directory(
    source_dir: Path,
    db_path: Path,
    location_periods_path: Path | None = None,
    allow_ip_geolocation: bool = False,
    geoip_db_path: Path | None = None,
    naive_timezone_name: str = "UTC",
) -> int:
    """Replace the local dataset from JSON files in a directory."""
    if allow_ip_geolocation and geoip_db_path is None:
        raise ValueError(
            "--allow-ip-geolocation requires a local GeoLite2 City .mmdb database."
        )
    if not allow_ip_geolocation and geoip_db_path is not None:
        raise ValueError(
            "Pass --allow-ip-geolocation explicitly before using a GeoIP database."
        )
    try:
        naive_timezone = ZoneInfo(naive_timezone_name)
    except ZoneInfoNotFoundError as error:
        raise ValueError(f"Unknown timezone: {naive_timezone_name}") from error

    source_dir = source_dir.expanduser().resolve()
    if not source_dir.is_dir():
        raise ValueError(f"Input directory does not exist: {source_dir}")
    json_files = sorted(source_dir.glob("*.json"))
    if not json_files:
        raise ValueError(f"No .json files found directly inside {source_dir}")

    periods = _load_location_periods(location_periods_path)
    geoip_reader = None
    if allow_ip_geolocation:
        try:
            from geoip2.database import Reader
        except ImportError as error:
            raise RuntimeError(
                "Install requirements.txt to enable optional local GeoIP lookup."
            ) from error
        if geoip_db_path is None or not geoip_db_path.is_file():
            raise ValueError(f"GeoIP database file not found: {geoip_db_path}")
        geoip_reader = Reader(str(geoip_db_path))
        LOGGER.warning(
            "IP geolocation consent is enabled. IPs are looked up locally and are "
            "not stored or sent to a network service."
        )

    rows: list[tuple[Any, ...]] = []
    try:
        for path in json_files:
            records = _load_records(path)
            for row_number, record in enumerate(records):
                normalised = _normalise_record(
                    record,
                    path.name,
                    row_number,
                    periods,
                    geoip_reader,
                    naive_timezone,
                )
                if normalised is not None:
                    rows.append(normalised)
    finally:
        if geoip_reader is not None:
            geoip_reader.close()

    db_path = db_path.expanduser().resolve()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with duckdb.connect(str(db_path)) as connection:
        connection.execute("SET TimeZone = 'UTC'")
        ensure_schema(connection)
        connection.execute("CREATE TEMP TABLE staged_events AS SELECT * FROM events WHERE FALSE")
        if rows:
            placeholders = ", ".join("?" for _ in range(17))
            connection.executemany(
                f"INSERT INTO staged_events VALUES ({placeholders})",
                rows,
            )
        connection.execute("BEGIN TRANSACTION")
        try:
            connection.execute("DELETE FROM events")
            connection.execute("INSERT INTO events SELECT * FROM staged_events")
            connection.execute("COMMIT")
        except Exception:
            connection.execute("ROLLBACK")
            raise

    return len(rows)


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Import Spotify-style streaming-history JSON into DuckDB."
    )
    parser.add_argument("--input-dir", type=Path, required=True)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB_PATH)
    parser.add_argument("--location-periods", type=Path)
    parser.add_argument(
        "--naive-timezone",
        default="UTC",
        help="Timezone for timestamps without an offset (default: UTC; e.g. Asia/Kolkata).",
    )
    parser.add_argument(
        "--allow-ip-geolocation",
        action="store_true",
        help=(
            "Explicitly consent to local IP lookup with a user-supplied GeoLite2 "
            "database. Raw IP addresses are not stored or transmitted."
        ),
    )
    parser.add_argument("--geoip-db", type=Path)
    return parser.parse_args()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    args = _parse_args()
    count = ingest_directory(
        args.input_dir,
        args.db,
        args.location_periods,
        args.allow_ip_geolocation,
        args.geoip_db,
        args.naive_timezone,
    )
    print(f"Imported {count:,} listening events into {args.db.expanduser().resolve()}")


if __name__ == "__main__":
    main()
