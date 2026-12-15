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
TEXT_LIMIT = 20000
WORD = re.compile(r"[^\W_]+")


class LibraryError(ValueError):
    """A scan did not finish or returned incomplete data."""


def identity(value):
    return type(value) is int and value > 0


def normalized_text(value):
    value = unicodedata.normalize("NFKD", value.casefold()).replace("&", " and ")
    return "".join(c for c in value if not unicodedata.combining(c))


def words(value):
    return tuple(WORD.findall(normalized_text(value[:TEXT_LIMIT]))) if isinstance(value, str) else ()


def word_spans(value):
    """Map scanner tokens back to the characters in a plain-text plot."""
    parts, starts, ends = [], [], []
    for start, char in enumerate(value[:TEXT_LIMIT]):
        part = normalized_text(char)
        if part:
            parts.append(part)
            starts.extend([start] * len(part))
            ends.extend([start + 1] * len(part))
        elif ends:
            # Keep decomposed accents attached to the preceding display character.
            ends[-1] = start + 1
    for match in WORD.finditer("".join(parts)):
        end = ends[match.end() - 1]
        if end == TEXT_LIMIT < len(value):
            following = normalized_text(value[end])
            if not following or WORD.match(following):
                break
        yield match.group(), starts[match.start()], end


def is_food(show):
    tags = show.get("genre")
    if not isinstance(tags, list):
        return False
    return any(words(tag) in FOOD_GENRES for tag in tags)


class Dictionary:
    def __init__(self, filename, additions=None, local=None):
        raw = Path(filename).read_bytes()
        if additions or local:
            from vocabulary import apply_local_terms, merge_vocabulary
            terms = merge_vocabulary(json.loads(raw), additions or {})
            raw = json.dumps(apply_local_terms(terms, local or {}), sort_keys=True, ensure_ascii=False).encode()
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
        labels = self.phrase_labels(raw)
        return next(iter(labels)) if len(labels) == 1 else None

    def phrase_labels(self, raw):
        node = self.trie
        for token in words(raw):
            if token not in node:
                return ()
            node = node[token]
        return node.get(None, ())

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


def episode_number(value):
    return (0, value) if type(value) is int and value >= 0 else (1, 0)


def scan(call, dictionary, cancelled=lambda: False, personal=None, catalog=None):
    index = defaultdict(set)
    read, matches = 0, 0
    sources = getattr(personal, "sources", (personal,)) if personal else ()
    bindings = [{} for _ in sources]
    rejected = [set() for _ in sources]

    def add(eid, terms):
        nonlocal matches
        for term in terms:
            if eid not in index[term]:
                matches += 1
                if matches > MAX_MATCHES:
                    raise LibraryError("Index limit reached")
                index[term].add(eid)

    if cancelled():
        raise LibraryError("Scan canceled")
    show_fields = ["genre"] + (["title"] if catalog is not None else []) + (["uniqueid"] if personal else [])
    episode_fields = EPISODE_READ + (["season", "episode"] if personal or catalog is not None else [])
    if personal:
        episode_fields += ["uniqueid"]
    shows = page_rows(call, "VideoLibrary.GetTVShows", "tvshows", MAX_SHOWS, properties=show_fields)
    for show in shows:
        if cancelled():
            raise LibraryError("Scan canceled")
        if not is_food(show):
            continue
        showid = show.get("tvshowid")
        if not identity(showid):
            raise LibraryError("Invalid Food show identity")
        ordering = []
        rows = page_rows(call, "VideoLibrary.GetEpisodes", "episodes", MAX_EPISODES,
                         tvshowid=showid, properties=episode_fields)
        for row in rows:
            if cancelled():
                raise LibraryError("Scan canceled")
            read += 1
            if read > MAX_EPISODES:
                raise LibraryError("Episode limit reached")
            eid = row.get("episodeid")
            if not identity(eid) or row.get("tvshowid") != showid:
                raise LibraryError("Mismatched episode identity")
            if catalog is not None:
                ordering.append((episode_number(row.get("season")), episode_number(row.get("episode")), eid))
            add(eid, dictionary.find(row.get("title"), row.get("plot")))
            for pack, bound, rejects in zip(sources, bindings, rejected):
                record = pack.match(show, row)
                if record is not None:
                    if record in bound and bound[record] != eid:
                        rejects.add(record)
                    bound[record] = eid
                elif pack.strict:
                    direct, fallback = pack.candidate_keys(show, row)
                    rejects.update(direct | fallback)
        if ordering:
            name = show.get("title")
            name = name.strip()[:512] if isinstance(name, str) else ""
            catalog.append((name, showid, [entry[-1] for entry in sorted(ordering)]))
    if catalog is not None:
        catalog.sort(key=lambda entry: (entry[0].casefold(), entry[0], entry[1]))
    for pack, bound, rejects in zip(sources, bindings, rejected):
        accepted = set(bound) - rejects
        for record in accepted:
            if cancelled():
                raise LibraryError("Scan canceled")
            add(bound[record], pack.records[record][-1])
        pack.hits = accepted
        pack.rejected = rejects
        pack.matched_episodes = {record: bound[record] for record in accepted}
    return {term: sorted(ids) for term, ids in index.items()}


def group_terms(index, show_empty=False):
    groups = defaultdict(list)
    for term in sorted(index, key=str.casefold):
        if index[term] or show_empty:
            letter = words(term)[0][0].upper()
            groups[letter].append(term)
    return dict(sorted(groups.items()))


def load_cache(path, dictionary, personal=None):
    try:
        with Path(path).open("rb") as handle:
            raw = handle.read(MAX_CACHE + 1)
        if len(raw) > MAX_CACHE:
            return None
        data = json.loads(raw)
        if data.get("version") != (2 if personal and personal.signature else 1) or data.get("dictionary") != dictionary.signature:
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
        stamp = data.get("library")
        return index, stamp if isinstance(stamp, str) and len(stamp) == 64 else None, read_catalog(data.get("episodes"))
    except (OSError, ValueError, TypeError, AttributeError, RecursionError):
        return None


def load_index(path, dictionary, personal=None):
    cache = load_cache(path, dictionary, personal)
    return cache[0] if cache is not None else None


def read_catalog(groups):
    if not isinstance(groups, list) or len(groups) > MAX_SHOWS:
        return None
    shows, episodes = set(), set()
    for group in groups:
        if not isinstance(group, list) or len(group) != 3:
            return None
        name, show, ids = group
        if (not isinstance(name, str) or len(name) > 512 or not identity(show) or show in shows
                or not isinstance(ids, list) or not ids or len(ids) + len(episodes) > MAX_EPISODES
                or not all(map(identity, ids)) or len(ids) != len(set(ids)) or episodes.intersection(ids)):
            return None
        shows.add(show)
        episodes.update(ids)
    return groups


def save_index(path, dictionary, index, personal=None, stamp=None, cancelled=lambda: False, catalog=None):
    payload = json.dumps({"version": 2 if personal and personal.signature else 1, "dictionary": dictionary.signature,
                          "personal": personal.signature if personal else "", "library": stamp, "index": index,
                          "episodes": catalog},
                         ensure_ascii=False, separators=(",", ":")).encode()
    write_local(path, payload, MAX_CACHE, cancelled)


def write_local(path, payload, limit, cancelled=lambda: False):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if len(payload) > limit:
        raise LibraryError("Index too large to save")
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
            tmp = handle.name
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        if cancelled():
            raise LibraryError("Operation canceled. Existing index kept.")
        os.replace(tmp, path)
    finally:
        if tmp is not None and os.path.exists(tmp):
            os.unlink(tmp)
