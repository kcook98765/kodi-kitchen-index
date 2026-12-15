"""Refresh the Food index while a Kitchen Index window is in use."""
import json
import sqlite3
from threading import Condition, Thread
from time import monotonic

import xbmc

from profile_index import ProfileBusy


class IndexWatch(xbmc.Monitor):
    def __init__(self, store, on_open=None):
        super().__init__()
        self.store = store
        self.on_open = on_open
        self.condition = Condition()
        self.closed = False
        self.pending = None
        self.quiet_until = 0
        self.library_busy_until = 0
        self.revision = 0
        self.generation = 0
        self.library_revision = 0
        self.failed = False

    def __enter__(self):
        self.worker = Thread(target=self.run, name="Kitchen Index refresh")
        self.worker.start()
        self.check()
        return self

    def __exit__(self, *exc):
        with self.condition:
            self.closed = True
            self.condition.notify()
        self.worker.join()

    def check(self):
        with self.condition:
            if self.pending is None:
                self.pending = "check"
                self.condition.notify()

    def changed(self):
        with self.condition:
            self.generation += 1
            self.pending = "force"
            self.quiet_until = monotonic() + .75
            self.condition.notify()

    def onNotification(self, sender, method, data):
        if method in ("VideoLibrary.OnScanStarted", "VideoLibrary.OnCleanStarted"):
            self.onScanStarted("video")
            return
        if method in ("VideoLibrary.OnScanFinished", "VideoLibrary.OnCleanFinished"):
            self.onScanFinished("video")
            return
        if method not in ("VideoLibrary.OnUpdate", "VideoLibrary.OnRemove"):
            return
        try:
            values = json.loads(data)
        except (ValueError, TypeError):
            return
        if not isinstance(values, dict):
            return
        item = values.get("item", values)
        if not isinstance(item, dict) or item.get("type") not in ("episode", "season", "tvshow"):
            return
        with self.condition:
            self.library_revision += 1
        if item["type"] != "season" and (
                method == "VideoLibrary.OnRemove" or values.get("added") or "playcount" not in values):
            self.changed()

    def onScanStarted(self, library):
        if library == "video":
            with self.condition:
                self.library_revision += 1
                self.generation += 1
                self.library_busy_until = monotonic() + 120
                self.condition.notify()

    def onScanFinished(self, library):
        if library == "video":
            with self.condition:
                self.library_revision += 1
                self.library_busy_until = 0
                if self.pending is None:
                    self.pending = "check"
                self.quiet_until = monotonic() + .75
                self.condition.notify()

    onCleanStarted = onScanStarted
    onCleanFinished = onScanFinished

    def run(self):
        retries = 0
        while True:
            with self.condition:
                while self.pending is None and not self.closed:
                    self.condition.wait()
                if self.closed:
                    return
                delay = max(self.quiet_until, self.library_busy_until) - monotonic()
                if delay > 0:
                    self.condition.wait(delay)
                    continue
                mode, self.pending = self.pending, None
                generation = self.generation

            def cancelled():
                return self.closed or self.abortRequested() or self.generation != generation

            try:
                if self.store.refresh(cancelled, mode=mode, background=True) is not None:
                    self.failed = False
                    self.revision += 1
            except ProfileBusy:
                if retries < 3:
                    with self.condition:
                        if self.pending != "force":
                            self.pending = mode
                        self.quiet_until = max(self.quiet_until, monotonic() + (1 << retries))
                    retries += 1
                    continue
                self.failed = True
                self.revision += 1
            except (ValueError, OSError, sqlite3.Error, RuntimeError) as exc:
                if not cancelled():
                    xbmc.log(f"Kitchen Index background refresh kept the previous index ({type(exc).__name__})",
                             xbmc.LOGWARNING)
                    self.failed = True
                    self.revision += 1
            retries = 0
            if self.on_open is not None and not cancelled():
                update, self.on_open = self.on_open, None
                try:
                    if update(cancelled):
                        self.revision += 1
                except (ValueError, OSError, sqlite3.Error, RuntimeError) as exc:
                    if not cancelled():
                        xbmc.log(f"Kitchen Index Food pack check stopped ({type(exc).__name__})", xbmc.LOGWARNING)
