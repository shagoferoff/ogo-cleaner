import datetime as dt
import gzip
import sys
import tempfile
import unittest
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from shield_simulate import identity, match_rules, simulate
from traffic_observe import Opening


class TestNetworks:
    def crawler(self, ip, user_agent):
        return "google" if ip == "192.0.2.2" and "Googlebot" in user_agent else None

    def resolve(self, ip):
        country = "SG" if ip in {"192.0.2.2", "192.0.2.3"} else "UA"
        return country, "unknown", ""


class ShieldSimulationTest(unittest.TestCase):
    def test_strict_sweep_and_verified_identity_exclusion(self):
        date = dt.date(2026, 12, 22)
        with tempfile.TemporaryDirectory() as folder:
            archive = Path(folder) / "sample.gz"
            with gzip.open(archive, "wt", encoding="utf-8") as stream:
                for second in range(16):
                    for ip, suffix in (("192.0.2.1", ""), ("192.0.2.2", " Googlebot/2.1"),
                                       ("192.0.2.3", " OGO-TechCheck/1")):
                        stream.write(
                            f'{ip} - - [22/Dec/2026:12:00:{second:02d} +0200] '
                            f'"GET /historical-item-{second}/ HTTP/1.1" 200 9 "-" '
                            f'"Chrome/116.0.0.0{suffix}" backend=1 \n'
                        )
            result = simulate([archive], date, ZoneInfo("Europe/Kyiv"), TestNetworks(), {})
        strict = result["rules"]["strict_sweep"]
        self.assertEqual(strict["openings"], 16)
        self.assertEqual(strict["country"], {"UA": 16})
        self.assertEqual(strict["identity_exclusions"],
                         {"verified_google": 16, "ogo_marker_unverified": 16})
        self.assertEqual(result["geographic_replay"]["SG"]["article_200"], 32)
        self.assertIsNone(result["confirmed_ogo_impact"])

    def test_distributed_pvc_requires_repeated_windows_and_companions(self):
        class DigitalOcean(TestNetworks):
            def resolve(self, ip):
                return "US", "14061", "DigitalOcean"

        day = dt.date(2026, 12, 22)
        rows = []
        catalog = {}
        companions = {}
        for window in range(2):
            for n in range(12):
                path = f"/archived-article-{n}/"
                agent = "Chrome/152.0.0.0"
                ip = f"192.0.2.{10+n}"
                epoch = window * 1800 + n
                rows.append(Opening(epoch, ip, agent, path, "-", 1, True))
                catalog[path] = (n, dt.date(2020, 1, 1))
                companions.setdefault((ip, agent, path), []).append((epoch, {n}, 1, "/", "-"))
        network = DigitalOcean()
        self.assertEqual(len(match_rules(rows, day, catalog, network, companions)["repeat_pvc"]), 24)
        self.assertFalse(match_rules(rows[:12], day, catalog, network, companions)["repeat_pvc"])
        self.assertFalse(match_rules(rows, day, catalog, network, {})["repeat_pvc"])

    def test_integration_identity_claims_are_conservative(self):
        network = TestNetworks()
        self.assertEqual(identity("198.51.100.1", "facebookexternalhit/1.1", network),
                         "social_preview_claim")
        self.assertEqual(identity("198.51.100.1", "AdsBot-Google", network), "advertising_claim")
        self.assertEqual(identity("198.51.100.1", "Googlebot/2.1", network), "crawler_or_automation_claim")
