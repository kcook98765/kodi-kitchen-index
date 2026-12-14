import json
from pathlib import Path
import tempfile
import unittest

from kitchen import Dictionary, LibraryError, batch_details, group_terms, load_index, page_rows, save_index, scan
from tools.update_dictionary import VOCAB, generate


ROOT = Path(__file__).resolve().parents[1]


class ResultTests(unittest.TestCase):
    def setUp(self):
        self.book = Dictionary(ROOT / 'plugin.video.kitchenindex/resources/terms.json')

    def test_aliases_plural_accents_and_exact_token_boundaries(self):
        terms = self.book.find('Lémon & chickpeas', 'Garbanzo beans, HAMBURGER and mac & cheese.')
        self.assertEqual(terms, {'Lemon', 'Chickpea', 'Macaroni and cheese'})

    def test_manual_alias_resolution_matches_entire_phrase(self):
        self.assertEqual(self.book.canonical("Garbanzo bean"), "Chickpea")
        self.assertEqual(self.book.canonical("mac & cheese"), "Macaroni and cheese")
        self.assertIsNone(self.book.canonical("my garbanzo bean salad"))

    def test_reviewed_dictionary_rebuild_and_match_boundaries(self):
        self.assertEqual(VOCAB.read_text(encoding="utf-8"),
                         json.dumps(generate(), ensure_ascii=False, indent=2) + "\n")
        for phrase, label in (("ARRÒS BRUT", "Arròs brut"), ("Arròs-brut", "Arròs brut"),
                              ("cornish pasties", "Cornish pasty"), ("pastel de nata", "Pastéis de nata"),
                              ("mussel", "Mussels"), ("beets", "Beetroot"), ("rapini", "Broccoli rabe")):
            self.assertEqual(self.book.canonical(phrase), label)
            self.assertIn(label, self.book.find(f"We try {phrase} today"))
        self.assertEqual(self.book.find("Hamlet brings poppers, islands and a special to the press"), set())
        self.assertIsNone(self.book.canonical("Grilled lamb burgers"))

    def test_multiword_phrase_never_bridges_metadata_fields(self):
        self.assertEqual(self.book.find('Chicken pot', 'pie'), {'Chicken'})

    def test_scan_reads_food_only_and_counts_an_episode_once(self):
        def rpc(method, **params):
            if method == "VideoLibrary.GetTVShows":
                items = [{"tvshowid": 1, "genre":["Food"]},
                         {"tvshowid": 2, "genre":["Travel"]},
                         {"tvshowid": 3}]
                key = 'tvshows'
            else:
                self.assertEqual(method, 'VideoLibrary.GetEpisodes')
                self.assertEqual(params['tvshowid'], 1)
                key = 'episodes'
                items = [{"episodeid": 6, "tvshowid":1, "title":"Lemon",
                          "plot":"More lemons with lemon and basil."},
                         {"episodeid": 9, "tvshowid": 1, "title": "Apple pie"},
                         {"episodeid": 10, "tvshowid": 1}]
            return {key: items, "limits": {"start":0,"end":len(items),"total":len(items)}}
        index = scan(rpc, self.book)
        self.assertEqual(index, {'Lemon': [6], 'Basil': [6], 'Apple': [9], 'Apple pie': [9]})
        self.assertEqual(group_terms(index), {'A': ['Apple', 'Apple pie'], 'B': ['Basil'], 'L': ['Lemon']})

    def test_atomic_local_cache_and_wrong_version(self):
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp)/'cache.json'
            save_index(target,self.book,{'Lemon':[1,2]})
            self.assertEqual(load_index(target,self.book), {'Lemon':[1,2]})
            target.write_text('{"version":2}')
            self.assertIsNone(load_index(target,self.book))

    def test_aborted_scan_never_returns_partial_index(self):
        item = {"tvshows":[{"tvshowid":1,"genre":["Food"]}],
                "limits":{"start":0,"end":1,"total":1}}
        with self.assertRaises(LibraryError):
            scan(lambda *a,**kw:item, self.book, lambda:True)

    def test_batch_reconciles_out_of_order_and_rejects_duplicate_ids(self):
        def execute(raw):
            self.assertEqual([r["id"] for r in json.loads(raw)], [1, 2, 3])
            return json.dumps([
                {"jsonrpc":"2.0", "id":3, "result":{"name":"third"}},
                {"jsonrpc":"2.0", "id":1, "result":{"name":"first"}},
                {"jsonrpc":"2.0", "id":3, "result":{"name":"conflict"}},
            ])
        self.assertEqual(batch_details(execute, [("read", {})] * 3),
                         [{"name":"first"}, None, None])

    def test_batch_never_marks_permission_errors_as_results(self):
        reply = '[{"jsonrpc":"2.0","id":1,"error":{"code":-1},"result":{"foo":1}}]'
        self.assertEqual(batch_details(lambda _: reply, [("read", {})]), [None])

    def test_pagination_reads_until_the_last_row(self):
        def call(method, limits):
            a, b = limits['start'], min(limits['end'], 405)
            return {"rows":[{"n":n} for n in range(a,b)],"limits":{"start":a,"end":b,"total":405}}
        self.assertEqual([x['n'] for x in page_rows(call,'read','rows',1000)], list(range(405)))

    def test_pagination_rejects_repeated_or_dropped_pages(self):
        def call(method, **kw):
            return {"rows":[], "limits":{"start":0,"end":0,"total":1}}
        with self.assertRaises(LibraryError):
            list(page_rows(call,'read','rows',1000))
