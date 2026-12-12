"""Read-only, local analysis of OGO access-log exports."""

import argparse
import bisect
import csv
import datetime as dt
import gzip
import ipaddress
import json
import re
import statistics
import tempfile
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from urllib.parse import unquote, urlsplit
from zoneinfo import ZoneInfo


LOG = re.compile(
    r'^(\S+) \S+ \S+ \[(\d\d/[A-Za-z]{3}/\d{4}):(\d\d):(\d\d):(\d\d) ([+-]\d{4})\] '
    r'"(\S+) (\S+) HTTP/[^"]+" (\d{3}) (\d+|-) "([^"]*)" "([^"]*)"(.*)$'
)
ARTICLE = re.compile(r"/[a-z0-9][a-z0-9-]{11,}/")
CHROME = re.compile(r"\bChrome/(\d+)(?:\.\d+){3}\b")
CLIENT = re.compile(r"\b(?:HeadlessChrome|Firefox|Edg|OPR|Version)/", re.I)
BOT = re.compile(r"bot|spider|crawler|facebookexternalhit|slackbot|discordbot|telegrambot|twitterbot|adsbot|GoogleOther|Google-InspectionTool|python-requests|curl/", re.I)
GOOGLE = re.compile(r"\bGooglebot(?:-Image|-Video|-News)?/", re.I)
BING = re.compile(r"\bbingbot/", re.I)
ASSET = re.compile(r"\.(?:css|js|jpe?g|png|webp|avif|gif|svg|ico|woff2?|ttf)$", re.I)
PVC = re.compile(r"^/wp-json/pvc/v1/increase/(\d+(?:,\d+)*)/?$")
EXACT_158 = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
             "Chrome/158.0.0.0 Safari/537.36")
UNATTRIBUTED = frozenset({"", "-"})
PROTECTED = re.compile(r"Googlebot|AdsBot|Mediapartners-Google|Google-InspectionTool|GoogleOther|"
                       r"bingbot|BingPreview|adidxbot|facebookexternalhit|Facebot|Meta-External"
                       r"|Twitterbot|LinkedInBot|Pinterestbot|TelegramBot|Discordbot|Slackbot|"
                       r"WhatsApp|SkypeUriPreview|Applebot", re.I)
EXCLUDED = ("/wp-", "/post-sitemap", "/page-sitemap", "/robots", "/favicon")
MONTHS = {month: i for i, month in enumerate(
    "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(), 1
)}


@lru_cache(maxsize=256)
def timestamp_origin(day, offset):
    offset_sign = 1 if offset.startswith("+") else -1
    minutes = (int(offset[1:3]) * 60 + int(offset[3:])) * offset_sign
    number, month, year = day.split("/")
    return dt.datetime(int(year), MONTHS[month], int(number),
                       tzinfo=dt.timezone(dt.timedelta(minutes=minutes))).timestamp()


def read_text(path):
    if path.suffix.lower() == ".gz":
        return gzip.open(path, "rt", encoding="utf-8", errors="replace")
    return path.open(encoding="utf-8", errors="replace")


def path_of(target):
    path = target.split("?", 1)[0]
    if path.startswith(("http://", "https://")):
        path = urlsplit(path).path
    return unquote(path).rstrip("/") + "/"


def article_path(target, catalog):
    path = path_of(target)
    return path if path in catalog or (
        ARTICLE.fullmatch(path) and not path.startswith(EXCLUDED)
    ) else None


def referee_path(referrer, domains):
    if referrer.startswith("/"):
        return path_of(referrer)
    if not referrer.startswith(("https://", "http://")):
        return None
    try:
        parsed = urlsplit(referrer)
    except ValueError:
        return None
    return path_of(parsed.path) if parsed.hostname in domains else None


class NetworkRanges:
    def __init__(self, directory):
        self.tables = {}
        self.verified = {}
        if directory is None:
            return
        for kind in ("country", "asn"):
            for version in (4, 6):
                path = directory / f"{kind}{version}.csv"
                if not path.exists():
                    continue
                with path.open(encoding="utf-8-sig", newline="") as handle:
                    rows = [
                        (int(ipaddress.ip_address(lo)), int(ipaddress.ip_address(hi)), fields)
                        for lo, hi, *fields in csv.reader(handle)
                    ]
                self.tables[kind, version] = ([item[0] for item in rows], rows)
        for crawler in ("google", "bing"):
            source = directory / f"{crawler}.json"
            if source.exists():
                prefixes = json.loads(source.read_text(encoding="utf-8"))["prefixes"]
                self.verified[crawler] = [
                    ipaddress.ip_network(network)
                    for prefix in prefixes for network in prefix.values()
                ]

    @lru_cache(maxsize=200000)
    def resolve(self, ip):
        try:
            address = ipaddress.ip_address(ip)
        except ValueError:
            return "unknown", "unknown", ""
        fields = []
        for kind, fallback in (("country", ["unknown"]), ("asn", ["unknown", ""])):
            starts, rows = self.tables.get((kind, address.version), ([], []))
            number = int(address)
            index = bisect.bisect_right(starts, number) - 1
            fields.extend(rows[index][2] if index >= 0 and number <= rows[index][1] else fallback)
        return fields[0], fields[1], fields[2]

    @lru_cache(maxsize=20000)
    def crawler(self, ip, user_agent):
        provider = "google" if GOOGLE.search(user_agent) else (
            "bing" if BING.search(user_agent) else None
        )
        if provider is None:
            return None
        try:
            address = ipaddress.ip_address(ip)
        except ValueError:
            return None
        return provider if any(address in item for item in self.verified.get(provider, ())) else None


@dataclass
class Opening:
    second: int
    ip: str
    ua: str
    path: str
    referrer: str
    size: int
    backend: bool
    category: str = "undetermined"
    profile: str = "other"


@dataclass
class Day:
    first: int | None = None
    last: int | None = None
    rows: int = 0
    bytes_sent: int = 0
    backend: int = 0
    by_minute: Counter = field(default_factory=Counter)
    openings: list = field(default_factory=list)
    companions: dict = field(default_factory=lambda: defaultdict(list))
    pvc_calls: Counter = field(default_factory=Counter)
    protected: Counter = field(default_factory=Counter)
    errors: Counter = field(default_factory=Counter)


def is_support(path):
    return bool(ASSET.search(path))


def parse_archives(paths, catalog, start, stop, tz, domains, replacements=None, redirection=None):
    replacements = replacements or {}
    days = defaultdict(Day)
    begin = int(start.timestamp())
    end = int(stop.timestamp())
    malformed = 0
    epoch_day = None
    for path, only_day in [(path, None) for path in paths] + [
            (path, date) for date, path in replacements.items()]:
        file_days = set()
        previous_interval = None
        with read_text(path) as source:
            for line in source:
                m = LOG.match(line)
                if m is None:
                    malformed += 1
                    continue
                ip, date, hour, minute, second, offset, method, url, status, size, ref, ua, extra = m.groups()
                epoch = int(timestamp_origin(date, offset)) + int(hour) * 3600 + int(minute) * 60 + int(second)
                if not begin <= epoch < end:
                    continue
                if epoch_day is None or not epoch_day[0] <= epoch < epoch_day[1]:
                    day_date = dt.datetime.fromtimestamp(epoch, tz).date()
                    midnight = dt.datetime.combine(day_date, dt.time(), tz)
                    next_midnight = dt.datetime.combine(day_date + dt.timedelta(days=1), dt.time(), tz)
                    epoch_day = (int(midnight.timestamp()), int(next_midnight.timestamp()), day_date)
                date_key = epoch_day[2]
                if (only_day is None and date_key in replacements) or (only_day and date_key != only_day):
                    continue
                if previous_interval is None or previous_interval[0] != date_key:
                    day = days[date_key]
                    if date_key not in file_days and day.first is not None:
                        raise ValueError(f"two input archives cover {date_key}; choose one with --replace-day")
                    file_days.add(date_key)
                    previous_interval = (date_key, day)
                day = previous_interval[1]
                day.first = epoch if day.first is None else min(day.first, epoch)
                day.last = epoch if day.last is None else max(day.last, epoch)
                day.rows += 1
                day.by_minute[epoch // 60] += 1
                if redirection and ua in redirection.agents:
                    redirection.observe(epoch, url, ua, ref, int(status))
                amount = int(size) if size != "-" else 0
                backend = " backend=1 " in extra + " "
                day.bytes_sent += amount
                day.backend += backend
                protection = PROTECTED.search(ua)
                if protection:
                    day.protected[protection[0].lower(), int(status)] += 1
                if method != "GET":
                    continue
                path_no_query = url.split("?", 1)[0]
                pvc = PVC.fullmatch(path_no_query)
                if pvc and status == "200" and backend:
                    ids = frozenset(int(value) for value in pvc[1].split(","))
                    day.pvc_calls[epoch, ip, ua, path_no_query, ref, amount] += 1
                else:
                    ids = None
                if status in {"200", "304"} and (ids or is_support(path_no_query)):
                    ref_path = referee_path(ref, domains)
                    if ref_path and article_path(ref_path, catalog):
                        day.companions[ip, ua, ref_path].append((epoch, ids, amount, path_no_query, ref))
                elif status == "200" and (article := article_path(url, catalog)):
                    day.openings.append(Opening(epoch, ip, ua, article, ref, amount, backend))
                elif status in {"301", "302", "404", "410"}:
                    route = legacy_route(url)
                    if route:
                        day.errors[route, status] += 1
    return days, malformed


def normalize_logged_target(url, domains):
    if url.startswith(("http://", "https://")):
        try:
            parsed = urlsplit(url)
        except ValueError:
            return unquote(url)
        if parsed.hostname in domains:
            return unquote(parsed.path + (f"?{parsed.query}" if parsed.query else ""))
    return unquote(url)


def legacy_route(url):
    path = url.split("?", 1)[0]
    if re.fullmatch(r"/tags/\d+/?", path):
        return "numeric_tag"
    if path == "/" and re.search(r"[?&]p=\d+(?:&|$)", url):
        return "numeric_post"
    if re.fullmatch(r"/articles/view/\d{4}-\d{2}-\d{2}/\d+\.html/?", path):
        return "legacy_article"
    return None


def stats_near(opening, companions):
    end = opening.second + 15
    return [item for item in companions.get((opening.ip, opening.ua, opening.path), ())
            if opening.second <= item[0] <= end]


def report_group(records, day, networks, catalog, calendar_day, tz):
    countries = Counter()
    owners = Counter()
    intervals = []
    ages = Counter()
    paths = Counter()
    ips = defaultdict(list)
    sequences = defaultdict(list)
    os_and_browser = Counter()
    hours = Counter()
    matched_assets = matched_counter = asset_bytes = 0
    calls = {}
    backend = sum(record.backend for record in records)
    minute = Counter()
    for row in records:
        ips[row.ip].append(row.second)
        sequences[row.ip, row.ua].append((row.second, row.path))
        hours[dt.datetime.fromtimestamp(row.second, tz).strftime("%H%z")] += 1
        chrome = CHROME.search(row.ua)
        version = "Chrome " + chrome[1] if chrome else ("Firefox" if "Firefox/" in row.ua else "other")
        os_name = next((name for name in ("Android","Windows","Linux","Macintosh","iPhone")
                        if name in row.ua), "other")
        os_and_browser[(version, os_name)] += 1
        paths[row.path] += 1
        country, asn, org = networks.resolve(row.ip)
        countries[country] += 1
        owners[(asn, org)] += 1
        minute[row.second // 60] += 1
        if row.path in catalog:
            published = catalog[row.path][1]
            if published is not None:
                age = (calendar_day - published).days
                label = ("after_log_day" if age < 0 else "0–7d" if age <= 7 else
                         "8–30d" if age <= 30 else "31–365d" if age <= 365 else ">365d")
                ages[label] += 1
        children = stats_near(row, day.companions)
        matched_assets += any(child[1] is None for child in children)
        matched_counter += any(child[1] is not None for child in children)
        asset_bytes += sum(child[2] for child in children if child[1] is None)
        for second, ids, size, target, ref in children:
            if ids:
                calls[second, row.ip, row.ua, target, ref, size] = ids
    for times in ips.values():
        times.sort()
        intervals.extend(second - first for first, second in zip(times, times[1:]))
    adjacent_change = adjacent_same = 0
    for items in sequences.values():
        items.sort()
        for (a, old), (b, new) in zip(items, items[1:]):
            if b-a <= 60:
                adjacent_same += old == new
                adjacent_change += old != new
    cohort_times = sorted(row.second for row in records)
    return {
        "quick_url_changes": adjacent_change, "quick_url_repeats": adjacent_same,
        "top_os_and_browser": [[version, os_name, n]
                               for (version, os_name), n in os_and_browser.most_common(8)],
        "opens_by_local_hour": dict(hours),
        "opens": len(records), "catalogued": sum(row.path in catalog for row in records),
        "ips": len(ips), "repeat_ips": sum(len(times) > 1 for times in ips.values()),
        "unique_urls": len(paths), "repeat_url_opens": sum(n for n in paths.values() if n > 1),
        "most_repeated_url_opens": max(paths.values(), default=0),
        "countries": dict(countries.most_common()),
        "asn_count": sum(asn != "unknown" for asn, _ in owners),
        "top_asns": [[asn, org, n] for (asn, org), n in owners.most_common(7)],
        "all_gap_seconds_median": statistics.median(b-a for a,b in zip(cohort_times, cohort_times[1:]))
        if len(cohort_times) > 1 else None,
        "same_ip_gap_seconds_median": statistics.median(intervals) if intervals else None,
        "active_minutes": len(minute), "peak_opens_per_minute": max(minute.values(), default=0),
        "age": dict(ages), "backend_article_requests": backend,
        "article_response_bytes": sum(row.size for row in records),
        "opens_with_static": matched_assets, "associated_static_bytes_gross": asset_bytes,
        "opens_with_pvc": matched_counter, "linked_unique_pvc_calls": len(calls),
        "linked_pvc_id_occurrences": sum(map(len, calls.values())),
    }


def classify(day, networks, domains):
    direct_teams = defaultdict(list)
    candidates = defaultdict(list)
    explicit = Counter()
    for row in day.openings:
        if (verified := networks.crawler(row.ip, row.ua)) is not None:
            row.category = "verified_search_crawler"
            row.profile = verified
            continue
        if BOT.search(row.ua) or PROTECTED.search(row.ua):
            explicit["claimed_automation"] += 1
            row.profile = "claimed_automation"
            continue
        direct = row.referrer in UNATTRIBUTED
        match = CHROME.search(row.ua)
        asn = networks.resolve(row.ip)[1] if match and match[1] == "152" else None
        if row.ua == EXACT_158 and direct:
            row.profile = "chrome158_linux_direct"
        elif match and match[1] == "152" and asn == "14061":
            row.profile = "chrome152_digitalocean"
        elif match and match[1] == "152" and direct:
            row.profile = "chrome152_direct_other"
        if direct and (match or CLIENT.search(row.ua)):
            direct_teams[row.ua].append(row)
            candidates[row.ip, row.ua].append(row)
        elif referee_path(row.referrer, domains) or row.referrer.startswith(("https://", "http://")):
            if stats_near(row, day.companions):
                row.category = "likely_reader"

    # A multi-IP cohort is a signal, not an actor identity. Require direct-visit
    # dominance, breadth, and sustained concurrency for the observation rule.
    all_by_ua = Counter(row.ua for row in day.openings)
    for group in direct_teams.values():
        if len(group) < 60:
            continue
        ua = group[0].ua
        ips = {row.ip for row in group}
        urls = {row.path for row in group}
        by_minute = defaultdict(set)
        for row in group:
            by_minute[row.second // 60].add(row.ip)
        concurrent_minutes = sum(len(value) >= 4 for value in by_minute.values())
        if (len(ips) >= 15 and len(urls) >= 25 and concurrent_minutes >= 8
                and len(group) / all_by_ua[ua] >= .90):
            for row in group:
                row.category = "suspicious"
                if row.profile == "other":
                    row.profile = "similar_direct_browser"

    # A high-confidence flag needs separate, directly observed client behavior.
    # Strictly periodic cadence alone can occur behind NAT, so also require a
    # rapid sweep across many distinct article URLs in the same active period.
    for group in candidates.values():
        if len(group) < 16:
            continue
        group.sort(key=lambda row: row.second)
        for index in range(len(group) - 15):
            subset = group[index:index+16]
            gaps = [b.second-a.second for a,b in zip(subset, subset[1:])]
            if (subset[-1].second - subset[0].second <= 60
                    and len({row.path for row in subset}) >= 15
                    and sum(gap <= 3 for gap in gaps) >= 13):
                for row in subset:
                    row.category = "high_confidence_automation"
                    if row.profile == "other":
                        row.profile = "similar_direct_browser"
    return explicit


def read_catalog(path):
    catalog = {}
    if path:
        with path.open(encoding="utf-8-sig", newline="") as handle:
            for item in csv.DictReader(handle):
                raw = item["published_at"]
                catalog[path_of(item["path"])] = (
                    int(item["post_id"]), dt.date.fromisoformat(raw[:10]) if raw else None
                )
    return catalog


class RedirectionAudit:
    def __init__(self, path, begin, end, domains):
        self.domains = domains
        self.agents = set()
        self.csv_keys = defaultdict(list)
        self.access_keys = defaultdict(list)
        self.stats = defaultdict(Counter)
        if path is None:
            return
        with path.open(encoding="utf-8-sig", newline="") as handle:
            for item in csv.DictReader(handle):
                when = dt.datetime.fromisoformat(item["date"])
                when = when.replace(tzinfo=begin.tzinfo) if when.tzinfo is None else when.astimezone(begin.tzinfo)
                if not begin <= when < end:
                    continue
                date = when.date()
                utc_second = int(when.timestamp())
                url, ua, ref = item["source"], item["useragent"], item["referrer"] or "-"
                exact = ua == EXACT_158 and ref == "-"
                stats = self.stats[date]
                stats["all"] += 1
                if legacy := legacy_route(url):
                    stats[legacy] += 1
                if exact:
                    stats["exact_profile"] += 1
                self.agents.add(ua)
                key = (normalize_logged_target(url, domains), ua)
                self.csv_keys[key].append((utc_second, date, url, ref, exact))

    def observe(self, second, url, ua, ref, status):
        key = (normalize_logged_target(url, self.domains), ua)
        if key in self.csv_keys:
            self.access_keys[key].append((second, url, ref, status))

    def results(self):
        for key, entries in self.csv_keys.items():
            access = sorted(self.access_keys.get(key, []))
            chosen = []
            picks = Counter()
            for second, date, url, ref, exact in entries:
                left = bisect.bisect_left(access, second - 2, key=lambda row: row[0])
                right = bisect.bisect_right(access, second + 2, key=lambda row: row[0])
                if left == right:
                    chosen.append((None, "unmatched"))
                    continue
                ranked = sorted(
                    ((abs(access[i][0] - second), access[i][1] != url, access[i][2] != ref), i)
                    for i in range(left, right)
                )
                if len(ranked) > 1 and ranked[0][0] == ranked[1][0]:
                    chosen.append((None, "ambiguous"))
                else:
                    index = ranked[0][1]
                    picks[index] += 1
                    chosen.append((index, None))
            for (_, date, _, _, exact), (index, reason) in zip(entries, chosen):
                if index is not None:
                    reason = f"http_{access[index][3]}" if picks[index] == 1 else "ambiguous"
                self.stats[date][reason] += 1
                if exact:
                    self.stats[date][f"exact_profile_{reason}"] += 1
        return self.stats


def daily_report(day, calendar_day, tz, catalog, networks, domains, redirection):
    explicit = classify(day, networks, domains)
    categories = Counter(row.category for row in day.openings)
    selected = defaultdict(list)
    by_country = defaultdict(Counter)
    for row in day.openings:
        country = networks.resolve(row.ip)[0]
        by_country[country][row.category] += 1
        if row.profile in {"chrome158_linux_direct", "chrome152_digitalocean",
                           "chrome152_direct_other", "similar_direct_browser"}:
            selected[row.profile].append(row)
        if row.category in {"suspicious", "high_confidence_automation"}:
            selected["all_flagged"].append(row)
    start = dt.datetime.combine(calendar_day, dt.time(), tz)
    next_day = dt.datetime.combine(calendar_day + dt.timedelta(days=1), dt.time(), tz)
    coverage = int((next_day.timestamp() - start.timestamp()) / 60)
    first = dt.datetime.fromtimestamp(day.first, tz).isoformat() if day.first is not None else None
    last = dt.datetime.fromtimestamp(day.last, tz).isoformat() if day.last is not None else None
    article_count = len(day.openings)
    rows = {name: report_group(records, day, networks, catalog, calendar_day, tz)
            for name, records in sorted(selected.items())}
    return {"first": first, "last": last, "covered_minutes": len(day.by_minute),
            "expected_minutes": coverage, "partial": len(day.by_minute) < coverage,
            "requests": day.rows, "response_bytes": day.bytes_sent,
            "backend_requests": day.backend, "article_opens": article_count,
            "catalogued_opens": sum(row.path in catalog for row in day.openings),
            "article_backend": sum(row.backend for row in day.openings),
            "article_bytes": sum(row.size for row in day.openings),
            "pvc_backend_200": sum(day.pvc_calls.values()),
            "pvc_unique_backend_200": len(day.pvc_calls),
            "categories": dict(categories), "categories_by_country": dict(by_country),
            "other_automation_claims": dict(explicit),
            "protected_agent_status": {f"{agent}:{status}": n for (agent,status), n in day.protected.items()},
            "legacy": {f"{route}:{status}": n for (route,status), n in day.errors.items()},
            "redirection": dict(redirection), "profiles": rows,
            "would_flag_percent": round(100 * len(selected["all_flagged"]) / article_count, 3)
            if article_count else None}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("logs", nargs="+", type=Path, help="Disjoint access-log archives")
    parser.add_argument("--from-day", required=True, type=dt.date.fromisoformat)
    parser.add_argument("--through-day", required=True, type=dt.date.fromisoformat)
    parser.add_argument("--timezone", default="Europe/Kyiv")
    parser.add_argument("--posts", type=Path, help="WordPress post_id,path,published_at CSV")
    parser.add_argument("--replace-day", action="append", default=[], metavar="YYYY-MM-DD=ARCHIVE",
                        help="Use this archive for the given whole local day")
    parser.add_argument("--networks", type=Path, help="Local DB-IP and verified crawler range files")
    parser.add_argument("--redirection", type=Path, help="WordPress Redirection 404 CSV")
    parser.add_argument("--domain", action="append", default=["ogo.ua", "www.ogo.ua"])
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    if args.through_day < args.from_day:
        parser.error("--through-day must be on or after --from-day")
    if len({path.resolve() for path in args.logs}) != len(args.logs):
        parser.error("each access-log archive must be supplied once")
    try:
        tz = ZoneInfo(args.timezone)
    except Exception as error:
        parser.error(f"timezone unavailable ({error}); install tzdata on Windows")
    start = dt.datetime.combine(args.from_day, dt.time(), tz)
    stop = dt.datetime.combine(args.through_day + dt.timedelta(days=1), dt.time(), tz)
    catalog = read_catalog(args.posts)
    networks = NetworkRanges(args.networks)
    domains = frozenset(args.domain)
    replacements = {}
    for spec in args.replace_day:
        date, separator, archive = spec.partition("=")
        try:
            day = dt.date.fromisoformat(date)
            if not separator or not archive or day in replacements:
                raise ValueError
        except ValueError:
            parser.error("each --replace-day needs a distinct YYYY-MM-DD=ARCHIVE")
        replacements[day] = Path(archive)
    inputs = [*args.logs, *replacements.values(), args.posts, args.networks, args.redirection]
    if any(item and args.out.resolve() == item.resolve() for item in inputs):
        parser.error("the output path must differ from input paths")
    audit = RedirectionAudit(args.redirection, start, stop, domains)
    days, malformed = parse_archives(args.logs, catalog, start, stop, tz, domains, replacements, audit)
    redirection = audit.results()
    result = {"version": 1, "mode": "observe", "timezone": args.timezone,
              "malformed_or_unsupported_rows": malformed, "catalog_posts": len(catalog),
              "network_tables": sorted(f"{kind}{version}" for kind,version in networks.tables),
              "verified_crawler_sources": sorted(networks.verified), "days": {}}
    for offset in range((args.through_day - args.from_day).days + 1):
        date = args.from_day + dt.timedelta(days=offset)
        result["days"][date.isoformat()] = daily_report(days.pop(date, Day()), date, tz,
            catalog, networks, domains, redirection.get(date, {}))
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n", delete=False,
                                     dir=args.out.parent) as output:
        temp = Path(output.name)
        json.dump(result, output, ensure_ascii=False, indent=2, sort_keys=True)
        output.write("\n")
    temp.replace(args.out)


if __name__ == "__main__":
    main()
