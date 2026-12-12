"""Compare observed and adjusted Page View Count rankings from local data."""

import argparse
from collections import Counter, defaultdict
import csv
import datetime as dt
import hashlib
import io
import json
from pathlib import Path
from zoneinfo import ZoneInfo

if __package__:
    from . import traffic_observe as observer
else:
    import traffic_observe as observer


NARROW = {"high_confidence_automation", "verified_search_crawler"}
SENSITIVITY = NARROW | {"suspicious"}
PROFILE_MARKERS = {"chrome158_linux_direct", "chrome152_digitalocean"}


def adjustments(day, catalog):
    links = defaultdict(list)
    for opened in day.openings:
        # Keep ambiguous paths ambiguous even if only one candidate is flagged.
        calls = {
            (second, opened.ip, opened.ua, target, referrer, size)
            for second, ids, size, target, referrer in observer.stats_near(opened, day.companions)
            if ids
        }
        for key in calls:
            links[key].append(opened)

    observed = Counter()
    narrow = Counter()
    broad = Counter()
    for key, count in day.pvc_calls.items():
        match = observer.PVC.fullmatch(key[3])
        ids = {int(raw_id) for raw_id in match[1].split(",")}
        for post_id in ids:
            observed[post_id] += count
        candidates = links.get(key, ())
        if count != 1 or len(candidates) != 1:
            continue
        opened = candidates[0]
        catalog_id = catalog.get(opened.path, (None,))[0]
        if catalog_id not in ids:
            continue
        if opened.category in NARROW:
            narrow[catalog_id] += 1
        if opened.category in SENSITIVITY or opened.profile in PROFILE_MARKERS:
            broad[catalog_id] += 1
    return observed, narrow, broad


def read_actual(path, manifest, dates, tz):
    raw = path.read_bytes()
    controls = json.loads(manifest.read_text(encoding="utf-8-sig"))
    if not isinstance(controls, dict) or controls.get("schema") != 1:
        raise ValueError("unsupported PVC export manifest schema")
    if controls.get("timezone") != tz.key:
        raise ValueError("PVC export timezone differs from the ranking timezone")
    if controls.get("sha256") != hashlib.sha256(raw).hexdigest():
        raise ValueError("PVC CSV checksum differs from the export manifest")
    exported_at = dt.datetime.fromisoformat(controls.get("exported_at", ""))
    expected = controls.get("days")
    if exported_at.utcoffset() is None or not isinstance(expected, dict):
        raise ValueError("PVC manifest needs a timezone-aware export timestamp and daily controls")
    days = defaultdict(Counter)
    with io.StringIO(raw.decode("utf-8-sig"), newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames != ["date", "post_id", "views"]:
            raise ValueError("PVC CSV header must be date,post_id,views")
        for row in reader:
            date = dt.date.fromisoformat(row["date"])
            post_id = int(row["post_id"])
            views = int(row["views"])
            if post_id <= 0 or views < 0 or post_id in days[date]:
                raise ValueError("actual PVC rows need one nonnegative value per date and post_id")
            days[date][post_id] = views
    required = {date.isoformat() for date in dates}
    if required - expected.keys() or {date.isoformat() for date in days} - expected.keys():
        raise ValueError("PVC export lacks daily control totals for the requested dates or CSV rows")
    for key, counts in expected.items():
        date = dt.date.fromisoformat(key)
        close = dt.datetime.combine(date + dt.timedelta(days=1), dt.time(), tz)
        if exported_at < close:
            raise ValueError(f"{key}: PVC export predates the close of the reporting day")
        if not isinstance(counts, dict) or any(type(counts.get(k)) is not int for k in ("rows", "views")):
            raise ValueError(f"{key}: PVC manifest needs integer rows and views totals")
        if (len(days[date]), sum(days[date].values())) != (counts["rows"], counts["views"]):
            raise ValueError(f"{key}: PVC CSV does not match source row and view totals")
    return {date: days[date] for date in dates}


def ranking_rows(reports, catalog, actual=None):
    paths = {post_id: path for path, (post_id, _) in catalog.items()}
    totals = [Counter(), Counter(), Counter()]
    for date, (observed, narrow, broad) in reports.items():
        baseline = observed if actual is None else actual[date]
        totals[0].update(baseline)
        totals[1].update(baseline - narrow)
        totals[2].update(baseline - broad)
    ordered = [sorted((ident for ident, count in series.items() if ident in paths and count > 0),
                      key=lambda ident: (-series[ident], ident)) for series in totals]
    positions = [{ident: rank for rank, ident in enumerate(items, 1)} for items in ordered]
    # Include the union of the three top-30 sets so a new entrant is auditable.
    for ident in dict.fromkeys(ident for items in ordered for ident in items[:30]):
        yield [ident, paths[ident], *(series[ident] for series in totals),
               *(ranks.get(ident, "") for ranks in positions)]


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("logs", type=Path, nargs="+", help="Access-log archives for disjoint local dates")
    cli.add_argument("--through-day", required=True, type=dt.date.fromisoformat)
    cli.add_argument("--posts", required=True, type=Path)
    cli.add_argument("--networks", type=Path)
    cli.add_argument("--timezone", default="Europe/Kyiv")
    cli.add_argument("--actual", type=Path, help="Complete daily PVC export: date,post_id,views")
    cli.add_argument("--actual-manifest", type=Path, help="Independent daily PVC export controls")
    cli.add_argument("--out-dir", required=True, type=Path)
    args = cli.parse_args()

    tz = ZoneInfo(args.timezone)
    dates = [args.through_day - dt.timedelta(days=6-i) for i in range(7)]
    start = dt.datetime.combine(dates[0], dt.time(), tz)
    stop = dt.datetime.combine(args.through_day + dt.timedelta(days=1), dt.time(), tz)
    if bool(args.actual) != bool(args.actual_manifest):
        cli.error("--actual and --actual-manifest must be supplied together")
    try:
        actual = read_actual(args.actual, args.actual_manifest, dates, tz) if args.actual else None
    except (OSError, ValueError, KeyError, TypeError) as exc:
        cli.error(f"invalid actual PVC export: {exc}")
    catalog = observer.read_catalog(args.posts)
    networks = observer.NetworkRanges(args.networks)
    domains = frozenset({"ogo.ua", "www.ogo.ua"})
    days, _ = observer.parse_archives(args.logs, catalog, start, stop, tz, domains)
    reports = {}
    for date in dates:
        day = days.get(date)
        first = dt.datetime.combine(date, dt.time(), tz)
        next_day = dt.datetime.combine(date + dt.timedelta(days=1), dt.time(), tz)
        minutes = int((next_day.timestamp() - first.timestamp()) / 60)
        if day is None or len(day.by_minute) < minutes:
            cli.error(f"{date}: an archive with full minute coverage is required")
        observer.classify(day, networks, domains)
        reports[date] = adjustments(day, catalog)

    args.out_dir.mkdir(parents=True, exist_ok=True)
    baseline_label = "actual_pvc_views" if actual is not None else "observed_pvc_http_200"
    for label, subset in (("day", {dates[-1]: reports[dates[-1]]}), ("week", reports)):
        with (args.out_dir / f"top30-{args.through_day}-{label}.csv").open(
                "w", encoding="utf-8-sig", newline="") as handle:
            output = csv.writer(handle)
            output.writerow(["post_id", "path", baseline_label, "adjusted_conservative",
                             "adjusted_sensitivity", "rank_baseline", "rank_conservative", "rank_sensitivity"])
            output.writerows(ranking_rows(subset, catalog, actual))


if __name__ == "__main__":
    main()
