import csv
import datetime as dt
import gzip
import json
from pathlib import Path
import tempfile
import unittest

from tools import traffic_observe as observe


TWO_HOURS = dt.timezone(dt.timedelta(hours=2))
DOMAIN = frozenset({"ogo.ua"})


class TrafficObserverTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)

    def test_reads_gzip_and_partial_days_with_timezone_conversion(self):
        first = self.root / "access.log.gz"
        prefix = '192.0.2.4 - - [04/Dec/2026:22:'
        with gzip.open(first, "wt", encoding="utf-8") as handle:
            handle.write(prefix + '01:03 +0000] "GET /example-article/ HTTP/2.0" '
                                   '200 1200 "-" "Firefox/100.0" backend=1 pr=\n')
            handle.write('bad line\n')
        start = dt.datetime(2026, 12, 5, tzinfo=TWO_HOURS)
        days, malformed = observe.parse_archives(
            [first], {}, start, start + dt.timedelta(days=1), TWO_HOURS, DOMAIN)
        day = days[start.date()]
        self.assertEqual((day.rows, day.backend, day.bytes_sent, malformed), (1, 1, 1200, 1))
        report = observe.daily_report(day, start.date(), TWO_HOURS, {},
                                     observe.NetworkRanges(None), DOMAIN, {})
        self.assertTrue(report["partial"])
        self.assertEqual(report["first"], "2026-12-05T00:01:03+02:00")

    def test_replacement_supersedes_monthly_day(self):
        base, replacement = self.root / "month.log", self.root / "day.log"
        def line(day, hour):
            return f'::1 - - [{day}/Dec/2026:{hour}:00:00 +0200] "GET / HTTP/2" 200 1 "-" "-" backend=0\n'
        base.write_text(line("04", "23") + line("05", "00"), encoding="utf-8")
        replacement.write_text(line("05", "01") + line("05", "02"), encoding="utf-8")
        start = dt.datetime(2026, 12, 4, tzinfo=TWO_HOURS)
        end = start + dt.timedelta(days=2)
        with self.assertRaisesRegex(ValueError, "two input archives"):
            observe.parse_archives([base, replacement], {}, start, end, TWO_HOURS, DOMAIN)
        days, _ = observe.parse_archives([base], {}, start, end, TWO_HOURS, DOMAIN,
            {dt.date(2026, 12, 5): replacement})
        self.assertEqual([days[dt.date(2026, 12, n)].rows for n in (4, 5)], [1, 2])

    def test_combines_multiple_signals_and_checks_crawler_origin(self):
        (self.root / "google.json").write_text(json.dumps(
            {"prefixes": [{"ipv6Prefix": "2001:db8:1::/48"}]}), encoding="utf-8")
        networks = observe.NetworkRanges(self.root)
        day = observe.Day()
        shared = observe.EXACT_158
        for index in range(60):
            row = observe.Opening(index*9, f"192.0.2.{index+1}", shared,
                                 f"/test-article-{index}/", "-", 800, True)
            day.openings.append(row)
        for index in range(16):
            row = observe.Opening(index*2, "198.51.100.2", "Firefox/100.0",
                                 f"/second-page-{index}/", "-", 900, True)
            day.openings.append(row)
        day.openings.extend([
            observe.Opening(999, "198.51.100.1", shared, "/ordinary-article/", "https://example.org", 1, True),
            observe.Opening(999, "2001:db8:1::1", "Googlebot/2.1", "/ordinary-article/", "-", 1, True),
            observe.Opening(999, "2001:db8:2::1", "Googlebot/2.1", "/ordinary-article/", "-", 1, True),
        ])
        counts = observe.classify(day, networks, DOMAIN)
        self.assertEqual({row.category for row in day.openings[:60]}, {"suspicious"})
        self.assertEqual({row.category for row in day.openings[60:76]}, {"high_confidence_automation"})
        self.assertEqual([row.category for row in day.openings[-3:]],
                         ["undetermined", "verified_search_crawler", "undetermined"])
        self.assertEqual(counts["claimed_automation"], 1)

    def test_companions_require_same_origin_ip_agent_and_window(self):
        log = self.root / "day.log"
        prefix = '192.0.2.1 - - [05/Dec/2026:12:00:'
        body = [
            '00 +0200] "GET /example-article/ HTTP/2" 200 100 "-" "Firefox/100.0" backend=1',
            '01 +0200] "GET /style.css HTTP/2" 200 75 "https://ogo.ua/example-article/" "Firefox/100.0" backend=0',
            '02 +0200] "GET /wp-json/pvc/v1/increase/1,1,2 HTTP/2" 200 55 "https://ogo.ua/example-article/" "Firefox/100.0" backend=1',
            '03 +0200] "GET /private.css HTTP/2" 200 500 "https://unrelated.test/example-article/" "Firefox/100.0" backend=0',
            '30 +0200] "GET /later.js HTTP/2" 200 100 "https://ogo.ua/example-article/" "Firefox/100.0" backend=0',
        ]
        log.write_text("".join(prefix + line + "\n" for line in body), encoding="utf-8")
        start = dt.datetime(2026, 12, 5, tzinfo=TWO_HOURS)
        days, _ = observe.parse_archives([log], {}, start, start + dt.timedelta(days=1), TWO_HOURS, DOMAIN)
        day = days[start.date()]
        stats = observe.report_group(day.openings, day, observe.NetworkRanges(None), {},
                                     start.date(), TWO_HOURS)
        self.assertEqual(stats["linked_pvc_id_occurrences"], 2)
        self.assertEqual(stats["linked_unique_pvc_calls"], 1)
        self.assertEqual(stats["associated_static_bytes_gross"], 75)
        self.assertEqual(len(day.openings), 1)

    def test_redirection_groups_old_routes_without_ip(self):
        path = self.root / "redirection.csv"
        with path.open("w", newline="", encoding="utf-8") as file:
            rows = csv.writer(file)
            rows.writerow(["date", "source", "ip", "referrer", "useragent"])
            rows.writerow(["2026-12-05 04:05:06", "/tags/12", "", "", observe.EXACT_158])
            rows.writerow(["2026-12-05 04:05:07", "/?utm_medium=extra&p=4", "", "", "test"])
        start = dt.datetime(2026, 12, 5, tzinfo=TWO_HOURS)
        audit = observe.RedirectionAudit(path, start, start + dt.timedelta(days=1), DOMAIN)
        second = int((start + dt.timedelta(hours=4, minutes=5, seconds=6)).timestamp())
        audit.observe(second, "/tags/12", observe.EXACT_158, "-", 404)
        data = audit.results()
        self.assertEqual(data[start.date()], {
            "all": 2, "exact_profile": 1, "numeric_tag": 1, "numeric_post": 1,
            "http_404": 1, "exact_profile_http_404": 1, "unmatched": 1,
        })


if __name__ == "__main__":
    unittest.main()
