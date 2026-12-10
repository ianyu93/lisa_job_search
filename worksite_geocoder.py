"""Resolve Toronto worksites from municipal address and establishment records."""

from collections import defaultdict
import csv
from dataclasses import dataclass, replace
import json
import math
from pathlib import Path
import re
import shutil
from tempfile import NamedTemporaryFile
import time
import unicodedata
from urllib.parse import urlencode
from urllib.request import urlopen


CKAN = "https://ckan0.cf.opendata.inter.prod-toronto.ca/datastore/dump/"
ADDRESS_DATA = ("0b3756af-9caf-4f0f-ac28-9c6617adede4", "ADDRESS_FULL,geometry")
DINESAFE_DATA = ("75dbb3ff-8281-4f03-9de2-bd1214761302",
                 "estName,address,latitude,longitude")
LICENCE_DATA = ("169e90ba-3ae0-43dd-8b2f-919e87002f50",
                "Operating Name,Licence Address Line 1,Cancel Date")
CACHE_SECONDS = 7 * 24 * 60 * 60
STREET_ALIASES = {
    "STREET": "ST", "AVENUE": "AVE", "ROAD": "RD", "BOULEVARD": "BLVD",
    "DRIVE": "DR", "COURT": "CRT", "CT": "CRT", "CRESCENT": "CRES",
    "TERRACE": "TERR", "PLACE": "PL", "PARKWAY": "PKWY", "LANE": "LN",
    "CIRCLE": "CIR", "TRAIL": "TRL", "NORTH": "N", "SOUTH": "S",
    "EAST": "E", "WEST": "W", "SQUARE": "SQ", "HIGHWAY": "HWY",
}
DIRECTIONS = {"N", "S", "E", "W"}
OUTSIDE_TORONTO = (
    "MARKHAM", "MISSISSAUGA", "RICHMOND HILL", "VAUGHAN", "BRAMPTON", "OSHAWA",
    "PICKERING", "AJAX", "WHITBY", "OAKVILLE", "BURLINGTON", "MILTON", "TOKYO",
    "MONTREAL", "VANCOUVER", "CALGARY", "OTTAWA",
)
STREET_TYPES = set(STREET_ALIASES.values()) - DIRECTIONS | {"WAY", "WALK"}
SHOP_WORDS = {"RESTAURANT", "CAFE", "SUSHI", "BAR", "BAKERY", "SALON", "DOWNTOWN",
              "TORONTO", "KITCHEN", "MARKET", "SHOP", "CANADA", "COFFEE", "FOOD",
              "SPA", "INC", "LTD", "THE"}
NUMBER = re.compile(r"[0-9]+[A-Z]?")


@dataclass(frozen=True)
class Worksite:
    address: str
    lat: float
    lng: float
    source: str
    business_name: str | None = None


def words(text):
    plain = unicodedata.normalize("NFKD", text or "").upper()
    plain = "".join(char for char in plain if not unicodedata.combining(char))
    plain = re.sub(r"['’]", "", plain)
    return tuple(re.findall(r"[A-Z]+[0-9]*|[0-9]+[A-Z]?", plain))


def address_words(text):
    return tuple(STREET_ALIASES.get(word, word) for word in words(text))


def outside_toronto(text):
    tokens = address_words(text)
    for city in OUTSIDE_TORONTO:
        name = tuple(city.split())
        for start in range(len(tokens) - len(name) + 1):
            end = start + len(name)
            if tokens[start:end] == name and (end == len(tokens) or tokens[end] not in STREET_TYPES):
                return True
    return False


def city_csv(cache_dir, filename, data):
    path = cache_dir / filename
    if path.is_file() and time.time() - path.stat().st_mtime < CACHE_SECONDS:
        return path
    resource, fields = data
    url = CKAN + resource + "?" + urlencode({"format": "csv", "fields": fields})
    cache_dir.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with NamedTemporaryFile(dir=cache_dir, delete=False) as handle:
            temporary = Path(handle.name)
            with urlopen(url, timeout=90) as response:
                shutil.copyfileobj(response, handle)
        with temporary.open(encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            if not set(fields.split(",")).issubset(reader.fieldnames or ()) or next(reader, None) is None:
                raise ValueError(f"Unexpected Toronto Open Data schema: {filename}")
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return path


def csv_rows(path):
    with path.open(encoding="utf-8-sig", newline="") as handle:
        yield from csv.DictReader(handle)


def coordinates(lat, lng):
    try:
        lat, lng = float(lat), float(lng)
    except (TypeError, ValueError):
        return None
    if math.isfinite(lat) and math.isfinite(lng) and 43.55 <= lat <= 43.87 and -79.65 <= lng <= -79.10:
        return lat, lng
    return None


class TorontoGeocoder:
    def __init__(self, address_rows, dinesafe_rows=(), licence_rows=()):
        self.addresses = defaultdict(set)
        self.undirected = defaultdict(set)
        self.names = defaultdict(set)
        for row in address_rows:
            try:
                longitude, latitude = json.loads(row["geometry"])["coordinates"][:2]
            except (TypeError, ValueError, KeyError):
                continue
            point = coordinates(latitude, longitude)
            address = row["ADDRESS_FULL"]
            key = address_words(address)
            if point is None or len(key) < 3 or not NUMBER.fullmatch(key[0]):
                continue
            self.addresses[key].add(Worksite(address, *point, "toronto_address_points"))
            if key[-1] in DIRECTIONS:
                self.undirected[key[:-1]].add(key)
        for row in dinesafe_rows:
            self._register_business(row["estName"], row["address"], "toronto_dinesafe",
                                    coordinates(row["latitude"], row["longitude"]))
        for row in licence_rows:
            if row["Cancel Date"].strip().lower() in ("", "none"):
                self._register_business(row["Operating Name"], row["Licence Address Line 1"],
                                        "toronto_business_licences")

    @classmethod
    def from_city_data(cls, cache_dir):
        cache_dir = Path(cache_dir)
        address_file = city_csv(cache_dir, "toronto-address-points.csv", ADDRESS_DATA)
        dinesafe_file = city_csv(cache_dir, "toronto-dinesafe.csv", DINESAFE_DATA)
        licence_file = city_csv(cache_dir, "toronto-business-licences.csv", LICENCE_DATA)
        return cls(csv_rows(address_file), csv_rows(dinesafe_file), csv_rows(licence_file))

    def _register_business(self, name, address, source, point=None):
        key = words(name)
        if not key or len("".join(key)) < 5 or not set(key) - SHOP_WORDS:
            return
        worksite = self.resolve_address(address)
        if worksite:
            self.names[key].add(replace(worksite, source=source, business_name=name.strip()))
        elif point:
            address_tokens = address_words(address)
            if (len(address_tokens) >= 3 and NUMBER.fullmatch(address_tokens[0])
                    and set(address_tokens) & STREET_TYPES):
                clean_address = re.sub(r"\s+None(?=\s|$)", "", address, flags=re.IGNORECASE).strip()
                self.names[key].add(Worksite(clean_address, *point, source, name.strip()))

    def _address_candidates(self, text):
        tokens = address_words(text)
        matches = set()
        for start, token in enumerate(tokens):
            if not NUMBER.fullmatch(token):
                continue
            for end in range(min(start + 10, len(tokens)), start + 2, -1):
                key = tokens[start:end]
                if end < len(tokens) and tokens[end] in DIRECTIONS:
                    continue
                exact = self.addresses.get(key)
                aliases = self.undirected.get(key, ())
                if exact or aliases:
                    matches.update(exact or ())
                    for alias in aliases:
                        matches.update(self.addresses[alias])
                    break
        return matches

    def resolve_address(self, address):
        if not address or outside_toronto(address):
            return None
        return unique_worksite(self._address_candidates(address))

    def resolve(self, location, title=None, business_name=None):
        if outside_toronto(location):
            return None
        # A civic address in the post takes priority over any registry business name.
        address_matches = self._address_candidates(location)
        if address_matches:
            point = unique_worksite(address_matches)
            if point and business_name:
                return replace(point, business_name=business_name)
            return point
        if re.search(r"\d+", location or "") and set(address_words(location)) & STREET_TYPES:
            return None
        names = words(business_name)
        if names:
            return unique_worksite(self.names.get(names, ()))
        places = []
        for text in (location, title):
            tokens = words(text)
            for start in range(len(tokens)):
                for end in range(start + 2, min(start + 9, len(tokens)) + 1):
                    name = tokens[start:end]
                    if name in self.names:
                        places.append((len(name), self.names[name]))
        if not places:
            return None
        longest = max(length for length, _ in places)
        return unique_worksite(
            point for length, points in places if length == longest for point in points
        )


def unique_worksite(points):
    candidates = sorted(points, key=lambda point: (point.address, point.lat, point.lng,
                                                    point.business_name or "", point.source))
    if not candidates:
        return None
    first = candidates[0]
    # Multiple entrances for one address can be close together. Distinct branches are not one worksite.
    def civic_key(address):
        tokens = address_words(address)
        for index, token in enumerate(tokens):
            if token in STREET_TYPES and index >= 2:
                end = index + 1
                if end < len(tokens) and tokens[end] in DIRECTIONS:
                    end += 1
                return tokens[:end]
        return tokens

    return first if all(
        civic_key(point.address) == civic_key(first.address)
        and (point.lat - first.lat) ** 2 + ((point.lng - first.lng) * 0.73) ** 2 <= 0.0006 ** 2
        for point in candidates
    ) else None
