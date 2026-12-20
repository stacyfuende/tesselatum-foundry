from __future__ import annotations

import tempfile
import unittest
import zipfile
from datetime import date
from pathlib import Path

from route_intelligence import audit


class RouteAuditTests(unittest.TestCase):
    def feed(self, path: Path, overrides: dict[str, str] | None = None) -> None:
        data = {
            "agency.txt": (
                "agency_id,agency_name,agency_url,agency_timezone\n"
                "a,Demo,https://example.org,Africa/Nairobi\n"
            ),
            "routes.txt": (
                "route_id,agency_id,route_short_name,route_long_name,route_type\n"
                "r1,a,1,North,3\n"
                "r2,a,2,South,3\n"
                "r3,a,3,East,3\n"
            ),
            "trips.txt": (
                "route_id,service_id,trip_id\n"
                "r1,wk,t1\n"
                "r2,wk,t2\n"
                "r3,wk,t3\n"
                "r3,we,t4\n"
            ),
            "calendar.txt": (
                "service_id,monday,tuesday,wednesday,thursday,friday,"
                "saturday,sunday,start_date,end_date\n"
                "wk,1,1,1,1,1,0,0,20260101,20261231\n"
                "we,0,0,0,0,0,1,1,20260101,20261231\n"
            ),
            "calendar_dates.txt": "service_id,date,exception_type\n",
            "stops.txt": (
                "stop_id,stop_name,stop_lat,stop_lon\n"
                "s1,Central,-1.0,36.0\n"
                "s2,Market,-1.1,36.1\n"
                "s3,Terminal,-1.2,36.2\n"
            ),
            "stop_times.txt": (
                "trip_id,arrival_time,departure_time,stop_id,stop_sequence\n"
                "t1,08:00:00,08:00:00,s1,1\n"
                "t1,08:10:00,08:10:00,s2,2\n"
                "t2,08:00:00,08:00:00,s2,1\n"
                "t2,08:10:00,08:10:00,s3,2\n"
                "t3,08:00:00,08:00:00,s3,1\n"
                "t3,08:10:00,08:10:00,s1,2\n"
                "t4,09:00:00,09:00:00,s1,1\n"
            ),
        }

        if overrides:
            data.update(overrides)

        with zipfile.ZipFile(path, "w") as archive:
            for name, content in data.items():
                archive.writestr(name, content)

    def test_weekday_graph_and_shared_stops(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            feed_path = Path(directory) / "feed.zip"
            self.feed(feed_path)

            result = audit(feed_path, date(2026, 12, 18))

            self.assertEqual(result["summary"]["active_trip_count"], 3)
            self.assertEqual(result["summary"]["route_graph_component_count"], 1)
            self.assertEqual(result["summary"]["largest_component_routes"], 3)
            self.assertEqual(result["summary"]["isolated_routes"], 0)
            shared_stop = next(
                stop for stop in result["stops"] if stop["stop_id"] == "s2"
            )
            self.assertEqual(shared_stop["route_degree"], 2)

    def test_weekend_service_calendar(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            feed_path = Path(directory) / "feed.zip"
            self.feed(feed_path)

            result = audit(feed_path, date(2026, 12, 19))

            self.assertEqual(result["summary"]["active_trip_count"], 1)
            self.assertEqual(result["summary"]["routes_with_stop_times"], 1)
            self.assertEqual(result["summary"]["isolated_routes"], 1)

    def test_summary_records_exact_feed_identity(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            feed_path = Path(directory) / "feed.zip"
            self.feed(feed_path)

            result = audit(feed_path, date(2026, 12, 18))
            summary = result["summary"]

            self.assertEqual(summary["input_size_bytes"], feed_path.stat().st_size)
            self.assertEqual(len(summary["input_sha256"]), 64)
            self.assertIn("routes.txt", summary["gtfs_files"])
            self.assertIn("stop_times.txt", summary["gtfs_files"])

    def test_duplicate_route_primary_key_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            feed_path = Path(directory) / "feed.zip"
            self.feed(feed_path, {
                "routes.txt": (
                    "route_id,agency_id,route_short_name,route_long_name,route_type\n"
                    "r1,a,1,North,3\n"
                    "r2,a,2,South,3\n"
                    "r3,a,3,East,3\n"
                    "r1,a,duplicate,Duplicate,3\n"
                ),
            })

            with self.assertRaisesRegex(ValueError, "duplicate route_id"):
                audit(feed_path, date(2026, 12, 18))

    def test_trip_with_unknown_route_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            feed_path = Path(directory) / "feed.zip"
            self.feed(feed_path, {
                "trips.txt": (
                    "route_id,service_id,trip_id\n"
                    "missing,wk,t1\n"
                    "r2,wk,t2\n"
                    "r3,wk,t3\n"
                    "r3,we,t4\n"
                ),
            })

            with self.assertRaisesRegex(ValueError, "references unknown route_id"):
                audit(feed_path, date(2026, 12, 18))

    def test_stop_time_with_unknown_stop_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            feed_path = Path(directory) / "feed.zip"
            self.feed(feed_path, {
                "stop_times.txt": (
                    "trip_id,arrival_time,departure_time,stop_id,stop_sequence\n"
                    "t1,08:00:00,08:00:00,missing,1\n"
                    "t1,08:10:00,08:10:00,s2,2\n"
                    "t2,08:00:00,08:00:00,s2,1\n"
                    "t2,08:10:00,08:10:00,s3,2\n"
                    "t3,08:00:00,08:00:00,s3,1\n"
                    "t3,08:10:00,08:10:00,s1,2\n"
                    "t4,09:00:00,09:00:00,s1,1\n"
                ),
            })

            with self.assertRaisesRegex(ValueError, "references unknown stop_id"):
                audit(feed_path, date(2026, 12, 18))

    def test_missing_core_file_fails(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            feed_path = Path(directory) / "bad.zip"
            with zipfile.ZipFile(feed_path, "w") as archive:
                archive.writestr("routes.txt", "route_id\nr1\n")

            with self.assertRaises(ValueError):
                audit(feed_path, date(2026, 12, 19))

    def test_duplicate_archive_member_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            feed_path = Path(directory) / "feed.zip"
            self.feed(feed_path)

            with zipfile.ZipFile(feed_path, "a") as archive:
                archive.writestr(
                    "routes.txt",
                    "route_id,agency_id,route_short_name,route_long_name,route_type\\n"
                    "shadow,a,x,Shadow,3\\n",
                )

            with self.assertRaisesRegex(ValueError, "duplicate member names"):
                audit(feed_path, date(2026, 12, 18))


if __name__ == "__main__":
    unittest.main()
