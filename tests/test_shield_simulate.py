import datetime as dt
import gzip
import sys
import tempfile
import unittest
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from shield_simulate import simulate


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
