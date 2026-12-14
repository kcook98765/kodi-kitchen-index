"""Read-only Food metadata matching and a small profile-local index."""
import hashlib
import json
import os
import re
import tempfile
import unicodedata
from collections import defaultdict
from pathlib import Path

PAGE = 200
MAX_SHOWS = 10000
MAX_EPISODES = 60000
MAX_MATCHES = 600000
MAX_CACHE = 12 * 1024 * 1024
FOOD_GENRES = {("food",), ("cooking",), ("food", "and", "drink")}
EPISODE_READ = ["tvshowid", "title", "plot"]


class LibraryError(ValueError):
    """A scan did not finish or returned incomplete data."""


def identity(value):
    return type(value) is int and value > 0


def words(value):
    if not isinstance(value, str):
        return ()
    value = unicodedata.normalize("NFKD", value[:20000].casefold()).replace("&", " and ")
    flattened = "".join(c for c in value if not unicodedata.combining(c))
    return tuple(re.findall(r"[^\W_]+", flattened, re.UNICODE))


def is_food(show):
    tags = show.get("genre")
    if not isinstance(tags, list):
        return False
    return any(words(tag) in FOOD_GENRES for tag in tags)


class Dictionary:
    def __init__(self, filename):
        raw = Path(filename).read_bytes()
        self.signature = hashlib.sha256(raw).hexdigest()
        self.terms = json.loads(raw)
        self.trie = {}
        for label, aliases in self.terms.items():
            for phrase in (label, *aliases):
                tokens = words(phrase)
                if not tokens:
                    raise ValueError("Blank dictionary entry")
                node = self.trie
                for token in tokens:
                    node = node.setdefault(token, {})
                node.setdefault(None, set()).add(label)

    def canonical(self, raw):
        """Resolve a unique full alias, without expanding a substring."""
        key = words(raw)
        if not key:
            return None
        node = self.trie
        for token in key:
            if token not in node:
                return None
            node = node[token]
        labels = node.get(None, ())
        return next(iter(labels)) if len(labels) == 1 else None

    def find(self, *fields):
        found = set()
        for field in fields:
            tokens = words(field)
            for pos in range(len(tokens)):
                node = self.trie
                for i in range(pos, len(tokens)):
                    node = node.get(tokens[i])
                    if node is None:
                        break
                    found.update(node.get(None, ()))
        return found


def batch_details(execute, calls):
    """Map a bounded Kodi batch by unique request ID, ignoring bad individual replies."""
    prepared = [
        {"jsonrpc": "2.0", "id": i, "method": method, "params": params}
        for i, (method, params) in enumerate(calls, 1)
    ]
    if not prepared:
        return []
    if len(prepared) > 80:
        raise LibraryError("Too many episode detail requests")
    try:
        values = json.loads(execute(json.dumps(prepared)))
    except (ValueError, TypeError):
        return [None] * len(prepared)
    replies = [None] * len(prepared)
    seen = set()
    if isinstance(values, list):
        for value in values:
            if not isinstance(value, dict):
                continue
            rid = value.get("id")
            if type(rid) is not int or not 1 <= rid <= len(prepared):
                continue
            result = value.get("result")
            if rid not in seen and value.get("jsonrpc") == "2.0" and not value.get("error") and isinstance(result, dict):
                replies[rid - 1] = result
            else:
                replies[rid - 1] = None
            seen.add(rid)
    return replies


def page_rows(call, method, key, ceiling, **params):
    start = 0
    known_total = None
    while True:
        result = call(method, limits={"start": start, "end": start + PAGE}, **params)
        limits = result.get("limits")
        if not isinstance(limits, dict):
            raise LibraryError("Missing page metadata")
        total, end = limits.get("total"), limits.get("end")
        rows = result.get(key, [])
        if (type(total) is not int or type(end) is not int or not 0 <= start <= end <= total <= ceiling
                or limits.get("start") != start or not isinstance(rows, list) or len(rows) != end - start
                or any(not isinstance(r, dict) for r in rows)
                or (known_total is not None and total != known_total)):
            raise LibraryError("Inconsistent library page")
        yield from rows
        if end == total:
            return
        if end == start:
            raise LibraryError("Incomplete library page")
        known_total, start = total, end


def scan(call, dictionary, cancelled=lambda: False, personal=None):
    index = defaultdict(set)
    read, matches = 0, 0
    shows = page_rows(call, "VideoLibrary.GetTVShows", "tvshows", MAX_SHOWS, properties=["genre"] + (["uniqueid"] if personal else []))
    for show in shows:
        if cancelled():
            raise LibraryError("Scan canceled")
        if not is_food(show):
            continue
        showid = show.get("tvshowid")
        if not identity(showid):
            raise LibraryError("Invalid Food show identity")
        rows = page_rows(call, "VideoLibrary.GetEpisodes", "episodes", MAX_EPISODES,
                         tvshowid=showid, properties=EPISODE_READ + (["season", "episode", "uniqueid"] if personal else []))
        for row in rows:
            if cancelled():
                raise LibraryError("Scan canceled")
            read += 1
            if read > MAX_EPISODES:
                raise LibraryError("Episode limit reached")
            eid = row.get("episodeid")
            if not identity(eid) or row.get("tvshowid") != showid:
                raise LibraryError("Mismatched episode identity")
            terms = dictionary.find(row.get("title"), row.get("plot"))
            if personal:
                terms.update(personal.lookup(show,row))
            for term in terms:
                if eid not in index[term]:
                    matches += 1
                    if matches > MAX_MATCHES:
                        raise LibraryError("Index limit reached")
                    index[term].add(eid)
    return {term: sorted(ids) for term, ids in index.items()}


def group_terms(index, show_empty=False):
    groups = defaultdict(list)
    for term in sorted(index, key=str.casefold):
        if index[term] or show_empty:
            letter = words(term)[0][0].upper()
            groups[letter].append(term)
    return dict(sorted(groups.items()))


def load_index(path, dictionary, personal=None):
    try:
        with Path(path).open("rb") as handle:
            raw = handle.read(MAX_CACHE + 1)
        if len(raw) > MAX_CACHE:
            return None
        data = json.loads(raw)
        if data.get("version") != 1 or data.get("dictionary") != dictionary.signature:
            return None
        if data.get("personal", "") != (personal.signature if personal else ""):
            return None
        index = data.get("index")
        if not isinstance(index, dict):
            return None
        match_count = 0
        for term, ids in index.items():
            if (term not in dictionary.terms and (not personal or term not in personal.terms)
                    or not isinstance(ids, list) or not ids or not all(map(identity, ids))):
                return None
            if len(ids) != len(set(ids)):
                return None
            match_count += len(ids)
            if len(ids) > MAX_EPISODES or match_count > MAX_MATCHES:
                return None
        return index
    except (OSError, ValueError, TypeError, AttributeError):
        return None


def save_index(path, dictionary, index, personal=None):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps({"version": 1, "dictionary": dictionary.signature,
                          "personal": personal.signature if personal else "", "index": index},
                         ensure_ascii=False, separators=(",", ":")).encode()
    write_local(path,payload,MAX_CACHE)


def write_local(path, payload, limit):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if len(payload) > limit:
        raise LibraryError("Index too large to save")
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
            tmp = handle.name
            handle.write(payload)
        os.replace(tmp, path)
    finally:
        if tmp is not None and os.path.exists(tmp):
            os.unlink(tmp)
