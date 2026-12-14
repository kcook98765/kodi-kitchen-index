"""Food-only discovery through Kodi library reads, without touching the index."""
from datetime import date, datetime, timedelta
from heapq import heappush, heapreplace, nlargest, nsmallest
from pathlib import Path
import json
import re

from kitchen import LibraryError, identity, is_food, page_rows, words, write_local

SCOPES = {"all":"Title, series, plot & index", "title":"Episode title", "series":"Series title",
          "plot":"Synopsis", "index":"Index terms only"}
SORTS = {"relevance":"Best match","aired":"Newest aired","added":"Newest added","alpha":"Title A–Z"}
DATE_FILTERS = {"any":"Any air date","month":"Aired in the last 30 days","year":"Aired in the last year","exact":"Pick an air year"}
FILTERS = {"all":"Any watch status","new":"Unwatched","resume":"In progress","seen":"Watched"}
SHELVES = {"aired":"Recently aired", "added":"Recently added", "resume":"Continue watching",
           "unwatched":"Unwatched", "watched":"Recently watched", "alpha":"Episodes A–Z"}
DEFAULT_SHELVES = ("aired","added","unwatched")
MAX_ROWS = 60000
MAX_RESULTS = 2000
WATCH_PROPS = ("playcount", "resume")
SHELF_PROPS = {
    "aired": ("firstaired",),
    "added": ("dateadded",),
    "resume": (*WATCH_PROPS, "lastplayed", "dateadded"),
    "unwatched": (*WATCH_PROPS, "dateadded"),
    "watched": (*WATCH_PROPS, "lastplayed"),
    "alpha": ("title",),
}


def parse_episode_number(value):
    if not value:
        return None, None
    match = re.fullmatch(r"(?:S([0-9]{1,4}))?(?:E([0-9]{1,5}))?", value.upper())
    if not match:
        raise LibraryError("Use S02, E05 or S02E05")
    return tuple(int(part) if part is not None else None for part in match.groups())


def discovery_properties(mode, scope, watch, sort, period, season=None, episode=None):
    props = ["tvshowid"]
    if mode != "search":
        return props + list(SHELF_PROPS[mode])
    if scope in ("all", "title") or sort == "alpha":
        props.append("title")
    if scope in ("all", "plot"):
        props.append("plot")
    if watch != "all":
        props.extend(WATCH_PROPS)
    if period != "any" or sort in ("relevance", "aired"):
        props.append("firstaired")
    if sort == "added":
        props.append("dateadded")
    if season is not None:
        props.append("season")
    if episode is not None:
        props.append("episode")
    return props



def clean_shelves(values):
    if not isinstance(values,(tuple,list)):
        return DEFAULT_SHELVES
    return tuple(dict.fromkeys(x for x in values if isinstance(x,str) and x in SHELVES))[:3]


def read_shelves(profile):
    path=Path(profile)/"home-shelves.json"
    try:
        with path.open("rb") as stream:
            raw=stream.read(1025)
        if len(raw)>1024:
            return DEFAULT_SHELVES
        values=json.loads(raw)
    except (OSError,ValueError,TypeError):
        return DEFAULT_SHELVES
    return clean_shelves(values)


def save_shelves(profile, shelves):
    write_local(Path(profile)/"home-shelves.json",json.dumps(clean_shelves(shelves)).encode(),1024)


def choose_shelves(current, picked):
    """Keep the order of retained shelves and append any new ones."""
    return clean_shelves([key for key in current if key in picked] + list(picked))


def move_shelf(shelves, key, offset):
    order = list(shelves)
    position = order.index(key)
    target = position + offset
    if 0 <= target < len(order):
        order[position], order[target] = order[target], order[position]
    return tuple(order)


def status(row):
    progress=row.get("resume")
    if isinstance(progress,dict):
        pos,total=progress.get("position"),progress.get("total")
        if type(pos) in (float,int) and type(total) in (float,int) and 0<pos<total:
            return "resume"
    plays=row.get("playcount")
    if type(plays) is not int or plays<0:
        return None
    return "seen" if plays else "new"


def date_key(raw):
    if not isinstance(raw,str) or len(raw)>24:
        return ""
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}(?:[ T][0-9]{2}:[0-9]{2}:[0-9]{2})?",raw):
        return ""
    try:
        datetime.fromisoformat(raw)
    except ValueError:
        return ""
    return raw.replace("T"," ")


def terms_in_text(needle, target, weight):
    if not target:
        return 0
    if needle == target:
        return 6*weight
    if any(target[i:i+len(needle)]==needle for i in range(len(target)-len(needle)+1)):
        return 4*weight
    if set(needle).issubset(set(target)):
        return weight
    return 0


def score(row, show_name, term_names, query, scope, canonical=None):
    tokens = words(query[:120])
    if scope not in SCOPES or not 0 < len(tokens) <= 14:
        return 0
    return _score(row, words(show_name), term_names, tokens, scope, canonical)


def _score(row, show_words, term_names, q, scope, canonical):
    fields=[]
    if scope in ("all","title"):fields.append((words(row.get("title")),5))
    if scope in ("all","series"):fields.append((show_words,4))
    if scope in ("all","plot"):fields.append((words(row.get("plot")),2))
    if scope in ("all","index"):
        fields.extend((words(t),6) for t in term_names)
        if canonical and canonical in term_names:
            return 40
    result=max((terms_in_text(q,t,w) for t,w in fields),default=0)
    if result==0 and scope=="all" and len(q)>1:
        if set(q).issubset({word for field,_ in fields for word in field}):
            return 1
    return result


def aired_matches(value, period, today):
    if period=="any":
        return True
    if not value:
        return False
    aired=date.fromisoformat(value[:10])
    if period=="year":
        return today-timedelta(days=365)<=aired<=today
    if period=="month":
        return today-timedelta(days=30)<=aired<=today
    return value.startswith(period+"-")


def food_episodes(call, properties, cancelled):
    seen = set()
    for show in page_rows(call, "VideoLibrary.GetTVShows", "tvshows", 10000, properties=["title", "genre"]):
        if cancelled():
            raise LibraryError("Cancelled")
        sid = show.get("tvshowid")
        if not is_food(show) or not identity(sid):
            continue
        for row in page_rows(call, "VideoLibrary.GetEpisodes", "episodes", MAX_ROWS,
                             tvshowid=sid, properties=properties):
            if cancelled():
                raise LibraryError("Cancelled")
            eid = row.get("episodeid")
            if not identity(eid) or row.get("tvshowid") != sid or eid in seen:
                continue
            seen.add(eid)
            if len(seen) > MAX_ROWS:
                raise LibraryError("Food episode limit reached")
            yield show, row


def shelf_rank(mode, row):
    eid = row["episodeid"]
    if mode == "alpha":
        return words(row.get("title")), eid
    if mode in ("aired", "added"):
        stamp = date_key(row.get("firstaired" if mode == "aired" else "dateadded"))
        return (stamp, -eid) if stamp else None
    watch = status(row)
    if mode == "unwatched" and watch == "new":
        return date_key(row.get("dateadded")), -eid
    if mode == "resume" and watch == "resume":
        return date_key(row.get("lastplayed")), date_key(row.get("dateadded")), -eid
    if mode == "watched" and watch == "seen":
        stamp = date_key(row.get("lastplayed"))
        return (stamp, -eid) if stamp else None


def preview_shelves(call, modes, limit, cancelled):
    """Read lightweight metadata once and retain at most limit IDs per shelf."""
    if not modes:
        return {}
    # For title order keep the smallest keys, using nsmallest as in discovery.
    properties = list(dict.fromkeys(["tvshowid", *(prop for mode in modes for prop in SHELF_PROPS[mode])]))
    heaps = {mode: [] for mode in modes if mode != "alpha"}

    def alphabetical():
        for _, row in food_episodes(call, properties, cancelled):
            eid = row["episodeid"]
            for mode, heap in heaps.items():
                key = shelf_rank(mode, row)
                if key is None:
                    continue
                entry = (key, eid)
                if len(heap) < limit:
                    heappush(heap, entry)
                elif entry > heap[0]:
                    heapreplace(heap, entry)
            if "alpha" in modes:
                yield shelf_rank("alpha", row), eid

    alpha = nsmallest(limit, alphabetical())
    return {mode: [eid for _, eid in (alpha if mode == "alpha" else sorted(heaps[mode], reverse=True))]
            for mode in modes}


def discover(call, mode, query="", scope="all", watch="all", index=None, canonical=None,
             cancelled=lambda: False, sort="relevance", period="any", today=None,
             season=None, episode=None):
    if mode not in (*SHELVES, "search") or scope not in SCOPES or watch not in FILTERS:
        raise LibraryError("Unsupported discovery view")
    if sort not in SORTS or (period not in ("any", "month", "year") and not re.fullmatch(r"[12][0-9]{3}", period)):
        raise LibraryError("Invalid discovery sort or date range")
    for value, maximum in ((season, 9999), (episode, 99999)):
        if value is not None and (type(value) is not int or not 0 <= value <= maximum):
            raise LibraryError("Invalid season or episode")
    query_words = words(query[:120])
    if query and not 0 < len(query_words) <= 14:
        raise LibraryError("Enter up to 14 search words")

    today = today or date.today()
    props = discovery_properties(mode, scope, watch, sort, period, season, episode)
    by_episode = {}
    if mode == "search" and query_words and scope in ("all", "index"):
        for term, ids in (index or {}).items():
            if cancelled():
                raise LibraryError("Cancelled")
            if _score({}, (), (term,), query_words, "index", canonical):
                for eid in ids:
                    by_episode.setdefault(eid, []).append(term)
    inspected = 0

    def candidates():
        nonlocal inspected
        last_show, show_words = None, ()
        for show, row in food_episodes(call, props, cancelled):
            inspected += 1
            eid = row["episodeid"]
            if mode != "search":
                key = shelf_rank(mode, row)
                if key is not None:
                    yield key, eid
                continue
            if watch != "all" and watch != status(row):
                continue
            if season is not None and season != row.get("season"):
                continue
            if episode is not None and episode != row.get("episode"):
                continue
            air = date_key(row.get("firstaired"))
            if not aired_matches(air, period, today):
                continue
            if show is not last_show and scope in ("all", "series"):
                last_show, show_words = show, words(show.get("title"))
            # Retain matching episodes with unknown sort dates at the end.
            weight = (_score(row, show_words, by_episode.get(eid, ()), query_words, scope, canonical)
                      if query_words else 1)
            if weight:
                if sort == "alpha":
                    yield (words(row.get("title")), eid), eid
                elif sort in ("aired", "added"):
                    stamp = air if sort == "aired" else date_key(row.get("dateadded"))
                    yield (stamp, weight, -eid), eid
                else:
                    yield (weight, air, -eid), eid

    bound = nsmallest if mode == "alpha" or (mode == "search" and sort == "alpha") else nlargest
    return [eid for _, eid in bound(MAX_RESULTS, candidates())], inspected
