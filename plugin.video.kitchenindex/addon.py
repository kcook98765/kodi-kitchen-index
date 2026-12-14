"""Kodi-facing routes. No network provider or Kodi library write routes."""
import json
from pathlib import Path
import sys
from urllib.parse import parse_qs, urlencode

import xbmc
import xbmcaddon
import xbmcgui
import xbmcplugin
import xbmcvfs

from kitchen import Dictionary, LibraryError, group_terms, identity, is_food, load_index, save_index, scan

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
    xbmcplugin.addDirectoryItem(handle, route, xbmcgui.ListItem(label=label), isFolder=folder)


def episode_rows(handle, ids, term):
    rows, checked_shows = [], {}
    for eid in ids:
        try:
            row = rpc("VideoLibrary.GetEpisodeDetails", episodeid=eid,
                      properties=EPISODE_PROPERTIES).get("episodedetails", {})
            show = row.get("tvshowid")
            if row.get("episodeid") != eid or not identity(show) or term not in DICT.find(row.get("title"), row.get("plot")):
                continue
            if show not in checked_shows:
                details = rpc("VideoLibrary.GetTVShowDetails", tvshowid=show, properties=["genre"])
                checked_shows[show] = is_food(details.get("tvshowdetails", {}))
            if not checked_shows[show]:
                continue
        except (LibraryError, AttributeError):
            continue
        title, path = row.get("title"), row.get("file")
        if not isinstance(title, str) or not isinstance(path, str) or not path:
            continue
        li = xbmcgui.ListItem(label=title, path=path)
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
    profile = xbmcvfs.translatePath(xbmcaddon.Addon().getAddonInfo("profile"))
    path = Path(profile) / "index.json"
    index = load_index(path, DICT)
    xbmcplugin.setPluginCategory(handle, NAME)
    if view == "scan":
        monitor = xbmc.Monitor()
        try:
            result = scan(rpc, DICT, monitor.abortRequested)
            save_index(path, DICT, result)
            index = result
        except (LibraryError, OSError, TypeError):
            xbmcgui.Dialog().notification(NAME, "Scan did not finish. Existing index kept.")
        view = "index"
    jump = view == "alphabet" and bool(index)
    if jump:
        view = "index"
    if view == "index":
        if index:
            item(handle, "Jump to letter", url("alphabet"))
        for letter, terms in group_terms(index or {}).items():
            item(handle, f"{letter}  ·  {len(terms)} terms", url("letter", value=letter))
        item(handle, "Refresh Food index" if index is not None else "Scan Food episodes", url("scan"))
        if index == {}:
            xbmcgui.Dialog().notification(NAME, "No matches in your Food shows.")
    elif view == "letter":
        terms = group_terms(index or {}).get(value, [])
        for term in terms:
            item(handle, f"{term}  ·  {len(index[term])}", url("term", value=term, page=0))
    elif view == "term" and index is not None and value in index:
        page = args.get("page", ["0"])[0]
        if not page.isascii() or not page.isdecimal() or len(page) > 4:
            raise LibraryError("Invalid page")
        start = int(page) * 80
        ids = index[value]
        xbmcplugin.setContent(handle, "episodes")
        xbmcplugin.setPluginCategory(handle, value)
        if not episode_rows(handle, ids[start:start + 80], value):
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
    except (LibraryError, OSError, ValueError):
        xbmcgui.Dialog().notification(NAME, "This index view is unavailable.")
        xbmcplugin.endOfDirectory(handle, succeeded=False, cacheToDisc=False)
