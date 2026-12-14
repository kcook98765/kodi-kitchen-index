"""Kodi-facing routes. No network provider or Kodi library write routes."""
import json
import sqlite3
from pathlib import Path
import sys
from urllib.parse import parse_qs, urlencode

import xbmc
import xbmcaddon
import xbmcgui
import xbmcplugin
import xbmcvfs

from kitchen import Dictionary, LibraryError, batch_details, group_terms, identity, is_food, load_index, save_index, scan, write_local

from edits import edit_terms, fingerprint, overlay, read_edits
from personal import MAX_BYTES, PACK_FILENAME, PersonalLinks, read_links

NAME = "Kitchen Index"
BASE = "plugin://plugin.video.kitchenindex/"
DICT = Dictionary(Path(__file__).resolve().parent / "resources" / "terms.json")
EPISODE_PROPERTIES = ["tvshowid", "title", "showtitle", "plot", "season", "episode",
                      "file", "art", "playcount", "firstaired", "resume"]


def rpc(method, **params):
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


def url(view, **args):
    return BASE + "?" + urlencode(dict(view=view, **args))


def item(handle, label, route, folder=True):
    xbmcplugin.addDirectoryItem(handle, route, xbmcgui.ListItem(label=label, offscreen=True), isFolder=folder)


def displayed_index(profile, automatic, show_empty, personal=None):
    edits = read_edits(profile)
    result = overlay(automatic or {}, edits)
    if show_empty:
        result = {**dict.fromkeys(set(DICT.terms) | (personal.terms if personal else set()), ()), **result}
    return result, edits


def episode_rows(handle, ids, term, edits, personal):
    rows, candidates = [], []
    requests = [("VideoLibrary.GetEpisodeDetails", {"episodeid": eid, "properties": EPISODE_PROPERTIES + (["uniqueid"] if personal.signature else [])})
                for eid in ids]
    for eid, result in zip(ids, batch_details(xbmc.executeJSONRPC, requests)):
        row = (result or {}).get("episodedetails")
        if not isinstance(row, dict) or row.get("episodeid") != eid:
            continue
        if identity(row.get("tvshowid")):
            candidates.append(row)

    show_ids = sorted({row["tvshowid"] for row in candidates})
    requests = [("VideoLibrary.GetTVShowDetails", {"tvshowid": show, "properties": ["genre"] + (["uniqueid"] if personal.signature else [])})
                for show in show_ids]
    allowed = {}
    for show, result in zip(show_ids, batch_details(xbmc.executeJSONRPC, requests)):
        details = (result or {}).get("tvshowdetails")
        if isinstance(details, dict) and details.get("tvshowid") == show and is_food(details):
            allowed[show] = details
    for row in candidates:
        if row["tvshowid"] not in allowed:
            continue
        eid = row["episodeid"]
        current = edits.get(eid)
        if current is not None and fingerprint(row) != current.key:
            current = None
        matches = DICT.find(row.get("title"), row.get("plot"))
        if personal.signature:
            matches.update(personal.lookup(allowed[row["tvshowid"]], row))
        if term not in edit_terms(matches,current):
            continue
        title, path = row.get("title"), row.get("file")
        if not isinstance(title, str) or not isinstance(path, str) or not path:
            continue
        li = xbmcgui.ListItem(label=title, path=path, offscreen=True)
        li.setProperty("IsPlayable", "true")
        meta = {"title": title, "mediatype": "episode", "dbid": eid}
        for source, key in (("showtitle", "tvshowtitle"), ("plot", "plot"), ("firstaired", "aired"),
                            ("season", "season"), ("episode", "episode"), ("playcount", "playcount")):
            if type(row.get(source)) in (str, int):
                meta[key] = row[source]
        li.setInfo("video", meta)
        art = row.get("art")
        if isinstance(art, dict):
            li.setArt({key: value for key, value in art.items() if isinstance(value, str)})
        resume = row.get("resume")
        if isinstance(resume, dict):
            pos, total = resume.get("position"), resume.get("total")
            if type(pos) in (int, float) and type(total) in (int, float) and 0 < pos < total:
                li.setProperty("ResumeTime", str(pos))
                li.setProperty("TotalTime", str(total))
        rows.append((path, li, False))
    xbmcplugin.addDirectoryItems(handle, rows, len(rows))
    return len(rows)


def main(handle, query):
    args = parse_qs(query.lstrip("?"), max_num_fields=5)
    view = args.get("view", ["index"])[0]
    value = args.get("value", [""])[0]
    addon = xbmcaddon.Addon()
    profile = xbmcvfs.translatePath(addon.getAddonInfo("profile"))
    path = Path(profile) / "index.json"
    personal = read_links(profile)
    automatic = load_index(path, DICT, personal)
    show_empty = addon.getSettingBool("show_terms_without_matches")
    if view == "toggle":
        show_empty = not show_empty
        addon.setSettingBool("show_terms_without_matches", show_empty)
        view = "index"
    xbmcplugin.setPluginCategory(handle, NAME)
    if view == "personal":
        try:
            chosen = xbmcgui.Dialog().browseSingle(1, "Choose your personal episode links", "files", ".json")
            if chosen:
                with xbmcvfs.File(chosen) as source:
                    data = bytes(source.readBytes(MAX_BYTES + 1))
                candidate = PersonalLinks(data)
                result = scan(rpc, DICT, xbmc.Monitor().abortRequested, candidate)
                if not candidate.hits:
                    xbmcgui.Dialog().notification(NAME, "No episode IDs matched. Existing index kept.")
                else:
                    write_local(Path(profile) / PACK_FILENAME, data, MAX_BYTES)
                    save_index(path, DICT, result, candidate)
                    personal, automatic = candidate, result
                    xbmcgui.Dialog().notification(NAME, f"{len(candidate.hits)} personal episode links matched.")
        except (ValueError, OSError, TypeError, RuntimeError):
            xbmcgui.Dialog().notification(NAME, "Could not import personal episode links.")
        view = "index"
    if view == "scan":
        monitor = xbmc.Monitor()
        try:
            result = scan(rpc, DICT, monitor.abortRequested, personal if personal.signature else None)
            save_index(path, DICT, result, personal)
            automatic = result
        except (LibraryError, OSError, TypeError):
            xbmcgui.Dialog().notification(NAME, "Scan did not finish. Existing index kept.")
        view = "index"
    index, edits = displayed_index(profile, automatic, show_empty, personal)
    jump = view == "alphabet" and bool(index)
    if jump:
        view = "index"
    if view == "index":
        if index:
            item(handle, "Jump to letter", url("alphabet"))
        item(handle, "Hide terms without matches" if show_empty else "Show terms without matches", url("toggle"))
        for letter, terms in group_terms(index, show_empty).items():
            label = f"{letter}  ·  {len(terms)} " + ("term" if len(terms)==1 else "terms")
            item(handle, label, url("letter", value=letter))
        item(handle, "Refresh Food index" if automatic is not None else "Scan Food episodes", url("scan"))
        item(handle, "Import personal episode links", url("personal"))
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
        xbmcplugin.setPluginCategory(handle, value)
        if not ids:
            xbmcgui.Dialog().notification(NAME, "No matching episodes.")
        elif not episode_rows(handle, ids[start:start + 80], value, edits, personal):
            xbmcgui.Dialog().notification(NAME, "No current matches on this page. Try refreshing the index.")
        if start + 80 < len(ids):
            item(handle, "More episodes", url("term", value=value, page=int(page) + 1))
    else:
        raise LibraryError("Unavailable index destination")
    xbmcplugin.endOfDirectory(handle, cacheToDisc=False)
    if jump:
        entry = Path(__file__).resolve().parent / "alphabet.py"
        xbmc.executebuiltin(f'RunScript("{entry}")')


if __name__ == "__main__":
    handle = int(sys.argv[1])
    try:
        main(handle, sys.argv[2] if len(sys.argv) > 2 else "")
    except (LibraryError, OSError, ValueError, sqlite3.Error):
        xbmcgui.Dialog().notification(NAME, "This index view is unavailable.")
        xbmcplugin.endOfDirectory(handle, succeeded=False, cacheToDisc=False)
