"""Resolve explicit Peel Region civic addresses from its open address points."""

from functools import lru_cache
import json
import re
from urllib.parse import urlencode
from urllib.request import urlopen

from worksite_geocoder import DIRECTIONS, NUMBER, STREET_TYPES, Worksite, address_words, unique_worksite


ADDRESS_QUERY = (
    "https://services6.arcgis.com/ONZht79c8QWuX759/arcgis/rest/services/Address_Points/FeatureServer/0/query"
)
CITIES = {"BRAMPTON", "MISSISSAUGA"}
FIELDS = "STREETNUM,UNIT_IDENTIFIER,STREETNAME,STREETTYPE,STREETDIRECTION,MUNICIPALITY,LATITUDE,LONGITUDE"
UNIT = re.compile(r"\b(?:UNIT|SUITE)\s+#?([A-Z0-9]+)\b", re.IGNORECASE)


def address_keys(text):
    tokens = address_words(text)
    for start, number in enumerate(tokens):
        if not NUMBER.fullmatch(number):
            continue
        for end in range(start + 2, min(len(tokens), start + 9)):
            if tokens[end] not in STREET_TYPES:
                continue
            finish = end + 1
            if finish < len(tokens) and tokens[finish] in DIRECTIONS:
                finish += 1
            yield tokens[start:end], tokens[end:finish]


@lru_cache(maxsize=1000)
def civic_candidates(city, number, street):
    if city not in CITIES or not NUMBER.fullmatch(number) or not street.replace(" ", "").isalnum():
        return ()
    query = urlencode({
        "where": f"UPPER(MUNICIPALITY)='{city}' AND STREETNUM='{number}' AND UPPER(STREETNAME)='{street}'",
        "outFields": FIELDS,
        "returnGeometry": "false",
        "f": "json",
    })
    with urlopen(f"{ADDRESS_QUERY}?{query}", timeout=15) as response:
        payload = json.load(response)
    if "error" in payload or payload.get("exceededTransferLimit"):
        raise ValueError("Peel civic-address query did not return a complete result")
    return tuple(feature["attributes"] for feature in payload["features"])


def resolve_peel_address(text, location_hint=None):
    explicit = CITIES.intersection(address_words(text))
    cities = explicit or CITIES.intersection(address_words(location_hint))
    if len(cities) != 1:
        return None
    city = cities.pop()
    matches = []
    for (number, *street), suffix in address_keys(text):
        for row in civic_candidates(city, number, " ".join(street)):
            direction = row["STREETDIRECTION"] or ""
            street_type = "PKWY" if row["STREETTYPE"] == "PKY" else row["STREETTYPE"]
            canonical_suffix = address_words(f"{street_type} {direction}")
            if canonical_suffix[:len(suffix)] != suffix:
                continue
            lat, lng = row["LATITUDE"], row["LONGITUDE"]
            if lat is None or lng is None or not (43.4 < lat < 44 and -80 < lng < -79.4):
                continue
            address = " ".join(filter(None, (row["STREETNUM"], row["STREETNAME"], street_type, direction)))
            matches.append((row["UNIT_IDENTIFIER"],
                            Worksite(f"{address}, {row['MUNICIPALITY']}", lat, lng, "peel_address_points")))
    unit = UNIT.search(text) if text else None
    if unit:
        exact = {worksite for identifier, worksite in matches
                 if identifier and identifier.upper() == unit[1].upper()}
        if exact:
            return unique_worksite(exact)
    civic = {worksite for identifier, worksite in matches if not identifier}
    return unique_worksite(civic or {worksite for _, worksite in matches})
