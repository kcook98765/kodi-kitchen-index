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
