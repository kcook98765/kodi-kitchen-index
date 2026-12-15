from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic, sleep
from types import SimpleNamespace
from unittest import TestCase, mock

from kitchen import Dictionary, load_cache, save_index, scan
from profile_index import ProfileIndex
from seeds import EpisodePacks

PACKAGE = Path(__file__).resolve().parents[1] / "plugin.video.kitchenindex"
TERMS = PACKAGE / "resources/terms.json"


class Control:
    def __init__(self):
        self.reset()
        self.visible = True
        self.text = ""
        self.text_changes = []

    def reset(self):
        self.items = []
        self.position = 0

    def addItems(self, items):
        self.items.extend(items)

    def selectItem(self, position):
        self.position = position

    def getSelectedPosition(self):
        return self.position if self.items else -1

    def setVisible(self, visible):
        self.visible = visible

    def setLabel(self, text):
        self.text = text

    def setText(self, text):
        self.text = text
        self.text_changes.append(text)


class Window:
    def __init__(self, *_args):
        self.controls = {i: Control() for i in (100, 101, 103, 104, 110, 113, 120, 121, 122, 123)}
        self.focus = None
        self.properties = {}

    def getControl(self, ident):
        return self.controls[ident]

    def getFocusId(self):
        return self.focus

    def setFocusId(self, ident):
        self.focus = ident

    def setProperty(self, key, value):
        self.properties[key] = value

    def getProperty(self, key):
        return self.properties.get(key, "")

    def clearProperty(self, key):
        self.properties.pop(key, None)

    def close(self):
        pass


class Item:
    def __init__(self, label, **kwargs):
        self.label = label
        self.properties = {}
        self.metadata = None
        self.art = {}

    def setLabel(self, label):
        self.label = label

    def getLabel(self):
        return self.label

    def setProperty(self, key, value):
        self.properties[key] = value

    def setInfo(self, category, metadata):
        self.metadata = metadata

    def setArt(self, art):
        self.art = art


class Monitor:
    def abortRequested(self):
        return False

    def waitForAbort(self, seconds):
        return False


def kodi_modules():
    kodi = mock.MagicMock()
    kodi.Monitor = Monitor
    kodi.Player.return_value.isPlayingVideo.return_value = False
    gui = SimpleNamespace(WindowXMLDialog=Window, ListItem=Item, Dialog=mock.MagicMock())
    fake = {"xbmc": kodi, "xbmcgui": gui,
            **{name: mock.MagicMock() for name in ("xbmcaddon", "xbmcplugin", "xbmcvfs")}}
    with mock.patch.dict(sys.modules, fake):
        result = {}
        for name in ("navigation", "addon", "episode_pane", "index_watch", "alphabet", "home_shelves", "home"):
            spec = spec_from_file_location(name, PACKAGE / f"{name}.py")
            module = module_from_spec(spec)
            sys.modules[name] = result[name] = module
            spec.loader.exec_module(module)
    return SimpleNamespace(**result)


def row(eid, show=4, season=2, episode=1, **extra):
    return dict({"episodeid": eid, "tvshowid": show, "title": f"Lemon episode {eid}",
                 "showtitle": "Alder", "season": season, "episode": episode, "file": f"/test/{eid}.mp4",
                 "plot": "", "art": {"thumb": "fixture.jpg"}}, **extra)


class CatalogTests(TestCase):
    def test_cached_catalog_groups_by_show_identity_and_sorts_numbers(self):
        dictionary = Dictionary(TERMS)
        series = [
            {"tvshowid": 3, "title": "zest", "genre": ["Food"], "episode": 1},
            {"tvshowid": 4, "title": "Alder", "genre": ["Cooking"], "episode": 4},
            {"tvshowid": 5, "title": "Alder", "genre": ["Food"], "episode": 1},
            {"tvshowid": 6, "title": "AAA", "genre": ["Travel"], "episode": 1},
        ]
        episodes = {3: [row(3, show=3)], 4: [
            row(9, season=10), row(8, episode=10), row(7, episode=2), row(2, episode=2)],
            5: [row(17, show=5, season=0)], 6: [row(23, show=6)]}
        reads = []

        def library(method, **params):
            reads.append(method)
            if method.endswith("GetTVShows"):
                name, records = "tvshows", series
            else:
                name, records = "episodes", episodes[params["tvshowid"]]
            return {name: records, "limits": dict(start=0, end=len(records), total=len(records))}

        old_index = scan(library, dictionary)
        with TemporaryDirectory() as temp:
            path = Path(temp) / "index.json"
            save_index(path, dictionary, old_index)
            store = ProfileIndex(temp, TERMS, library, dictionary)
            self.assertEqual(store.snapshot(include_catalog=True)[2:], (old_index, None))
            store.refresh(lambda: False, mode="check")
            cache = load_cache(path, dictionary)
            self.assertEqual(cache[0], old_index)
            self.assertEqual(cache[2], [["Alder", 4, [2, 7, 8, 9]], ["Alder", 5, [17]], ["zest", 3, [3]]])
            reads.clear()
            self.assertIsNone(store.refresh(lambda: False, mode="check"))
            self.assertEqual(reads, ["VideoLibrary.GetTVShows"])

    def test_loader_limits_batches_and_drops_a_stale_term(self):
        pane = kodi_modules().episode_pane
        called, release, finished = Event(), Event(), Event()
        requests = []

        def read(ids, term, *args):
            requests.append((term, list(ids)))
            if term == "first":
                called.set()
                self.assertTrue(release.wait(2))
            else:
                finished.set()
            return [row(eid) for eid in ids]

        ids = list(range(1, 101))
        catalog = [["Alder", 4, ids]]
        def request(term, start):
            return catalog, ids, term, start, {}, None, None, None

        with pane.EpisodeLoader(Monitor(), read) as loader:
            loader.submit(request("first", 0))
            self.assertTrue(called.wait(2))
            loader.submit(request("second", 32))
            release.set()
            self.assertTrue(finished.wait(2))
            deadline = monotonic() + 2
            while loader.result is None and monotonic() < deadline:
                sleep(.01)
            self.assertEqual(loader.result.start, 32)
            self.assertEqual(loader.result.total, 100)
            self.assertEqual([r["episodeid"] for r in loader.result.rows], list(range(33, 73)))
            self.assertEqual(requests, [("first", list(range(1, 41))), ("second", list(range(33, 73)))])

    def test_episode_page_uses_two_kodi_batches_for_many_rows(self):
        app = kodi_modules().addon
        ids = list(range(1, 41))

        def jsonrpc(payload):
            replies = []
            for request in json.loads(payload):
                if request["method"].endswith("GetEpisodeDetails"):
                    result = {"episodedetails": row(request["params"]["episodeid"])}
                else:
                    result = {"tvshowdetails": {"tvshowid": 4, "genre": ["Food"]}}
                replies.append({"jsonrpc": "2.0", "id": request["id"], "result": result})
            return json.dumps(replies)

        app.xbmc.executeJSONRPC.side_effect = jsonrpc
        self.assertEqual([r["episodeid"] for r in app.matched_details(ids, "Lemon", {}, EpisodePacks())], ids)
        self.assertEqual(app.xbmc.executeJSONRPC.call_count, 2)


class PlotTextTests(TestCase):
    def setUp(self):
        self.plot = kodi_modules().episode_pane.plot_text

    def test_matches_only_canonical_and_variants_and_keeps_display_text(self):
        value = "HAM, hamburger, wham, hams, prosciutto; café-au-lait / CAFE\u0301 AU LAIT."
        actual = self.plot(value, "Ham", ["prosciutto", "cafe au lait"])
        self.assertEqual(actual, "[COLOR FFFFDC82]HAM[/COLOR], hamburger, wham, hams, "
                         "[COLOR FFFFDC82]prosciutto[/COLOR]; [COLOR FFFFDC82]café-au-lait[/COLOR] / "
                         "[COLOR FFFFDC82]CAFE\u0301 AU LAIT[/COLOR].")
        self.assertEqual(self.plot("Lemon and limeade", "Ham"), "Lemon and limeade")

    def test_uses_scanner_boundaries_and_prefers_full_overlapping_phrases(self):
        value = "Mac & Cheese; fish_and_chips. Macaroni & Cheesesteak."
        self.assertEqual(self.plot(value, "Mac and Cheese", ["cheese", "fish & chips"]),
                         "[COLOR FFFFDC82]Mac & Cheese[/COLOR]; [COLOR FFFFDC82]fish_and_chips[/COLOR]. "
                         "Macaroni & Cheesesteak.")
        value = "x" * 19996 + " hamburger"
        self.assertEqual(self.plot(value, "ham"), value)

    def test_escapes_library_markup_and_handles_missing_plot(self):
        self.assertEqual(self.plot("[B]HAM[/B] $INFO[Label] $LBRACKET", "Ham"),
                         "［B］[COLOR FFFFDC82]HAM[/COLOR]［/B］ $INFO［Label］ $\u200bLBRACKET")
        self.assertEqual(self.plot("$INFO[Label]", "Info"), "$[COLOR FFFFDC82]INFO[/COLOR]［Label］")
        self.assertEqual(self.plot("$INFO& ham", "and ham"), "$\u200bINFO[COLOR FFFFDC82]& ham[/COLOR]")
        for value in (None, False, "", " \n "):
            self.assertEqual(self.plot(value, "Ham"), "No plot available.")


class IndexWindowTests(TestCase):
    def setUp(self):
        self.kodi = kodi_modules()

    def window(self, control=100, restore_eid=None, deferred=False, automatic=None, letter="L"):
        dialog = self.kodi.alphabet.Alphabet()
        dialog.addon = SimpleNamespace(getSettingBool=lambda _: True)
        dialog.profile = None
        dialog.dictionary = SimpleNamespace(terms={"Lemon": ["citrus limon"]})
        dialog.packs = None
        dialog.automatic = {"Almond": [], "Lamb": [], "Lemon": [1, 2], "Lime": []} if deferred else {
            "Lemon": [1, 2], "Lime": []}
        if automatic is not None:
            dialog.automatic = automatic
        if deferred:
            for ident in (100, 110, 120):
                listing = dialog.getControl(ident)
                listing.selectItem = mock.Mock()
        dialog.catalog = [["Alder", 4, [1, 2]]]
        dialog.loader = SimpleNamespace(result=None, submit=mock.Mock())
        dialog.letter, dialog.term, dialog.selected_control = letter, "Lemon", control
        dialog.restore_eid, dialog.restore_start, dialog.wants_pane = restore_eid, 0, control == 120
        with mock.patch.object(self.kodi.alphabet, "displayed_index", return_value=(dialog.automatic, {})):
            dialog.onInit()
        return dialog

    def test_initial_terms_use_restored_or_first_eligible_letter(self):
        index = {"Basil": [3], "Lemon": [1, 2], "Lime": []}
        restored = self.window(automatic=index)
        self.assertEqual(restored.focus, 100)
        self.assertEqual(restored.entries, ["Lemon", "Lime"])
        self.assertEqual(restored.getControl(113).text, "L  /  2 terms")
        self.assertEqual(restored.getControl(100).getSelectedPosition(), 1)
        for letter in (None, "Z"):
            dialog = self.window(automatic=index, letter=letter)
            self.assertEqual(dialog.entries, ["Basil"])
            self.assertEqual(dialog.getControl(100).getSelectedPosition(), 0)
        self.assertTrue(restored.getControl(110).visible)
        self.assertFalse(restored.getControl(120).visible)
        self.assertEqual(restored.loader.submit.call_args_list, [mock.call(None)])

    def test_rapid_alphabet_movement_waits_a_full_pause_without_entering_terms(self):
        layer = self.kodi.alphabet
        dialog = self.window(automatic={"Apple": [1], "Basil": [3], "Lemon": [1, 2]})
        strip = dialog.getControl(100)
        with mock.patch.object(layer, "monotonic") as clock:
            strip.selectItem(1)
            clock.return_value = 10.0
            dialog.tick()
            strip.selectItem(0)
            clock.return_value = 10.35
            dialog.tick()
            clock.return_value = 11.34
            dialog.tick()
            self.assertEqual((dialog.letter, dialog.entries), ("L", ["Lemon"]))
            clock.return_value = 11.36
            dialog.tick()
        self.assertEqual((dialog.letter, dialog.entries, dialog.focus), ("A", ["Apple"], 100))
        self.assertEqual(dialog.getControl(113).text, "A  /  1 term")
        self.assertIsNone(dialog.preview_term)
        self.assertEqual(dialog.loader.submit.call_args_list, [mock.call(None)])
        dialog.onClick(110)
        self.assertIsNone(dialog.choice)

    def test_leaving_alphabet_cancels_preview_and_ok_switches_immediately(self):
        dialog = self.window(automatic={"Basil": [3], "Lemon": [1, 2], "Lime": []})
        dialog.getControl(100).selectItem(0)
        dialog.tick()
        self.assertIsNotNone(dialog.alphabet_preview)
        dialog.setFocusId(110)  # Kodi's Down action in the skin.
        dialog.onFocus(110)
        dialog.tick()
        self.assertIsNone(dialog.alphabet_preview)
        self.assertEqual((dialog.focus, dialog.selected_term()), (110, "Lemon"))
        self.assertEqual(dialog.loader.submit.call_args.args[0][2], "Lemon")

        dialog.setFocusId(100)
        dialog.onFocus(100)
        dialog.loader.result = self.kodi.episode_pane.Page(0, 1, [row(1)], {4: "Alder"})
        dialog.tick()
        self.assertIsNone(dialog.page)
        self.assertIsNone(dialog.preview_term)
        self.assertFalse(dialog.getControl(120).visible)
        self.assertEqual(dialog.getControl(122).text, "")
        dialog.loader.result = None
        self.assertIsNotNone(dialog.alphabet_preview)
        dialog.onClick(100)
        dialog.tick()
        self.assertIsNone(dialog.alphabet_preview)
        self.assertEqual((dialog.focus, dialog.selected_term()), (110, "Basil"))

        dialog.setFocusId(100)
        dialog.onFocus(100)
        dialog.getControl(100).selectItem(1)
        dialog.tick()
        dialog.setFocusId(104)
        dialog.onFocus(104)
        self.assertIsNone(dialog.alphabet_preview)
        self.assertEqual(dialog.letter, "B")
        dialog.setFocusId(100)
        dialog.tick()
        self.assertIsNotNone(dialog.alphabet_preview)
        dialog.close()
        self.assertIsNone(dialog.alphabet_preview)
        with mock.patch.object(self.kodi.alphabet, "monotonic", return_value=float("inf")):
            dialog.tick()
        self.assertEqual(dialog.letter, "B")

    def test_snapshot_refresh_keeps_the_displayed_letter_and_pending_cursor(self):
        dialog = self.window(automatic={"Basil": [3], "Lemon": [1, 2]})
        dialog.getControl(100).selectItem(0)
        with mock.patch.object(self.kodi.alphabet, "monotonic") as clock:
            clock.return_value = 10.0
            dialog.tick()
            index = {"Apple": [4], "Basil": [3], "Lemon": [2], "Lime": []}
            with mock.patch.object(self.kodi.alphabet, "displayed_index", return_value=(index, {})):
                dialog.load_snapshot((dialog.dictionary, dialog.packs, index, dialog.catalog), False)
            self.assertEqual(dialog.getControl(100).getSelectedPosition(), 1)
            self.assertEqual((dialog.letter, dialog.entries), ("L", ["Lemon", "Lime"]))
            clock.return_value = 11.1
            dialog.tick()
        self.assertEqual(dialog.letter, "B")

    def test_no_letters_keep_refresh_and_footer_available(self):
        dialog = self.window(automatic={})
        self.assertEqual(dialog.focus, 103)
        self.assertEqual(dialog.getControl(113).text, "No matching terms.")
        self.assertFalse(dialog.getControl(100).visible)
        self.assertFalse(dialog.getControl(110).visible)
        dialog.tick()
        self.assertEqual(dialog.focus, 103)
        dialog.onClick(110)
        self.assertIsNone(dialog.choice)

    def test_remote_focus_waits_for_results_and_empty_right_stays_in_terms(self):
        dialog = self.window(control=110)
        pane = self.kodi.episode_pane
        right = SimpleNamespace(getId=lambda: 2)
        back = SimpleNamespace(getId=lambda: 92)
        dialog.getControl(110).selectItem(0)
        dialog.tick()
        dialog.tick()
        dialog.onAction(right)
        self.assertEqual(dialog.focus, 110)
        dialog.loader.result = pane.Page(0, 2, [row(1, plot="Lemon and Citrus Limon."), row(2)], {4: "Alder"})
        dialog.tick()
        self.assertEqual(dialog.focus, 120)
        plot = dialog.getControl(122)
        self.assertEqual(plot.text, "[COLOR FFFFDC82]Lemon[/COLOR] and [COLOR FFFFDC82]Citrus Limon[/COLOR].")
        changes = len(plot.text_changes)
        dialog.tick()
        self.assertEqual(len(plot.text_changes), changes)
        dialog.getControl(120).selectItem(1)
        dialog.tick()
        self.assertEqual(dialog.getControl(122).text, "No plot available.")
        dialog.onAction(back)
        self.assertEqual((dialog.focus, dialog.selected_term()), (110, "Lemon"))
        dialog.onAction(right)
        self.assertEqual(dialog.selected_episode()["episodeid"], 2)
        dialog.onAction(back)
        dialog.getControl(110).selectItem(1)
        dialog.onAction(right)
        self.assertEqual((dialog.focus, dialog.selected_term()), (110, "Lime"))
        self.assertFalse(dialog.getControl(120).visible)
        self.assertEqual(dialog.getControl(122).text, "")
        dialog.onAction(back)
        self.assertTrue(dialog.closed)

    def test_repeated_select_and_remote_info_keep_the_same_window_and_episode(self):
        pane = self.kodi.episode_pane
        page = pane.Page(0, 2, [row(1), row(2, plot="Different plot")], {4: "Alder"})
        dialog = self.window(control=110)
        dialog.loader.result = page
        dialog.tick()
        dialog.tick()
        dialog.setFocusId(120)
        dialog.getControl(120).selectItem(1)
        dialog.tick()
        back = SimpleNamespace(getId=lambda: 92)
        native = pane.xbmcgui.Dialog.return_value

        def dismiss_info(item):
            self.assertEqual(item.metadata["dbid"], 2)
            self.assertFalse(dialog.closed)
            # A queued callback during the native modal must not navigate Index.
            dialog.onAction(back)
            self.assertEqual(dialog.focus, 120)
            return True

        native.info.side_effect = dismiss_info
        with mock.patch.object(self.kodi.alphabet, "matched_details", side_effect=lambda *args: iter([page.rows[1]])), \
             mock.patch.object(pane, "select_action", return_value=3) as setting:
            for remote in (False, True, True, False):
                if remote:
                    dialog.onAction(SimpleNamespace(getId=lambda: 11))
                else:
                    dialog.onClick(120)
                self.assertEqual(dialog.episode_request, (remote, page.rows[1]))
                dialog.open_requested_episode(Monitor())
                self.assertIsNone(dialog.episode_request)
                self.assertFalse(dialog.closed)
                self.assertEqual(dialog.focus, 120)
                self.assertEqual(dialog.selected_episode()["episodeid"], 2)
                self.assertEqual(dialog.getControl(122).text, "Different plot")
        self.assertEqual(native.info.call_count, 4)
        self.assertEqual(setting.call_count, 2)
        dialog.onAction(back)
        self.assertEqual((dialog.focus, dialog.selected_term()), (110, "Lemon"))
        dialog.onAction(back)
        self.assertTrue(dialog.closed)

    def test_playback_returns_to_saved_episode_after_queued_kodi_selections(self):
        pane = self.kodi.episode_pane
        page = pane.Page(0, 2, [row(1), row(2, plot="Different plot")], {4: "Alder"})
        dialog = self.window(control=110)
        dialog.loader.result = page
        dialog.tick()
        dialog.tick()
        dialog.setFocusId(120)
        dialog.getControl(120).selectItem(1)
        dialog.onClick(120)
        with mock.patch.object(self.kodi.alphabet, "matched_details", return_value=iter([page.rows[1]])), \
             mock.patch.object(pane, "select_action", return_value=1), \
             mock.patch.object(pane, "play_episode") as play:
            dialog.open_requested_episode(Monitor())
        self.assertTrue(dialog.closed)
        self.assertEqual(dialog.choice, "playback-return")
        self.assertEqual(dialog.restore_eid, 2)
        self.assertEqual(play.call_args.args[0]["episodeid"], 2)
        reopened = self.window(dialog.selected_control, dialog.restore_eid, deferred=True)
        reopened.loader.result = page
        # Kodi has not processed the alphabet selection or the term selection.
        reopened.tick()
        reopened.tick()
        self.assertEqual(reopened.restore_eid, 2)
        self.assertIsNone(reopened.page)
        self.assertEqual(reopened.focus, 110)
        reopened.getControl(100).position = 1
        reopened.tick()
        self.assertEqual(reopened.restore_eid, 2)
        self.assertIsNone(reopened.page)
        reopened.getControl(110).position = 1
        reopened.tick()
        self.assertEqual(reopened.focus, 110)
        self.assertEqual(reopened.restore_eid, 2)
        reopened.getControl(120).position = 1
        reopened.tick()
        self.assertEqual(reopened.focus, 120)
        self.assertEqual(reopened.selected_episode()["episodeid"], 2)
        self.assertEqual(reopened.getControl(122).text, "Different plot")

    def test_play_info_resume_and_unavailable_file(self):
        pane = self.kodi.episode_pane
        dialog = pane.xbmcgui.Dialog.return_value
        video = row(1, plot="A plot")
        with mock.patch.object(pane, "select_action", return_value=3), \
             mock.patch.object(pane, "wait_for_video"):
            suspend = mock.Mock()
            pane.open_episode(video, False, Monitor(), suspend)
            info = dialog.info.call_args.args[0]
            self.assertEqual(info.metadata["dbid"], 1)
            self.assertEqual(info.art["thumb"], "fixture.jpg")
            suspend.assert_not_called()
        with mock.patch.object(pane, "select_action", return_value=2), \
             mock.patch.object(pane, "play_episode") as play:
            resumable = dict(video, resume={"position": 5, "total": 100})
            pane.open_episode(resumable, False, Monitor(), suspend)
            self.assertTrue(play.call_args.args[2])
            pane.open_episode(dict(video, file=""), False, Monitor(), suspend)
            play.assert_called_once()
            suspend.assert_called_once()
        self.assertEqual(pane.episode_code(dict(video, season=-1, episode=None)), "S—E—")
        unplayable = pane.episode_list_item(dict(video, file=""), "Alder", True)
        self.assertEqual(unplayable.properties["IsPlayable"], "false")
        self.assertEqual(unplayable.properties["PaneGroupStart"], "1")
