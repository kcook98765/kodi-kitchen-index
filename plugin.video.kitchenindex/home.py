"""Remote-friendly landing page with bounded previews of native episode shelves."""
from functools import partial
from pathlib import Path
import sqlite3
import sys
from time import monotonic

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

from addon import (enter_dictionary_term, episode_details, episode_item, export_seed_with_feedback,
                   import_pack, play_episode, profile_index, rpc)
from alphabet import browse_index
from episode_pane import display_text, episode_code
from explore import (DATE_FILTERS, DEFAULT_SHELVES, FILTERS, SCOPES, SHELVES,
                     SORTS, choose_shelves, move_shelf, parse_episode_number,
                     read_shelves, save_shelves)
from foodpacks import automatic_check, pack_menu
from home_shelves import ShelfLoad, library_token
from index_watch import IndexWatch
from kitchen import LibraryError, is_food
from navigation import BACK, HOME_OPEN, VIDEOS, leave_direct_home, open_directory, route, wait_for_direct_home

NAME = "Kitchen Index"
ADDON = "plugin.video.kitchenindex"
BROWSE, SEARCH, MORE = 101, 102, 104
FIRST_SHELF = 110
STATUS = 109
MORE_ITEMS = ("Search options", "Food packs", "Import and export", "Refresh Food index",
              "Customize shelves", "Add index term")
IMPORT_ITEMS = (("vocabulary", "Import shareable vocabulary"), ("personal", "Import personal episode links"),
                ("seed", "Import Food seed"))


def poster_item(row):
    item = episode_item(row)
    for key in ("season.poster", "tvshow.poster", "poster"):
        art = item.getArt(key)
        if art:
            item.setProperty("ShelfArt", art)
            break
    item.setProperty("ShelfSeries", " ".join(display_text(row.get("showtitle")).split()) or "Unknown series")
    item.setProperty("ShelfTitle", " ".join(display_text(item.getLabel()).split()))
    if any(type(row.get(key)) is int and row[key] >= 0 for key in ("season", "episode")):
        item.setProperty("ShelfCode", episode_code(row))
    return item


def current_episode(chosen):
    row = next(episode_details([chosen["episodeid"]]), None)
    keys = ("tvshowid", "file", "season", "episode", "title")
    if row and all(row.get(key) == chosen.get(key) for key in keys):
        show = rpc("VideoLibrary.GetTVShowDetails", tvshowid=row["tvshowid"], properties=["genre"])
        if is_food(show.get("tvshowdetails") or {}):
            return row


def select(dialog, title, choices, current):
    keys = list(choices)
    picked = dialog.select(title, list(choices.values()), preselect=keys.index(current))
    return keys[picked] if picked >= 0 else None


class Home(xbmcgui.WindowXMLDialog):
    ready = False
    closed = False
    destination = None
    leaving = False

    def onInit(self):
        self.restore_shelf = self.focus if isinstance(self.focus, str) else None
        self.setFocusId(BROWSE if self.restore_shelf else self.focus)
        self.set_previews({})
        self.set_status("Loading episode shelves…" if self.slots else "Choose shelves under More.")
        self.ready = True

    def set_status(self, label):
        self.getControl(STATUS).setLabel(label)

    def shelf_focused(self):
        try:
            return FIRST_SHELF <= self.getFocusId() < FIRST_SHELF + len(self.visible)
        except RuntimeError:
            return False

    def set_previews(self, previews):
        self.previews = previews
        self.visible = [key for key in self.slots if previews.get(key, ([], False))[0]]
        for index in range(3):
            control = self.getControl(FIRST_SHELF + index)
            heading = self.getControl(120 + index)
            visible = index < len(self.visible)
            control.reset()
            if not visible:
                control.setVisible(False)
                heading.setVisible(False)
                continue
            mode = self.visible[index]
            heading.setLabel(SHELVES[mode])
            rows, more = previews[mode]
            items = [poster_item(row) for row in rows]
            if more:
                item = xbmcgui.ListItem(label="View all", offscreen=True)
                item.setProperty("ShelfAction", "1")
                items.append(item)
            control.addItems(items)
            position, episodeid = self.positions.get(mode, (0, None))
            control.selectItem(next((index for index, row in enumerate(rows) if row["episodeid"] == episodeid),
                                    min(position, len(items) - 1)))
            control.setVisible(True)
            heading.setVisible(True)

    def remember_positions(self):
        for index, mode in enumerate(self.visible):
            position = self.getControl(FIRST_SHELF + index).getSelectedPosition()
            rows, _ = self.previews[mode]
            if position >= 0:
                self.positions[mode] = (position, rows[position]["episodeid"] if position < len(rows) else None)

    def go(self, control, target=None):
        self.remember_positions()
        self.focus = control
        self.destination = target
        self.close()

    def search(self, advanced):
        dialog = xbmcgui.Dialog()
        if not advanced:
            query = dialog.input("Search Food episodes").strip()[:120]
            return route("search", value=query) if query else None

        # A single menu keeps filters visible and allows changing one choice
        # without restarting the search.
        while True:
            options = self.options
            scope, watch, period, sort = (options[k] for k in ("scope", "watch", "period", "sort"))
            labels = [
                "Find episodes",
                "Search text · " + (options["value"] or "Any"),
                "Look in · " + SCOPES[scope],
                "Watch status · " + FILTERS[watch],
                "Air date · " + DATE_FILTERS.get(period, period),
                "Sort · " + SORTS[sort],
                "Season and episode · " + (options["number"] or "Any"),
            ]
            picked = dialog.select("Food search options", labels)
            if picked < 0:
                return None
            if picked == 0:
                return route("search", **options)
            if picked == 1:
                options["value"] = dialog.input("Search text (optional)", options["value"]).strip()[:120]
            elif picked == 2:
                options["scope"] = select(dialog, "Look in", SCOPES, scope) or scope
            elif picked == 3:
                options["watch"] = select(dialog, "Watch status", FILTERS, watch) or watch
            elif picked == 4:
                choice = select(dialog, "Air date", DATE_FILTERS, period if period in DATE_FILTERS else "exact")
                if choice is None:
                    continue
                if choice == "exact":
                    choice = dialog.input("Air year (YYYY)", "" if period in DATE_FILTERS else period).strip()
                    if not choice:
                        continue
                    if len(choice) != 4 or not choice.isascii() or not choice.isdecimal() or choice[0] not in "12":
                        dialog.notification(NAME, "Enter a four-digit air year.")
                        continue
                options["period"] = choice
            elif picked == 5:
                options["sort"] = select(dialog, "Sort", SORTS, sort) or sort
            else:
                number = dialog.input("Season or episode (S02, E05 or S02E05). Leave blank for any.",
                                      options["number"]).strip().upper()
                try:
                    parse_episode_number(number)
                except ValueError:
                    dialog.notification(NAME, "Use S02, E05 or S02E05.")
                else:
                    options["number"] = number

    def customize(self):
        dialog = xbmcgui.Dialog()
        while True:
            actions = ["Choose shelves", "Reorder shelves", "Restore default shelves"]
            action = dialog.select("Customize shelves", actions)
            if action < 0:
                return
            shelves = DEFAULT_SHELVES
            if action == 0:
                keys = list(SHELVES)
                picked = dialog.multiselect("Choose up to three shelves", list(SHELVES.values()),
                                            preselect=[keys.index(k) for k in self.slots])
                if picked is None:
                    continue
                if len(picked) > 3:
                    dialog.notification(NAME, "Choose no more than three shelves.")
                    continue
                shelves = choose_shelves(self.slots, [keys[i] for i in picked])
            elif action == 1:
                if len(self.slots) < 2:
                    dialog.notification(NAME, "Choose at least two shelves to rearrange them.")
                    continue
                index = dialog.select("Reorder shelves", [SHELVES[key] for key in self.slots])
                if index < 0:
                    continue
                directions = {}
                if index > 0:
                    directions[-1] = "Move up"
                if index < len(self.slots) - 1:
                    directions[1] = "Move down"
                picked = dialog.select(SHELVES[self.slots[index]], list(directions.values()))
                if picked < 0:
                    continue
                shelves = move_shelf(self.slots, self.slots[index], list(directions)[picked])
            try:
                save_shelves(self.profile, shelves)
                self.slots = shelves
            except OSError:
                dialog.notification(NAME, "Could not save your shelves.")
                continue
            return

    def local_files(self, watch):
        labels = [label for _, label in IMPORT_ITEMS] + ["Export Food seed"]
        dialog = xbmcgui.Dialog()
        choice = 0
        while not watch.abortRequested():
            choice = dialog.select("Import and export", labels, preselect=choice)
            if choice < 0 or watch.abortRequested():
                return
            if choice < len(IMPORT_ITEMS):
                import_pack(watch.store, IMPORT_ITEMS[choice][0])
            else:
                export_seed_with_feedback(watch.store, *watch.store.snapshot())

    def more(self, addon, watch):
        dialog = xbmcgui.Dialog()
        choice = 0
        while not watch.abortRequested():
            choice = dialog.select("More", list(MORE_ITEMS), preselect=choice)
            if choice < 0 or watch.abortRequested():
                return
            if choice == 0:
                return self.search(advanced=True)
            if choice == 1:
                pack_menu(addon, watch.store)
            elif choice == 2:
                self.local_files(watch)
            elif choice == 3:
                return "refresh"
            elif choice == 4:
                self.customize()
                return
            else:
                enter_dictionary_term(self.profile)
                return

    def onClick(self, ident):
        if self.closed or self.leaving or not self.ready:
            return
        if ident == BROWSE:
            self.go(ident, "browse")
        elif ident == SEARCH:
            self.go(ident, "search")
        elif ident == MORE:
            self.go(ident, "more")
        elif FIRST_SHELF <= ident < FIRST_SHELF + len(self.visible):
            mode = self.visible[ident - FIRST_SHELF]
            rows, more = self.previews[mode]
            position = self.getControl(ident).getSelectedPosition()
            if 0 <= position < len(rows):
                self.go(mode, rows[position])
            elif more and position == len(rows):
                self.go(mode, route("shelf", value=mode))

    def onAction(self, action):
        if self.closed or self.leaving:
            return
        ident = action.getId()
        if ident in BACK:
            self.leaving = True
            try:
                leave_direct_home(self.entry, self.watch)
            finally:
                self.close()
        elif self.ready and ident in (1, 2, 3, 4, 7):
            # A D-pad press during loading takes priority over restoring old focus.
            self.restore_shelf = None

    def close(self):
        self.closed = True
        super().close()


def show_home(dialog, watch, token):
    """Pump native controls on the script thread after showing the window."""
    load = None
    revision = watch.library_revision
    pending = bool(dialog.slots)
    retries = 0
    retry_at = 0
    dialog.show()
    try:
        while not dialog.closed and not watch.waitForAbort(.08):
            if not dialog.ready or dialog.closed or not dialog.slots:
                continue
            if revision != watch.library_revision:
                revision = watch.library_revision
                pending, retries = True, 0
                retry_at = monotonic() + .75
                dialog.set_status("Library changed. Move up to refresh shelves." if dialog.shelf_focused() else
                                  "Library changed. Refreshing shelves…")
                if load is not None:
                    load.close()
                    load = None
            if pending and monotonic() >= max(retry_at, watch.library_busy_until):
                if dialog.shelf_focused():
                    continue
                dialog.remember_positions()
                dialog.set_previews({})
                dialog.set_status("Loading episode shelves…")
                load = ShelfLoad(dialog.profile, dialog.slots, token, watch, use_cache=revision == 0)
                pending = False
            if load is not None and load.result is not None:
                previews, failed = load.result
                load.close()
                load = None
                if watch.library_revision != revision:
                    continue
                if previews is None and retries < 2:
                    pending = True
                    retries += 1
                    retry_at = monotonic() + .75
                    continue
                dialog.set_previews(previews or {})
                if dialog.restore_shelf in dialog.visible:
                    dialog.setFocusId(FIRST_SHELF + dialog.visible.index(dialog.restore_shelf))
                dialog.restore_shelf = None
                dialog.set_status("Shelves unavailable. Reopen Kitchen Index to retry."
                                  if failed or previews is None else
                                  "" if dialog.visible else "No Food episodes on these shelves.")
    finally:
        if not dialog.closed:
            dialog.close()
        if load is not None:
            load.close()


def run(entry=None):
    if entry and not wait_for_direct_home(entry, xbmc.Monitor()):
        return
    addon = xbmcaddon.Addon(ADDON)
    path = Path(xbmcvfs.translatePath(addon.getAddonInfo("path")))
    profile = xbmcvfs.translatePath(addon.getAddonInfo("profile"))
    store = profile_index(profile)
    with IndexWatch(store, automatic_check(addon, store)) as watch:
        home_loop(addon, path, watch, entry)


def home_loop(addon, path, watch, entry=None):
    profile = watch.store.path
    token = partial(library_token, Path(xbmcvfs.translatePath("special://database/")),
                    [Path(xbmcvfs.translatePath(f"special://{root}/advancedsettings.xml"))
                     for root in ("profile", "masterprofile", "xbmc/system")])
    options = dict(value="", scope="all", watch="all", period="any", sort="relevance", number="")
    focus = BROWSE
    positions = {}
    while not watch.abortRequested():
        dialog = Home("KitchenHome.xml", str(path), "default", "720p")
        dialog.profile, dialog.options, dialog.focus = profile, options, focus
        dialog.slots, dialog.positions = read_shelves(profile), positions
        dialog.entry, dialog.watch = entry, watch
        show_home(dialog, watch, token)
        if watch.abortRequested():
            return
        target, focus = dialog.destination, dialog.focus
        if target in ("search", "more"):
            target = dialog.search(advanced=False) if target == "search" else dialog.more(addon, watch)
            if target is None:
                continue
        del dialog
        if target is None:
            return
        if isinstance(target, dict):
            try:
                checked = current_episode(target)
            except (LibraryError, RuntimeError):
                checked = None
            if checked:
                play_episode(checked, watch)
            else:
                xbmcgui.Dialog().notification(NAME, "This episode has changed or is no longer available.")
        elif target in ("browse", "refresh"):
            if not browse_index(addon, path, watch, refresh=target == "refresh"):
                return
        elif not open_directory(target):
            return


if __name__ == "__main__":
    entry = sys.argv[1] if len(sys.argv) > 1 else None
    videos = xbmcgui.Window(VIDEOS)
    videos.setProperty(HOME_OPEN, entry or "1")
    try:
        run(entry)
    except (OSError, ValueError, sqlite3.Error):
        xbmcgui.Dialog().notification(NAME, "This index view is unavailable.")
    finally:
        videos.clearProperty(HOME_OPEN)
