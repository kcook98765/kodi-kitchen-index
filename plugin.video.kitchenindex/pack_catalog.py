"""Validate the public catalog, scoped seeds and installed-pack snapshot."""
from dataclasses import dataclass
from hashlib import sha256
import json
import re
from typing import Mapping

from kitchen import MAX_SHOWS, is_food, page_rows
from personal import MAX_BYTES as SEED_LIMIT, provider_ids
from seeds import FoodSeed

CATALOG_LIMIT = 256 * 1024
PACK_LIMIT = 2 * 1024 * 1024
MAX_PACKS = 800
MAX_EPISODES = 20000
MAX_REVISION = 2**31 - 1
INSTALLED_FILE = "hosted-food-packs.v1.json"
INSTALLED_FORMAT = "kitchen-index-installed-packs-v1"
INSTALLED_LIMIT = SEED_LIMIT + CATALOG_LIMIT
CATALOG_ASSET = "catalog.v1.json"
ASSET_PATTERN = r"tvdb-[1-9][0-9]{0,12}-[0-9a-f]{16}\.json"


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _object(pairs):
    result = {}
    for key, value in pairs:
        _require(key not in result, "Duplicate JSON field")
        result[key] = value
    return result


def _loads(raw, limit):
    _require(isinstance(raw, bytes) and len(raw) <= limit, "Pack data exceeds the size limit")
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=_object)
    except (UnicodeDecodeError, RecursionError) as exc:
        raise ValueError("Invalid pack data") from exc


def _id(value):
    return isinstance(value, str) and re.fullmatch(r"[1-9][0-9]{0,12}", value)


def _count(value, limit):
    return type(value) is int and 0 < value <= limit


def _digest(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value)


@dataclass(frozen=True)
class Pack:
    series: str
    revision: int
    title: str
    asset: str
    digest: str
    length: int
    count: int


def read_catalog(raw):
    obj = _loads(raw, CATALOG_LIMIT)
    _require(isinstance(obj, dict) and set(obj) == {"format", "packs"}
             and obj["format"] == "kitchen-index-catalog-v1"
             and isinstance(obj["packs"], list) and len(obj["packs"]) <= MAX_PACKS,
             "Unsupported Food pack catalog")
    packs = {}
    for item in obj["packs"]:
        _require(isinstance(item, dict) and set(item) == {
            "revision", "series_ids", "title", "asset", "sha256", "bytes", "episode_count"
        }, "Invalid catalog entry")
        ids, title, digest = item["series_ids"], item["title"], item["sha256"]
        _require(isinstance(ids, dict) and set(ids) == {"tvdb"} and _id(ids["tvdb"]),
                 "Invalid public series ID")
        series = ids["tvdb"]
        _require(series not in packs and isinstance(title, str) and bool(title.strip())
                 and len(title) <= 200 and title.isprintable()
                 and _digest(digest)
                 and item["asset"] == "tvdb-{}-{}.json".format(series, digest[:16])
                 and _count(item["revision"], MAX_REVISION)
                 and _count(item["bytes"], PACK_LIMIT) and _count(item["episode_count"], MAX_EPISODES),
                 "Invalid or duplicate Food pack")
        packs[series] = Pack(series, item["revision"], title, item["asset"], digest,
                             item["bytes"], item["episode_count"])
    return packs


def plan(packs: Mapping[str, Pack], tracked: Mapping[str, tuple], local_ids,
         selected=(), auto=False, enabled=False):
    """Return packs plus per-series integrity warnings without contacting a host."""
    local = set(local_ids)
    if auto and not enabled:
        return (), ()
    requested = (set(tracked) if auto else set(selected)) & local
    updates, warnings = [], []
    for series in sorted(requested):
        pack = packs.get(series)
        if pack is None:
            continue
        prior = tracked.get(series)
        if prior:
            revision, digest = prior
            if pack.revision < revision or ((pack.revision == revision) != (pack.digest == digest)):
                warnings.append(series)
                continue
            if pack.revision == revision:
                continue
        updates.append(pack)
    return tuple(updates), tuple(warnings)


def local_series(call, cancelled):
    """Use only distinct public TVDB IDs from Kodi's Food shows."""
    found, duplicate = set(), set()
    for show in page_rows(call, "VideoLibrary.GetTVShows", "tvshows", MAX_SHOWS,
                          properties=["genre", "uniqueid"]):
        _require(not cancelled(), "Food pack operation canceled.")
        series = provider_ids(show.get("uniqueid")).get("tvdb") if is_food(show) else None
        if series in found:
            duplicate.add(series)
        elif series:
            found.add(series)
    return found - duplicate


class HostedFoodSeed(FoodSeed):
    """A hosted record can only bind within its exact public TVDB series."""

    @staticmethod
    def validate_fields(item, direct, show, has_fallback):
        FoodSeed.validate_fields(item, direct, show, has_fallback)
        _require(has_fallback and set(show) == {"tvdb"} and set(direct) <= {"tvdb"},
                 "Hosted Food seeds require TVDB series identities and TVDB episode IDs.")

    def candidate_keys(self, show_row, row):
        tvdb = provider_ids(show_row.get("uniqueid")).get("tvdb")
        if tvdb is None:
            return set(), set()
        direct, fallback = super().candidate_keys(show_row, row)
        return {number for number in direct if self.records[number][1]["tvdb"] == tvdb}, fallback


def validate_payload(pack, raw):
    _require(isinstance(raw, bytes) and len(raw) == pack.length <= PACK_LIMIT
             and sha256(raw).hexdigest() == pack.digest,
             "Food pack checksum or size does not match")
    payload = _loads(raw, PACK_LIMIT)
    _require(isinstance(payload, dict) and set(payload) == {"format", "records"}
             and payload["format"] == "kitchen-index-seed-v1"
             and isinstance(payload["records"], list) and len(payload["records"]) == pack.count,
             "Wrong Food pack format or episode count")
    _require(all(isinstance(record, dict) and record.get("show_ids") == {"tvdb": pack.series}
                 for record in payload["records"]), "Food pack includes another series")
    return HostedFoodSeed(raw)


@dataclass(frozen=True)
class Installed:
    seed: HostedFoodSeed
    revisions: dict
    payload: bytes = b""


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def installed_bytes(revisions, seed_payload):
    return encode({"format": INSTALLED_FORMAT, "installed": revisions,
                   "records": _loads(seed_payload, SEED_LIMIT)["records"]})


def read_installed(raw):
    data = _loads(raw, INSTALLED_LIMIT)
    _require(isinstance(data, dict) and set(data) == {"format", "installed", "records"}
             and data["format"] == INSTALLED_FORMAT, "Invalid installed Food pack snapshot.")
    revisions = data["installed"]
    _require(isinstance(revisions, dict) and 0 < len(revisions) <= MAX_PACKS
             and all(_id(series) and isinstance(pair, list) and len(pair) == 2
                     and _count(pair[0], MAX_REVISION) and _digest(pair[1]) for series, pair in revisions.items()),
             "Invalid installed Food pack revisions.")
    payload = encode({"format": FoodSeed.format, "records": data["records"]})
    seed = HostedFoodSeed(payload)
    _require({row[1]["tvdb"] for row in seed.records} == set(revisions),
             "Installed Food pack revisions do not match the series data.")
    return Installed(seed, {series: tuple(pair) for series, pair in revisions.items()}, payload)


def installed_packs(profile):
    try:
        with (profile / INSTALLED_FILE).open("rb") as file:
            return read_installed(file.read(INSTALLED_LIMIT + 1))
    except FileNotFoundError:
        return Installed(HostedFoodSeed(), {})
