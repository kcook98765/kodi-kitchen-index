"""Bounded episode windows for the custom Index."""
from collections import Counter
from dataclasses import dataclass
import json
import re
from threading import Condition, Thread
from time import monotonic
from textwrap import shorten

import xbmc
import xbmcgui

from addon import NAME, episode_item, matched_details, play_episode, wait_for_video
from explore import status
from kitchen import LibraryError, word_spans, words

PAGE_SIZE = 40
PAGE_STEP = 32
PANE = 120
INFO = 11
RIGHT = 2
PLOT_EXPANSION = re.compile(r"\$(?=(?:LBRACKET|RBRACKET|COMMA|[A-Z]+\[))")


def display_text(value):
    """Keep library text literal in Kodi's markup-aware controls."""
    return value.replace("[", "［").replace("]", "］") if isinstance(value, str) else ""


def plot_text(value, term, variants=()):
    plot = display_text(value)
    if not plot.strip():
        return "No plot available."
    phrases = {tokens for phrase in (term, *variants) if (tokens := words(phrase))}
    spans = list(word_spans(plot)) if phrases else []
    tokens = tuple(token for token, _, _ in spans)
    lengths = sorted({len(phrase) for phrase in phrases}, reverse=True)
    highlights = []
    for pos, (_, start, _) in enumerate(spans):
        for size in lengths:
            if pos + size <= len(spans) and tokens[pos:pos + size] in phrases:
                end = spans[pos + size - 1][2]
                if highlights and start < highlights[-1][1]:
                    start, previous_end = highlights.pop()
                    end = max(end, previous_end)
                highlights.append((start, end))
                break
    parts, previous_end = [], 0
    for start, end in highlights:
        parts.extend((plot[previous_end:start], "[COLOR FFFFDC82]", plot[start:end], "[/COLOR]"))
        previous_end = end
    parts.append(plot[previous_end:])
    # Kodi expands dollar keywords before rendering color, including when a
    # generated tag lands next to library text. Break only those expansions.
    return PLOT_EXPANSION.sub("$\u200b", "".join(parts))


def episode_code(row):
    def number(value):
        return f"{value:02}" if type(value) is int and value >= 0 else "—"

    return f"S{number(row.get('season'))}E{number(row.get('episode'))}"


def catalog_positions(catalog):
    """Map identity to a stable episode position and a readable series label."""
    names = Counter(name.casefold() for name, _, _ in catalog)
    occurrences = Counter()
    order, labels, identities = {}, {}, {}
    for name, showid, ids in catalog:
        key = name.casefold()
        occurrences[key] += 1
        label = " ".join(display_text(name).split()) or "Unknown series"
        if names[key] > 1:
            label = f"{label} · {occurrences[key]}"
        labels[showid] = label
        for eid in ids:
            order[eid] = len(order)
            identities[eid] = showid
    return order, labels, identities


@dataclass(frozen=True)
class Page:
    start: int
    total: int
    rows: list
    labels: dict
    failed: bool = False


class EpisodeLoader:
    """Only the latest highlighted term or page can publish a result."""

    def __init__(self, monitor, read=matched_details):
        self.monitor = monitor
        self.read = read
        self.condition = Condition()
        self.closed = False
        self.ticket = 0
        self.request = None
        self.result = None

    def __enter__(self):
        self.worker = Thread(target=self.run, name="Kitchen Index episode pane")
        self.worker.start()
        return self

    def __exit__(self, *args):
        with self.condition:
            self.closed = True
            self.condition.notify()
        self.worker.join()

    def submit(self, request):
        with self.condition:
            self.ticket += 1
            self.request = request
            self.result = None
            self.condition.notify()

    def run(self):
        last_catalog, last_ids = None, None
        ordered, order, labels, identities = (), {}, {}, {}
        while True:
            with self.condition:
                while self.request is None and not self.closed:
                    self.condition.wait()
                if self.closed:
                    return
                ticket, request = self.ticket, self.request
                # Debounce D-pad bursts before touching the library.
                due = monotonic() + .12
                while ticket == self.ticket and not self.closed and monotonic() < due:
                    self.condition.wait(max(0, due - monotonic()))
                if self.closed:
                    return
                if ticket != self.ticket:
                    continue
                self.request = None

            def cancelled():
                return self.closed or self.ticket != ticket or self.monitor.abortRequested()

            catalog, ids, term, start, edits, packs, dictionary, automatic = request
            if catalog is not last_catalog:
                order, labels, identities = catalog_positions(catalog)
                last_catalog, last_ids = catalog, None
            if ids is not last_ids:
                # Old caches missing the catalog are rebuilt by the normal
                # watcher. Unknown IDs are never displayed out of order.
                ordered = sorted((eid for eid in ids if eid in order), key=order.__getitem__)
                last_ids = ids
            start = min(start, max(0, (len(ordered) - 1) // PAGE_STEP) * PAGE_STEP)
            try:
                rows = []
                if not cancelled():
                    rows = [row for row in self.read(ordered[start:start + PAGE_SIZE], term, edits, packs,
                                                     dictionary, automatic, cancelled)
                            if identities.get(row["episodeid"]) == row["tvshowid"]]
                page = Page(start, len(ordered), rows, labels)
            except (LibraryError, OSError, RuntimeError):
                page = Page(start, len(ordered), [], labels, failed=True)
            with self.condition:
                if not cancelled():
                    self.result = page


def episode_list_item(row, series, group_start):
    item = episode_item(row, allow_unplayable=True)
    code = episode_code(row)
    title = " ".join(display_text(item.getLabel()).split())
    item.setLabel(f"{series} · {code} · {title}")
    item.setProperty("PaneSeries", series)
    item.setProperty("PaneCode", code)
    item.setProperty("PaneTitle", title)
    plot = display_text(row.get("plot"))
    item.setProperty("PanePreview", shorten(plot, width=110, placeholder="…") if plot.strip() else "No plot available")
    if group_start:
        item.setProperty("PaneGroupStart", "1")
    return item


def select_action():
    request = {"jsonrpc": "2.0", "id": 1, "method": "Settings.GetSettingValue",
               "params": {"setting": "myvideos.selectaction"}}
    try:
        result = json.loads(xbmc.executeJSONRPC(json.dumps(request))).get("result", {})
        value = result.get("value")
        return value if type(value) is int else None
    except (ValueError, AttributeError, TypeError, RuntimeError):
        return None


def open_episode(row, info, monitor, suspend_for_playback):
    dialog = xbmcgui.Dialog()
    playable = isinstance(row.get("file"), str) and bool(row["file"])
    action = 3 if info else select_action()
    if action not in (1, 2, 3):
        choices = ["Episode information", "Play"] if playable else ["Episode information"]
        answer = dialog.contextmenu(choices)
        if answer < 0:
            return
        action = 3 if answer == 0 else 1
    if action == 3:
        show_info = getattr(dialog, "info", None)
        try:
            shown = show_info is not None and show_info(episode_item(row, allow_unplayable=True))
        except (RuntimeError, ValueError):
            shown = False
        if shown and xbmc.Player().isPlayingVideo():
            suspend_for_playback()
            wait_for_video(monitor)
        elif not shown:
            dialog.notification(NAME, "Kodi could not open episode information.")
    elif playable:
        resume = status(row) == "resume"
        if resume and action == 1:
            answer = dialog.contextmenu(["Resume", "Play from beginning"])
            if answer < 0:
                return
            resume = answer == 0
        suspend_for_playback()
        play_episode(row, monitor, resume)
    else:
        dialog.notification(NAME, "This episode has no playable file.")
