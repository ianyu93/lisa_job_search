"""Resolve Toronto worksites from municipal address and establishment records."""

from collections import defaultdict
import csv
from dataclasses import dataclass, replace
from io import TextIOWrapper
import json
import math
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
import time
import unicodedata
from urllib.parse import urlencode
from urllib.request import urlopen


CKAN = "https://ckan0.cf.opendata.inter.prod-toronto.ca/datastore/dump/"
ADDRESS_DATA = (
    "https://ckan0.cf.opendata.inter.prod-toronto.ca/dataset/abedd8bc-e3dd-4d45-8e69-79165a76e4fa"
    "/resource/64d4e54b-738f-4cd9-a9e7-8050fac8a52f/download/address-points-4326.csv",
    "ADDRESS_FULL,geometry",
)
DINESAFE_DATA = (CKAN + "75dbb3ff-8281-4f03-9de2-bd1214761302",
                 "estName,address,latitude,longitude")
LICENCE_DATA = (CKAN + "169e90ba-3ae0-43dd-8b2f-919e87002f50",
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
BUSINESS_SUFFIXES = SHOP_WORDS | {"SPORTS", "GRILL", "LOUNGE", "JAPANESE", "CUISINE", "HOUSE"}
# Civic addresses from the City's Mall Redevelopment Guide, Scarborough Centre
# Secondary Plan records, and 2025 Toronto Urban Design Awards jury report.
VENUES = {
    ("YORKDALE", "MALL"): "3401 Dufferin St",
    ("YORKDALE", "SHOPPING", "CENTRE"): "3401 Dufferin St",
    ("SCARBOROUGH", "TOWN", "CENTRE"): "300 Borough Dr",
    ("SCARBOROUGH", "TOWN", "CENTER"): "300 Borough Dr",
    ("THE", "WELL"): "486 Front St W",
}
VENUE_QUALIFIERS = {"TORONTO", "ONTARIO", "ON", "FOOD", "COURT", "AT"}
NON_STREET_HINTS = {("YORK",), ("N", "YORK"), ("NORTH", "YORK"), ("SCARBOROUGH",),
                    ("DOWNTOWN",), ("W",), ("E",), ("N",), ("S",)}
NUMBER = re.compile(r"[0-9]+[A-Z]?")
TOKEN = re.compile(r"[A-Z][A-Z0-9]*|[0-9]+[A-Z]?(?![A-Z0-9])|[0-9]+")
CIVIC_UNIT = re.compile(r"(?<!\w)([0-9]+)[-‐‑–][A-Z][0-9]+(?=\s+[A-Z])", re.IGNORECASE)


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
    return tuple(TOKEN.findall(plain))


def address_words(text):
    text = CIVIC_UNIT.sub(r"\1", unicodedata.normalize("NFKC", text or ""))
    tokens = words(text)
    return tuple(
        word if tokens[index:index + 2] in {("NORTH", "YORK"), ("EAST", "YORK")}
        else STREET_ALIASES.get(word, word)
        for index, word in enumerate(tokens)
    )


def civic_key(address):
    tokens = address_words(address)
    for index, token in enumerate(tokens):
        if token in STREET_TYPES and index >= 2:
            end = index + 1
            if end < len(tokens) and tokens[end] in DIRECTIONS:
                end += 1
            return tokens[:end]
    return tokens


def business_root(name):
    while name and name[-1] in BUSINESS_SUFFIXES:
        name = name[:-1]
    return name if len(name) >= 2 and len("".join(name)) >= 7 else ()


def branch_on_street(location, title, point):
    address = civic_key(point.address)[1:]
    if not address:
        return False
    undirected = address[:-1] if address[-1] in DIRECTIONS else address
    if undirected[-1] not in STREET_TYPES:
        return False
    stem = undirected[:-1]
    clue = tuple(word for word in address_words(location) if word not in {"TORONTO", "ONTARIO", "ON"})
    if clue and clue not in NON_STREET_HINTS and clue in {stem, address, undirected}:
        return True
    title_clue = address_words(title)
    return any(
        title_clue[start:start + len(undirected)] == undirected
        and (start + len(undirected) == len(title_clue)
             or title_clue[start + len(undirected)] not in DIRECTIONS
             or (len(address) > len(undirected) and title_clue[start:start + len(address)] == address))
        for start in range(len(title_clue) - len(undirected) + 1)
    )


def outside_toronto(text):
    tokens = address_words(text)
    for city in OUTSIDE_TORONTO:
        name = tuple(city.split())
        for start in range(len(tokens) - len(name) + 1):
            end = start + len(name)
            if tokens[start:end] == name and (end == len(tokens) or tokens[end] not in STREET_TYPES):
                return True
    return False


def city_csv(cache_dir, filename, data, minimum_rows=1):
    path = cache_dir / filename
    if path.is_file() and time.time() - path.stat().st_mtime < CACHE_SECONDS:
        return path
    url, fields = data
    if url.startswith(CKAN):
        url += "?" + urlencode({"format": "csv", "fields": fields})
    columns = fields.split(",")
    cache_dir.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", newline="", dir=cache_dir, delete=False) as handle:
            temporary = Path(handle.name)
            writer = csv.DictWriter(handle, fieldnames=columns)
            writer.writeheader()
            count = 0
            with urlopen(url, timeout=90) as response:
                reader = csv.DictReader(TextIOWrapper(response, encoding="utf-8-sig", newline=""))
                if not set(columns).issubset(reader.fieldnames or ()):
                    raise ValueError(f"Unexpected Toronto Open Data schema: {filename}")
                for row in reader:
                    if any(row[column] is None for column in columns):
                        raise ValueError(f"Incomplete Toronto Open Data row: {filename}")
                    writer.writerow({column: row[column] for column in columns})
                    count += 1
            if count < minimum_rows:
                raise ValueError(f"Incomplete Toronto Open Data resource: {filename}")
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
        self.aliases = defaultdict(set)
        self.names = defaultdict(set)
        self.name_roots = defaultdict(set)
        for row in address_rows:
            try:
                geometry = json.loads(row["geometry"])
                points = geometry["coordinates"]
                if geometry.get("type") == "MultiPoint":
                    if len(points) != 1:
                        continue
                    points = points[0]
                longitude, latitude = points[:2]
            except (TypeError, ValueError, KeyError):
                continue
            point = coordinates(latitude, longitude)
            address = row["ADDRESS_FULL"]
            key = address_words(address)
            if point is None or len(key) < 3 or not NUMBER.fullmatch(key[0]):
                continue
            self.addresses[key].add(Worksite(address, *point, "toronto_address_points"))
            direction = key[-1] in DIRECTIONS
            if direction:
                self.aliases[key[:-1]].add(key)
            street_type = len(key) - 2 if direction else len(key) - 1
            if street_type >= 2 and key[street_type] in STREET_TYPES:
                abbreviated = key[:street_type] + key[street_type + 1:]
                self.aliases[abbreviated].add(key)
                if direction:
                    self.aliases[abbreviated[:-1]].add(key)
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
        address_file = city_csv(cache_dir, "toronto-address-points.csv", ADDRESS_DATA, minimum_rows=500_000)
        dinesafe_file = city_csv(cache_dir, "toronto-dinesafe.csv", DINESAFE_DATA)
        licence_file = city_csv(cache_dir, "toronto-business-licences.csv", LICENCE_DATA)
        geocoder = cls(csv_rows(address_file), csv_rows(dinesafe_file), csv_rows(licence_file))
        if not geocoder.addresses:
            raise ValueError("Toronto Open Data has no usable civic address coordinates")
        return geocoder

    def _register_business(self, name, address, source, point=None):
        key = words(name)
        if not key or len("".join(key)) < 5 or not set(key) - SHOP_WORDS:
            return
        worksite = self.resolve_address(address)
        if worksite:
            worksite = replace(worksite, source=source, business_name=name.strip())
        elif point:
            address_tokens = address_words(address)
            if (len(address_tokens) >= 3 and NUMBER.fullmatch(address_tokens[0])
                    and set(address_tokens) & STREET_TYPES):
                clean_address = re.sub(r"\s+None(?=\s|$)", "", address, flags=re.IGNORECASE).strip()
                worksite = Worksite(clean_address, *point, source, name.strip())
        if worksite:
            self.names[key].add(worksite)
            root = business_root(key)
            if root:
                self.name_roots[root].add(worksite)

    def _address_candidates(self, text):
        tokens = address_words(text)
        matches = set()
        for start, token in enumerate(tokens):
            if not NUMBER.fullmatch(token):
                continue
            for end in range(min(start + 10, len(tokens)), start + 1, -1):
                key = tokens[start:end]
                if end < len(tokens) and tokens[end] in DIRECTIONS:
                    continue
                exact = self.addresses.get(key)
                aliases = self.aliases.get(key, ())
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

    def venue(self, location):
        raw = (location or "").replace("モール", " MALL ")
        if re.search(r"[;/／]|または|いずれか", raw):
            return None
        key = tuple(word for word in words(raw) if word not in VENUE_QUALIFIERS)
        address = VENUES.get(key)
        return self.resolve_address(address) if address else None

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
            venue = self.venue(location)
            if venue:
                return replace(venue, source="toronto_city_landmark", business_name=business_name)
            points = self.names.get(names, ()) or self.name_roots.get(business_root(names), ())
            return (unique_worksite(points)
                    or unique_worksite(point for point in points if branch_on_street(location, title, point)))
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
    return first if all(
        civic_key(point.address) == civic_key(first.address)
        and (point.lat - first.lat) ** 2 + ((point.lng - first.lng) * 0.73) ** 2 <= 0.0006 ** 2
        for point in candidates
    ) else None
