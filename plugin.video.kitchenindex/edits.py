"""Manual matches in Kitchen Index's own profile database, never Kodi's."""
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import unicodedata

from kitchen import LibraryError, MAX_MATCHES, identity, words

MAX_EDITS = 2000
MAX_TERMS_PER_EDIT = 64
MAX_TERM_LENGTH = 64
EDIT_FILE = "manual-matches.sqlite3"


@dataclass(frozen=True)
class Edit:
    key: str
    mode: str = "automatic"
    include: frozenset = frozenset()
    exclude: frozenset = frozenset()
    locked: bool = False


def fingerprint(row):
    value = [row.get(field) for field in ("tvshowid", "file", "season", "episode")]
    if (not identity(value[0]) or not isinstance(value[1], str) or not value[1]
            or len(value[1]) > 4096 or any(type(n) is not int for n in value[2:])):
        return None
    return sha256(json.dumps(value, separators=(",", ":")).encode()).hexdigest()


def clean_term(raw):
    if type(raw) is not str or len(raw) > 100 or any(unicodedata.category(c).startswith("C") for c in raw):
        return None
    term = " ".join(unicodedata.normalize("NFC", raw).split())
    # Kodi's native labels support bracket markup; custom terms are plain text.
    if not 1 <= len(term) <= MAX_TERM_LENGTH or not words(term) or any(c in "[]<>" for c in term):
        return None
    return term


def choose_term(raw, labels):
    term = clean_term(raw)
    if term is None:
        return None
    return next((known for known in sorted(labels, key=str.casefold) if words(known) == words(term)), term)


def valid_index_term(term):
    if term is not None and clean_term(term) == term:
        return True
    from vocabulary import validate_name
    try:
        return validate_name(term) == term
    except ValueError:
        return False


def edit_terms(automatic, edit):
    if edit is None:
        return set(automatic)
    base = set() if edit.mode == "only" else set(automatic)
    return (base - edit.exclude) | edit.include


def change(current, key, action, term=None):
    # A recycled Kodi library ID must not inherit the previous item’s edit.
    row = current if current is not None and current.key == key else Edit(key)
    if action == "restore":
        return None
    if action == "clear":
        return Edit(key, "only")
    if not valid_index_term(term):
        raise LibraryError("Invalid manual term")
    if action == "only":
        return Edit(key, "only", frozenset({term}))
    if action == "include":
        return Edit(key, row.mode, row.include | {term}, row.exclude - {term})
    if action == "exclude":
        return Edit(key, row.mode, row.include - {term}, row.exclude | {term} if row.mode == "automatic" else row.exclude)
    raise LibraryError("Unknown edit")


def overlay(index, edits):
    if not edits:
        return index
    merged = {term: set(ids) for term, ids in index.items()}
    replaced = {eid for eid, entry in edits.items() if entry.mode == "only"}
    if replaced:
        for ids in merged.values():
            ids.difference_update(replaced)
    for eid, entry in edits.items():
        for term in entry.exclude:
            if term in merged:
                merged[term].discard(eid)
        for term in entry.include:
            merged.setdefault(term, set()).add(eid)
    return {term: sorted(ids) for term, ids in merged.items() if ids}


def _decoded(row):
    if row is None:
        return None
    key, mode, added, removed = row
    a, b = json.loads(added), json.loads(removed)
    if (mode not in ("only", "automatic") or not isinstance(a, list) or not isinstance(b, list)
            or len(a)+len(b)>MAX_TERMS_PER_EDIT
            or not all(map(valid_index_term, a + b))):
        raise LibraryError("Invalid manual match record")
    return Edit(key, mode, frozenset(a), frozenset(b))


def _locked(row):
    if row is None:
        return None
    key, added = row
    terms = json.loads(added)
    if (not isinstance(terms, list) or len(terms) > MAX_MATCHES
            or not all(map(valid_index_term, terms))):
        raise LibraryError("Invalid locked match record")
    return Edit(key, "only", frozenset(terms), locked=True)


def read_edits(profile):
    path = Path(profile) / EDIT_FILE
    if not path.is_file():
        return {}
    with sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True, timeout=2) as con:
        con.execute("BEGIN")
        rows = con.execute("SELECT episode,key,mode,added,removed FROM changes LIMIT ?", (MAX_EDITS+1,)).fetchall()
        locks = []
        if con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='locks'").fetchone():
            locks = con.execute("SELECT episode,key,tags FROM locks LIMIT ?", (MAX_EDITS + 1,)).fetchall()
    if len(rows) > MAX_EDITS or len(locks) > MAX_EDITS:
        raise LibraryError("Too many manual matches")
    edits = {row[0]: _decoded(row[1:]) for row in rows if identity(row[0])}
    for eid, key, tags in locks:
        if identity(eid) and (eid not in edits or edits[eid].key == key):
            edits[eid] = _locked((key, tags))
    return edits


def write_edit(profile, eid, key, action, term=None, *, automatic=None):
    if not identity(eid) or type(key) is not str or len(key) != 64:
        raise LibraryError("Episode identity unavailable")
    profile = Path(profile)
    profile.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(profile / EDIT_FILE, timeout=2) as con:
        con.execute("BEGIN IMMEDIATE")
        con.execute("CREATE TABLE IF NOT EXISTS changes (episode INTEGER PRIMARY KEY, key TEXT NOT NULL, mode TEXT NOT NULL, added TEXT NOT NULL, removed TEXT NOT NULL)")
        con.execute("CREATE TABLE IF NOT EXISTS locks (episode INTEGER PRIMARY KEY, key TEXT NOT NULL, tags TEXT NOT NULL)")
        current = _decoded(con.execute("SELECT key,mode,added,removed FROM changes WHERE episode=?", (eid,)).fetchone())
        locked = _locked(con.execute("SELECT key,tags FROM locks WHERE episode=?", (eid,)).fetchone())
        if locked is not None and locked.key != key:
            locked = None
        if action == "unlock":
            con.execute("DELETE FROM locks WHERE episode=? AND key=?", (eid, key))
            return
        if action == "lock":
            if locked is None:
                if automatic is None:
                    raise LibraryError("Current matches unavailable")
                if con.execute("SELECT count(*) FROM locks WHERE episode<>?", (eid,)).fetchone()[0] >= MAX_EDITS:
                    raise LibraryError("Too many locked episodes")
                base = current if current is not None and current.key == key else None
                if current is not None and base is None:
                    con.execute("DELETE FROM changes WHERE episode=?", (eid,))
                tags = edit_terms(automatic, base)
                if len(tags) > MAX_MATCHES or not all(map(valid_index_term, tags)):
                    raise LibraryError("Too many or invalid matches to lock")
                con.execute("INSERT OR REPLACE INTO locks VALUES (?,?,?)", (eid, key, json.dumps(sorted(tags))))
            return
        if locked is not None and action == "restore":
            raise LibraryError("Unlock the episode to restore automatic matches")
        if action == "restore" and current is not None and current.key != key:
            return
        next_edit = change(current,key,action,term)
        if next_edit is None:
            con.execute("DELETE FROM changes WHERE episode=?", (eid,))
            return
        if len(next_edit.include)+len(next_edit.exclude)>MAX_TERMS_PER_EDIT:
            raise LibraryError("Too many terms for this episode")
        if current is None and con.execute("SELECT count(*) FROM changes").fetchone()[0] >= MAX_EDITS:
            raise LibraryError("Too many manual matches")
        con.execute("INSERT OR REPLACE INTO changes VALUES (?,?,?,?,?)",
                    (eid,key,next_edit.mode,json.dumps(sorted(next_edit.include)),json.dumps(sorted(next_edit.exclude))))
        if locked is not None:
            snapshot = change(locked, key, action, term)
            if len(snapshot.include) > MAX_MATCHES:
                raise LibraryError("Too many locked matches")
            con.execute("UPDATE locks SET tags=? WHERE episode=?", (json.dumps(sorted(snapshot.include)), eid))
