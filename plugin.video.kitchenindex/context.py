"""Food show context menu: choose an episode and edit its Kitchen Index matches."""
import sqlite3
import sys

import xbmcaddon
import xbmcgui
import xbmcvfs

from addon import DICT, NAME, rpc
from edits import choose_term, clean_term, edit_terms, fingerprint, read_edits, write_edit
from kitchen import LibraryError, identity, is_food, page_rows

DETAILS = ["title", "plot", "file", "season", "episode", "tvshowid"]


def food_show(show_id):
    result = rpc("VideoLibrary.GetTVShowDetails", tvshowid=show_id, properties=["title","genre"])
    details = result.get("tvshowdetails")
    return details if isinstance(details,dict) and details.get("tvshowid")==show_id and is_food(details) else None


def pick_episode(dialog, show):
    rows = list(page_rows(rpc,"VideoLibrary.GetEpisodes","episodes",6000,tvshowid=show["tvshowid"],
                          properties=["title","season","episode"]))
    rows = [row for row in rows if identity(row.get("episodeid"))]
    rows.sort(key=lambda row:(row.get("season", -1),row.get("episode",-1),row["episodeid"]))
    if not rows:
        dialog.notification(NAME,"This Food show has no indexed episodes.")
        return None
    labels = [f"S{row.get('season',0):02}E{row.get('episode',0):02}  ·  {row.get('title','Episode')}"
              for row in rows]
    i=dialog.select(show.get("title") or "Choose an episode", labels)
    return rows[i]["episodeid"] if 0<=i<len(rows) else None


def manage(dialog, profile, show_id, eid):
    row=rpc("VideoLibrary.GetEpisodeDetails",episodeid=eid,properties=DETAILS).get("episodedetails",{})
    key=fingerprint(row)
    if row.get("episodeid")!=eid or row.get("tvshowid")!=show_id or key is None:
        dialog.notification(NAME,"This episode is no longer available.")
        return
    actions = ("Add a match", "Remove a match", "Replace all with one match",
               "Clear all matches", "Restore automatic matches")
    while True:
        edits=read_edits(profile)
        previous=edits.get(eid)
        if previous is not None and previous.key!=key:
            previous=None
        auto=DICT.find(row.get("title"),row.get("plot"))
        terms=sorted(edit_terms(auto,previous),key=str.casefold)
        heading=f"{len(terms)} matches · {row.get('title','Episode')}"
        index=dialog.select(heading,list(actions))
        if index<0:
            return
        action=("include","exclude","only","clear","restore")[index]
        term=None
        if action=="exclude":
            if not terms:
                dialog.notification(NAME,"There are no matches to remove.")
                continue
            choice=dialog.select("Remove which match?",terms)
            if choice<0:
                continue
            term=terms[choice]
        elif action in ("include","only"):
            raw=dialog.input("Enter a term (e.g. Lemon or Lemon meringue pie)")
            if not raw:
                continue
            labels=set(DICT.terms)
            for edit in edits.values():
                labels.update(edit.include)
            term=clean_term(raw)
            if term is not None:
                term=DICT.canonical(term) or choose_term(term,labels)
            if term is None:
                dialog.notification(NAME,"Enter a short term using plain text.")
                continue
        fresh=rpc("VideoLibrary.GetEpisodeDetails",episodeid=eid,properties=DETAILS).get("episodedetails",{})
        if fresh.get("episodeid")!=eid or fingerprint(fresh)!=key or not food_show(show_id):
            dialog.notification(NAME,"The episode or show changed. No edits were saved.")
            return
        write_edit(profile,eid,key,action,term)
        dialog.notification(NAME,"Kitchen Index matches saved.")


if __name__ == "__main__":
    dialog=xbmcgui.Dialog()
    try:
        li=getattr(sys,"listitem",None)
        tag=li.getVideoInfoTag() if li is not None else None
        show_id=tag.getDbId() if tag is not None and tag.getMediaType()=="tvshow" else None
        show=food_show(show_id) if identity(show_id) else None
        if show is None:
            dialog.notification(NAME,"Choose a TV show in the Food genre.")
        else:
            eid=pick_episode(dialog,show)
            if eid is not None:
                profile=xbmcvfs.translatePath(xbmcaddon.Addon().getAddonInfo("profile"))
                manage(dialog,profile,show_id,eid)
    except (ValueError, OSError, sqlite3.Error, TypeError, AttributeError):
        dialog.notification(NAME,"Could not edit Kitchen Index matches.")
