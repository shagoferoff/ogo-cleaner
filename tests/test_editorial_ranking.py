import datetime as dt
import unittest
from collections import Counter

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
