import importlib.util
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
from unittest import TestCase, mock

from edits import edit_terms, fingerprint, overlay, read_edits, write_edit
from kitchen import LibraryError
from local_dictionary import LOCAL_FILE
from personal import PACK_FILENAME, PersonalLinks
import profile_index as profile_module
from profile_index import INDEX, PENDING, ProfileBusy, ProfileIndex, profile_writer
from seeds import SEED_FILE, export_identity, seed_bytes
from test_seeds import kodi_addon
from vocabulary import FORMAT, PACK_FILENAME as VOCAB_FILE


PACKAGE = Path(__file__).resolve().parents[1] / "plugin.video.kitchenindex"
SHOW = {"tvshowid": 1, "genre": ["Food"], "uniqueid": {"tvdb": "9001"}}
TRAVEL = {"tvshowid": 2, "genre": ["Travel"], "uniqueid": {"tvdb": "9002"}}


def row(eid, title="", *, show=SHOW, **fields):
    return dict({"episodeid": eid, "tvshowid": show["tvshowid"], "season": 1, "episode": eid,
                 "uniqueid": {"tvdb": str(1000 + eid)}, "title": title, "file": f"/fixture/{eid}.mp4",
                 "plot": ""}, **fields)


def record(episode, *tags, show=SHOW):
    return {**export_identity(show, episode), "terms": list(tags)}


def vocabulary(terms):
    return json.dumps({"format": FORMAT, "terms": terms}).encode()


def personal(*records):
    return json.dumps({"format": PersonalLinks.format, "records": records}).encode()


class Library:
    def __init__(self):
        self.rows = [row(1, "Lemon Tea"), row(2, "Market Supper"), row(3, "Mushroom Picnic"),
                     row(4, "Lemon Journey", show=TRAVEL)]
        self.reads = []
        self.fail = False
        self.after_page = None

    def __call__(self, method, **params):
        self.reads.append((method, params))
        if method == "VideoLibrary.GetTVShows":
            key = "tvshows"
            rows = [dict(show, episode=sum(item["tvshowid"] == show["tvshowid"] for item in self.rows))
                    for show in (SHOW, TRAVEL)]
        else:
            assert method == "VideoLibrary.GetEpisodes" and params["tvshowid"] == SHOW["tvshowid"]
            if self.fail:
                raise LibraryError("Fixture read failed")
            key = "episodes"
            rows = [item for item in self.rows if item["tvshowid"] == params["tvshowid"]]
            if self.after_page is not None:
                self.after_page()
        start = params["limits"]["start"]
        end = min(len(rows), params["limits"]["end"])
        return {key: rows[start:end], "limits": dict(start=start, end=end, total=len(rows))}


class ProfileIndexTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)
        self.library = Library()
        self.store = ProfileIndex(self.path, PACKAGE / "resources/terms.json", self.library)

    def index(self):
        return self.store.snapshot()[2]

    def files(self, filename):
        return tuple(((self.path / name).read_bytes(), (self.path / name).stat().st_mtime_ns)
                     for name in (INDEX, filename))

    def test_seed_partial_union_and_legacy_pack_scoping_through_kodi_routes(self):
        app = kodi_addon()
        app.xbmcvfs.translatePath.return_value = str(self.path)
        app.xbmcaddon.Addon.return_value.getSettingBool.return_value = False
        app.xbmcgui.Dialog.return_value.browseSingle.return_value = "/fixture/selected.json"
        picker = app.xbmcvfs.File.return_value.__enter__.return_value
        first, second, third, travel = self.library.rows
        a = seed_bytes([record(first, "First tag"), record(second, "Retained tag")])
        b = seed_bytes([record(first, "New tag"), record(third, "New record")])
        with mock.patch.object(app, "rpc", self.library):
            app.main(1, "?view=index")
            self.assertEqual(self.index()["Lemon"], [1])
            for payload in (a, b):
                picker.readBytes.return_value = payload
                app.main(1, "?view=seed")
                self.assertIn("Updated Food seed", app.xbmcgui.Dialog.return_value.notification.call_args.args[1])
            self.assertEqual({tag: self.index()[tag] for tag in ("First tag", "New tag", "Retained tag", "New record")},
                             {"First tag": [1], "New tag": [1], "Retained tag": [2], "New record": [3]})
            before = self.files(SEED_FILE)
            self.library.reads.clear()
            for payload in (a, b):
                picker.readBytes.return_value = payload
                app.main(1, "?view=seed")
                self.assertIn("Already imported", app.xbmcgui.Dialog.return_value.notification.call_args.args[1])
            self.assertEqual(self.library.reads, [])
            self.assertEqual(self.files(SEED_FILE), before)
            for payload, message in ((seed_bytes([dict(record(first, "Rejected"), episode=81)]), "Conflicting"),
                                     (seed_bytes([record(travel, "Travel tag", show=TRAVEL)]), "No new pack records matched")):
                picker.readBytes.return_value = payload
                app.main(1, "?view=seed")
                self.assertIn(message, app.xbmcgui.Dialog.return_value.notification.call_args.args[1])
            self.assertEqual(self.files(SEED_FILE), before)
            for entries in (
                [dict(record(first, "Legacy initial"), title=first["title"]), dict(record(second, "Legacy retained"), title=second["title"])],
                [{"episode_ids": first["uniqueid"], "terms": ["Legacy addition"]}],
            ):
                for entry in entries:
                    entry.pop("title_key", None)
                picker.readBytes.return_value = personal(*entries)
                app.main(1, "?view=personal")
            self.assertEqual(self.index()["Legacy initial"], [1])
            self.assertEqual(self.index()["Legacy addition"], [1])
            self.assertEqual(self.index()["Legacy retained"], [2])
            before = self.files(PACK_FILENAME)
            app.main(1, "?view=personal")
            self.assertEqual(self.files(PACK_FILENAME), before)
            self.assertNotIn("Travel tag", self.index())

    def test_shared_partials_keep_owner_and_local_dictionary_with_locks(self):
        first, second, third, _ = self.library.rows
        self.store.add_term("Personal picnic", "Mushroom Picnic", lambda: False)
        local = (self.path / LOCAL_FILE).read_bytes()
        self.store.import_bytes("vocabulary", vocabulary({
            "Fixture brew": ["Lemon Tea"], "Summer market": ["Market Supper"]}))
        self.store.import_bytes("seed", seed_bytes([record(first, "Initial seed")]))
        key1, key2 = fingerprint(first), fingerprint(second)
        write_edit(self.path, 1, key1, "exclude", "Lemon")
        write_edit(self.path, 1, key1, "lock", automatic={"Lemon", "Initial seed", "Fixture brew"})
        write_edit(self.path, 2, key2, "lock", automatic=set())
        write_edit(self.path, 1, key1, "include", "Local choice")
        update = vocabulary({"Fixture brew": ["Citrus infusion"], "Fresh table": []})
        self.store.import_bytes("vocabulary", update)
        self.store.import_bytes("seed", seed_bytes([record(first, "Second seed"), record(second, "Seed for empty lock")]))
        prior = self.files(VOCAB_FILE)
        self.assertIsNone(self.store.import_bytes("vocabulary", update))
        self.assertEqual(self.files(VOCAB_FILE), prior)
        for alias in ("Market Supper", "Mushroom Picnic", "garbanzo bean"):
            with self.subTest(alias=alias), self.assertRaisesRegex(ValueError, "already used"):
                self.store.import_bytes("vocabulary", vocabulary({"Thief": [alias], "New dish": []}))
        self.assertEqual(self.files(VOCAB_FILE), prior)
        self.assertEqual((self.path / LOCAL_FILE).read_bytes(), local)
        reload = ProfileIndex(self.path, self.store.source, self.library)
        dictionary, _, index = reload.snapshot()
        self.assertEqual(dictionary.canonical("Citrus infusion"), "Fixture brew")
        self.assertEqual(dictionary.canonical("Market Supper"), "Summer market")
        self.assertEqual(dictionary.canonical("Mushroom Picnic"), "Personal picnic")
        edits = read_edits(self.path)
        self.assertEqual(edit_terms({"Other tag"}, edits[1]), {"Initial seed", "Fixture brew", "Local choice"})
        self.assertTrue(edits[2].locked)
        self.assertEqual(edit_terms({"Other tag"}, edits[2]), set())
        self.assertNotIn("Second seed", overlay(index, edits))
        write_edit(self.path, 1, key1, "unlock")
        write_edit(self.path, 2, key2, "unlock")
        shown = overlay(index, read_edits(self.path))
        self.assertEqual({tag: shown[tag] for tag in ("Initial seed", "Second seed", "Local choice", "Seed for empty lock")},
                         {"Initial seed": [1], "Second seed": [1], "Local choice": [1], "Seed for empty lock": [2]})
        self.assertNotIn("Lemon", shown)

    def test_failure_cancel_limits_and_interrupted_promotion_preserve_committed_cache(self):
        first = self.library.rows[0]
        self.store.import_bytes("seed", seed_bytes([record(first, "First tag")]))
        prior = self.files(SEED_FILE)
        with self.assertRaisesRegex(LibraryError, "vocabulary"):
            self.store.import_bytes("seed", seed_bytes([record(first, *(f"Tag {n}" for n in range(60)))]))
        update = seed_bytes([record(first, "New tag")])
        with self.assertRaisesRegex(LibraryError, "canceled"):
            self.store.import_bytes("seed", update, lambda: True)
        self.library.fail = True
        with self.assertRaisesRegex(LibraryError, "Fixture read failed"):
            self.store.import_bytes("seed", update)
        self.library.fail = False
        with mock.patch.object(profile_module, "write_local", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                self.store.import_bytes("seed", update)
        write_local = profile_module.write_local
        cancel_at_replace = Event()

        def interrupt_pack(path, payload, limit, cancelled):
            cancel_at_replace.set()
            return write_local(path, payload, limit, cancelled)

        with mock.patch.object(profile_module, "write_local", side_effect=interrupt_pack):
            with self.assertRaisesRegex(LibraryError, "canceled"):
                self.store.import_bytes("seed", update, cancel_at_replace.is_set)
        self.assertEqual(self.files(SEED_FILE), prior)
        self.assertFalse((self.path / PENDING).exists())

        replace = profile_module.os.replace

        def fail_promotion(src, dst):
            if Path(src).name == PENDING:
                raise OSError("interrupted promotion")
            replace(src, dst)

        with mock.patch.object(profile_module.os, "replace", side_effect=fail_promotion):
            self.store.import_bytes("seed", update)
        self.assertEqual((self.path / INDEX).read_bytes(), prior[0][0])
        self.assertEqual(self.index()["New tag"], [1])
        self.store.import_bytes("seed", seed_bytes([record(first, "Later tag")]))
        self.assertFalse((self.path / PENDING).exists())
        self.assertTrue({"First tag", "New tag", "Later tag"} <= self.index().keys())

    def test_warm_reopen_probes_show_counts_and_failed_refresh_keeps_cache(self):
        self.store.refresh(lambda: False, mode="check")
        prior = (self.path / INDEX).read_bytes()
        self.library.reads.clear()
        self.assertIsNone(self.store.refresh(lambda: False, mode="check"))
        self.assertEqual([method for method, _ in self.library.reads], ["VideoLibrary.GetTVShows"])
        self.library.rows.append(row(9, "Lemon Cake"))
        self.library.fail = True
        with self.assertRaises(LibraryError):
            self.store.refresh(lambda: False, mode="check")
        self.assertEqual((self.path / INDEX).read_bytes(), prior)
        self.library.fail = False
        self.library.after_page = lambda: self.library.rows.append(row(10, "Lemon Peel"))
        with self.assertRaisesRegex(LibraryError, "changed during indexing"):
            self.store.refresh(lambda: False, mode="check")
        self.assertEqual((self.path / INDEX).read_bytes(), prior)
        self.library.after_page = None
        self.store.refresh(lambda: False, mode="check")
        self.assertEqual(self.index()["Lemon"], [1, 9, 10])
        with profile_writer(self.path):
            with self.assertRaises(ProfileBusy):
                self.store.refresh(lambda: False, background=True)

    def test_monitor_indexes_while_open_and_coalesces_real_notification_shapes(self):
        class Monitor:
            def abortRequested(self):
                return False

        xbmc = SimpleNamespace(Monitor=Monitor, LOGWARNING=2, log=mock.Mock())
        spec = importlib.util.spec_from_file_location("kitchen_watch_test", PACKAGE / "index_watch.py")
        watcher = importlib.util.module_from_spec(spec)
        with mock.patch.dict(sys.modules, {"xbmc": xbmc}):
            spec.loader.exec_module(watcher)
        refreshed = Event()
        original = self.store.refresh

        def refresh(*args, **kwargs):
            result = original(*args, **kwargs)
            if result is not None:
                refreshed.set()
            return result

        with mock.patch.object(self.store, "refresh", side_effect=refresh) as running, watcher.IndexWatch(self.store) as watch:
            self.assertTrue(refreshed.wait(2))
            self.assertEqual(self.index()["Lemon"], [1])
            refreshed.clear()
            watch.onNotification("xbmc", "VideoLibrary.OnUpdate", '{"item":{"type":"episode"},"playcount":1}')
            watch.onNotification("xbmc", "VideoLibrary.OnUpdate", '{"item":{"type":"movie"},"added":true}')
            self.assertIsNone(watch.pending)
            watch.onScanStarted("video")
            self.library.rows.append(row(9, "Lemon Cake"))
            for _ in range(5):
                watch.onNotification("xbmc", "VideoLibrary.OnUpdate", '{"item":{"type":"episode"},"added":true}')
            self.assertEqual(self.index()["Lemon"], [1])
            watch.onScanFinished("video")
            self.assertTrue(refreshed.wait(3))
            self.assertEqual(self.index()["Lemon"], [1, 9])
            self.assertEqual(running.call_count, 2)
        self.assertFalse(watch.worker.is_alive())
        xbmc.log.assert_not_called()
