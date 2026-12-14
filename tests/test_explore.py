from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from explore import (SHELVES, choose_shelves, clean_shelves, date_key, discover, move_shelf,
                     preview_shelves, read_shelves, save_shelves, score, status)


class ExploreTests(TestCase):
    def test_weighted_search_and_scope(self):
        row={"title":"Lemon Tart","plot":"Recipe with vanilla and cloves."}
        self.assertGreater(score(row,"Bakery",[],"Lemon tart","all"),score(row,"Bakery",[],"Vanilla","all"))
        self.assertEqual(score(row,"Bakery",["Chickpea"],"garbanzos","index","Chickpea"),40)
        self.assertEqual(score(row,"Bakery",[],"tart","plot"),0)
        self.assertGreater(score(row,"Bakery",[],"lemon cloves","all"),0)

    def test_status_does_not_treat_missing_as_unwatched(self):
        self.assertIsNone(status({}))
        self.assertEqual(status({"playcount":0}),"new")
        self.assertEqual(status({"playcount":0,"resume":{"position":8,"total":10}}),"resume")
        self.assertEqual(status({"playcount":2}),"seen")

    def test_home_lists_preference_round_trip_and_bound(self):
        self.assertEqual(clean_shelves(["added","added","aired","resume","watched"]),("added","aired","resume"))
        with TemporaryDirectory() as directory:
            self.assertEqual(read_shelves(directory),("aired","added","unwatched"))
            save_shelves(directory,("resume","added"))
            self.assertEqual(read_shelves(Path(directory)),("resume","added"))
            save_shelves(directory,())
            self.assertEqual(read_shelves(directory),())

    def test_unknown_or_malformed_dates_are_not_recent(self):
        self.assertFalse(date_key("0000-00-00"))
        self.assertFalse(date_key(None))
        self.assertEqual(date_key("2026-02-08T10:22:31"),"2026-02-08 10:22:31")

    def test_shelf_reorder_persists_and_editing_membership_retains_relative_order(self):
        with TemporaryDirectory() as directory:
            current = read_shelves(directory)
            current = move_shelf(current, "added", -1)
            self.assertEqual(current, ("added", "aired", "unwatched"))
            self.assertEqual(move_shelf(current, "added", -1), current)
            current = choose_shelves(current, ("aired", "added", "resume"))
            self.assertEqual(current, ("added", "aired", "resume"))
            current = move_shelf(current, "aired", 1)
            save_shelves(directory, current)
            self.assertEqual(read_shelves(directory), ("added", "resume", "aired"))

    def test_previews_share_a_food_only_read_and_match_native_shelf_order(self):
        rows = [
            {"tvshowid": 7, "episodeid": 2, "title": "Zulu", "firstaired": "2025-01-01",
             "dateadded": "2025-04-01", "playcount": 0},
            {"tvshowid": 7, "episodeid": 3, "title": "Apple", "firstaired": "2025-01-01",
             "dateadded": "", "playcount": 1, "lastplayed": "2025-02-01"},
            {"tvshowid": 7, "episodeid": 5, "title": "Beet", "firstaired": "2024-06-01",
             "playcount": 0, "resume": {"position": 3, "total": 9}},
            {"tvshowid": 7, "episodeid": 6, "title": "Biscuit", "firstaired": "2023-01-02"},
        ]
        calls = []

        def rpc(method, **args):
            calls.append(method)
            if method.endswith("GetTVShows"):
                key, data = "tvshows", [{"tvshowid": 7, "genre": ["Food"]}, {"tvshowid": 8, "genre": ["Travel"]}]
            else:
                self.assertEqual(args["tvshowid"], 7)
                key, data = "episodes", rows
                self.assertNotIn("file", args["properties"])
                self.assertNotIn("art", args["properties"])
            return {key: data, "limits": {"start": 0, "end": len(data), "total": len(data)}}

        self.assertEqual(preview_shelves(rpc, (), 2, lambda: False), {})
        previews = preview_shelves(rpc, tuple(SHELVES), 2, lambda: False)
        self.assertEqual(calls, ["VideoLibrary.GetTVShows", "VideoLibrary.GetEpisodes"])
        self.assertEqual(previews, {"aired": [2, 3], "added": [2], "resume": [5],
                                    "unwatched": [2], "watched": [3], "alpha": [3, 5]})
        for mode in SHELVES:
            self.assertEqual(previews[mode], discover(rpc, mode)[0][:2])

    def test_food_only_and_ascending_vs_descending_dates(self):
        def rpc(method, **args):
            if method.endswith("GetTVShows"):
                key="tvshows"
                rows=[{"tvshowid":2,"genre":["Food"],"title":"Test kitchen"},
                      {"tvshowid":3,"genre":["Travel"],"title":"Other"}]
            else:
                self.assertEqual(args["tvshowid"],2)
                key="episodes"
                rows=[{"tvshowid":2,"episodeid":3,"title":"Apple pie","plot":"Crust with lard","firstaired":"2026-01-04","dateadded":"2026-08-04","playcount":0},
                      {"tvshowid":2,"episodeid":9,"title":"Lemon tart","plot":"Lemon and butter","firstaired":"2026-07-02","dateadded":"2026-07-03","playcount":1},
                      {"tvshowid":2,"episodeid":11,"title":"Caramel flan","firstaired":"","playcount":0}]
            return {key:rows,"limits":{"start":0,"end":len(rows),"total":len(rows)}}
        self.assertEqual(discover(rpc,"aired")[0],[9,3])
        self.assertEqual(discover(rpc,"added")[0],[3,9])
        self.assertEqual(discover(rpc,"search","lemon","title")[0],[9])
        self.assertEqual(discover(rpc,"search","lemon","title","new")[0],[])
        self.assertEqual(discover(rpc,"search","crust","plot","new")[0],[3])
        self.assertEqual(discover(rpc,"search","lemon","title",period="2025")[0],[])
        self.assertEqual(discover(rpc,"search","lemon","title",period="2026",sort="aired")[0],[9])

    def test_filter_only_specials_and_undated_result_sorting(self):
        rows = [
            {"tvshowid": 7, "episodeid": 1, "title": "Lemon", "season": 0, "episode": 2,
             "firstaired": "2025-04-30", "dateadded": "", "playcount": 0},
            {"tvshowid": 7, "episodeid": 2, "title": "Lemon", "season": 1, "episode": 2,
             "firstaired": "", "dateadded": "2025-08-22 17:21:33", "playcount": 1},
            {"tvshowid": 7, "episodeid": 3, "title": "Lemon", "season": 0, "episode": 2},
            {"tvshowid": 7, "episodeid": 2, "title": "Lemon", "season": 1, "episode": 2},
        ]

        def rpc(method, **args):
            if method == "VideoLibrary.GetTVShows":
                key, data = "tvshows", [{"tvshowid": 7, "genre": ["Cooking"], "title": "Same title"}]
            else:
                self.assertEqual(args["tvshowid"], 7)
                self.assertNotIn("episodeid", args["properties"])
                self.assertTrue(set(args["properties"]) <= {
                    "tvshowid", "title", "plot", "playcount", "resume",
                    "firstaired", "dateadded", "lastplayed", "season", "episode",
                })
                key = "episodes"
                props = {*args["properties"], "episodeid"}
                data = [{k: v for k, v in row.items() if k in props} for row in rows]
            return {key: data, "limits": {"start": 0, "end": len(data), "total": len(data)}}

        self.assertEqual(discover(rpc, "search", "lemon", sort="added")[0], [2, 1, 3])
        self.assertEqual(discover(rpc, "search", "lemon", sort="aired")[0], [1, 2, 3])
        self.assertEqual(discover(rpc, "search", sort="alpha", season=0, episode=2)[0], [1, 3])
        self.assertEqual(discover(rpc, "search", watch="new", season=0, period="2025")[0], [1])
        self.assertEqual(discover(rpc, "search", watch="new", season=1)[0], [])
        self.assertEqual(discover(rpc, "search", season=0, period="2025", sort="added")[0], [1])

    def test_calendar_and_season_validation(self):
        from datetime import date

        from explore import aired_matches, parse_episode_number

        self.assertEqual(parse_episode_number("S00E002"), (0, 2))
        self.assertEqual(parse_episode_number("e7"), (None, 7))
        self.assertEqual(parse_episode_number("S5"), (5, None))
        self.assertEqual(parse_episode_number(""), (None, None))
        for value in ("S-1", "S00E００２", "S10000", "02", "S02/E01"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_episode_number(value)
        self.assertEqual(date_key("2025-04-11 99:00:00"), "")
        self.assertTrue(aired_matches("2025-04-01", "month", date(2025, 5, 1)))
        self.assertFalse(aired_matches("2025-05-02", "month", date(2025, 5, 1)))
        self.assertFalse(aired_matches("", "2025", date(2025, 5, 1)))
