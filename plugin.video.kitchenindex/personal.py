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


class PersonalLinks:
    def __init__(self, payload=None):
        self.signature = ""
        self.terms = set()
        self.direct = defaultdict(set)
        self.by_show = defaultdict(set)
        self.records = []
        self.hits = set()
        if payload is None:
            return
        if not 0 < len(payload) <= MAX_BYTES:
            raise LibraryError("Personal pack size is invalid")
        doc = json.loads(payload)
        if not isinstance(doc,dict) or doc.get("format") != "kitchen-index-personal-v1":
            raise LibraryError("Unsupported personal pack format")
        records = doc.get("records")
        if not isinstance(records, list) or not 1 <= len(records) <= MAX_ROWS:
            raise LibraryError("Invalid personal pack size")
        for item in records:
            if not isinstance(item, dict):
                raise LibraryError("Invalid personal link")
            direct = provider_ids(item.get("episode_ids"))
            show = provider_ids(item.get("show_ids"))
            season, episode = item.get("season"), item.get("episode")
            title = words(item.get("title"))
            terms = item.get("terms")
            if not isinstance(terms,list) or not 1 <= len(terms) <= 60 or any(not clean_term(t) or clean_term(t)!=t for t in terms):
                raise LibraryError("Invalid personal vocabulary")
            has_fallback = bool(show and title and type(season) is int and type(episode) is int and 0<=season<=9999 and 0<=episode<=99999)
            if not direct and not has_fallback:
                raise LibraryError("A personal episode has no usable identity")
            idx=len(self.records)
            self.records.append((direct,show,season,episode,title,frozenset(terms)))
            self.terms.update(terms)
            for k,v in direct.items():
                self.direct[k,v].add(idx)
            if has_fallback:
                for k,v in show.items():
                    self.by_show[k,v,season,episode,title].add(idx)
        self.signature=hashlib.sha256(payload).hexdigest()

    def lookup(self, show_row, row):
        if not self.records:
            return ()
        direct=provider_ids(row.get("uniqueid"))
        show=provider_ids(show_row.get("uniqueid"))
        season,episode=row.get("season"),row.get("episode")
        matches=set()
        for provider, val in direct.items():
            matches.update(self.direct.get((provider,val),()))
        if matches:
            if len(matches)!=1:
                return ()
            record=self.records[next(iter(matches))]
            if conflict(record[0],direct) or conflict(record[1],show):
                return ()
            if type(season) is int and type(record[2]) is int and record[2]!=season:
                return ()
            if type(episode) is int and type(record[3]) is int and record[3]!=episode:
                return ()
            self.hits.add(next(iter(matches)))
            return record[-1]
        if type(season) is not int or type(episode) is not int or season<0 or episode<0:
            return ()
        title=words(row.get("title"))
        for provider, val in show.items():
            matches.update(self.by_show.get((provider,val,season,episode,title),()))
        if len(matches)!=1:
            return ()
        record=self.records[next(iter(matches))]
        if conflict(record[0],direct) or conflict(record[1],show):
            return ()
        self.hits.add(next(iter(matches)))
        return record[-1]


def read_links(profile):
    path=Path(profile)/PACK_FILENAME
    try:
        with path.open("rb") as source:
            return PersonalLinks(source.read(MAX_BYTES+1))
    except FileNotFoundError:
        return PersonalLinks()
