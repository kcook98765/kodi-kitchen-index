import json
import tempfile
import unittest
from pathlib import Path

from vocabulary import FORMAT, MAX_ALIASES, MAX_BYTES, PACK_FILENAME
from vocabulary import merge_vocabulary, parse_vocabulary, read_vocabulary


def payload(terms, **extra):
    return json.dumps(dict(format=FORMAT, terms=terms, **extra)).encode()


class VocabularyTests(unittest.TestCase):
    def test_plain_food_names_and_scanner_equivalent_aliases(self):
        self.assertEqual(
            parse_vocabulary(payload({"Crème brûlée": ["Creme brulee", "Burnt cream"],
                                      "CRÈME BRÛLÉE": ["burnt-cream", "Custard dessert"],
                                      "Mac & cheese": ["mac and cheese"]})),
            {"Crème brûlée": ["Burnt cream", "Custard dessert"], "Mac & cheese": []},
        )

    def test_refuses_personal_metadata_and_machine_values(self):
        for raw in (
            payload({}, episode_ids={"imdb": "tt123"}),
            payload({}, title="Private episode"),
            payload({"Tomato": {"aliases": [], "episodeid": 7}}),
            payload({"Tomato": ["smb://server/share"]}),
            payload({"Tomato": ["http://example.org/poster.jpg"]}),
            payload({"Tomato": ["www.example.org"]}),
            payload({"Tomato": ["tt1234567"]}),
            payload({"Tomato": ["1234567"]}),
            payload({"Tomato": ["a\nb"]}),
            payload({"Tomato": [23]}),
            b'{"format":"kitchen-index-personal-v1","terms":{}}',
        ):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                parse_vocabulary(raw)

    def test_cross_owner_collision_and_duplicate_keys_are_rejected(self):
        for raw in (
            payload({"Biscuit": ["Scone"], "Scone": []}),
            payload({"Aubergine": ["Eggplant"], "Brinjal": ["egg-plant", "Eggplant"]}),
            b'{"format":"kitchen-index-vocabulary-v1","terms":{"A":[],"A":[]}}',
        ):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                parse_vocabulary(raw)

    def test_bounds_and_path_reader(self):
        with tempfile.TemporaryDirectory() as directory:
            self.assertEqual(read_vocabulary(directory), {})
            path = Path(directory) / PACK_FILENAME
            path.write_bytes(payload({"Lime": []}))
            self.assertEqual(read_vocabulary(directory), {"Lime": []})
            path.write_bytes(b" " * (MAX_BYTES + 1))
            with self.assertRaises(ValueError):
                read_vocabulary(directory)
        with self.assertRaises(ValueError):
            parse_vocabulary(payload({"Lime": ["Limes"] * (MAX_ALIASES + 1)}))
        with self.assertRaises(ValueError):
            parse_vocabulary(b"[" * 1500 + b"]" * 1500)

    def test_merge_does_not_mutate_or_introduce_ambiguous_phrases(self):
        base = {"Aubergine": ["Eggplant"], "Chili": ["Pepper"], "Ginger": ["Root"],
                "Beet": ["Root"]}
        additions = parse_vocabulary(payload({
            "AUBERGINE": ["Garden egg"], "Eggplant": ["New alias"],
            "Capsicum": ["Pepper", "Sweet pepper"], "Root": ["Turnip-like"],
        }))
        self.assertEqual(merge_vocabulary(base, additions), {
            "Aubergine": ["Eggplant", "Garden egg"], "Chili": ["Pepper"],
            "Ginger": ["Root"], "Beet": ["Root"], "Capsicum": ["Sweet pepper"],
        })
        self.assertEqual(base["Aubergine"], ["Eggplant"])
