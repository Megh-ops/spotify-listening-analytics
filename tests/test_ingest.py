import json
import tempfile
import unittest
from datetime import timezone
from pathlib import Path

import duckdb

from backend.ingest import ingest_directory


class IngestTests(unittest.TestCase):
    def test_imports_supported_aliases_without_storing_raw_ip(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            source = root / "input"
            source.mkdir()
            payload = [
                {
                    "endTime": "2025-03-01 09:30",
                    "trackName": "Example song",
                    "artistName": "Example artist",
                    "trackUri": "spotify:track:abc",
                    "msPlayed": 120000,
                    "country": "in",
                    "platform": "Mobile",
                    "ipAddress": "192.0.2.10",
                    "skipped": False,
                }
            ]
            (source / "history.json").write_text(json.dumps(payload), encoding="utf-8")
            database = root / "analytics.duckdb"

            imported = ingest_directory(
                source,
                database,
                naive_timezone_name="Asia/Kolkata",
            )

            self.assertEqual(imported, 1)
            with duckdb.connect(str(database), read_only=True) as connection:
                row = connection.execute(
                    "SELECT content_name, artist_name, country, device, played_at FROM events"
                ).fetchone()
                columns = {
                    result[0]
                    for result in connection.execute("DESCRIBE events").fetchall()
                }
            self.assertEqual(row[:4], ("Example song", "Example artist", "IN", "Mobile"))
            self.assertEqual(row[4].astimezone(timezone.utc).hour, 4)
            self.assertNotIn("ip_addr", columns)
            self.assertNotIn("ip_address", columns)

    def test_location_periods_are_optional_and_repeat_ingest_replaces_data(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            source = root / "input"
            source.mkdir()
            (source / "history.json").write_text(
                json.dumps(
                    [
                        {
                            "ts": "2025-06-15T12:00:00Z",
                            "master_metadata_track_name": "Song",
                            "master_metadata_album_artist_name": "Artist",
                            "ms_played": 60000,
                        }
                    ]
                ),
                encoding="utf-8",
            )
            periods = root / "locations.json"
            periods.write_text(
                json.dumps(
                    [{"location": "Home", "start": "2025-01-01", "end": "2025-12-31"}]
                ),
                encoding="utf-8",
            )
            database = root / "analytics.duckdb"

            self.assertEqual(ingest_directory(source, database, periods), 1)
            self.assertEqual(ingest_directory(source, database, periods), 1)

            with duckdb.connect(str(database), read_only=True) as connection:
                result = connection.execute(
                    "SELECT COUNT(*), MIN(location_period) FROM events"
                ).fetchone()
            self.assertEqual(result, (1, "Home"))

    def test_ip_lookup_requires_explicit_consent_and_local_database(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            source = root / "input"
            source.mkdir()
            (source / "history.json").write_text("[]", encoding="utf-8")

            with self.assertRaisesRegex(ValueError, "requires a local GeoLite2"):
                ingest_directory(
                    source,
                    root / "analytics.duckdb",
                    allow_ip_geolocation=True,
                )


if __name__ == "__main__":
    unittest.main()
