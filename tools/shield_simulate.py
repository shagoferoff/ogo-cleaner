"""Offline OGO Shield simulation over same-site Access Log exports."""
import argparse
import datetime as dt
import json
from collections import Counter, defaultdict
from pathlib import Path
from zoneinfo import ZoneInfo

from daily_import import bounds, row_epoch
from traffic_observe import (BOT, CHROME, CLIENT, LOG, PROTECTED, UNATTRIBUTED, NetworkRanges,
                             article_path, parse_archives, read_catalog, read_text, stats_near)

DOMAINS = frozenset(("ogo.ua", "www.ogo.ua"))
BASELINE = ("strict_sweep", "synchronized_direct", "repeat_pvc", "old_browser_filter")
PROTECTED_COUNTRIES = ("SG", "HK", "CN")


def identity(ip, ua, networks):
    verified = networks.crawler(ip, ua)
    if verified:
        return "verified_" + verified
    agent = ua.lower()
    if "ogo-techcheck/" in agent:
        return "ogo_marker_unverified"
    if any(name in agent for name in ("adsbot", "mediapartners", "adidxbot", "adsense",
                                      "adstxtcrawler", "criteobot", "externalads")):
        return "advertising_claim"
    if any(name in agent for name in ("facebookexternalhit", "facebot", "telegrambot", "twitterbot",
                                      "linkedinbot", "discordbot", "slackbot", "whatsapp", "pinterestbot")):
        return "social_preview_claim"
    if PROTECTED.search(ua) or BOT.search(ua):
        return "crawler_or_automation_claim"
    return "unverified_client"


def has_pvc(row, companions):
    return any(bool(ids) for _, ids, *_ in stats_near(row, companions))


def is_old(row, calendar_day, catalog):
    _, published = catalog.get(row.path, (None, None))
    return published is not None and (calendar_day - published).days >= 365


def match_rules(openings, calendar_day, catalog, networks, companions):
    """Return retrospective opening indices. These are cohort rules, not live actions."""
    strict = defaultdict(list)
    synchronized = defaultdict(list)
    pvc_windows = defaultdict(list)
    matches = {name: set() for name in BASELINE}
    for index, row in enumerate(openings):
        direct = row.referrer in UNATTRIBUTED
        agent = row.ua
        browser = CHROME.search(agent) or CLIENT.search(agent)
        if direct and any(token.lower() in agent.lower() for token in (
                "Chrome/133.0.0.0", "Firefox/120.0", "Version/16.0 Safari/605.1.15")):
            matches["old_browser_filter"].add(index)
        if not browser:
            continue
        if direct:
            strict[row.ip, agent].append(index)
            if is_old(row, calendar_day, catalog):
                synchronized[agent, row.second // 60].append(index)
        version = CHROME.search(agent)
        if (version and version[1] == "152" and networks.resolve(row.ip)[1] == "14061"
                and is_old(row, calendar_day, catalog) and has_pvc(row, companions)):
            pvc_windows[agent, row.second // 1800].append(index)

    for group in strict.values():
        if len(group) < 16:
            continue
        group.sort(key=lambda index: openings[index].second)
        for position in range(len(group) - 15):
            subset = group[position:position + 16]
            rows = [openings[index] for index in subset]
            if rows[-1].second - rows[0].second > 60:
                continue
            if (len({row.path for row in rows}) >= 15
                    and sum(b.second - a.second <= 3 for a, b in zip(rows, rows[1:])) >= 13):
                matches["strict_sweep"].update(subset)

    qualifying_minutes = {
        key: group for key, group in synchronized.items()
        if len(group) >= 8
        and len({openings[index].ip for index in group}) >= 6
        and len({openings[index].path for index in group}) >= 7
    }
    active_minutes = Counter(agent for agent, _ in qualifying_minutes)
    for (agent, _), group in qualifying_minutes.items():
        if active_minutes[agent] >= 8:
            matches["synchronized_direct"].update(group)

    qualifying_windows = {
        key: group for key, group in pvc_windows.items()
        if len(group) >= 12
        and len({openings[index].ip for index in group}) >= 6
        and len({openings[index].path for index in group}) >= 10
    }
    active_windows = Counter(agent for agent, _ in qualifying_windows)
    for (agent, _), group in qualifying_windows.items():
        if active_windows[agent] >= 2:
            matches["repeat_pvc"].update(group)
    return matches


def geography(inputs, calendar_day, zone, networks, catalog):
    counts = defaultdict(Counter)
    start, end = bounds(calendar_day, zone)
    for source in inputs:
        with read_text(source) as handle:
            for line in handle:
                row = LOG.match(line)
                if not row:
                    continue
                ip = row[1]
                country = networks.resolve(ip)[0]
                if country not in PROTECTED_COUNTRIES:
                    continue
                epoch = row_epoch(row)
                if epoch is None or not start <= epoch < end:
                    continue
                record = counts[country]
                record["http_" + row[9]] += 1
                record["identity_" + identity(ip, row[12], networks)] += 1
                if row[7] == "GET" and row[9] == "200" and article_path(row[8], catalog):
                    record["article_200"] += 1
    return counts


def summarize(rows, selected, all_identities, reader_like, networks, companions):
    dimensions = defaultdict(Counter)
    for idx in selected:
        row = rows[idx]
        country = networks.resolve(row.ip)[0]
        dimensions["country"][country] += 1
        dimensions["identity"][all_identities[idx]] += 1
        dimensions["impact"]["backend_marked"] += row.backend
        dimensions["impact"]["has_linked_pvc"] += has_pvc(row, companions)
        dimensions["impact"]["ip_also_had_referred_client"] += row.ip in reader_like
    return {"openings": len(selected), **dimensions}


def simulate(archives, calendar_day, zone, networks, catalog):
    start = dt.datetime.combine(calendar_day, dt.time(), zone)
    stop = dt.datetime.combine(calendar_day + dt.timedelta(days=1), dt.time(), zone)
    days, malformed = parse_archives(archives, catalog, start, stop, zone, DOMAINS)
    if calendar_day not in days:
        return {"date": calendar_day.isoformat(), "status": "no_observed_data"}
    data = days[calendar_day]
    identities = [identity(row.ip, row.ua, networks) for row in data.openings]
    reader_like = {row.ip for row, tag in zip(data.openings, identities)
                   if tag == "unverified_client" and row.referrer.startswith(("https://", "http://"))
                   and stats_near(row, data.companions)}
    all_matches = match_rules(data.openings, calendar_day, catalog, networks, data.companions)
    eligible = {}
    rules = {}
    for name, indexes in all_matches.items():
        # Unknown identity is not verification. Never turn these projections into an allow/deny list.
        allowed_scope = {idx for idx in indexes if identities[idx] == "unverified_client"}
        eligible[name] = allowed_scope
        rules[name] = summarize(data.openings, allowed_scope, identities, reader_like,
                                networks, data.companions)
        rules[name]["identity_exclusions"] = Counter(identities[idx] for idx in indexes - allowed_scope)
    pairs = {f"{a}+{b}": len(eligible[a] & eligible[b]) for i, a in enumerate(BASELINE)
             for b in BASELINE[i+1:]}
    country_totals = Counter(networks.resolve(row.ip)[0] for row in data.openings)
    return {"date": calendar_day.isoformat(), "http_rows": data.rows,
            "covered_minutes": len(data.by_minute), "malformed_source_rows": malformed,
            "openings": len(data.openings), "baseline_identities": Counter(identities),
            "opening_countries": country_totals, "rules": rules, "intersections": pairs,
            "geographic_replay": geography(archives, calendar_day, zone, networks, catalog),
            "confirmed_ogo_impact": None,
            "limitations": ["Original Host and all edge decisions are unavailable.",
                            "Country replay uses a versioned local GeoIP snapshot, not provider verdicts.",
                            "A protected identity can be unobserved or have an unfamiliar user agent.",
                            "No joinable private OGO execution ledger was supplied."]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archives", type=Path, nargs="+", help="One resolved input per calendar day")
    parser.add_argument("--day", type=dt.date.fromisoformat, required=True)
    parser.add_argument("--networks", type=Path, required=True)
    parser.add_argument("--posts", type=Path, required=True)
    parser.add_argument("--timezone", default="Europe/Kyiv")
    args = parser.parse_args()
    print(json.dumps(simulate(args.archives, args.day, ZoneInfo(args.timezone),
                              NetworkRanges(args.networks), read_catalog(args.posts)), indent=2))


if __name__ == "__main__":
    main()
