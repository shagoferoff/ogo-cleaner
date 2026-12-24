"""Reconcile manual gzip exports into a single local calendar day."""
import argparse
import datetime as dt
import gzip
import hashlib
import json
import os
import tempfile
import zlib
from collections import Counter
from pathlib import Path
from zoneinfo import ZoneInfo

from traffic_observe import LOG, timestamp_origin


def row_epoch(match):
    day, hour, minute, second, offset = match.group(2, 3, 4, 5, 6)
    try:
        clock = dt.time(int(hour), int(minute), int(second))
        return int(timestamp_origin(day, offset)) + clock.hour * 3600 + clock.minute * 60 + clock.second
    except (KeyError, ValueError):
        return None


def bounds(day, zone):
    return tuple(int(dt.datetime.combine(d, dt.time(), zone).timestamp())
                 for d in (day, day + dt.timedelta(days=1)))


def format_time(epoch, zone):
    return dt.datetime.fromtimestamp(epoch, zone).isoformat()


def missing_ranges(start, end, covered, zone):
    gaps = []
    for minute in range(start // 60, end // 60):
        if minute in covered:
            continue
        if gaps and gaps[-1][1] == minute:
            gaps[-1][1] += 1
        else:
            gaps.append([minute, minute + 1])
    return [[format_time(a * 60, zone), format_time(b * 60, zone)] for a, b in gaps]


def reconcile(inputs, day, zone, output, closed=False):
    """Keep the maximum observed multiplicity of each exact log line."""
    if not inputs:
        raise ValueError("provide at least one archive")
    if any(source.resolve() == output.resolve()
           or (output.exists() and source.samefile(output)) for source in inputs):
        raise ValueError("output must be separate from source archives")
    start, end = bounds(day, zone)
    previous, _ = bounds(day - dt.timedelta(days=1), zone)
    _, following = bounds(day + dt.timedelta(days=1), zone)
    emitted = Counter()
    covered = set()
    reports = []
    edge = Counter()
    rows = 0
    malformed = 0
    first = last = None
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=output.parent, suffix=".part", delete=False) as staged:
        temporary = Path(staged.name)
    try:
        with gzip.open(temporary, "wb", compresslevel=3) as target:
            for source in inputs:
                seen = Counter()
                source_report = dict.fromkeys((
                    "target_rows", "already_present", "added_rows", "malformed",
                    "previous_day_rows", "following_day_rows", "other_days_rows",
                    "new_first_minute", "new_last_minute"), 0)
                opener = gzip.open if source.suffix.lower() == ".gz" else open
                with opener(source, "rb") as stream:
                    for raw in stream:
                        line = raw.rstrip(b"\r\n")
                        matched = LOG.match(line.decode("utf-8", errors="replace"))
                        epoch = row_epoch(matched) if matched else None
                        if epoch is None:
                            malformed += 1
                            source_report["malformed"] += 1
                            continue
                        if not start <= epoch < end:
                            field = ("previous_day_rows" if previous <= epoch < start else
                                     "following_day_rows" if end <= epoch < following else "other_days_rows")
                            source_report[field] += 1
                            continue
                        source_report["target_rows"] += 1
                        key = hashlib.sha256(line).digest()
                        seen[key] += 1
                        if seen[key] <= emitted[key]:
                            source_report["already_present"] += 1
                            continue
                        emitted[key] += 1
                        rows += 1
                        source_report["added_rows"] += 1
                        first = epoch if first is None else min(first, epoch)
                        last = epoch if last is None else max(last, epoch)
                        covered.add(epoch // 60)
                        if epoch < start + 60:
                            source_report["new_first_minute"] += 1
                            edge["first_minute"] += 1
                        if epoch >= end - 60:
                            source_report["new_last_minute"] += 1
                            edge["last_minute"] += 1
                        target.write(line + b"\n")
                source_report["distinct_target_rows"] = len(seen)
                reports.append(source_report)
        os.replace(temporary, output)
    finally:
        temporary.unlink(missing_ok=True)
    gaps = missing_ranges(start, end, covered, zone)
    # Minute coverage is traffic evidence, not proof of provider completeness.
    return {
        "day": day.isoformat(), "timezone": str(zone),
        "status": "partial" if gaps else "closed_with_coverage" if closed else "coverage_unconfirmed",
        "operator_confirmed_closed": closed, "expected_minutes": (end - start) // 60,
        "observed_minutes": len(covered), "missing_minute_ranges": gaps,
        "rows": rows, "malformed_source_rows": malformed, "sources": reports,
        "first": None if first is None else format_time(first, zone),
        "last": None if last is None else format_time(last, zone),
        "boundary_rows": dict(edge),
        "overlapping_rows_removed": sum(report["already_present"] for report in reports),
        "identity_limitation": "Exact lines across replicas use maximum multiplicity. "
                               "Changed lines and independent request streams cannot be reconciled by identity.",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archives", type=Path, nargs="+", help="Same-site replicas, daily or monthly")
    parser.add_argument("--day", type=dt.date.fromisoformat, required=True)
    parser.add_argument("--timezone", default="Europe/Kyiv")
    parser.add_argument("--out", type=Path, required=True, help="Private output filename ending in .gz")
    parser.add_argument("--closed", action="store_true", help="Operator independently confirmed rotation")
    args = parser.parse_args()
    if args.out.suffix.lower() != ".gz":
        parser.error("--out must end in .gz")
    try:
        report = reconcile(args.archives, args.day, ZoneInfo(args.timezone), args.out, args.closed)
    except (OSError, EOFError, ValueError, zlib.error) as error:
        parser.exit(2, f"Import failed: {type(error).__name__}\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
