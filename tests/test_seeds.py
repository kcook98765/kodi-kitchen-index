import importlib.util
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock

from edits import EDIT_FILE, fingerprint, overlay, read_edits, write_edit
from kitchen import Dictionary, LibraryError, load_index, save_index, scan
from personal import PersonalLinks
from seeds import SEED_FILE, EpisodePacks, FoodSeed, export_identity, read_packs, seed_bytes, write_export

PACKAGE = Path(__file__).resolve().parents[1] / "plugin.video.kitchenindex"
DICTIONARY = Dictionary(PACKAGE / "resources/terms.json")
SHOW = {"tvshowid": 5, "genre": ["Food"], "uniqueid": {"tvdb": "51"}}
EPISODE_ID = "141"
EPISODE = {"episodeid": 14, "tvshowid": 5, "season": 13, "episode": 13,
           "uniqueid": {"tvdb": EPISODE_ID}, "title": "Garden Dinner", "file": "/fixture/a.mp4"}
TAG = "Weeknight garden supper"


def library(show, *episodes):
    def rpc(method, **params):
        key, rows = (("tvshows", [dict(show, episode=len(episodes))] if show else [])
                     if method.endswith("GetTVShows") else ("episodes", episodes))
        assert params["limits"]["start"] == 0
        return {key: list(rows), "limits": {"start": 0, "end": len(rows), "total": len(rows)}}
    return rpc


def episode_record(show=SHOW, episode=EPISODE, terms=(TAG,)):
    return dict(export_identity(show, episode), terms=list(terms))


def kodi_addon():
    modules = {name: mock.MagicMock() for name in ("xbmc", "xbmcaddon", "xbmcgui", "xbmcplugin", "xbmcvfs")}
    spec = importlib.util.spec_from_file_location("kitchen_addon_under_test", PACKAGE / "addon.py")
    app = importlib.util.module_from_spec(spec)
    with mock.patch.dict(sys.modules, modules):
        spec.loader.exec_module(app)
    app.xbmc.Monitor.return_value.abortRequested.return_value = False
    app.xbmcgui.DialogProgress.return_value.iscanceled.return_value = False
    return app


class SeedTests(unittest.TestCase):
    def test_clean_startup_empty_scan_metadata_scan_and_explicit_import(self):
        app = kodi_addon()
        app.xbmcgui.Window.return_value.getProperty.return_value = ""
        app.xbmcaddon.Addon.return_value.getSettingBool.return_value = False
        reader = app.xbmcvfs.File.return_value.__enter__.return_value
        payload = seed_bytes([episode_record()])
        with tempfile.TemporaryDirectory() as folder:
            profile = Path(folder)
            cache, installed = profile / "index.json", profile / SEED_FILE
            app.xbmcvfs.translatePath.return_value = folder
            with mock.patch.object(app, "rpc", side_effect=library(None)) as rpc:
                app.main(1, "")
                rpc.assert_not_called()
                app.xbmc.executebuiltin.assert_called_once_with(f'RunScript("{PACKAGE / "home.py"}")')
                self.assertEqual(list(profile.iterdir()), [])
                app.main(1, "?view=index")
            self.assertEqual(load_index(cache, DICTIONARY, read_packs(profile)), {})

            episode = dict(EPISODE, plot="Lemon and black pepper")
            with mock.patch.object(app, "rpc", side_effect=library(SHOW, episode)) as rpc:
                app.main(1, "?view=scan")
                self.assertTrue(all("uniqueid" not in call.kwargs["properties"] for call in rpc.call_args_list))
                self.assertEqual(load_index(cache, DICTIONARY, read_packs(profile))["Lemon"], [14])
                self.assertNotIn(TAG, load_index(cache, DICTIONARY, read_packs(profile)))
                self.assertFalse(installed.exists())
                app.xbmcgui.Dialog.return_value.browseSingle.return_value = "/fixture/selected.json"
                reader.readBytes.return_value = payload
                app.main(1, "?view=seed")
            self.assertEqual(installed.read_bytes(), payload)
            imported = load_index(cache, DICTIONARY, read_packs(profile))
            self.assertEqual(imported[TAG], [14])
            self.assertEqual(imported["Lemon"], [14])

    def test_prior_seed_cache_is_invalid_without_a_profile_pack(self):
        with tempfile.TemporaryDirectory() as folder:
            cache = Path(folder) / "index.json"
            previous = EpisodePacks(FoodSeed(seed_bytes([episode_record()])))
            save_index(cache, DICTIONARY, {TAG: [14]}, previous)
            clean = read_packs(folder)
            self.assertEqual(clean.signature, "")
            self.assertIsNone(load_index(cache, DICTIONARY, clean))

    def test_round_trip_direct_and_fallback_with_fresh_local_ids(self):
        payload = seed_bytes([episode_record()])
        direct = FoodSeed(payload)
        uncovered = dict(EPISODE, episodeid=2, uniqueid={}, season=1, title="Lemon tart")
        rows = scan(library(SHOW, EPISODE, uncovered), DICTIONARY, personal=EpisodePacks(direct))
        self.assertEqual(rows[TAG], [14])
        self.assertEqual(rows["Lemon"], [2])
        self.assertEqual(scan(library(SHOW, EPISODE), DICTIONARY, personal=direct)[TAG], [14])
        other_show = dict(SHOW, tvshowid=1001)
        other_episode = dict(EPISODE, episodeid=1006, tvshowid=1001, uniqueid={"kodi": "14"},
                             title="GARDEN–DINNER", file="/different/fixture.mp4")
        self.assertEqual(scan(library(other_show, other_episode), DICTIONARY, personal=direct)[TAG], [1006])
        self.assertEqual(direct.matched_episodes, {0: 1006})
        fallback_only = FoodSeed(seed_bytes([episode_record(other_show, other_episode)]))
        self.assertNotIn("episode_ids", json.loads(seed_bytes([episode_record(other_show, other_episode)]))["records"][0])
        self.assertEqual(scan(library(SHOW, EPISODE), DICTIONARY, personal=fallback_only)[TAG], [14])
        self.assertNotIn(TAG, scan(library(other_show, dict(other_episode, title="Different show")),
                                   DICTIONARY, personal=direct))
        self.assertEqual(export_identity({}, dict(EPISODE, uniqueid={"plex": "123", "kodi": "14"})), {})

    def test_strict_duplicate_conflict_invalid_or_private_fields(self):
        record = episode_record()
        for records in (
                [record, record],
                [record, dict(record, episode_ids={"tvdb": "200"}, title_key="1" * 64)],
                [dict(record, episode_ids={"tvdb": EPISODE_ID, "plex": "98"})],
                [dict(record, episode_ids={"tvdb": "0000"})],
                [dict(record, terms=[TAG, TAG])],
                [dict(record, terms=["Recipe /fixture/private"])],
                [dict(record, file="/fixture/private.mp4")],
                [dict(record, episodeid=14)],
                [dict(record, title="Private title")],
                [dict(record, locked=True)]):
            with self.subTest(records=records), self.assertRaises(LibraryError):
                FoodSeed(seed_bytes(records))
        with self.assertRaises(LibraryError):
            FoodSeed(seed_bytes([record]).replace(b'"season": 13', b'"season": 1, "season": 13'))
        pack = FoodSeed(seed_bytes([record]))
        for rows in (
                (EPISODE, dict(EPISODE, episodeid=101)),
                (EPISODE, dict(EPISODE, episodeid=101, season=2)),
                (dict(EPISODE, uniqueid={"tvdb": "22221"}),),
        ):
            with self.subTest(rows=rows):
                self.assertNotIn(TAG, scan(library(SHOW, *rows), DICTIONARY, personal=pack))
                self.assertEqual(pack.rejected, {0})
        # Different providers must not bind two seed records to the same local episode.
        pack = FoodSeed(seed_bytes([{"episode_ids": {"tvdb": EPISODE_ID}, "terms": [TAG]},
                                    {"episode_ids": {"tmdb": "45422"}, "terms": ["Another tag"]}]))
        self.assertNotIn(TAG, scan(library(SHOW, dict(EPISODE, uniqueid={"tvdb": EPISODE_ID, "tmdb": "45422"})),
                                   DICTIONARY, personal=pack))
        self.assertEqual(pack.rejected, {0, 1})

    def test_lock_survives_refresh_import_and_seed_upgrade_including_empty_set(self):
        key = fingerprint(EPISODE)
        second = dict(EPISODE, episodeid=15, episode=14, file="/fixture/b.mp4", uniqueid={"tvdb": "101"})
        second_key = fingerprint(second)
        old = FoodSeed(seed_bytes([episode_record()]))
        personal = PersonalLinks(json.dumps({"format": PersonalLinks.format, "records": [
            {"episode_ids": EPISODE["uniqueid"], "terms": ["Prior personal tag"]},
        ]}).encode())
        with tempfile.TemporaryDirectory() as folder:
            cache = Path(folder) / "index.json"
            # Exercise a genuine pre-lock SQLite profile.
            with sqlite3.connect(Path(folder) / EDIT_FILE) as con:
                con.execute("CREATE TABLE changes (episode INTEGER PRIMARY KEY, key TEXT NOT NULL, mode TEXT NOT NULL, added TEXT NOT NULL, removed TEXT NOT NULL)")
                con.execute("INSERT INTO changes VALUES (?, ?, 'automatic', ?, '[]')",
                            (14, key, json.dumps(["Prior local correction"])))
            self.assertFalse(read_edits(folder)[14].locked)
            packs = EpisodePacks(old, personal)
            base = scan(library(SHOW, EPISODE, second), DICTIONARY, personal=packs)
            save_index(cache, DICTIONARY, base, packs)
            write_edit(folder, 14, key, "lock", automatic={TAG, "Prior personal tag"})
            write_edit(folder, 15, second_key, "lock", automatic=set())
            write_edit(folder, 14, key, "include", "Deliberate local edit")
            write_edit(folder, 14, key, "exclude", TAG)
            # A fresh seed and local scan update the unlocked index without touching lock storage.
            user_seed = FoodSeed(seed_bytes([episode_record(terms=("Imported cooking tag",)),
                                             episode_record(episode=second, terms=("Second imported tag",))]))
            upgraded = EpisodePacks(user_seed, personal)
            self.assertIsNone(load_index(cache, DICTIONARY, upgraded))
            refreshed = scan(library(SHOW, dict(EPISODE, plot="Lemon and black pepper"), second),
                             DICTIONARY, personal=upgraded)
            save_index(cache, DICTIONARY, refreshed, upgraded)
            self.assertIn("Lemon", refreshed)
            self.assertIn("Second imported tag", refreshed)
            expected = {"Prior local correction": [14], "Deliberate local edit": [14], "Prior personal tag": [14]}
            self.assertEqual(overlay(load_index(cache, DICTIONARY, upgraded), read_edits(folder)), expected)
            write_edit(folder, 14, key, "lock", automatic={"Unwanted replacement"})
            self.assertEqual(overlay(refreshed, read_edits(folder)), expected)
            write_edit(folder, 14, key, "unlock")
            unlocked = overlay(refreshed, read_edits(folder))
            self.assertEqual(unlocked["Imported cooking tag"], [14])
            self.assertEqual(unlocked["Prior local correction"], [14])
            self.assertEqual(unlocked["Deliberate local edit"], [14])
            self.assertNotIn("Second imported tag", unlocked)
            write_edit(folder, 15, second_key, "unlock")
            self.assertEqual(overlay(refreshed, read_edits(folder))["Second imported tag"], [15])

    def test_export_exclusively_writes_the_chosen_destination(self):
        payload = seed_bytes([episode_record()])
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "chosen.json"
            write_export(path, payload)
            with self.assertRaises(FileExistsError):
                write_export(path, seed_bytes([episode_record(terms=("Different tag",))]))
            self.assertEqual(path.read_bytes(), payload)
            self.assertEqual(list(Path(folder).iterdir()), [path])

    def test_kodi_import_handler_preserves_bytes_after_duplicate_binding_or_conflict(self):
        app = kodi_addon()
        app.xbmcgui.Dialog.return_value.browseSingle.return_value = "/fixture/selected.json"
        reader = app.xbmcvfs.File.return_value.__enter__.return_value
        first = seed_bytes([episode_record(terms=("Imported fixture tag",))])
        reader.readBytes.return_value = first
        with tempfile.TemporaryDirectory() as folder:
            cache = Path(folder) / "index.json"
            installed = Path(folder) / SEED_FILE
            with mock.patch.object(app, "rpc", library(SHOW, EPISODE)):
                _, _, result = app.import_pack(app.profile_index(folder), "seed")
            self.assertEqual(result["Imported fixture tag"], [14])
            self.assertEqual(installed.read_bytes(), first)
            before = cache.read_bytes(), installed.read_bytes()
            for bad_rows in ((EPISODE, dict(EPISODE, episodeid=99)), (dict(EPISODE, episode=99),)):
                reader.readBytes.return_value = seed_bytes([episode_record(terms=("Rejected fixture tag",))])
                with mock.patch.object(app, "rpc", library(SHOW, *bad_rows)):
                    self.assertIsNone(app.import_pack(app.profile_index(folder), "seed"))
                self.assertEqual((cache.read_bytes(), installed.read_bytes()), before)
