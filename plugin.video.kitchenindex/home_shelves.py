"""Load bounded home previews and cache only their ranked Kodi IDs."""
import json
from pathlib import Path
import re
from threading import Event, Thread
from time import time

from addon import episode_details, rpc
from explore import preview_shelves
from kitchen import LibraryError, identity, write_local

PREVIEW_SIZE = 5
CACHE_SECONDS = 120
CACHE_LIMIT = 4096
DATABASE_FILE = re.compile(r"MyVideos[0-9]+\.db(?:-wal)?\Z")


def library_token(database, advanced_settings):
    """Reuse ranks only when Kodi is using its default local SQLite database."""
    try:
        for path in advanced_settings:
            try:
                path.stat()
            except FileNotFoundError:
                continue
            return None
        files = []
        for path in sorted(database.iterdir()):
            if DATABASE_FILE.fullmatch(path.name):
                stat = path.stat()
                files.append([path.name, stat.st_dev, stat.st_ino, stat.st_size,
                              stat.st_mtime_ns, stat.st_ctime_ns])
            elif path.name.startswith("MyVideos") and path.name.endswith("-journal"):
                return None
        return files if any(entry[0].endswith(".db") for entry in files) else None
    except OSError:
        return None


def cached_ranks(path, modes, token, now):
    if token is None:
        return None
    try:
        with path.open("rb") as stream:
            raw = stream.read(CACHE_LIMIT + 1)
        if len(raw) > CACHE_LIMIT:
            return None
        data = json.loads(raw)
        if (not isinstance(data, dict) or data.get("version") != 1
                or type(data.get("saved")) not in (float, int)
                or not 0 <= now - data["saved"] <= CACHE_SECONDS
                or data.get("modes") != list(modes) or data.get("library") != token):
            return None
        ids = data.get("ids")
        if (not isinstance(ids, dict) or set(ids) != set(modes)
                or any(not isinstance(rank, list) or len(rank) > PREVIEW_SIZE + 1
                       or not all(identity(eid) for eid in rank) or len(set(rank)) != len(rank)
                       for rank in ids.values())):
            return None
        return ids
    except (OSError, ValueError, RecursionError):
        return None


def shelf_items(ids):
    rows = {row["episodeid"]: row for row in episode_details(list(dict.fromkeys(
        eid for shelf in ids.values() for eid in shelf[:PREVIEW_SIZE]
    ))) if isinstance(row.get("file"), str) and row["file"] and isinstance(row.get("title"), str)}
    return {key: ([rows[eid] for eid in shelf[:PREVIEW_SIZE] if eid in rows],
                  len(shelf) > PREVIEW_SIZE) for key, shelf in ids.items()}


class ShelfLoad:
    """One cancellable native read, with no window or GUI calls from the worker."""

    def __init__(self, profile, modes, token, watch, use_cache):
        self.path = Path(profile) / "home-preview.json"
        self.modes, self.token, self.watch = modes, token, watch
        self.revision = watch.library_revision
        self.stop = Event()
        self.result = None
        self.worker = Thread(target=self.run, args=(use_cache,), name="Kitchen Index shelves")
        self.worker.start()

    def cancelled(self):
        return (self.stop.is_set() or self.watch.abortRequested()
                or self.revision != self.watch.library_revision)

    def close(self):
        self.stop.set()
        self.worker.join()

    def run(self, use_cache):
        token = self.token()
        try:
            ids = cached_ranks(self.path, self.modes, token, time()) if use_cache else None
            missed = ids is None
            if missed:
                ids = preview_shelves(rpc, self.modes, PREVIEW_SIZE + 1, self.cancelled)
            if self.cancelled():
                return
            previews = shelf_items(ids)
            if self.cancelled():
                return
            after = self.token()
            if token is not None and after != token:
                # The database changed during the read, even if Kodi sent no event.
                # Let the window retry after the change settles.
                self.result = (None, False)
                return
            if missed and token is not None:
                record = dict(version=1, saved=time(), modes=self.modes, library=token, ids=ids)
                try:
                    write_local(self.path, json.dumps(record).encode(), CACHE_LIMIT, self.cancelled)
                except (OSError, LibraryError):
                    pass
            if not self.cancelled():
                self.result = (previews, False)
        except (LibraryError, OSError, RuntimeError):
            if not self.cancelled():
                self.result = ({}, True)
