import json
import unittest

from personal import PersonalLinks


def entry(**changes):
    return dict(dict(episode_ids={"tvdb":"100","tmdb":"500"},show_ids={"tvdb":"71"},
                     season=1,episode=2,title="Lemon Tart",terms=["Meyer lemon"]),**changes)


def pack(*entries):
    return PersonalLinks(json.dumps({"format":"kitchen-index-personal-v1","records":list(entries)}).encode())


class PortableLinkTests(unittest.TestCase):
    def test_direct_imdb_does_not_depend_on_plex_or_kodi_numeric_id(self):
        lib=pack(entry(episode_ids={"imdb":"tt1234567"}))
        row=dict(uniqueid={"imdb":"tt1234567"},season=1,episode=2,title="A different localized title",episodeid=99156)
        self.assertEqual(lib.lookup({},row),{"Meyer lemon"})

    def test_verified_show_id_number_and_title_are_all_required_for_fallback(self):
        lib=pack(entry())
        show={"uniqueid":{"tvdb":"71"}}
        row={"season":1,"episode":2,"title":"Lemon-Tart"}
        self.assertEqual(lib.lookup(show,row),{"Meyer lemon"})
        self.assertFalse(lib.lookup({},row))
        self.assertFalse(lib.lookup(show,dict(row,episode=3)))
        self.assertFalse(lib.lookup(show,dict(row,title="Lemon Pie")))
        self.assertFalse(lib.lookup(show,dict(row,uniqueid={"tmdb":"900"})))

    def test_provider_disagreement_or_duplicate_link_denies(self):
        lib=pack(entry(),entry(terms=["Lemon zest"]))
        self.assertFalse(lib.lookup({},{"uniqueid":{"tvdb":"100"}}))
        lib=pack(entry())
        self.assertFalse(lib.lookup({},{"uniqueid":{"tvdb":"100","tmdb":"600"}}))

    def test_nonportable_plex_id_alone_does_not_match(self):
        self.assertFalse(pack(entry()).lookup({},{"uniqueid":{"plex":"100"}}))

    def test_import_across_libraries_rejects_reused_kodi_ids_and_duplicate_portable_identity(self):
        from pathlib import Path

        from kitchen import Dictionary, scan

        dictionary = Dictionary(Path(__file__).resolve().parents[1] /
                                "plugin.video.kitchenindex/resources/terms.json")
        direct_id, duplicate_id = (f"tt{value:05d}" for value in (1, 3))
        links = pack(
            entry(episode_ids={"imdb": direct_id}, show_ids={}, season=None, episode=None,
                  terms=["Fixture direct"]),
            entry(episode_ids={}, terms=["Fixture fallback"]),
            entry(episode_ids={"imdb": duplicate_id}, show_ids={}, season=None, episode=None,
                  terms=["Fixture duplicate"]),
        )

        def library(offset, localized, duplicate):
            rows = [
                dict(episodeid=offset + 1, tvshowid=9, uniqueid={"imdb": direct_id}, title=localized),
                dict(episodeid=offset + 2, tvshowid=9, season=1, episode=2, title="Lemon Tart"),
                dict(episodeid=offset + 3, tvshowid=9, uniqueid={"imdb": duplicate_id}),
                dict(episodeid=offset + 4, tvshowid=9, season=1, episode=2, title="Lemon Pie"),
            ]
            if duplicate:
                rows.append(dict(rows[2], episodeid=offset + 8))

            def rpc(method, **params):
                if method == "VideoLibrary.GetTVShows":
                    key, data = "tvshows", [{"tvshowid": 9, "genre": ["Food"], "uniqueid": {"tvdb": "71"}}]
                else:
                    key, data = "episodes", rows
                return {key: data, "limits": {"start": 0, "end": len(data), "total": len(data)}}

            return rpc

        first = scan(library(0, "Citrus Supper", False), dictionary, personal=links)
        self.assertEqual(first["Fixture direct"], [1])
        self.assertEqual(first["Fixture fallback"], [2])
        self.assertEqual(first["Fixture duplicate"], [3])

        second = scan(library(100, "Localized Dinner", True), dictionary, personal=links)
        self.assertEqual(links.hits, {0, 1})
        self.assertEqual(second["Fixture direct"], [101])
        self.assertEqual(second["Fixture fallback"], [102])
        self.assertNotIn("Fixture duplicate", second)
