"""Local profile transactions for index refreshes and additive imports."""
from contextlib import closing, contextmanager
from enum import IntEnum
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3

from kitchen import (Dictionary, LibraryError, MAX_SHOWS, identity, is_food, load_cache,
                     page_rows, save_index, scan, write_local)
from local_dictionary import LOCAL_FILE, plan_local_term, read_local_terms
from pack_catalog import (INSTALLED_FILE, INSTALLED_LIMIT, installed_bytes, installed_packs, local_series,
                          plan, read_installed, validate_payload)
from personal import MAX_BYTES as EPISODE_BYTES, PACK_FILENAME as PERSONAL_FILE, PersonalLinks, read_links
from seeds import SEED_FILE, EpisodePacks, FoodSeed, merge_episode_pack, read_packs, read_seed
from vocabulary import (MAX_BYTES as VOCAB_BYTES, PACK_FILENAME as VOCAB_FILE, merge_shared,
                        parse_vocabulary, read_vocabulary, vocabulary_bytes)

INDEX = "index.json"
PENDING = "index-pending.json"
IMPORT_LIMITS = {"seed": EPISODE_BYTES, "personal": EPISODE_BYTES, "vocabulary": VOCAB_BYTES}


class HostedInstall(IntEnum):
    NO_CHANGE = 0
    APPLIED = 1
    FUTURE_ONLY = 2


class ProfileBusy(LibraryError):
    pass


@contextmanager
def profile_writer(profile, timeout=0):
    """Serialize writers across Kodi's separate plugin and script interpreters."""
    profile.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(profile / "index-writer.sqlite3", timeout=timeout)) as con:
        try:
            con.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as exc:
            if "locked" in str(exc).lower() or "busy" in str(exc).lower():
                raise ProfileBusy("The Food index is busy. Try again in a moment.") from exc
            raise
        yield


def library_stamp(call, cancelled):
    """Read only bounded TV-show summaries for the reopen fallback."""
    counts = {}
    for show in page_rows(call, "VideoLibrary.GetTVShows", "tvshows", MAX_SHOWS, properties=["genre", "episode"]):
        check_cancelled(cancelled)
        if is_food(show):
            sid, count = show.get("tvshowid"), show.get("episode")
            if not identity(sid) or sid in counts:
                raise LibraryError("Invalid Food show identity")
            if type(count) is not int or count < 0:
                return None
            counts[sid] = count
    return sha256(json.dumps(sorted(counts.items())).encode()).hexdigest()


def check_cancelled(cancelled):
    if cancelled():
        raise LibraryError("Operation canceled. Existing index kept.")


class ProfileIndex:
    def __init__(self, profile, source, call, base=None):
        self.path = Path(profile)
        self.source = source
        self.call = call
        self.base = base if base is not None else Dictionary(source)

    def dictionary(self, shared, local):
        return Dictionary(self.source, shared, local) if shared or local else self.base

    def packs(self, *, seed=None, personal=None, hosted=None):
        local = read_packs(self.path, personal=personal, seed=seed)
        if hosted is None:
            hosted = installed_packs(self.path).seed
        return EpisodePacks(*local.sources, hosted) if hosted.signature else local

    def inputs(self):
        return self.dictionary(read_vocabulary(self.path), read_local_terms(self.path)), self.packs()

    def cache(self, dictionary, packs):
        for name in (PENDING, INDEX):
            cached = load_cache(self.path / name, dictionary, packs)
            if cached is not None:
                return cached
        return None

    def snapshot(self, include_catalog=False):
        dictionary, packs = self.inputs()
        cached = self.cache(dictionary, packs)
        result = dictionary, packs, cached[0] if cached is not None else None
        return (*result, cached[2] if cached is not None else None) if include_catalog else result

    def scan(self, dictionary, packs, cancelled, before, seed=None, touched=None):
        catalog = []
        result = scan(self.call, dictionary, cancelled, packs if packs.signature else None, catalog)
        if seed is not None:
            if seed.strict and seed.rejected:
                raise LibraryError("Conflicting or duplicate public episode IDs in the Food library.")
            if not seed.hits.intersection(touched):
                raise LibraryError("No new pack records matched this Food library. Existing pack kept.")
        after = library_stamp(self.call, cancelled)
        if before is not None and after != before:
            raise LibraryError("The Food library changed during indexing. Existing index kept.")
        check_cancelled(cancelled)
        return result, after, catalog

    def refresh(self, cancelled, *, mode="force", background=False):
        """Cold reads build once. Reopen checks compare Food counts before scanning."""
        if mode == "check":
            check_cancelled(cancelled)
            dictionary, packs = self.inputs()
            cached = self.cache(dictionary, packs)
            observed = library_stamp(self.call, cancelled)
            if cached is not None and cached[2] is not None and (observed is None or observed == cached[1]):
                return None
        with profile_writer(self.path, 0 if background else 2):
            dictionary, packs = self.inputs()
            cached = self.cache(dictionary, packs)
            if mode == "missing" and cached is not None:
                return dictionary, packs, cached[0]
            check_cancelled(cancelled)
            before = library_stamp(self.call, cancelled)
            if mode == "check" and cached is not None and cached[2] is not None and (before is None or before == cached[1]):
                return None
            result, stamp, catalog = self.scan(dictionary, packs, cancelled, before)
            self.promote_pending(dictionary, packs)
            save_index(self.path / INDEX, dictionary, result, packs, stamp, cancelled, catalog)
            return dictionary, packs, result

    def promote_pending(self, dictionary, packs):
        pending = self.path / PENDING
        if pending.is_file() and load_cache(pending, dictionary, packs) is not None:
            os.replace(pending, self.path / INDEX)

    def commit(self, current, candidate, filename, payload, limit, cancelled, episode_pack=None, touched=None):
        dictionary, packs = candidate
        check_cancelled(cancelled)
        result, stamp, catalog = self.scan(dictionary, packs, cancelled, library_stamp(self.call, cancelled),
                                           episode_pack, touched)
        self.promote_pending(*current)
        pending = self.path / PENDING
        save_index(pending, dictionary, result, packs, stamp, cancelled, catalog)
        try:
            check_cancelled(cancelled)
            write_local(self.path / filename, payload, limit, cancelled)
        except (OSError, ValueError):
            pending.unlink()
            raise
        # The input file is the commit point. After interruption, readers can
        # still use the pending cache if it matches the committed inputs.
        try:
            os.replace(pending, self.path / INDEX)
        except OSError:
            pass
        return dictionary, packs, result

    def import_bytes(self, kind, payload, cancelled=lambda: False):
        """Validate and integrate selected local bytes. Return None on an exact semantic repeat."""
        if kind not in IMPORT_LIMITS or not isinstance(payload, bytes):
            raise ValueError("Choose a supported local JSON pack.")
        limit = IMPORT_LIMITS[kind]
        if not 0 < len(payload) <= limit:
            raise ValueError("Pack is empty or exceeds the byte limit.")
        incoming = {"seed": FoodSeed, "personal": PersonalLinks, "vocabulary": parse_vocabulary}[kind](payload)
        with profile_writer(self.path, 2):
            check_cancelled(cancelled)
            current = self.inputs()
            if kind == "vocabulary":
                shared, local = read_vocabulary(self.path), read_local_terms(self.path)
                merged = merge_shared(self.base.terms, shared, local, incoming)
                if merged == shared:
                    return None
                return self.commit(current, (self.dictionary(merged, local), current[1]), VOCAB_FILE,
                                   vocabulary_bytes(merged), limit, cancelled)
            is_seed = kind == "seed"
            previous = read_seed(self.path / SEED_FILE) if is_seed else read_links(self.path)
            episode_pack, merged_bytes, touched = merge_episode_pack(previous, incoming, payload)
            if merged_bytes is None:
                return None
            if is_seed:
                hosted = installed_packs(self.path).seed
                if hosted.signature:
                    merge_episode_pack(hosted, incoming, payload)
            packs = self.packs(**{"seed" if is_seed else "personal": episode_pack})
            return self.commit(current, (current[0], packs), SEED_FILE if is_seed else PERSONAL_FILE,
                               merged_bytes, limit, cancelled, episode_pack, touched)

    def install_hosted(self, entry, payload, cancelled):
        """Publish validated additive episode data and its revision in one atomic replace."""
        incoming = validate_payload(entry, payload)
        with profile_writer(self.path, 2):
            check_cancelled(cancelled)
            installed = installed_packs(self.path)
            local = local_series(self.call, cancelled)
            updates, warnings = plan({entry.series: entry}, installed.revisions, local, selected=(entry.series,))
            if entry.series not in local:
                raise LibraryError("The pack's TVDB series is no longer an unambiguous Food show.")
            if warnings:
                raise LibraryError("Food pack revision or checksum conflicts with the installed version.")
            if not updates:
                return HostedInstall.NO_CHANGE
            manual = read_seed(self.path / SEED_FILE)
            if manual.signature:
                merge_episode_pack(manual, FoodSeed(payload), payload)
            _, merged, touched = merge_episode_pack(installed.seed, incoming, payload)
            revisions = {**installed.revisions, entry.series: (entry.revision, entry.digest)}
            data = installed_bytes(revisions, merged or installed.payload)
            candidate = read_installed(data)
            if merged is not None:
                current = self.inputs()
                packs = self.packs(seed=manual, hosted=candidate.seed)
                eligible = touched
                if entry.series in installed.revisions:
                    # An installed series may add only episodes the user does not
                    # have yet, provided this same series still binds locally.
                    eligible = {number for number, record in enumerate(candidate.seed.records)
                                if record[1]["tvdb"] == entry.series}
                self.commit(current, (current[0], packs), INSTALLED_FILE, data, INSTALLED_LIMIT,
                            cancelled, candidate.seed, eligible)
                if not candidate.seed.hits.intersection(touched):
                    return HostedInstall.FUTURE_ONLY
            else:
                # The full validated seed is already stored. Its revision can
                # advance without rebuilding a byte-identical episode index.
                write_local(self.path / INSTALLED_FILE, data, INSTALLED_LIMIT, cancelled)
            return HostedInstall.APPLIED

    def add_term(self, name, synonyms, cancelled):
        with profile_writer(self.path, 2):
            current = self.inputs()
            shared, local = read_vocabulary(self.path), read_local_terms(self.path)
            term, updated = plan_local_term(self.source, shared, local, name, synonyms)
            self.commit(current, (self.dictionary(shared, updated), current[1]), LOCAL_FILE,
                        vocabulary_bytes(updated), VOCAB_BYTES, cancelled)
            return term
