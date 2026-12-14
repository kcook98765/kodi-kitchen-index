"""Remote-friendly index window. Results stay native Kodi episode lists."""
from pathlib import Path
import sqlite3

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

from addon import NAME, displayed_index, matched_details, profile_index, refresh_index
from episode_pane import (INFO, PAGE_SIZE, PAGE_STEP, PANE, RIGHT, EpisodeLoader,
                          display_text, episode_list_item, open_episode)
from foodpacks import automatic_check
from index_watch import IndexWatch
from kitchen import group_terms
from navigation import BACK, open_directory, route


ALPHABET, TERMS = 100, 110
FOOTER = (101, 103, 104)
BROWSE_TERMS = "KitchenIndexBrowseTerms"
ENTER_TERMS = "KitchenIndexEnterTerms"


class Alphabet(xbmcgui.WindowXMLDialog):
    choice = None
    closed = False
    ready = False
    preview_term = None
    page = None
    pending = False
    wants_pane = False
    plot_key = None
    result_seen = None
    episode_request = None
    restoring_term = None
    entering_terms = False

    def onInit(self):
        self.refresh()
        if not self.groups:
            self.setFocusId(103)
        elif self.selected_control in (TERMS, PANE):
            self.enter_terms(use_prepared_letter=True)
        else:
            self.setFocusId(self.selected_control)
        self.ready = True

    def refresh(self):
        self.show_empty = self.addon.getSettingBool("show_terms_without_matches")
        self.index, self.edits = displayed_index(self.profile, self.automatic, self.show_empty, self.packs, self.dictionary)
        self.groups = tuple(group_terms(self.index, self.show_empty).items())
        self.getControl(104).setLabel("Hide empty terms" if self.show_empty else "Show empty terms")
        strip = self.getControl(100)
        self.entries = []
        strip.reset()
        strip.addItems([xbmcgui.ListItem(label=letter, offscreen=True) for letter, _ in self.groups])
        self.getControl(103).setLabel("Refresh index")
        self.preview_term = None
        self.restoring_term = None
        self.clear_pane()
        strip.setVisible(bool(self.groups))
        self.getControl(TERMS).setVisible(bool(self.groups))
        if self.groups:
            letters = [letter for letter, _ in self.groups]
            pos = letters.index(self.letter) if self.letter in letters else 0
            strip.selectItem(pos)
            self.show_terms(pos)
            if self.term in self.entries:
                # Kodi queues list bind and selection separately. Preserve the
                # saved term while the native controls apply those messages.
                self.restoring_term = self.term
            else:
                self.restore_start, self.restore_eid = 0, None
        else:
            self.finish_entering_terms()
            self.wants_pane = False
            self.restore_start, self.restore_eid = 0, None
            self.entries = []
            self.getControl(110).reset()
            if self.automatic is not None:
                message = "No matching terms."
            else:
                message = "Could not build the Food index." if self.failed else "The Food index is getting ready."
            self.getControl(113).setLabel(message)

    def show_terms(self, position):
        if not 0 <= position < len(self.groups):
            return
        letter, terms = self.groups[position]
        listing = self.getControl(110)
        if self.entries == terms and self.letter == letter:
            return
        self.letter, self.entries = letter, terms
        listing.reset()
        listing.addItems([xbmcgui.ListItem(label=term, label2=str(len(self.index[term])), offscreen=True)
                          for term in terms])
        if self.term in terms:
            listing.selectItem(terms.index(self.term))
        self.getControl(113).setLabel(f"{letter}  /  {len(terms)} " + ("term" if len(terms) == 1 else "terms"))

    def enter_terms(self, use_prepared_letter=False):
        if not self.groups or self.entering_terms:
            return
        if not use_prepared_letter:
            self.show_terms(self.getControl(ALPHABET).getSelectedPosition())
            self.restoring_term = self.term if self.term in self.entries else None
        if self.entries:
            # A hidden Kodi control cannot receive focus. Reveal it for this
            # explicit transition and wait for the skin to apply visibility.
            self.entering_terms = True
            self.setProperty(ENTER_TERMS, "1")

    def finish_entering_terms(self):
        if self.entering_terms:
            self.entering_terms = False
            self.clearProperty(ENTER_TERMS)

    def clear_pane(self):
        self.loader.submit(None)
        listing = self.getControl(PANE)
        listing.reset()
        listing.setVisible(False)
        self.page, self.result_seen, self.plot_key = None, None, None
        self.pending = False
        self.getControl(122).setText("")
        self.getControl(121).setLabel("")
        self.getControl(123).setLabel("")

    def selected_term(self):
        pos = self.getControl(110).getSelectedPosition()
        return self.entries[pos] if 0 <= pos < len(self.entries) else None

    def sync_term(self, term=None):
        if term is None:
            term = self.selected_term()
        if term == self.preview_term:
            return
        self.preview_term = self.term = term
        self.clear_pane()
        self.getControl(121).setLabel(display_text(term))
        ids = self.index.get(term, ())
        if not ids:
            self.getControl(123).setLabel("No matching episodes." if term else "")
        elif self.catalog is None:
            self.getControl(123).setLabel("Preparing episode matches…")
        else:
            self.request_page(self.restore_start)
        if not ids:
            self.restore_start, self.restore_eid = 0, None

    def request_page(self, start):
        self.pending = True
        if self.page is None:
            self.getControl(123).setLabel("Loading episodes…")
        self.loader.submit((self.catalog, self.index[self.term], self.term, start,
                            self.edits, self.packs, self.dictionary, self.automatic))

    def focused_control(self):
        try:
            return self.getFocusId()
        except RuntimeError:
            return None

    def selected_episode(self):
        if self.page is not None:
            pos = self.getControl(PANE).getSelectedPosition()
            if 0 <= pos < len(self.page.rows):
                return self.page.rows[pos]
        return None

    def render_page(self, page):
        old = self.selected_episode()
        keep = old["episodeid"] if old is not None else self.restore_eid
        old_start = self.page.start if self.page is not None else 0
        listing = self.getControl(PANE)
        if not page.rows:
            if self.page is None or not self.page.rows:
                listing.setVisible(False)
                self.getControl(123).setLabel("Could not load episodes." if page.failed else "No current matches.")
            return
        if old is not None and page.start != old_start and all(row["episodeid"] != keep for row in page.rows):
            # The user moved away from the overlap before the next batch arrived.
            self.loader.submit(None)
            self.result_seen = self.page
            return
        self.page = page
        self.getControl(123).setLabel("")
        listing.reset()
        items = []
        previous = None
        selected = len(page.rows) - 1 if page.start < old_start else 0
        for pos, row in enumerate(page.rows):
            show = row["tvshowid"]
            series = page.labels.get(show) or display_text(row.get("showtitle")) or "Unknown series"
            items.append(episode_list_item(row, series, previous != show))
            previous = show
            if row["episodeid"] == keep:
                selected = pos
        listing.addItems(items)
        listing.selectItem(selected)
        listing.setVisible(True)
        self.restore_start = 0
        if not self.wants_pane or page.rows[selected]["episodeid"] != self.restore_eid:
            self.restore_eid = None
        if self.wants_pane and self.restore_eid is None:
            self.setFocusId(PANE)
            self.wants_pane = False

    def tick(self):
        focus = self.focused_control()
        if focus in (ALPHABET, *FOOTER) and self.getProperty(BROWSE_TERMS):
            # The skin records the navigation at its origin. In particular,
            # Up on the alphabet goes to the footer without triggering its Up.
            self.clearProperty(BROWSE_TERMS)
            self.enter_terms()
        if self.entering_terms:
            if focus == TERMS:
                self.finish_entering_terms()
            elif xbmc.getCondVisibility(f"Control.IsVisible({TERMS})"):
                self.setFocusId(TERMS)
        if focus not in (TERMS, PANE):
            return
        if self.restoring_term is not None:
            letter = self.getControl(ALPHABET).getSelectedPosition()
            if (not 0 <= letter < len(self.groups) or self.groups[letter][0] != self.letter
                    or self.selected_term() != self.restoring_term):
                return
            self.sync_term(self.restoring_term)
            self.restoring_term = None
        if self.selected_term() != self.preview_term:
            self.wants_pane = False
            self.restore_start, self.restore_eid = 0, None
            self.sync_term()
        page = self.loader.result
        if page is not None and page is not self.result_seen:
            self.result_seen, self.pending = page, False
            self.render_page(page)
        row = self.selected_episode()
        if row is None:
            return
        if self.wants_pane and self.restore_eid is not None:
            if row["episodeid"] != self.restore_eid:
                return
            self.restore_eid = None
            self.wants_pane = False
            self.setFocusId(PANE)
        plot = display_text(row.get("plot"))
        key = row["episodeid"], plot
        if key != self.plot_key:
            self.plot_key = key
            self.getControl(122).setText(plot if plot.strip() else "No plot available.")
        if self.focused_control() != PANE or self.pending or self.result_seen is not self.page:
            return
        pos = self.getControl(PANE).getSelectedPosition()
        if pos >= len(self.page.rows) - 3 and self.page.start + PAGE_SIZE < self.page.total:
            self.request_page(self.page.start + PAGE_STEP)
        elif pos <= 2 and self.page.start:
            self.request_page(self.page.start - PAGE_STEP)

    def onFocus(self, control_id):
        if not self.ready or self.episode_request is not None:
            return
        if control_id == TERMS:
            self.finish_entering_terms()
        elif control_id in (ALPHABET, *FOOTER) and not self.entering_terms:
            self.restoring_term = self.preview_term = None
            self.wants_pane = False
            self.restore_start, self.restore_eid = 0, None
            self.clear_pane()

    def onClick(self, control_id):
        if self.closed or self.episode_request is not None:
            return
        if control_id == ALPHABET:
            self.enter_terms()
        elif control_id == TERMS and self.focused_control() == TERMS:
            pos = self.getControl(110).getSelectedPosition()
            if 0 <= pos < len(self.entries):
                self.term = self.entries[pos]
                self.selected_control = 110
                self.choice = route("term", value=self.term, page=0)
                self.close()
        elif control_id == PANE:
            self.choose_episode(False)
        elif control_id == 103:
            self.selected_control = 103
            self.choice = "refresh"
            self.close()
        elif control_id == 104:
            pos = self.getControl(ALPHABET).getSelectedPosition()
            if 0 <= pos < len(self.groups):
                self.letter = self.groups[pos][0]
            self.addon.setSettingBool("show_terms_without_matches", not self.show_empty)
            self.entries = []
            self.refresh()
        elif control_id == 101:
            self.close()

    def close(self):
        self.closed = True
        super().close()

    def choose_episode(self, info):
        if self.closed or self.episode_request is not None or self.focused_control() != PANE:
            return
        row = self.selected_episode()
        if row is not None and self.preview_term == self.selected_term():
            self.episode_request = info, row

    def open_requested_episode(self, watch):
        info, chosen = self.episode_request

        def suspend_for_playback():
            self.choice = "playback-return"
            self.selected_control = PANE
            self.restore_start, self.restore_eid = self.page.start, chosen["episodeid"]
            self.close()

        try:
            checked = next(matched_details([chosen["episodeid"]], self.term, self.edits, self.packs,
                                           self.dictionary, self.automatic, watch.abortRequested), None)
            keys = ("tvshowid", "file", "season", "episode")
            if checked is not None and all(checked.get(key) == chosen.get(key) for key in keys):
                # Open Kodi's modal from the window loop. Leave this populated
                # list in place under Info, and only close it for video playback.
                open_episode(checked, info, watch, suspend_for_playback)
            else:
                xbmcgui.Dialog().notification(NAME, "This episode is no longer an available match.")
        finally:
            if not self.closed and not watch.waitForAbort(.08):
                self.setFocusId(PANE)
            self.episode_request = None

    def load_snapshot(self, snapshot, failed):
        if snapshot[2] is None:
            if self.automatic is None and failed:
                self.getControl(113).setLabel("Could not build the Food index.")
            return
        self.failed = failed
        self.dictionary, self.packs, self.automatic, self.catalog = snapshot
        had_groups = bool(self.groups)
        row = self.selected_episode()
        self.wants_pane = self.focused_control() == PANE or self.wants_pane
        if self.wants_pane and row is not None and self.restore_eid is None:
            self.restore_start, self.restore_eid = self.page.start, row["episodeid"]
        if self.wants_pane:
            self.setFocusId(110)
        if had_groups and self.restoring_term is None:
            pos = self.getControl(ALPHABET).getSelectedPosition()
            if 0 <= pos < len(self.groups):
                self.letter = self.groups[pos][0]
            if self.focused_control() in (TERMS, PANE):
                self.term = self.selected_term()
        self.refresh()
        if self.groups and not had_groups:
            self.setFocusId(100)
        elif had_groups and not self.groups:
            self.setFocusId(103)

    def onAction(self, action):
        if self.closed or self.episode_request is not None:
            return
        action_id, focus = action.getId(), self.focused_control()
        if action_id in BACK:
            if focus == PANE or (self.wants_pane and self.restore_eid is not None):
                self.wants_pane = False
                self.restore_eid = None
                self.restoring_term = None
                self.setFocusId(110)
            else:
                self.close()
        elif action_id == RIGHT and focus == TERMS and self.restoring_term is None:
            self.sync_term()
            if self.page is not None and self.page.rows:
                self.setFocusId(PANE)
            elif self.index.get(self.term) and (self.pending or self.catalog is None):
                self.wants_pane = True
        elif action_id == INFO and focus == PANE:
            self.choose_episode(True)


def browse_index(addon, path, watch, refresh=False):
    with EpisodeLoader(watch) as loader:
        return index_loop(addon, path, watch, loader, refresh)


def index_loop(addon, path, watch, loader, refresh):
    store = watch.store
    letter, term, control = None, None, 100
    start, eid = 0, None
    while not watch.abortRequested():
        watch.check()
        revision = watch.revision
        snapshot = refresh_index(store) if refresh else None
        dictionary, packs, automatic, catalog = store.snapshot(include_catalog=True)
        dialog = Alphabet("KitchenAlphabet.xml", str(path), "default", "720p")
        dialog.addon, dialog.profile, dialog.dictionary, dialog.packs = addon, store.path, dictionary, packs
        dialog.automatic = automatic
        dialog.catalog, dialog.loader = catalog, loader
        dialog.restore_start, dialog.restore_eid = start, eid
        dialog.wants_pane = control == PANE
        dialog.failed = watch.failed or (refresh and snapshot is None)
        refresh = False
        dialog.letter, dialog.term, dialog.selected_control, dialog.entries = letter, term, control, []
        dialog.show()
        try:
            while not dialog.closed and not watch.waitForAbort(.08):
                if dialog.ready and not dialog.closed:
                    if dialog.episode_request is not None:
                        dialog.open_requested_episode(watch)
                        continue
                    if revision != watch.revision:
                        revision = watch.revision
                        dialog.load_snapshot(store.snapshot(include_catalog=True), watch.failed)
                    dialog.tick()
        finally:
            if not dialog.closed:
                dialog.close()
        destination = dialog.choice
        letter, term, control = dialog.letter, dialog.term, dialog.selected_control
        start, eid = dialog.restore_start, dialog.restore_eid
        loader.submit(None)
        del dialog
        if destination is None:
            return True
        if destination == "refresh":
            refresh = True
        elif destination == "playback-return":
            continue
        elif not open_directory(destination):
            return False


def main():
    addon = xbmcaddon.Addon("plugin.video.kitchenindex")
    path = Path(xbmcvfs.translatePath(addon.getAddonInfo("path")))
    try:
        profile = xbmcvfs.translatePath(addon.getAddonInfo("profile"))
        store = profile_index(profile)
        with IndexWatch(store, automatic_check(addon, store)) as watch:
            browse_index(addon, path, watch)
    except (OSError, ValueError, sqlite3.Error):
        xbmcgui.Dialog().notification(NAME, "This index view is unavailable.")


if __name__ == "__main__":
    main()
