import datetime as dt
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from collections import Counter
from zoneinfo import ZoneInfo

from tools import editorial_ranking as ranking
from tools import traffic_observe as observe


class EditorialRankingTest(unittest.TestCase):
    def test_counts_batch_ids_once_and_adjusts_only_referring_post(self):
        day = observe.Day()
        url = "/wp-json/pvc/v1/increase/7,7,8"
        ref = "https://ogo.ua/first-article/"
        opened = observe.Opening(10, "test", "ua", "/first-article/", "-", 12, True,
                                 "high_confidence_automation")
        day.openings.append(opened)
        day.pvc_calls[11, "test", "ua", url, ref, 3] += 1
        day.companions["test", "ua", opened.path].append((11, {7, 8}, 3, url, ref))
        baseline, narrow, broad = ranking.adjustments(day, {opened.path: (7, None)})
        self.assertEqual(baseline, {7: 1, 8: 1})
        self.assertEqual(narrow, {7: 1})
        self.assertEqual(broad, {7: 1})

        # A repeated indistinguishable hit cannot be attributed one-to-one.
        day.pvc_calls[11, "test", "ua", url, ref, 3] += 1
        baseline, narrow, broad = ranking.adjustments(day, {opened.path: (7, None)})
        self.assertEqual(baseline, {7: 2, 8: 2})
        self.assertFalse(narrow)
        self.assertFalse(broad)

    def test_two_identical_openings_in_same_second_keep_the_increment(self):
        day = observe.Day()
        path = "/first-article/"
        url = "/wp-json/pvc/v1/increase/7"
        ref = "https://ogo.ua" + path
        for _ in range(2):
            day.openings.append(observe.Opening(
                10, "test", "ua", path, "-", 12, True, "high_confidence_automation"
            ))
        day.pvc_calls[11, "test", "ua", url, ref, 3] = 1
        day.companions["test", "ua", path].append((11, {7}, 3, url, ref))
        observed, narrow, broad = ranking.adjustments(day, {path: (7, None)})
        self.assertEqual(observed, {7: 1})
        self.assertFalse(narrow)
        self.assertFalse(broad)

    def test_actual_export_requires_independent_daily_totals_and_closed_days(self):
        with tempfile.TemporaryDirectory() as folder:
            csv_path, manifest = (Path(folder) / name for name in ("daily.csv", "daily.json"))
            raw = b"date,post_id,views\n2026-12-10,7,11\n"
            csv_path.write_bytes(raw)
            zone = ZoneInfo("UTC")
            a, b = dt.date(2026, 12, 10), dt.date(2026, 12, 11)
            record = {
                "schema": 1, "timezone": "UTC", "exported_at": "2026-12-12T01:00:00+00:00",
                "sha256": hashlib.sha256(raw).hexdigest(),
                "days": {a.isoformat(): {"rows": 1, "views": 11}, b.isoformat(): {"rows": 0, "views": 0}},
            }

            def validate():
                manifest.write_text(json.dumps(record), encoding="utf-8")
                return ranking.read_actual(csv_path, manifest, [a, b], zone)

            self.assertEqual(validate(), {a: {7: 11}, b: {}})
            # The CSV has a Dec 10 row and matches its hash, but is truncated.
            record["days"][a.isoformat()] = {"rows": 2, "views": 17}
            with self.assertRaisesRegex(ValueError, "source row and view totals"):
                validate()
            record["days"][a.isoformat()] = {"rows": 1, "views": 12}
            with self.assertRaisesRegex(ValueError, "source row and view totals"):
                validate()
            record["days"][a.isoformat()] = {"rows": 1, "views": 11}
            record["exported_at"] = "2026-12-11T23:59:59+00:00"
            with self.assertRaisesRegex(ValueError, "predates the close"):
                validate()
            record["exported_at"] = "2026-12-12T01:00:00+00:00"
            del record["days"][b.isoformat()]
            with self.assertRaisesRegex(ValueError, "lacks daily control"):
                validate()
            csv_path.write_bytes(raw.replace(b",11", b",12"))
            with self.assertRaisesRegex(ValueError, "checksum"):
                validate()

    def test_actual_is_used_and_adjustment_is_capped_per_day(self):
        a, b = dt.date(2026, 12, 10), dt.date(2026, 12, 11)
        reports = {
            a: (Counter({1: 99}), Counter({1: 2}), Counter({1: 5})),
            b: (Counter({1: 99}), Counter(), Counter()),
        }
        actual = {a: Counter({1: 1}), b: Counter({1: 7})}
        rows = list(ranking.ranking_rows(reports, {"/published/": (1, None)}, actual))
        self.assertEqual(rows, [[1, "/published/", 8, 7, 7, 1, 1, 1]])


if __name__ == "__main__":
    unittest.main()
