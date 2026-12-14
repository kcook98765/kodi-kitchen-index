import importlib
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, mock

from edits import Edit, overlay
from kitchen import Dictionary, group_terms, load_index, save_index, scan
from local_dictionary import LOCAL_FILE, MAX_LOCAL_TERMS, add_local_term, read_local_terms
from seeds import SEED_FILE, read_packs, seed_bytes
from vocabulary import FORMAT, PACK_FILENAME, read_vocabulary


class LocalDictionaryTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.profile = self.home / "addon_profile"
        self.profile.mkdir()
        self.source = self.home / "terms.json"
        self.source.write_text(json.dumps({"Lemon": ["lemons"], "Ginger": ["root"], "Beetroot": ["root"]}))
        self.local_file = self.profile / LOCAL_FILE

    def write_pack(self, terms):
        path = self.profile / PACK_FILENAME
        path.write_text(json.dumps({"format": FORMAT, "terms": terms}))
        return path

    def test_add_is_atomic_on_rejection_and_checks_existing_phrase_owners(self):
        pack = self.write_pack({"Matcha pudding": ["green tea pudding"]})
        original_pack = pack.read_bytes()
        add_local_term(self.profile, self.source, "Maíze soup", "corn potage, maize pottage")
        before = self.local_file.read_bytes()
        for name, aliases in (("maize soup", ""), ("corn potage", ""), ("Lemons", ""), ("Root", ""),
                              ("Fresh term", "Green Tea Pudding"), ("Fresh term", "maize pottage"),
                              ("Fresh term", "x, X"), ("Fresh term", "fresh-term"), ("[recipe]", ""),
                              ("https://example.com", ""), ("tt1234567", ""), ("12345", ""),
                              ("Word\nWord", ""), ("x" * 65, ""), ("Fresh term", "a,,b"),
                              ("Fresh term", ",".join(f"Alias {n}" for n in range(9)))):
            with self.subTest(name=name, aliases=aliases), self.assertRaises(ValueError):
                add_local_term(self.profile, self.source, name, aliases)
            self.assertEqual(self.local_file.read_bytes(), before)
        self.assertEqual(pack.read_bytes(), original_pack)
        self.assertEqual(read_local_terms(self.profile), {"Maíze soup": ["corn potage", "maize pottage"]})

    def test_corrupt_or_full_profile_dictionary_is_preserved(self):
        for data in (b'{"terms":', json.dumps({"format": FORMAT, "terms": {
                f"Term {n}": [] for n in range(MAX_LOCAL_TERMS)}}).encode()):
            self.local_file.write_bytes(data)
            with self.assertRaises(ValueError):
                add_local_term(self.profile, self.source, "New term", "")
            self.assertEqual(self.local_file.read_bytes(), data)

    def test_rescan_seed_and_dictionary_updates_preserve_local_matches_and_locks(self):
        db = self.home / "MyVideos.db"
        db.write_bytes(b"test sentinel for Kodi library data")
        episodes = [dict(tvshowid=4, episodeid=eid, title=title, plot="",
                         season=1, episode=eid, uniqueid={"tvdb": str(100 + eid)})
                    for eid, title in enumerate(("Corn potage", "Maize soup", "Corn potage"), 1)]

        def rpc(method, **params):
            if method == "VideoLibrary.GetTVShows":
                key = "tvshows"
                rows = [dict(tvshowid=4, genre=["Food"]), dict(tvshowid=5, genre=["Travel"])]
            else:
                self.assertEqual(method, "VideoLibrary.GetEpisodes")
                self.assertEqual(params["tvshowid"], 4)
                key, rows = "episodes", episodes
            return {key: rows, "limits": {"start": 0, "end": len(rows), "total": len(rows)}}

        path = self.profile / "index.json"
        baseline = Dictionary(self.source)
        save_index(path, baseline, scan(rpc, baseline))
        self.assertEqual(load_index(path, baseline), {})
        add_local_term(self.profile, self.source, "Maíze soup", "corn potage")
        add_local_term(self.profile, self.source, "Winter fruit flan", "")
        local = self.local_file.read_bytes()
        dictionary = Dictionary(self.source, local=read_local_terms(self.profile))
        self.assertIsNone(load_index(path, dictionary))
        index = scan(rpc, dictionary)
        self.assertEqual(index, {"Maíze soup": [1, 2, 3]})
        self.assertNotIn("W", group_terms(index))
        self.assertEqual(group_terms({**index, "Winter fruit flan": []}, True)["W"], ["Winter fruit flan"])

        seed = self.profile / SEED_FILE
        seed.write_bytes(seed_bytes([{"episode_ids": {"tvdb": "101"}, "terms": ["Portable dish"]}]))
        self.source.write_text(json.dumps({"Maize soup": ["different soup"], "Another soup": ["corn potage"]}))
        self.write_pack({"Corn potage": ["alternate porridge"], "Imported dish": []})
        reloaded = Dictionary(self.source, read_vocabulary(self.profile), read_local_terms(self.profile))
        self.assertEqual(reloaded.canonical("different soup"), "Maíze soup")
        self.assertEqual(reloaded.phrase_labels("Corn potage"), {"Maíze soup"})
        self.assertIn("Imported dish", reloaded.terms)
        seed_pack = read_packs(self.profile)
        updated = scan(rpc, reloaded, personal=seed_pack)
        locked = {2: Edit("held", "only", frozenset({"Locked tag"}), locked=True),
                  3: Edit("held empty", "only", locked=True)}
        self.assertEqual(overlay(updated, locked), {
            "Maíze soup": [1], "Portable dish": [1], "Locked tag": [2]})
        save_index(path, reloaded, updated, seed_pack)
        self.assertEqual(load_index(path, reloaded, read_packs(self.profile)), updated)
        self.assertEqual(self.local_file.read_bytes(), local)
        self.assertEqual(db.read_bytes(), b"test sentinel for Kodi library data")


class LocalDictionaryDialogTests(TestCase):
    def test_cancel_from_either_keyboard_never_saves_or_scans(self):
        for answers in ([(False, "ter")], [(True, "Term"), (False, "alias")], [(True, "")]):
            with self.subTest(answers=answers):
                self.dialog(answers, saved=False)

    def test_keyboard_done_with_no_synonyms_saves_and_refreshes(self):
        self.dialog([(True, "Some dish"), (True, "")], saved=True)

    def dialog(self, answers, saved):
        keyboards = [SimpleNamespace(doModal=mock.Mock(), isConfirmed=mock.Mock(return_value=confirmed),
                                     getText=mock.Mock(return_value=value)) for confirmed, value in answers]
        with TemporaryDirectory() as profile, mock.patch.dict(sys.modules, {
                name: mock.Mock() for name in ("xbmc", "xbmcaddon", "xbmcgui", "xbmcplugin", "xbmcvfs")
        }):
            spec = importlib.util.spec_from_file_location("local_addon", Path(__file__).resolve().parents[1]
                                                          / "plugin.video.kitchenindex/addon.py")
            addon = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(addon)
            addon.xbmc.Keyboard.side_effect = keyboards
            addon.xbmc.Monitor.return_value.abortRequested.return_value = False
            addon.xbmcgui.DialogProgress.return_value.iscanceled.return_value = False
            with mock.patch.object(addon, "rpc", return_value={
                "tvshows": [], "limits": {"start": 0, "end": 0, "total": 0}
            }) as rpc:
                addon.enter_dictionary_term(profile)
            self.assertEqual(addon.xbmc.Keyboard.call_count, len(answers))
            self.assertEqual(read_local_terms(profile), {"Some dish": []} if saved else {})
            self.assertEqual(bool(rpc.called), saved)
            self.assertEqual((Path(profile) / "index.json").exists(), saved)
