"""Opt-in portable episode links. No Plex, IMDb or model network calls."""
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import re

from edits import clean_term
from kitchen import LibraryError, words

PACK_FILENAME = "personal-links.json"
MAX_BYTES = 8 * 1024 * 1024
MAX_ROWS = 20000
PROVIDERS = ("imdb", "tmdb", "tvdb")


def provider_ids(value):
    if not isinstance(value, dict):
        return {}
    result = {}
    for provider in PROVIDERS:
        val = value.get(provider)
        if type(val) is int:
            val = str(val)
        if isinstance(val, str) and re.fullmatch(r"tt[0-9]{5,14}" if provider=="imdb" else r"[1-9][0-9]{0,12}",val):
            result[provider] = val
    return result


def conflict(left, right):
    return any(left.get(k) != right[k] for k in left.keys() & right.keys())


def fallback_identity(show, season, episode, title):
    return bool(show and title and type(season) is int and type(episode) is int
                and 0 <= season <= 9999 and 0 <= episode <= 99999)


class PersonalLinks:
    format = "kitchen-index-personal-v1"
    strict = False

    @staticmethod
    def title_key(value):
        return words(value)

    def __init__(self, payload=None):
        self.signature = ""
        self.terms = set()
        self.direct = defaultdict(set)
        self.by_show = defaultdict(set)
        self.records = []
        self.hits = set()
        self.rejected = set()
        if payload is None:
            return
        if not 0 < len(payload) <= MAX_BYTES:
            raise LibraryError("Personal pack size is invalid")
        try:
            doc = json.loads(payload, object_pairs_hook=unique_fields if self.strict else None)
        except (UnicodeError, RecursionError) as exc:
            raise LibraryError("Invalid episode pack JSON") from exc
        if not isinstance(doc,dict) or doc.get("format") != self.format:
            raise LibraryError("Unsupported personal pack format")
        if self.strict and set(doc) != {"format", "records"}:
            raise LibraryError("Unexpected seed fields")
        records = doc.get("records")
        if not isinstance(records, list) or not 1 <= len(records) <= MAX_ROWS:
            raise LibraryError("Invalid personal pack size")
        fallback_keys = set()
        for item in records:
            if not isinstance(item, dict):
                raise LibraryError("Invalid personal link")
            direct = provider_ids(item.get("episode_ids"))
            show = provider_ids(item.get("show_ids"))
            season, episode = item.get("season"), item.get("episode")
            title = self.record_title(item)
            terms = item.get("terms")
            if not isinstance(terms,list) or not 1 <= len(terms) <= 60 or any(not clean_term(t) or clean_term(t)!=t for t in terms):
                raise LibraryError("Invalid personal vocabulary")
            has_fallback = fallback_identity(show, season, episode, title)
            if not direct and not has_fallback:
                raise LibraryError("A personal episode has no usable identity")
            if self.strict:
                self.validate_fields(item, direct, show, has_fallback)
                keys = {(k, v, season, episode) for k, v in show.items()}
                if any(pair in self.direct for pair in direct.items()) or fallback_keys & keys:
                    raise LibraryError("Duplicate seed episode identity")
                if len(set(terms)) != len(terms):
                    raise LibraryError("Duplicate seed term")
                fallback_keys.update(keys)
            idx=len(self.records)
            self.records.append((direct,show,season,episode,title,frozenset(terms)))
            self.terms.update(terms)
            for k,v in direct.items():
                self.direct[k,v].add(idx)
            if has_fallback:
                for k,v in show.items():
                    self.by_show[k,v,season,episode,title].add(idx)
        self.signature=hashlib.sha256(payload).hexdigest()

    def record_title(self, item):
        return self.title_key(item.get("title"))

    def candidate_keys(self, show_row, row):
        direct = provider_ids(row.get("uniqueid"))
        show = provider_ids(show_row.get("uniqueid"))
        season, episode = row.get("season"), row.get("episode")
        direct_keys = set().union(*(self.direct.get(pair, ()) for pair in direct.items()))
        fallback_keys = set()
        if self.by_show and show and type(season) is int and type(episode) is int:
            title = self.title_key(row.get("title"))
            for provider, value in show.items():
                fallback_keys.update(self.by_show.get((provider, value, season, episode, title), ()))
        return direct_keys, fallback_keys

    def match(self, show_row, row):
        if not self.records:
            return None
        direct=provider_ids(row.get("uniqueid"))
        show=provider_ids(show_row.get("uniqueid"))
        season,episode=row.get("season"),row.get("episode")
        direct_keys, fallback_keys = self.candidate_keys(show_row, row)
        if self.strict and len(direct_keys | fallback_keys) > 1:
            return None
        matches = direct_keys or fallback_keys
        if matches:
            if len(matches)!=1:
                return None
            record=self.records[next(iter(matches))]
            if conflict(record[0],direct) or conflict(record[1],show):
                return None
            if type(season) is int and type(record[2]) is int and record[2]!=season:
                return None
            if type(episode) is int and type(record[3]) is int and record[3]!=episode:
                return None
            return next(iter(matches))
        return None


    def lookup(self, show_row, row):
        record = self.match(show_row, row)
        return self.records[record][-1] if record is not None else ()


def read_links(profile):
    path=Path(profile)/PACK_FILENAME
    try:
        with path.open("rb") as source:
            return PersonalLinks(source.read(MAX_BYTES+1))
    except FileNotFoundError:
        return PersonalLinks()


def unique_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise LibraryError("Duplicate JSON field in seed")
    return fields
