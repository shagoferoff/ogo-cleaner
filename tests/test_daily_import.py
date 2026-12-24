import datetime as dt
import gzip
import sys
import tempfile
import unittest
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from daily_import import bounds, reconcile


def row(stamp, target="/sample-article/"):
    return (f'192.0.2.1 - - [{stamp}] "GET {target} HTTP/1.1" 200 5 "-" "test"\n'
            .encode())


class DailyImportTest(unittest.TestCase):
    def test_boundaries_and_replica_multiplicity(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            day = dt.date(2026, 12, 22)
            previous = row("21/Dec/2026:23:59:59 +0200")
            leading = row("22/Dec/2026:00:00:00 +0200")
            repeat = row("22/Dec/2026:00:01:00 +0200")
            trailing = row("22/Dec/2026:23:59:59 +0200")
            following = row("23/Dec/2026:00:00:00 +0200")
            a, b, out = [base / n for n in ("a.gz", "b.gz", "out.gz")]
            a.write_bytes(gzip.compress(repeat + repeat + trailing + following))
            b.write_bytes(gzip.compress(previous + leading + repeat + trailing + following))
            info = reconcile([a, b, a], day, ZoneInfo("Europe/Kyiv"), out, closed=True)

            self.assertEqual(gzip.decompress(out.read_bytes()).splitlines(),
                             (repeat + repeat + trailing + leading).splitlines())
            self.assertEqual(info["rows"], 4)
            self.assertEqual(info["sources"][1]["new_first_minute"], 1)
            self.assertEqual(info["sources"][0]["following_day_rows"], 1)
            self.assertEqual(info["sources"][1]["previous_day_rows"], 1)
            self.assertEqual(info["overlapping_rows_removed"], 5)
            self.assertEqual(info["status"], "partial")
            self.assertEqual(info["missing_minute_ranges"],
                             [["2026-12-22T00:02:00+02:00", "2026-12-22T23:59:00+02:00"]])

    def test_failed_gzip_preserves_existing_artifact(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "broken.gz"
            target = Path(folder) / "existing.gz"
            source.write_bytes(gzip.compress(row("22/Dec/2026:10:00:00 +0200"))[:-5])
            target.write_bytes(b"previous")
            with self.assertRaises(EOFError):
                reconcile([source], dt.date(2026, 12, 22), ZoneInfo("Europe/Kyiv"), target)
            self.assertEqual(target.read_bytes(), b"previous")
            self.assertEqual(list(Path(folder).glob("*.part")), [])

    def test_calendar_day_uses_dst_bounds(self):
        zone = ZoneInfo("Europe/Kyiv")
        for day, hours in ((dt.date(2026, 3, 29), 23), (dt.date(2026, 10, 25), 25)):
            start, end = bounds(day, zone)
            self.assertEqual(end - start, hours * 3600)
