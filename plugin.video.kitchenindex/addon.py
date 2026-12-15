"""Kodi-facing routes with read-only library access."""
import json
import re
import sqlite3
from pathlib import Path
import sys
from urllib.parse import parse_qs
from uuid import uuid4

import xbmc
import xbmcaddon
import xbmcgui
import xbmcplugin
import xbmcvfs

from kitchen import (Dictionary, LibraryError, MAX_EPISODES, MAX_SHOWS, batch_details,
                     group_terms, identity, is_food, page_rows, scan)

from edits import edit_terms, fingerprint, overlay, read_edits
from foodpacks import pack_menu
from profile_index import IMPORT_LIMITS, ProfileIndex
from seeds import FoodSeed, export_identity, seed_bytes, write_export
from explore import FILTERS, SCOPES, SHELVES, discover, parse_episode_number, status
from navigation import (HOME_DIRECTORY, HOME_ENTRY, HOME_OPEN, VIDEOS, from_video_addons, location,
                        returning_home_entry, route as url)

NAME = "Kitchen Index"
LIBRARY_READS = {"VideoLibrary.GetTVShows", "VideoLibrary.GetEpisodes",
                 "VideoLibrary.GetTVShowDetails", "VideoLibrary.GetEpisodeDetails"}
DICT_PATH = Path(__file__).resolve().parent / "resources" / "terms.json"
DICT = Dictionary(DICT_PATH)
EPISODE_PROPERTIES = ["tvshowid", "title", "showtitle", "plot", "season", "episode",
                      "file", "art", "playcount", "firstaired", "resume"]


def episode_art(values):
    """Keep Kodi's artwork keys and fill common skin slots from parent art."""
    if not isinstance(values, dict):
        return {}
    art = {key: value for key, value in values.items()
           if isinstance(key, str) and key and isinstance(value, str) and value}
    for kind in ("poster", "fanart", "landscape", "banner", "clearlogo"):
        for key in (kind, f"season.{kind}", f"tvshow.{kind}"):
            if key in art:
                art[kind] = art[key]
                break
    return art


def rpc(method, **params):
    if method not in LIBRARY_READS:
        raise LibraryError("Unsupported library operation")
    try:
        response = json.loads(xbmc.executeJSONRPC(json.dumps(
            {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        )))
        result = response.get("result")
        if response.get("error") or not isinstance(result, dict):
            raise LibraryError("Kodi did not return library data")
        return result
    except (ValueError, TypeError, AttributeError) as exc:
        raise LibraryError("Kodi library response unavailable") from exc


def profile_index(profile):
    return ProfileIndex(profile, DICT_PATH, rpc, DICT)


def refresh_index(store, interactive=True, mode="force"):
    monitor = xbmc.Monitor()
    progress = xbmcgui.DialogProgress() if interactive else None
    try:
        if progress is not None:
            progress.create(NAME, "Scanning Food episodes…")
        return store.refresh(lambda: monitor.abortRequested() or (progress is not None and progress.iscanceled()),
                             mode=mode)
    except (ValueError, OSError, sqlite3.Error):
        xbmcgui.Dialog().notification(NAME, "Scan did not finish. Existing index kept.")
        return None
    finally:
        if progress is not None:
            progress.close()


def item(handle, label, route, folder=True):
    xbmcplugin.addDirectoryItem(handle, route, xbmcgui.ListItem(label=label, offscreen=True), isFolder=folder)


def enter_dictionary_term(profile):
    dialog = xbmcgui.Dialog()
    values = []
    for heading in ("New index term", "Optional synonyms (separate with commas)"):
        keyboard = xbmc.Keyboard("", heading)
        keyboard.doModal()
        if not keyboard.isConfirmed():
            return
        values.append(keyboard.getText())
        if len(values) == 1 and not values[0]:
            return
    store = profile_index(profile)
    monitor = xbmc.Monitor()
    progress = xbmcgui.DialogProgress()
    try:
        progress.create(NAME, "Applying your dictionary term…")
        try:
            term = store.add_term(*values, lambda: monitor.abortRequested() or progress.iscanceled())
        finally:
            progress.close()
    except ValueError as exc:
        dialog.ok("Add index term", str(exc))
    except (OSError, sqlite3.Error):
        dialog.ok("Add index term", "Could not save your local dictionary.")
    else:
        dialog.notification(NAME, f"Added {term}.")


def current_edits(profile):
    """Discard edits whose Kodi ID now belongs to a different episode."""
    edits = read_edits(profile)
    by_show = {}
    ids = list(edits)
    for offset in range(0, len(ids), 80):
        page = ids[offset:offset + 80]
        calls = [("VideoLibrary.GetEpisodeDetails",
                  {"episodeid": eid, "properties": ["tvshowid", "file", "season", "episode"]})
                 for eid in page]
        for eid, result in zip(page, batch_details(xbmc.executeJSONRPC, calls)):
            row = (result or {}).get("episodedetails")
            if isinstance(row, dict) and row.get("episodeid") == eid and fingerprint(row) == edits[eid].key:
                by_show.setdefault(row["tvshowid"], {})[eid] = edits[eid]
    valid = {}
    shows = list(by_show)
    for offset in range(0, len(shows), 80):
        page = shows[offset:offset + 80]
        calls = [("VideoLibrary.GetTVShowDetails", {"tvshowid": sid, "properties": ["genre"]}) for sid in page]
        for sid, result in zip(page, batch_details(xbmc.executeJSONRPC, calls)):
            show = (result or {}).get("tvshowdetails") or {}
            if show.get("tvshowid") == sid and is_food(show):
                valid.update(by_show[sid])
    return valid


def displayed_index(profile, automatic, show_empty, packs=None, dictionary=DICT):
    edits = current_edits(profile)
    result = overlay(automatic or {}, edits)
    if show_empty:
        result = {**dict.fromkeys(set(dictionary.terms) | (packs.terms if packs else set()), ()), **result}
    return result, edits


def episode_details(ids, external_ids=False):
    properties = EPISODE_PROPERTIES + (["uniqueid"] if external_ids else [])
    requests = [("VideoLibrary.GetEpisodeDetails", {"episodeid": eid, "properties": properties})
                for eid in ids]
    for eid, result in zip(ids, batch_details(xbmc.executeJSONRPC, requests)):
        row = (result or {}).get("episodedetails")
        if isinstance(row, dict) and row.get("episodeid") == eid and identity(row.get("tvshowid")):
            yield row


def episode_item(row, allow_unplayable=False):
    title, path = row.get("title"), row.get("file")
    playable = isinstance(path, str) and bool(path)
    if not allow_unplayable and (not isinstance(title, str) or not playable):
        return None
    title = title if isinstance(title, str) and title.strip() else "Untitled episode"
    li = xbmcgui.ListItem(label=title, path=path if playable else "", offscreen=True)
    li.setProperty("IsPlayable", "true" if playable else "false")
    meta = {"title": title, "mediatype": "episode", "dbid": row["episodeid"]}
    for source, key in (("showtitle", "tvshowtitle"), ("plot", "plot"), ("firstaired", "aired"),
                        ("season", "season"), ("episode", "episode"), ("playcount", "playcount")):
        if type(row.get(source)) in (str, int):
            meta[key] = row[source]
    li.setInfo("video", meta)
    art = episode_art(row.get("art"))
    if art:
        li.setArt(art)
    resume = row.get("resume")
    if isinstance(resume, dict):
        pos, total = resume.get("position"), resume.get("total")
        if type(pos) in (int, float) and type(total) in (int, float) and 0 < pos < total:
            li.setProperty("ResumeTime", str(pos))
            li.setProperty("TotalTime", str(total))
    return li


def automatic_matches(dictionary, packs, automatic, show, row):
    matches = dictionary.find(row.get("title"), row.get("plot"))
    eid = row["episodeid"]
    matches.update(term for term in packs.lookup(show, row) if eid in (automatic or {}).get(term, ()))
    return matches


def matched_details(ids, term, edits, packs, dictionary=DICT, automatic=None, cancelled=lambda: False):
    if cancelled():
        return
    candidates = list(episode_details(ids, bool(packs.signature)))
    if cancelled():
        return
    show_ids = sorted({row["tvshowid"] for row in candidates})
    requests = [("VideoLibrary.GetTVShowDetails", {"tvshowid": show, "properties": ["genre"] + (["uniqueid"] if packs.signature else [])})
                for show in show_ids]
    allowed = {}
    for show, result in zip(show_ids, batch_details(xbmc.executeJSONRPC, requests)):
        details = (result or {}).get("tvshowdetails")
        if isinstance(details, dict) and details.get("tvshowid") == show and is_food(details):
            allowed[show] = details
    for row in candidates:
        if cancelled():
            return
        if row["tvshowid"] not in allowed:
            continue
        eid = row["episodeid"]
        current = edits.get(eid)
        if current is not None and fingerprint(row) != current.key:
            current = None
        if term is not None:
            matches = automatic_matches(dictionary, packs, automatic, allowed[row["tvshowid"]], row)
            if term not in edit_terms(matches,current):
                continue
        yield row


def episode_rows(handle, ids, term, edits, packs, dictionary=DICT, automatic=None):
    rows = []
    for row in matched_details(ids, term, edits, packs, dictionary, automatic):
        li = episode_item(row)
        if li is not None:
            rows.append((row["file"], li, False))
    xbmcplugin.addDirectoryItems(handle, rows, len(rows))
    return len(rows)


def wait_for_video(monitor, starting=False):
    player = xbmc.Player()
    if starting:
        for _ in range(60):
            if player.isPlayingVideo():
                break
            if monitor.waitForAbort(.15):
                return
    while player.isPlayingVideo() and not monitor.waitForAbort(.15):
        pass


def play_episode(row, monitor, resume=None):
    # Opening by library ID gives Kodi the normal episode identity.
    request = {"jsonrpc": "2.0", "id": 1, "method": "Player.Open",
               "params": {"item": {"episodeid": row["episodeid"]},
                          "options": {"resume": status(row) == "resume" if resume is None else resume}}}
    response = json.loads(xbmc.executeJSONRPC(json.dumps(request)))
    if response.get("result") != "OK":
        xbmcgui.Dialog().notification(NAME, "Could not open this episode.")
        return
    wait_for_video(monitor, starting=True)


def import_pack(store, kind):
    dialog = xbmcgui.Dialog()
    label = {"seed": "Food seed", "personal": "personal episode links", "vocabulary": "shareable vocabulary pack"}[kind]
    chosen = dialog.browseSingle(1, f"Choose your {label}", "files", ".json")
    if not chosen:
        return None
    try:
        with xbmcvfs.File(chosen) as source:
            data = bytes(source.readBytes(IMPORT_LIMITS[kind] + 1))
        progress = xbmcgui.DialogProgress()
        monitor = xbmc.Monitor()
        progress.create(NAME, f"Applying {label}…")
        try:
            result = store.import_bytes(kind, data, lambda: monitor.abortRequested() or progress.iscanceled())
        finally:
            progress.close()
    except ValueError as exc:
        dialog.notification(NAME, str(exc))
    except (OSError, sqlite3.Error, RuntimeError, TypeError):
        dialog.notification(NAME, f"Could not import {label}. Existing pack kept.")
    else:
        dialog.notification(NAME, f"Updated {label}." if result is not None else f"Already imported · {label}.")
        return result
    return None


def export_seed(store, dictionary, packs, automatic):
    dialog = xbmcgui.Dialog()
    shows = sorted((row for row in page_rows(rpc, "VideoLibrary.GetTVShows", "tvshows", MAX_SHOWS,
                                            properties=["title", "genre", "uniqueid"])
                    if is_food(row)), key=lambda row: row.get("title", "").casefold())
    if not shows:
        dialog.notification(NAME, "There are no Food shows to export.")
        return
    chosen = dialog.select("Choose a Food show for this seed", [show["title"] for show in shows])
    if chosen < 0:
        return
    show = shows[chosen]
    rows = sorted(page_rows(rpc, "VideoLibrary.GetEpisodes", "episodes", MAX_EPISODES,
                            tvshowid=show["tvshowid"], properties=["title", "season", "episode"]),
                  key=lambda row: (row["season"], row["episode"], row["episodeid"]))
    captions = [f"S{row['season']:02}E{row['episode']:02} · {row['title']}" for row in rows]
    selected = dialog.multiselect("Choose episodes to share", captions) if rows else None
    if not selected:
        return
    if len(selected) > 80:
        dialog.notification(NAME, "Choose up to 80 episodes per export.")
        return
    ids = [rows[i]["episodeid"] for i in selected]
    edits = read_edits(store.path)
    if automatic is None:
        refreshed = refresh_index(store, mode="missing")
        if refreshed is None:
            return
        dictionary, packs, automatic = refreshed
    records, exported_ids = [], []
    skipped = 0
    for row in episode_details(ids, external_ids=True):
        if row["tvshowid"] != show["tvshowid"]:
            continue
        ident = export_identity(show, row)
        if not ident:
            skipped += 1
            continue
        edit = edits.get(row["episodeid"])
        if edit is not None and edit.key != fingerprint(row):
            edit = None
        tags = sorted(edit_terms(automatic_matches(dictionary, packs, automatic, show, row), edit), key=str.casefold)
        if tags:
            shared = dialog.multiselect(f"Share tags for {row['title']}", tags)
            if shared:
                records.append(dict(ident, terms=[tags[i] for i in shared]))
                exported_ids.append(row["episodeid"])
    if skipped:
        dialog.ok(NAME, f"Skipped {skipped} episode(s) without a portable public ID.")
    if not records:
        dialog.notification(NAME, "No tags selected for export.")
        return
    payload = seed_bytes(records)
    candidate = FoodSeed(payload)
    scan(rpc, dictionary, xbmc.Monitor().abortRequested, candidate)
    if candidate.matched_episodes != dict(enumerate(exported_ids)):
        raise LibraryError("Duplicate or changed episode identities")
    destination = dialog.browseSingle(3, "Choose a local folder for the Food seed", "files")
    if not destination:
        return
    directory = Path(xbmcvfs.translatePath(destination))
    if not directory.is_absolute() or not directory.is_dir():
        raise LibraryError("Choose a local destination")
    name = dialog.input("Seed filename (without .json)").strip()
    if not name:
        return
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", name):
        raise LibraryError("Invalid export filename")
    write_export(directory / (name + ".json"), payload)
    dialog.notification(NAME, f"Exported {len(records)} episode(s) to {name}.json.")


def export_seed_with_feedback(store, dictionary, packs, automatic):
    try:
        export_seed(store, dictionary, packs, automatic)
    except FileExistsError:
        xbmcgui.Dialog().notification(NAME, "That filename already exists. Choose a new name.")
    except (ValueError, OSError, TypeError, RuntimeError, sqlite3.Error) as exc:
        xbmc.log(f"{NAME} seed export: {type(exc).__name__}", xbmc.LOGWARNING)
        xbmcgui.Dialog().notification(NAME, "Could not export the Food seed. Check the IDs and destination.")


def main(handle, query, hosted_transport=None):
    args = parse_qs(query.lstrip("?"), max_num_fields=8)
    view = args.get("view", ["index"])[0]
    value = args.get("value", [""])[0]
    open_home = view == "home" or (not args and xbmc.getCondVisibility("Window.IsActive(videos)")
                                   and not xbmcgui.Window(VIDEOS).getProperty(HOME_OPEN))
    entry = None
    if not query.lstrip("?"):
        if open_home and from_video_addons():
            entry = uuid4().hex
        elif not open_home:
            entry = returning_home_entry()
    addon = xbmcaddon.Addon()
    profile = xbmcvfs.translatePath(addon.getAddonInfo("profile"))
    store = profile_index(profile)
    dictionary, packs, automatic = store.snapshot()
    show_empty = addon.getSettingBool("show_terms_without_matches")
    jump = view == "alphabet"
    replace_listing = False
    if view == "toggle":
        show_empty = not show_empty
        addon.setSettingBool("show_terms_without_matches", show_empty)
        view = "index"
    xbmcplugin.setPluginCategory(handle, NAME)
    if view in IMPORT_LIMITS:
        imported = import_pack(store, view)
        if imported is not None:
            dictionary, packs, automatic = imported
        view = "index"
    elif view == "hosted-packs":
        current = location() if xbmcgui.getCurrentWindowId() == VIDEOS else None
        pack_menu(addon, store, hosted_transport)
        # The legacy folder URL still opens the modal and returns a directory.
        # When used inside the pack listing, reuse that single history level.
        replace_listing = (current is not None and current[:3] == HOME_DIRECTORY[:3]
                           and current[3] in ({"view": ["packs"]}, {"view": ["hosted-packs"]})
                           and xbmcgui.getCurrentWindowId() == VIDEOS and current == location())
        dictionary, packs, automatic = store.snapshot()
        view = "packs"
    elif view == "export":
        export_seed_with_feedback(store, dictionary, packs, automatic)
        view = "index"
    elif view == "scan":
        refreshed = refresh_index(store, interactive=False)
        if refreshed is not None:
            dictionary, packs, automatic = refreshed
        view = "index"
    elif automatic is None and not (open_home or jump) and (
            view in ("index", "letter", "term", "packs") or
            view == "search" and args.get("scope", ["all"])[0] in ("all", "index")):
        refreshed = refresh_index(store, interactive=False, mode="missing")
        if refreshed is not None:
            dictionary, packs, automatic = refreshed
    index, edits = {}, {}
    if view != "shelf" and (view != "search" or args.get("scope", ["all"])[0] in ("all", "index")):
        index, edits = displayed_index(profile, automatic, show_empty, packs, dictionary)
    if open_home or jump:
        view = "index"
    if view in ("index", "packs"):
        item(handle, "Kitchen home", url("home"))
        item(handle, "Browse custom index", url("alphabet"))
        item(handle, "Hide terms without matches" if show_empty else "Show terms without matches", url("toggle"))
        for letter, terms in group_terms(index, show_empty).items():
            label = f"{letter}  ·  {len(terms)} " + ("term" if len(terms)==1 else "terms")
            item(handle, label, url("letter", value=letter))
        item(handle, "Refresh Food index", url("scan"))
        item(handle, "Import shareable vocabulary", url("vocabulary"))
        item(handle, "Import personal episode links", url("personal"))
        item(handle, "Import Food seed", url("seed"))
        item(handle, "Export Food seed", url("export"))
        if view == "packs":
            item(handle, "Food pack downloads and updates", url("hosted-packs"))
        if automatic == {} and not index:
            xbmcgui.Dialog().notification(NAME, "No matches in your Food shows.")
    elif view == "letter":
        terms = group_terms(index, show_empty).get(value, [])
        for term in terms:
            item(handle, f"{term}  ·  {len(index[term])}", url("term", value=term, page=0))
    elif view == "term" and value in index:
        page = args.get("page", ["0"])[0]
        if not page.isascii() or not page.isdecimal() or len(page) > 4:
            raise LibraryError("Invalid page")
        start = int(page) * 80
        ids = index[value]
        xbmcplugin.setContent(handle, "episodes")
        xbmcplugin.addSortMethod(handle, xbmcplugin.SORT_METHOD_UNSORTED)
        xbmcplugin.setPluginCategory(handle, value)
        if not ids:
            xbmcgui.Dialog().notification(NAME, "No matching episodes.")
        elif not episode_rows(handle, ids[start:start + 80], value, edits, packs, dictionary, automatic):
            xbmcgui.Dialog().notification(NAME, "No current matches on this page. Try refreshing the index.")
        if start + 80 < len(ids):
            item(handle, "More episodes", url("term", value=value, page=int(page) + 1))
    elif view in ("search", "shelf"):
        page = args.get("page", ["0"])[0]
        if not page.isascii() or not page.isdecimal() or len(page) > 2:
            raise LibraryError("Invalid discovery page")
        mode = "search" if view == "search" else value
        scope = args.get("scope", ["all"])[0]
        watch = args.get("watch", ["all"])[0]
        period = args.get("period", ["any"])[0]
        sort = args.get("sort", ["relevance"])[0]
        number = args.get("number", [""])[0]
        season, episode = parse_episode_number(number)
        if (view == "search" and len(value) > 120
                or (view == "shelf" and mode not in SHELVES) or scope not in SCOPES or watch not in FILTERS):
            raise LibraryError("Invalid Food search")
        xbmcplugin.setContent(handle, "episodes")
        xbmcplugin.setPluginCategory(handle, ("Food search: " + value if value else "Food search") if view == "search" else SHELVES[mode])
        xbmcplugin.addSortMethod(handle, xbmcplugin.SORT_METHOD_UNSORTED)
        ids, _ = discover(rpc, mode, value if view == "search" else "", scope, watch, index,
                          dictionary.canonical(value), xbmc.Monitor().abortRequested, sort=sort, period=period, season=season, episode=episode)
        start = int(page) * 50
        count = episode_rows(handle, ids[start:start+50], None, edits, packs, dictionary)
        if not count:
            xbmcgui.Dialog().notification(NAME, "No matching Food episodes.")
        if start+50 < len(ids):
            item(handle, "More episodes", url(view, value=value, scope=scope, watch=watch, period=period, sort=sort, number=number, page=int(page)+1))
    else:
        raise LibraryError("Unavailable index destination")
    if entry:
        xbmcplugin.setProperty(handle, HOME_ENTRY, entry)
    xbmcplugin.endOfDirectory(handle, updateListing=replace_listing, cacheToDisc=False)
    if open_home or jump:
        script = Path(__file__).resolve().parent / ("home.py" if open_home else "alphabet.py")
        argument = f",{entry}" if entry else ""
        xbmc.executebuiltin(f'RunScript("{script}"{argument})')


if __name__ == "__main__":
    handle = int(sys.argv[1])
    try:
        main(handle, sys.argv[2] if len(sys.argv) > 2 else "")
    except (LibraryError, OSError, ValueError, sqlite3.Error):
        xbmcgui.Dialog().notification(NAME, "This index view is unavailable.")
        xbmcplugin.endOfDirectory(handle, succeeded=False, cacheToDisc=False)
