"""Estimate transit travel time using published GTA schedules."""

import csv
from collections import defaultdict
from datetime import time
from functools import lru_cache
import io
from math import ceil, floor, hypot
from typing import NamedTuple
from zipfile import ZipFile


TTC_FEED_URL = (
    "https://ckan0.cf.opendata.inter.prod-toronto.ca/dataset/"
    "b811ead4-6eaf-4adb-8408-d389fb5a069c/resource/"
    "c920e221-7a1c-488b-8c5b-6d8cd4e85eaf/download/completegtfs.zip"
)
MIWAY_FEED_URL = "https://www.miapp.ca/GTFS/google_transit.zip"
BRAMPTON_FEED_URL = (
    "https://www.arcgis.com/sharing/rest/content/items/a355aabd5a8c490186bdce559c9c75fb/data"
)
MAX_DURATION = 3 * 60 * 60
ACCESS_DISTANCE = 900
TRANSFER_DISTANCE = 300
WALK_METRES_PER_SECOND = 1.3
WALK_DISTANCE_FACTOR = 1.25
STOP_TRANSFER_SECONDS = 60
STATION_ACCESS_SECONDS = 90
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


class Connection(NamedTuple):
    departure: int
    trip: int
    sequence: int
    board: int
    alight: int
    arrival: int
    pickup: bool
    drop_off: bool


def read_rows(archive, name):
    with archive.open(name + ".txt") as source, io.TextIOWrapper(source, encoding="utf-8-sig") as stream:
        yield from csv.DictReader(stream)


def seconds(value):
    hour, minute, second = map(int, value.split(":"))
    return hour * 3600 + minute * 60 + second


def gtfs_clock(value):
    hour, rest = divmod(value, 3600)
    minute, second = divmod(rest, 60)
    return f"{hour:02}:{minute:02}:{second:02}"


def active_services(archive, service_date):
    stamp = service_date.strftime("%Y%m%d")
    weekday = WEEKDAYS[service_date.weekday()]
    files = archive.namelist()
    active = {
        row["service_id"] for row in read_rows(archive, "calendar")
        if row["start_date"] <= stamp <= row["end_date"] and row[weekday] == "1"
    } if "calendar.txt" in files else set()
    if "calendar_dates.txt" in files:
        for row in read_rows(archive, "calendar_dates"):
            if row["date"] == stamp:
                if row["exception_type"] == "1":
                    active.add(row["service_id"])
                elif row["exception_type"] == "2":
                    active.discard(row["service_id"])
    if not active:
        raise ValueError(f"The GTFS feed has no scheduled service for {service_date.isoformat()}.")
    return active


def read_connections(archive, trip_ids, stop_ids, first_departure, last_arrival):
    first_clock, last_clock = gtfs_clock(first_departure), gtfs_clock(last_arrival)
    times_by_trip = defaultdict(list)
    with archive.open("stop_times.txt") as source, io.TextIOWrapper(source, encoding="utf-8-sig") as stream:
        rows = csv.reader(stream)
        header = next(rows)
        trip_col, stop_col, seq_col, dep_col, arr_col = (
            header.index(name) for name in ("trip_id", "stop_id", "stop_sequence", "departure_time", "arrival_time")
        )
        pickup_col = header.index("pickup_type") if "pickup_type" in header else None
        drop_col = header.index("drop_off_type") if "drop_off_type" in header else None
        for row in rows:
            trip = trip_ids.get(row[trip_col])
            if trip is None:
                continue
            dep, arr = row[dep_col], row[arr_col]
            if not dep or not arr or dep.zfill(8) < first_clock or arr.zfill(8) > last_clock:
                continue
            stop = stop_ids.get(row[stop_col])
            if stop is None:
                continue
            times_by_trip[trip].append((int(row[seq_col]), stop, seconds(dep), seconds(arr),
                                       pickup_col is None or row[pickup_col] in ("", "0"),
                                       drop_col is None or row[drop_col] in ("", "0")))

    connections = []
    for trip, times in times_by_trip.items():
        times.sort()
        for first, second in zip(times, times[1:]):
            order, start, departure, _, pickup, _ = first
            _, end, _, arrival, _, drop_off = second
            if arrival < departure:
                raise ValueError("The GTFS feed contains a trip with reversed stop times.")
            connections.append(Connection(departure, trip, order, start, end, arrival, pickup, drop_off))
    return connections


def project(point):
    lat, lon = point
    return (lon + 79.4) * 80500, (lat - 43.7) * 111100


def walk_seconds(distance):
    return ceil(WALK_DISTANCE_FACTOR * distance / WALK_METRES_PER_SECOND)


class TransitRouter:
    """Route a service date and local departure time across one or more GTFS feeds."""

    def __init__(self, gtfs_zip_path, service_date, departure=time(9), *, additional_feeds=()):
        self.departure = departure.hour * 3600 + departure.minute * 60 + departure.second
        self.deadline = self.departure + MAX_DURATION
        self.points = []
        self.station_buffers = []
        self.connections = []
        trip_offset = 0
        for path in (gtfs_zip_path, *additional_feeds):
            with ZipFile(path) as archive:
                active = active_services(archive, service_date)
                stop_ids = {}
                for stop in read_rows(archive, "stops"):
                    if stop.get("location_type", "") not in ("", "0") or not stop["stop_lat"] or not stop["stop_lon"]:
                        continue
                    stop_ids[stop["stop_id"]] = len(self.points)
                    self.points.append(project((float(stop["stop_lat"]), float(stop["stop_lon"]))))
                    self.station_buffers.append(STATION_ACCESS_SECONDS if stop.get("parent_station") else 0)
                eligible = (row for row in read_rows(archive, "trips") if row["service_id"] in active)
                trips = {row["trip_id"]: number for number, row in enumerate(eligible, start=trip_offset)}
                trip_offset += len(trips)
                self.connections.extend(read_connections(archive, trips, stop_ids, self.departure, self.deadline))
        if not self.connections:
            raise ValueError("The GTFS feeds have no trips in the commute window.")
        self.connections.sort()

        self.cells = defaultdict(list)
        active_stops = {c.board for c in self.connections} | {c.alight for c in self.connections}
        for stop in active_stops:
            x, y = self.points[stop]
            self.cells[floor(x / TRANSFER_DISTANCE), floor(y / TRANSFER_DISTANCE)].append(stop)
        self.transfers = [()] * len(self.points)
        for stop in active_stops:
            self.transfers[stop] = tuple(
                (target, STOP_TRANSFER_SECONDS + walk_seconds(distance))
                for target, distance in self.nearby_stops(self.points[stop], TRANSFER_DISTANCE)
                if target != stop
            )

    def nearby_stops(self, point, radius):
        x, y = point
        for col in range(floor((x - radius) / TRANSFER_DISTANCE), floor((x + radius) / TRANSFER_DISTANCE) + 1):
            for row in range(floor((y - radius) / TRANSFER_DISTANCE), floor((y + radius) / TRANSFER_DISTANCE) + 1):
                for stop in self.cells.get((col, row), ()):
                    stop_x, stop_y = self.points[stop]
                    distance = hypot(stop_x - x, stop_y - y)
                    if distance <= radius:
                        yield stop, distance

    @lru_cache(maxsize=32)
    def access_times(self, point):
        return {stop: walk_seconds(distance) + self.station_buffers[stop]
                for stop, distance in self.nearby_stops(project(point), ACCESS_DISTANCE)}

    def estimate_minutes(self, origin, destination):
        """Return elapsed minutes, or None when no route with a boarding is found."""
        access = self.access_times(tuple(origin))
        exits = self.access_times(tuple(destination))
        if not access or not exits:
            return None

        best = self.deadline + 1
        ready = [best] * len(self.points)
        arrivals = ready.copy()
        for stop, duration in access.items():
            ready[stop] = self.departure + duration
        onboard = set()

        # Scan departures in time order. A boarded trip can continue without a transfer.
        for departure, trip, _, board, alight, arrival, pickup, drop_off in self.connections:
            if departure >= best:
                break
            if trip not in onboard:
                if not pickup or ready[board] > departure:
                    continue
                onboard.add(trip)
            if not drop_off or arrival >= arrivals[alight] or arrival >= best:
                continue
            arrivals[alight] = arrival
            exit_duration = exits.get(alight)
            if exit_duration is not None:
                best = min(best, arrival + exit_duration)
            ready[alight] = min(ready[alight], arrival + STOP_TRANSFER_SECONDS)
            for target, transfer in self.transfers[alight]:
                ready[target] = min(ready[target], arrival + transfer)

        return ceil((best - self.departure) / 60) if best <= self.deadline else None
