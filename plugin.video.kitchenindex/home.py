"""Remote-friendly landing page with bounded previews of native episode shelves."""
from pathlib import Path
import sqlite3

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

from addon import enter_dictionary_term, episode_details, episode_item, play_episode, profile_index, rpc
from alphabet import browse_index
from explore import (DATE_FILTERS, DEFAULT_SHELVES, FILTERS, SCOPES, SHELVES,
                     SORTS, choose_shelves, move_shelf, parse_episode_number,
                     preview_shelves, read_shelves, save_shelves)
from foodpacks import automatic_check
from index_watch import IndexWatch
from kitchen import LibraryError
from navigation import BACK, open_directory, route

NAME = "Kitchen Index"
ADDON = "plugin.video.kitchenindex"
BROWSE, SEARCH, MORE = 101, 102, 104
FIRST_SHELF = 110
PREVIEW_SIZE = 5


def shelf_items(ids):
    rows = {row["episodeid"]: row for row in episode_details(list(dict.fromkeys(
        eid for shelf in ids.values() for eid in shelf[:PREVIEW_SIZE]
    ))) if isinstance(row.get("file"), str) and row["file"] and isinstance(row.get("title"), str)}
    return {key: ([rows[eid] for eid in shelf[:PREVIEW_SIZE] if eid in rows],
                  len(shelf) > PREVIEW_SIZE) for key, shelf in ids.items()}


def select(dialog, title, choices, current):
    keys = list(choices)
    picked = dialog.select(title, list(choices.values()), preselect=keys.index(current))
    return keys[picked] if picked >= 0 else None


class Home(xbmcgui.WindowXMLDialog):
    destination = None

    def onInit(self):
        self.refresh()
        if isinstance(self.focus, str):
            self.setFocusId(FIRST_SHELF + self.visible.index(self.focus) if self.focus in self.visible else BROWSE)
        else:
            self.setFocusId(self.focus)

    def refresh(self):
        self.slots = read_shelves(self.profile)
        missing = tuple(key for key in self.slots if key not in self.previews)
        if missing:
            try:
                ids = preview_shelves(rpc, missing, PREVIEW_SIZE + 1, xbmc.Monitor().abortRequested)
                self.previews.update(shelf_items(ids))
            except (LibraryError, OSError):
                xbmcgui.Dialog().notification(NAME, "Could not load episode shelves.")

        self.visible = [key for key in self.slots if self.previews.get(key, ([], False))[0]]
        self.getControl(109).setVisible(not self.visible)
        self.getControl(109).setLabel("No Food episodes on these shelves." if self.slots else
                                      "Choose shelves under More.")
        for index in range(3):
            control = self.getControl(FIRST_SHELF + index)
            heading = self.getControl(120 + index)
            visible = index < len(self.visible)
            control.reset()
            control.setVisible(visible)
            heading.setVisible(visible)
            if not visible:
                continue
            mode = self.visible[index]
            heading.setLabel(SHELVES[mode])
            rows, more = self.previews[mode]
            items = []
            for row in rows:
                item = episode_item(row)
                # Keep wide episode thumbnails letterboxed in the same art slot.
                art = item.getArt("poster") or item.getArt("thumb") or item.getArt("landscape")
                if art:
                    item.setProperty("ShelfArt", art)
                items.append(item)
            if more:
                item = xbmcgui.ListItem(label="View all", offscreen=True)
                item.setProperty("ShelfAction", "1")
                items.append(item)
            control.addItems(items)
            control.selectItem(min(self.positions.get(mode, 0), len(items) - 1))

    def go(self, control, target=None):
        for index, mode in enumerate(self.visible):
            self.positions[mode] = self.getControl(FIRST_SHELF + index).getSelectedPosition()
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

    def more(self):
        choice = xbmcgui.Dialog().select("Kitchen Index",
                                         ["Search options", "Refresh Food index", "Customize shelves",
                                          "Index files and packs", "Add index term"])
        if choice == 0:
            return self.search(advanced=True)
        elif choice == 1:
            return "refresh"
        elif choice == 2:
            self.customize()
        elif choice == 3:
            return route("packs")
        elif choice == 4:
            enter_dictionary_term(self.profile)
        return None

    def onClick(self, ident):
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
        if action.getId() in BACK:
            self.close()


def run():
    addon = xbmcaddon.Addon(ADDON)
    path = Path(xbmcvfs.translatePath(addon.getAddonInfo("path")))
    profile = xbmcvfs.translatePath(addon.getAddonInfo("profile"))
    store = profile_index(profile)
    with IndexWatch(store, automatic_check(addon, store)) as watch:
        home_loop(addon, path, watch)


def home_loop(addon, path, watch):
    profile = watch.store.path
    options = dict(value="", scope="all", watch="all", period="any", sort="relevance", number="")
    focus = BROWSE
    previews, positions = {}, {}
    while not watch.abortRequested():
        dialog = Home("KitchenHome.xml", str(path), "default", "720p")
        dialog.profile, dialog.options, dialog.focus = profile, options, focus
        dialog.previews, dialog.positions = previews, positions
        dialog.doModal()
        target, focus = dialog.destination, dialog.focus
        if target in ("search", "more"):
            target = dialog.search(advanced=False) if target == "search" else dialog.more()
            if target is None:
                continue
        del dialog
        if target is None:
            return
        if isinstance(target, dict):
            play_episode(target, watch)
            previews.clear()
        elif target in ("browse", "refresh"):
            if not browse_index(addon, path, watch, refresh=target == "refresh"):
                return
        elif not open_directory(target):
            return


if __name__ == "__main__":
    videos = xbmcgui.Window(10025)
    videos.setProperty("KitchenIndex.HomeOpen", "1")
    try:
        run()
    except (OSError, ValueError, sqlite3.Error):
        xbmcgui.Dialog().notification(NAME, "This index view is unavailable.")
    finally:
        videos.clearProperty("KitchenIndex.HomeOpen")
