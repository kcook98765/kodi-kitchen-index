import tempfile
import unittest

from edits import choose_term, edit_terms, fingerprint, overlay, read_edits, write_edit
from kitchen import group_terms


class EditTests(unittest.TestCase):
    def test_add_remove_replace_reset_without_mutating_automatic_index(self):
        auto = {"Lemon":[1,2], "Basil":[1]}
        with tempfile.TemporaryDirectory() as folder:
            key = "a" * 64
            write_edit(folder, 1, key, "include", "Picnic dishes")
            write_edit(folder, 1, key, "exclude", "Lemon")
            edits = read_edits(folder)
            self.assertEqual(overlay(auto,edits), {"Lemon":[2], "Basil":[1], "Picnic dishes":[1]})
            self.assertEqual(edit_terms({"Lemon","Basil"},edits[1]), {"Basil","Picnic dishes"})
            write_edit(folder, 1, key, "only", "Chickpea")
            self.assertEqual(overlay(auto,read_edits(folder)), {"Lemon":[2], "Chickpea":[1]})
            write_edit(folder, 1, key, "clear")
            self.assertEqual(overlay(auto,read_edits(folder)), {"Lemon":[2]})
            write_edit(folder, 1, key, "restore")
            self.assertEqual(overlay(auto,read_edits(folder)),auto)
            self.assertEqual(auto,{"Lemon":[1,2],"Basil":[1]})

    def test_recycled_id_does_not_copy_old_edits(self):
        row = dict(tvshowid=2,file="/example/ep.mkv",season=1,episode=2)
        key = fingerprint(row)
        other = fingerprint(dict(row,file="/example/new-ep.mkv"))
        self.assertNotEqual(key,other)
        with tempfile.TemporaryDirectory() as folder:
            write_edit(folder, 3, key, "only", "Lemon")
            write_edit(folder, 3, other, "include", "Basil")
            self.assertEqual(edit_terms({"Apple"},read_edits(folder)[3]), {"Apple","Basil"})

    def test_lock_can_persist_a_long_shared_label_and_remove_it_while_locked(self):
        term = "A long shared vocabulary label for lemon biscuits and apricot preserves"
        with tempfile.TemporaryDirectory() as folder:
            key = "a" * 64
            write_edit(folder, 1, key, "lock", automatic={term})
            self.assertEqual(read_edits(folder)[1].include, {term})
            write_edit(folder, 1, key, "exclude", term)
            self.assertEqual(edit_terms({term, "Basil"}, read_edits(folder)[1]), set())

    def test_custom_term_is_plain_and_reuses_canonical_label(self):
        self.assertEqual(choose_term(" LÉMON ", {"Lemon"}),"Lemon")
        self.assertEqual(choose_term("Lemon meringue pie", {"Lemon"}),"Lemon meringue pie")
        self.assertIsNone(choose_term("[COLOR]Lemon",set()))

    def test_show_empty_keeps_zero_match_terms_and_letters(self):
        index={"Basil":[1],"Lemon":[],"Lentil":[2],"Zucchini":[]}
        self.assertEqual(group_terms(index),{"B":["Basil"],"L":["Lentil"]})
        self.assertEqual(group_terms(index,True),{"B":["Basil"],"L":["Lemon","Lentil"],"Z":["Zucchini"]})
