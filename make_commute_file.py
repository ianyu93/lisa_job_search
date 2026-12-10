import argparse
from collections import Counter
from datetime import date, datetime, time, timedelta
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.request import urlopen
from zoneinfo import ZoneInfo

from peel_geocoder import resolve_peel_address
from transit_router import BRAMPTON_FEED_URL, MIWAY_FEED_URL, TTC_FEED_URL, TransitRouter
from worksite_geocoder import TorontoGeocoder, coordinates


LOCAL = Path(".local")
TORONTO = ZoneInfo("America/Toronto")


def next_weekday(departure):
    now = datetime.now(TORONTO)
    when = datetime.combine(now.date(), departure, TORONTO)
    while when <= now or when.weekday() >= 5:
        when += timedelta(days=1)
    return when.date()


def load_worksites(path):
    if not path.is_file():
        return {}
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]
    mapping = {row["post_id"]: row for row in rows}
    if len(mapping) != len(rows):
        raise ValueError("duplicate post IDs in worksite data")
    return mapping


def resolve_worksite(geocoder, job, source, include_peel=False):
    addresses = source.get("work_addresses", [])
    location = job.get("location")
    if addresses:
        matches = []
        for address in addresses:
            match = geocoder.resolve_address(address)
            if match is None and include_peel:
                match = resolve_peel_address(address, location)
            matches.append(match)
        if any(match is None for match in matches):
            return None
        if len({(match.lat, match.lng) for match in matches}) != 1:
            return None
        return matches[0]
    name = source.get("business_name") or job.get("business_name")
    if name:
        match = geocoder.resolve(location, title=job.get("title"), business_name=name)
    else:
        match = geocoder.resolve_address(location)
    return match or (resolve_peel_address(location) if include_peel else None)


def get_feed(path, url=TTC_FEED_URL):
    if path.is_file() and datetime.now().timestamp() - path.stat().st_mtime < 86400:
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as file:
        temp = Path(file.name)
        try:
            with urlopen(url, timeout=90) as response:
                for block in iter(lambda: response.read(512 * 1024), b""):
                    file.write(block)
            file.flush()
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)
    return path


def write_overlay(path, overlay):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as file:
        temp = Path(file.name)
        try:
            json.dump(overlay, file, ensure_ascii=False, indent=2)
            file.write("\n")
            file.flush()
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)


def write_public_commutes(path, overlay):
    write_overlay(path, {
        "service_date": overlay["service_date"],
        "departure_time": overlay["departure_time"],
        "routes": {post_id: {"transit_minutes": route["transit_minutes"]}
                   for post_id, route in overlay["routes"].items()},
    })


def resolve_destination(value, geocoder):
    latitude, _, longitude = value.partition(",")
    point = coordinates(latitude, longitude)
    if point is not None:
        return point
    destination = geocoder.resolve_address(value)
    if destination is None:
        raise ValueError("the destination did not match a unique Toronto address")
    return destination.lat, destination.lng


def calculate(jobs, worksites, geocoder, router, destination, include_peel=False):
    routes = {}
    counts = Counter()
    estimates = {}
    for job in jobs:
        source = worksites.get(job["id"], {})
        if source.get("updated_at", job.get("updated_at")) != job.get("updated_at"):
            source = {}
        worksite = resolve_worksite(geocoder, job, source, include_peel)
        if worksite is None:
            counts["unresolved"] += 1
            continue
        coordinates = (worksite.lat, worksite.lng)
        if coordinates not in estimates:
            estimates[coordinates] = router.estimate_minutes(coordinates, destination)
        minutes = estimates[coordinates]
        if minutes is None:
            counts["no transit route"] += 1
            continue
        routes[job["id"]] = {"transit_minutes": minutes, "work_address": worksite.address}
        counts["routed"] += 1
        if worksite.source == "peel_address_points":
            counts["Peel"] += 1
    return routes, counts


def main():
    parser = argparse.ArgumentParser(description="Create a private transit commute file for the job board.")
    parser.add_argument("--jobs", type=Path, default=Path("site/jobs.json"))
    parser.add_argument("--worksites", type=Path, default=LOCAL / "worksites.jsonl")
    parser.add_argument("--output", type=Path, default=LOCAL / "commute-times.json")
    parser.add_argument("--public-output", type=Path, help="Also save a minutes-only file for the website")
    parser.add_argument("--gtfs", type=Path, help="Use a local TTC GTFS feed instead of downloading it")
    parser.add_argument("--city-cache", type=Path, default=LOCAL / "city-data")
    parser.add_argument("--include-peel", action="store_true",
                        help="Include Peel addresses, MiWay, and Brampton Transit")
    parser.add_argument("--departure", type=time.fromisoformat, default=time(17))
    parser.add_argument("--date", type=date.fromisoformat)
    args = parser.parse_args()
    if args.public_output and args.public_output.resolve() == args.output.resolve():
        parser.error("--public-output and --output must be different files")
    if args.departure.tzinfo is not None or args.departure.second or args.departure.microsecond:
        parser.error("--departure must be a Toronto local time in HH:MM format")
    address = os.environ.get("COMMUTE_DESTINATION")
    if not address:
        parser.error("set COMMUTE_DESTINATION to a Toronto address or latitude,longitude")

    try:
        jobs = json.loads(args.jobs.read_text(encoding="utf-8"))
        worksites = load_worksites(args.worksites)
        service_date = args.date or next_weekday(args.departure)
        geocoder = TorontoGeocoder.from_city_data(args.city_cache)
        destination = resolve_destination(address, geocoder)
        feed = args.gtfs or get_feed(LOCAL / "ttc-gtfs.zip")
        regional = tuple(get_feed(LOCAL / filename, url) for filename, url in (
            ("miway-gtfs.zip", MIWAY_FEED_URL), ("brampton-gtfs.zip", BRAMPTON_FEED_URL)
        )) if args.include_peel else ()
        router = TransitRouter(feed, service_date, departure=args.departure, additional_feeds=regional)
        routes, counts = calculate(jobs, worksites, geocoder, router, destination, args.include_peel)
        if jobs and not routes:
            raise ValueError("no offers had a matched worksite and scheduled transit route")
        overlay = {"service_date": service_date.isoformat(),
                   "departure_time": args.departure.isoformat(timespec="minutes"),
                   "agencies": ["TTC", "MiWay", "Brampton Transit"] if regional else ["TTC"],
                   "routes": routes}
        write_overlay(args.output, overlay)
        if args.public_output:
            write_public_commutes(args.public_output, overlay)
    except (KeyError, OSError, TypeError, ValueError) as error:
        parser.exit(1, f"Commute calculation failed: {error}\n")
    print(f"Scheduled transit estimates saved for {counts['routed']} offers, including {counts['Peel']} in Peel. "
          f"{counts['unresolved']} had no unique worksite and {counts['no transit route']} had no route.")


if __name__ == "__main__":
    main()
