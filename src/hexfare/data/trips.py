"""Coordinate-era TLC ingestion with explicit provenance and local-time semantics."""

import csv
import hashlib
import heapq
import json
import math
import os
import tempfile
import urllib.parse
import urllib.request
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from hexfare.geo.index import distance_m
from hexfare.sim.trace import canonical

SOURCE = "https://data.cityofnewyork.us/resource/2yzn-sicd.csv"
CATALOG = "https://www.nyc.gov/site/tlc/about/tlc-trip-record-data.page"
MAX_TRIPS = 10_000
MAX_SOURCE_BYTES = 64 * 1024 * 1024
COORDINATES = ("pickup_latitude", "pickup_longitude", "dropoff_latitude", "dropoff_longitude")


def local_time(value: str) -> datetime:
    """Return UTC; reject DST folds/gaps instead of choosing an unrecorded offset."""
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is not None:
        return parsed.astimezone(UTC)
    zone = ZoneInfo("America/New_York")
    candidates = {
        parsed.replace(tzinfo=zone, fold=fold).astimezone(UTC)
        for fold in (0, 1)
        if parsed.replace(tzinfo=zone, fold=fold)
        .astimezone(UTC)
        .astimezone(zone)
        .replace(tzinfo=None)
        == parsed
    }
    if len(candidates) != 1:
        raise ValueError("ambiguous or nonexistent America/New_York timestamp")
    return candidates.pop()


@dataclass(frozen=True, slots=True)
class Trip:
    request_id: str
    at_us: int
    pickup_lat: float
    pickup_lon: float
    dropoff_lat: float
    dropoff_lon: float
    duration_us: int
    distance_m: float

    def __post_init__(self):
        if not isinstance(self.request_id, str) or not self.request_id or len(self.request_id) > 64:
            raise ValueError("invalid trip identity")
        if type(self.at_us) is not int or type(self.duration_us) is not int:
            raise ValueError("trip times must be integer microseconds")
        if self.at_us < 0 or not 1_000_000 <= self.duration_us <= 6 * 3600_000_000:
            raise ValueError("invalid trip timing")
        for lat, lon in ((self.pickup_lat, self.pickup_lon), (self.dropoff_lat, self.dropoff_lon)):
            if not (40.4 <= lat <= 41.1 and -74.3 <= lon <= -73.5):
                raise ValueError("coordinate outside supported NYC bounds")
        if not math.isfinite(self.distance_m) or not 0 < self.distance_m <= 250_000:
            raise ValueError("invalid reported trip distance")
        seconds = self.duration_us / 1_000_000
        chord = distance_m(self.pickup_lat, self.pickup_lon, self.dropoff_lat, self.dropoff_lon)
        if max(self.distance_m, chord) / seconds > 60:
            raise ValueError("occupied trip exceeds 60 m/s quality ceiling")


def _hash(workload):
    return hashlib.sha256(
        canonical({k: v for k, v in workload.items() if k != "dataset_hash"})
    ).hexdigest()


def validate_workload(workload):
    if workload.get("schema_version") != 1 or workload.get("kind") != "historical_trips":
        raise ValueError("unsupported historical workload")
    if workload.get("dataset_hash") != _hash(workload):
        raise ValueError("historical dataset checksum mismatch")
    trips = [Trip(**row) for row in workload["trips"]]
    horizon = workload["duration_us"]
    if type(horizon) is not int or not 0 < horizon <= 24 * 3600_000_000:
        raise ValueError("invalid historical horizon")
    if not 1 <= len(trips) <= MAX_TRIPS or len({t.request_id for t in trips}) != len(trips):
        raise ValueError("invalid historical trip count or duplicate identities")
    if any(t.at_us >= horizon for t in trips) or trips != sorted(
        trips, key=lambda t: (t.at_us, t.request_id)
    ):
        raise ValueError("historical arrivals must be sorted inside the fixed horizon")
    return trips


def load_workload(path):
    path = Path(path)
    if path.stat().st_size > MAX_SOURCE_BYTES:
        raise ValueError("historical workload too large")
    workload = json.loads(path.read_text())
    validate_workload(workload)
    return workload


def normalize(path, *, start, seconds=600, limit=1000):
    if not 1 <= limit <= MAX_TRIPS or not 0 < seconds <= 86400:
        raise ValueError("historical import requires 1..10000 trips and a window <=24h")
    origin = local_time(start)
    duration_us = round(seconds * 1_000_000)
    path = Path(path)
    if path.stat().st_size > MAX_SOURCE_BYTES:
        raise ValueError("source exceeds 64 MiB import budget")
    with path.open("rb") as stream:
        source_hash = hashlib.file_digest(stream, "sha256").hexdigest()
    counts, trips = Counter(), []
    with path.open(newline="", encoding="utf-8-sig") as stream:
        reader = csv.DictReader(stream)
        fields = set(reader.fieldnames or [])
        if not set(COORDINATES) <= fields:
            raise ValueError("coordinate CSV required; zone IDs cannot be treated as precise GPS")
        pickup = next((k for k in ("tpep_pickup_datetime", "pickup_datetime") if k in fields), None)
        dropoff = next(
            (k for k in ("tpep_dropoff_datetime", "dropoff_datetime") if k in fields), None
        )
        if not pickup or not dropoff or "trip_distance" not in fields:
            raise ValueError("missing TLC pickup/dropoff timestamp or trip_distance columns")
        for row_number, row in enumerate(reader, 1):
            counts["rows_scanned"] += 1
            if counts["rows_scanned"] > 1_000_000:
                raise ValueError("source exceeds one-million-row scan budget")
            try:
                picked, dropped = local_time(row[pickup]), local_time(row[dropoff])
            except (ValueError, TypeError):
                counts["invalid_timestamp"] += 1
                continue
            at_us = (picked - origin) // timedelta(microseconds=1)
            if not 0 <= at_us < duration_us:
                counts["outside_window"] += 1
                continue
            try:
                lat, lon, end_lat, end_lon = (float(row[key]) for key in COORDINATES)
                trip = Trip(
                    f"tlc-{row_number:08}",
                    at_us,
                    lat,
                    lon,
                    end_lat,
                    end_lon,
                    (dropped - picked) // timedelta(microseconds=1),
                    float(row["trip_distance"]) * 1609.344,
                )
            except (ValueError, TypeError):
                counts["invalid_trip"] += 1
                continue
            counts["valid_in_window"] += 1
            candidate = (-at_us, -row_number, asdict(trip))
            if len(trips) < limit:
                heapq.heappush(trips, candidate)
            elif candidate[:2] > trips[0][:2]:
                heapq.heapreplace(trips, candidate)
    trips = [entry[2] for entry in trips]
    trips.sort(key=lambda t: (t["at_us"], t["request_id"]))
    counts["omitted_by_limit"] = counts["valid_in_window"] - len(trips)
    if not trips:
        raise ValueError(f"no usable historical trips: {dict(counts)}")
    counts["retained"] = len(trips)
    source = {"sha256": source_hash, "bytes": path.stat().st_size, "format": "coordinate_csv"}
    receipt_path = path.with_suffix(".source.json")
    if receipt_path.exists():
        receipt = json.loads(receipt_path.read_text())
        if receipt["sha256"] != source_hash:
            raise ValueError("download receipt and source checksum disagree")
        source["download"] = receipt
    workload = {
        "schema_version": 1,
        "kind": "historical_trips",
        "source": source,
        "start_utc": origin.isoformat(),
        "timezone": "America/New_York",
        "duration_us": duration_us,
        "selection": "first valid trips ordered by pickup time/source row",
        "quality_rules": {
            "max_occupied_speed_mps": 60,
            "max_trip_hours": 6,
            "max_reported_distance_m": 250_000,
            "latitude_bounds": [40.4, 41.1],
            "longitude_bounds": [-74.3, -73.5],
        },
        "counts": dict(counts),
        "trips": trips,
        "assumptions": [
            "Meter-engagement timestamp is a demand-arrival proxy, not observed request time.",
            "Coordinates are vendor-reported; TLC does not warrant accuracy.",
            "Observed occupied duration is retained; road geometry is not available.",
            "No real driver identities or original fleet supply are reconstructed.",
        ],
    }
    workload["dataset_hash"] = _hash(workload)
    validate_workload(workload)
    return workload


def fetch_tlc(output, *, start, seconds=600, limit=1000, bbox=None):
    """Fetch an explicitly bounded slice from the official 2015 coordinate archive."""
    origin = local_time(start)
    if not 1 <= limit <= MAX_TRIPS or not 0 < seconds <= 86400:
        raise ValueError("invalid fetch budget")
    local = origin.astimezone(ZoneInfo("America/New_York")).replace(tzinfo=None)
    end = (
        (origin + timedelta(seconds=seconds))
        .astimezone(ZoneInfo("America/New_York"))
        .replace(tzinfo=None)
    )
    if local.year != 2015 or end.year != 2015 or end <= local:
        raise ValueError("coordinate fetch supports unambiguous windows within 2015")
    fields = ["pickup_datetime", "dropoff_datetime", *COORDINATES, "trip_distance"]
    query = {
        "$select": ",".join(fields),
        "$where": (
            f"pickup_datetime >= '{local.isoformat()}' AND pickup_datetime < '{end.isoformat()}'"
        ),
        "$order": ",".join(fields),
        "$limit": str(limit),
    }
    url = SOURCE + "?" + urllib.parse.urlencode(query)
    if bbox is not None:
        west, south, east, north = bbox
        if not (-74.3 <= west < east <= -73.5 and 40.4 <= south < north <= 41.1):
            raise ValueError("TLC fetch bounds must be inside supported NYC bounds")
        for prefix in ("pickup", "dropoff"):
            query["$where"] += (
                f" AND {prefix}_latitude >= {south} AND {prefix}_latitude <= {north}"
                f" AND {prefix}_longitude >= {west} AND {prefix}_longitude <= {east}"
            )
        url = SOURCE + "?" + urllib.parse.urlencode(query)
    output = Path(output)
    if output.exists():
        raise ValueError("fetch output must be a new CSV path")
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    digest, size = hashlib.sha256(), 0
    try:
        request = urllib.request.Request(url, headers={"User-Agent": "Hexfare research lab"})
        with (
            urllib.request.urlopen(request, timeout=30) as response,
            tempfile.NamedTemporaryFile(
                mode="wb", prefix=".tlc-", dir=output.parent, delete=False
            ) as stream,
        ):
            temporary = Path(stream.name)
            while chunk := response.read(64 * 1024):
                size += len(chunk)
                if size > MAX_SOURCE_BYTES:
                    raise ValueError("download exceeds 64 MiB budget")
                stream.write(chunk)
                digest.update(chunk)
            stream.flush()
            os.fsync(stream.fileno())
        # Validate schema and usable rows before publishing the raw download.
        normalize(temporary, start=start, seconds=seconds, limit=limit)
        temporary.replace(output)
        receipt = {
            "url": url,
            "catalog": CATALOG,
            "sha256": digest.hexdigest(),
            "bytes": size,
            "retrieved_utc": datetime.now(UTC).isoformat(),
            "row_limit": limit,
            "selection": "ordered API prefix; may truncate the requested window",
            "bbox": list(bbox) if bbox is not None else None,
        }
        output.with_suffix(".source.json").write_bytes(canonical(receipt) + b"\n")
        return receipt
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
