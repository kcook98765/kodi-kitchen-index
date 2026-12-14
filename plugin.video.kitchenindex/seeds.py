"""Portable Food seeds and their relationship to opt-in personal links."""
from errno import ENOSYS, EOPNOTSUPP, EPERM
from hashlib import sha256
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile

from kitchen import LibraryError, words
from personal import MAX_BYTES, MAX_ROWS, PersonalLinks, conflict, fallback_identity, provider_ids, read_links

SEED_FILE = "food-seed.v1.json"


def title_key(value):
    tokens = words(value)
    return sha256(" ".join(tokens).encode()).hexdigest() if tokens else ""


class FoodSeed(PersonalLinks):
    format = "kitchen-index-seed-v1"
    strict = True
    title_key = staticmethod(title_key)

    def record_title(self, item):
        value = item.get("title_key")
        return value if isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) else ""

    @staticmethod
    def validate_fields(item, direct, show, has_fallback):
        expected = {"terms"}
        if direct:
            expected.add("episode_ids")
        if has_fallback:
            expected.update(("show_ids", "season", "episode", "title_key"))
        if (set(item) != expected or ("episode_ids" in item and item["episode_ids"] != direct)
                or ("show_ids" in item and item["show_ids"] != show)):
            raise LibraryError("Invalid seed fields or provider IDs")
        if any(any(mark in tag for mark in ("/", "\\", "@")) for tag in item["terms"]):
            raise LibraryError("Seed tags must be plain food terms")


class EpisodePacks:
    """Each pack is bound independently; local Food metadata is always scanned."""

    def __init__(self, *packs):
        self.sources = tuple(pack for pack in packs if pack.signature)
        signatures = ":".join(pack.signature for pack in self.sources)
        self.signature = sha256(signatures.encode()).hexdigest() if signatures else ""
        self.terms = set().union(*(pack.terms for pack in self.sources))

    def lookup(self, show, row):
        return set().union(*(pack.lookup(show, row) for pack in self.sources))


def read_seed(path):
    try:
        with Path(path).open("rb") as source:
            return FoodSeed(source.read(MAX_BYTES + 1))
    except FileNotFoundError:
        return FoodSeed()


def read_packs(profile, personal=None, seed=None):
    return EpisodePacks(seed if seed is not None else read_seed(Path(profile) / SEED_FILE),
                        personal if personal is not None else read_links(profile))


def export_identity(show, row):
    """Take only allowlisted provider IDs already attached to the Kodi library item."""
    ident = {}
    direct = provider_ids(row.get("uniqueid"))
    if direct:
        ident["episode_ids"] = direct
    series = provider_ids(show.get("uniqueid"))
    key = title_key(row.get("title"))
    season, episode = row.get("season"), row.get("episode")
    if (series and key and type(season) is int and type(episode) is int
            and 0 <= season <= 9999 and 0 <= episode <= 99999):
        ident.update(show_ids=series, season=season, episode=episode, title_key=key)
    return ident


def seed_bytes(records):
    return (json.dumps({"format": FoodSeed.format, "records": records},
                       indent=2, ensure_ascii=False, sort_keys=True) + "\n").encode()


def identity_keys(record, strict):
    direct, show, season, episode, title, _ = record
    yield from direct.items()
    if fallback_identity(show, season, episode, title):
        for provider, value in show.items():
            slot = (provider, value, season, episode)
            yield slot if strict else (*slot, title)


def merge_episode_pack(previous, incoming, payload):
    """Union records that agree on public IDs, keeping existing owner assignments."""
    records, owners, touched = list(previous.records), {}, set()
    for number, record in enumerate(records):
        for key in identity_keys(record, incoming.strict):
            owners.setdefault(key, set()).add(number)
    incoming_keys = set()
    for record in incoming.records:
        keys = tuple(identity_keys(record, incoming.strict))
        candidates = set().union(*(owners.get(key, ()) for key in keys))
        if len(candidates) > 1 or incoming_keys.intersection(keys):
            raise LibraryError("Episode identity belongs to multiple pack records")
        incoming_keys.update(keys)
        if candidates:
            number = next(iter(candidates))
            existing = records[number]
            direct, show, season, episode, title, tags = existing
            new_direct, new_show, new_season, new_episode, new_title, new_tags = record
            if (conflict(direct, new_direct) or conflict(show, new_show)
                    or type(season) is int and type(new_season) is int and season != new_season
                    or type(episode) is int and type(new_episode) is int and episode != new_episode
                    or (fallback_identity(show, season, episode, title)
                        and fallback_identity(new_show, new_season, new_episode, new_title) and title != new_title)):
                raise LibraryError("Conflicting public IDs, episode numbers or title for an existing record")
            merged = ({**direct, **new_direct}, {**show, **new_show},
                      season if type(season) is int else new_season,
                      episode if type(episode) is int else new_episode,
                      title if fallback_identity(show, season, episode, title) else new_title or title,
                      tags | new_tags)
            if merged != existing:
                records[number] = merged
                touched.add(number)
        else:
            number = len(records)
            records.append(record)
            touched.add(number)
        for key in identity_keys(records[number], incoming.strict):
            if owners.setdefault(key, {number}) != {number}:
                raise LibraryError("Episode identity belongs to multiple pack records")
    if not touched:
        return previous, None, touched
    if len(records) > MAX_ROWS:
        raise LibraryError("Merged episode pack exceeds the record limit")
    if not previous.signature and records == incoming.records:
        return incoming, payload, touched
    encoded = []
    for direct, show, season, episode, title, terms in records:
        item = {"terms": sorted(terms)}
        if direct:
            item["episode_ids"] = direct
        if fallback_identity(show, season, episode, title):
            item.update(show_ids=show, season=season, episode=episode)
            item["title_key" if incoming.strict else "title"] = title if incoming.strict else " ".join(title)
        elif not incoming.strict:
            # A legacy direct link may carry optional guards without fallback.
            item.update(show_ids=show, season=season, episode=episode, title=" ".join(title))
        encoded.append(item)
    payload = json.dumps({"format": incoming.format, "records": encoded}, ensure_ascii=False,
                         separators=(",", ":"), sort_keys=True).encode()
    return type(incoming)(payload), payload, touched


def write_export(path, payload):
    """Publish a complete file exclusively at the explicitly chosen local path."""
    FoodSeed(payload)
    path = Path(path)
    temp = None
    try:
        with NamedTemporaryFile(dir=path.parent, delete=False) as handle:
            temp = Path(handle.name)
            handle.write(payload)
        try:
            os.link(temp, path)
        except OSError as exc:
            if exc.errno not in (ENOSYS, EOPNOTSUPP, EPERM):
                raise
            # Some local removable filesystems do not support hard links.
            destination = path.open("xb")
            try:
                with destination:
                    destination.write(payload)
            except OSError:
                path.unlink()
                raise
    finally:
        if temp is not None:
            temp.unlink()
