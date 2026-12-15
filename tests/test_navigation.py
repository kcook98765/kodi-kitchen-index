from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, mock

from profile_index import ProfileIndex
from test_episode_pane import Monitor, kodi_modules
from test_hosted_packs import FixtureTransport, HostedLibrary, asset, record


class NavigationTests(TestCase):
    def setUp(self):
        self.modules = kodi_modules()
        self.nav = self.modules.navigation
        self.home = self.modules.home
        self.app = self.modules.addon
        self.gui = self.nav.xbmcgui
        self.kodi = self.nav.xbmc
        self.gui.getCurrentWindowId = mock.Mock(return_value=self.nav.VIDEOS)
        self.gui.Window = mock.Mock()
        self.gui.Window.return_value.getProperty.return_value = ""
        self.kodi.getCondVisibility.return_value = True
        self.folder = "addons://sources/video/"
        self.entry = ""
        self.kodi.getInfoLabel.side_effect = lambda key: (
            self.folder if key == "Container.FolderPath" else self.entry)
        self.store = mock.Mock()
        self.store.snapshot.return_value = (self.app.DICT, None, {})
        self.watch = mock.Mock(store=self.store)
        self.watch.abortRequested.return_value = False
        self.app.xbmcaddon.Addon.return_value.getSettingBool.return_value = False

    def listing(self, query):
        with mock.patch.object(self.app, "profile_index", return_value=self.store):
            return self.app.main(1, query)

    def test_only_bare_video_addons_launch_tags_the_listing(self):
        self.listing("")
        _, name, token = self.app.xbmcplugin.setProperty.call_args.args
        self.assertEqual(name, self.nav.HOME_ENTRY)
        self.assertRegex(token, "^[0-9a-f]{32}$")
        self.assertIn(f'home.py",{token})', self.kodi.executebuiltin.call_args.args[0])

        self.app.xbmcplugin.setProperty.reset_mock()
        self.folder = self.nav.BASE
        self.listing("")
        self.assertTrue(self.kodi.executebuiltin.call_args.args[0].endswith('home.py")'))
        self.listing("?view=home")
        self.assertTrue(self.kodi.executebuiltin.call_args.args[0].endswith('home.py")'))
        self.app.xbmcplugin.setProperty.assert_not_called()

    def test_back_runs_a_single_native_parent_action_while_home_is_modal(self):
        self.folder, self.entry = self.nav.BASE, "current"
        home = self.home.Home()
        home.entry, home.watch = self.entry, self.watch
        home.close = mock.Mock()
        def send(command, wait):
            home.onAction(SimpleNamespace(getId=lambda: 92))
            home.close.assert_not_called()
        self.kodi.executebuiltin.side_effect = send
        home.onAction(SimpleNamespace(getId=lambda: 92))
        self.kodi.executebuiltin.assert_called_once_with("Action(ParentFolder,videos)", True)
        home.close.assert_called_once_with()

    def test_unwind_skips_child_routes_foreign_windows_stale_entry_and_abort(self):
        for window, path, marker, topmost, aborted in (
                (10025, self.nav.route("home"), "current", True, False),
                (10025, self.nav.route("search", value="rice"), "current", True, False),
                (10025, "addons://sources/video", "current", True, False),
                (10000, self.nav.BASE, "current", True, False),
                (10025, self.nav.BASE, "old", True, False),
                (10025, self.nav.BASE, "current", False, False),
                (10025, self.nav.BASE, "current", True, True)):
            with self.subTest(window=window, path=path, marker=marker, topmost=topmost, aborted=aborted):
                self.gui.getCurrentWindowId.return_value = window
                self.folder, self.entry = path, marker
                self.kodi.getCondVisibility.return_value = topmost
                self.watch.abortRequested.return_value = aborted
                self.nav.leave_direct_home("current", self.watch)
        self.nav.leave_direct_home(None, Monitor())
        self.kodi.executebuiltin.assert_not_called()

    def test_owned_home_back_survives_playback_refresh_losing_listing_marker(self):
        self.folder, self.entry = self.nav.BASE, ""
        owner = self.gui.Window.return_value.getProperty
        owner.return_value = "current"
        self.nav.leave_direct_home("current", self.watch)
        self.kodi.executebuiltin.assert_called_once_with("Action(ParentFolder,videos)", True)
        owner.return_value = "some-other-home"
        self.nav.leave_direct_home("current", self.watch)
        self.kodi.executebuiltin.assert_called_once()

    def test_startup_waits_for_its_own_native_listing(self):
        monitor = mock.Mock()
        monitor.abortRequested.return_value = False
        monitor.waitForAbort.return_value = False
        def load_listing(seconds):
            self.folder, self.entry = self.nav.BASE, "current"
            return False
        monitor.waitForAbort.side_effect = load_listing
        self.assertTrue(self.nav.wait_for_direct_home("current", monitor))
        self.assertFalse(self.nav.wait_for_direct_home("different", monitor))
        self.folder = "videodb://movies/titles/"
        self.assertFalse(self.nav.wait_for_direct_home("current", monitor))
        monitor.waitForAbort.assert_called_once()
        self.kodi.executebuiltin.assert_not_called()

    def test_native_results_restore_the_ticket_when_kodi_reloads_home(self):
        for target in (self.nav.route("search", value="rice"), self.nav.route("shelf", value="aired"),
                       self.nav.route("term", value="Rice", page=0)):
            with self.subTest(target=target):
                self.folder, self.entry = self.nav.BASE, "current"
                properties = {self.nav.HOME_OPEN: self.entry}
                videos = self.gui.Window.return_value
                videos.getProperty.side_effect = lambda key: properties.get(key, "")
                videos.setProperty.side_effect = lambda key, value: properties.update({key: value})
                videos.clearProperty.side_effect = properties.pop
                self.app.xbmcplugin.setProperty.reset_mock()
                def return_to_parent(request, parent):
                    self.folder, self.entry = request, ""
                    self.listing("")
                    self.app.xbmcplugin.setProperty.assert_called_once_with(1, self.nav.HOME_ENTRY, "current")
                    self.folder, self.entry = self.nav.BASE, "current"
                    return True
                with mock.patch.object(self.nav, "wait_for_directory", side_effect=return_to_parent):
                    self.assertTrue(self.nav.open_directory(target))
                self.assertNotIn(self.nav.HOME_RETURN, properties)
                self.kodi.executebuiltin.assert_not_called()

        self.assertEqual(self.nav.returning_home_entry(), "current")
        self.folder = self.nav.route("index")
        self.assertIsNone(self.nav.returning_home_entry())

    def test_keyboard_and_more_cancel_restore_controls_without_dispatching_back(self):
        self.watch.store.path = Path("/fixture")
        self.home.xbmcvfs.translatePath.side_effect = lambda path: path
        reopened = []

        def show(dialog, watch, token):
            reopened.append(dialog.focus)
            dialog.destination, dialog.focus = {
                1: ("search", self.home.SEARCH), 2: ("more", self.home.MORE), 3: (None, self.home.MORE)
            }[len(reopened)]

        with mock.patch.object(self.home, "show_home", side_effect=show), \
                mock.patch.object(self.home, "read_shelves", return_value=[]), \
                mock.patch.object(self.home.Home, "search", return_value=None), \
                mock.patch.object(self.home.Home, "more", return_value=None):
            self.home.home_loop(mock.Mock(), Path("/fixture"), self.watch, "current")
        self.assertEqual(reopened, [self.home.BROWSE, self.home.SEARCH, self.home.MORE])
        self.kodi.executebuiltin.assert_not_called()

    def test_packs_modal_cancel_returns_to_more_with_same_item_and_no_transport(self):
        dialog = self.gui.Dialog.return_value
        dialog.select.side_effect = [1, -1, -1]
        home = self.home.Home()
        addon = self.app.xbmcaddon.Addon.return_value
        transport = mock.Mock()
        with mock.patch.dict(self.home.pack_menu.__globals__,
                             {"configured_transport": lambda: transport, "xbmcgui": self.gui}):
            self.assertIsNone(home.more(addon, self.watch))
        calls = dialog.select.call_args_list
        self.assertEqual([call.args[0] for call in calls], ["More", "Food packs on GitHub", "More"])
        self.assertEqual(calls[0].args[1][1:3], ["Food packs", "Import and export"])
        self.assertEqual(calls[-1].kwargs["preselect"], 1)
        transport.get.assert_not_called()
        self.kodi.executebuiltin.assert_not_called()
        self.app.xbmcplugin.endOfDirectory.assert_not_called()

    def test_successful_fixture_download_returns_to_more_without_a_native_folder(self):
        dialog = self.gui.Dialog.return_value
        dialog.select.side_effect = [1, 1, -1]
        dialog.yesno.return_value = True
        self.gui.DialogProgress = mock.Mock()
        self.gui.DialogProgress.return_value.iscanceled.return_value = False
        addon = self.app.xbmcaddon.Addon.return_value
        library = HostedLibrary()
        release = asset(1, record(library.rows[0], "Fixture spice"))
        transport = FixtureTransport(release)
        with TemporaryDirectory() as folder:
            store = ProfileIndex(folder, self.app.DICT_PATH, library)
            self.watch.store = store
            with mock.patch.dict(self.home.pack_menu.__globals__, {
                    "configured_transport": lambda: transport, "xbmcgui": self.gui, "xbmc": self.kodi}):
                self.assertIsNone(self.home.Home().more(addon, self.watch))
            self.assertEqual(store.snapshot()[2]["Fixture spice"], [1])
        self.assertEqual([name for name, _ in transport.calls], ["catalog.v1.json", release[0]["asset"]])
        self.assertIn("matches your Food library on this device", dialog.yesno.call_args.args[1])
        self.assertEqual(dialog.select.call_args.kwargs["preselect"], 1)
        self.kodi.executebuiltin.assert_not_called()
        self.app.xbmcplugin.endOfDirectory.assert_not_called()

    def test_declining_fixture_download_does_not_fetch_asset_or_import(self):
        dialog = self.gui.Dialog.return_value
        dialog.select.side_effect = [1, 1, -1]
        dialog.yesno.return_value = False
        self.gui.DialogProgress = mock.Mock()
        self.gui.DialogProgress.return_value.iscanceled.return_value = False
        addon = self.app.xbmcaddon.Addon.return_value
        library = HostedLibrary()
        transport = FixtureTransport(asset(1, record(library.rows[0], "Fixture spice")))
        with TemporaryDirectory() as folder:
            store = ProfileIndex(folder, self.app.DICT_PATH, library)
            self.watch.store = store
            with mock.patch.dict(self.home.pack_menu.__globals__, {
                    "configured_transport": lambda: transport, "xbmcgui": self.gui, "xbmc": self.kodi}):
                self.assertIsNone(self.home.Home().more(addon, self.watch))
            self.assertNotIn("Fixture spice", store.snapshot()[2] or {})
            self.assertFalse(self.home.pack_menu.__globals__["installed_packs"](store.path).revisions)
        self.assertEqual([name for name, _ in transport.calls], ["catalog.v1.json"])
        self.assertEqual(dialog.select.call_args.kwargs["preselect"], 1)
        self.kodi.executebuiltin.assert_not_called()

    def test_local_operations_return_to_short_menu_without_opening_a_folder(self):
        dialog = self.gui.Dialog.return_value
        dialog.select.side_effect = [2, 0, 1, 2, 3, -1, -1]
        with mock.patch.object(self.home, "import_pack", side_effect=[object(), None, object()]) as imported, \
                mock.patch.object(self.home, "export_seed_with_feedback") as exported:
            self.assertIsNone(self.home.Home().more(mock.Mock(), self.watch))
        self.assertEqual(imported.call_args_list, [mock.call(self.store, kind)
                                                for kind in ("vocabulary", "personal", "seed")])
        exported.assert_called_once_with(self.store, *self.store.snapshot.return_value)
        selections = dialog.select.call_args_list
        self.assertEqual([c.args[0] for c in selections],
                         ["More"] + ["Import and export"] * 5 + ["More"])
        self.assertEqual([c.kwargs["preselect"] for c in selections], [0, 0, 0, 1, 2, 3, 2])
        self.kodi.executebuiltin.assert_not_called()

    def test_legacy_hosted_folder_reuses_its_native_list_only_in_pack_directory(self):
        with mock.patch.object(self.app, "pack_menu") as menu:
            self.folder = self.nav.route("packs")
            self.listing("?view=hosted-packs")
            menu.assert_called_once()
            self.app.xbmcplugin.endOfDirectory.assert_called_with(1, updateListing=True, cacheToDisc=False)
            self.folder = "addons://sources/video/"
            self.listing("?view=hosted-packs")
            self.app.xbmcplugin.endOfDirectory.assert_called_with(1, updateListing=False, cacheToDisc=False)
