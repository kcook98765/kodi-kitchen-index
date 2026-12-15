from contextlib import closing
import importlib.util
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import MagicMock, patch

from explore import DEFAULT_SHELVES

PACKAGE = Path(__file__).resolve().parents[1] / "plugin.video.kitchenindex"


def with_addon(filename, **addon):
    spec = importlib.util.spec_from_file_location("test_" + filename, PACKAGE / f"{filename}.py")
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {"addon": SimpleNamespace(**addon)}):
        spec.loader.exec_module(module)
    return module


class HomeShelfTests(TestCase):
    def test_local_cache_uses_only_ids_and_reloads_details_on_a_hit(self):
        current = {"episodeid": 1, "file": "/fixture.mp4", "title": "First title"}
        details = MagicMock(side_effect=lambda ids: [dict(current)] if 1 in ids else [])
        shelves = with_addon("home_shelves", episode_details=details, rpc=MagicMock())
        watch = SimpleNamespace(library_revision=0, abortRequested=lambda: False)
        modes = DEFAULT_SHELVES[:1]

        with TemporaryDirectory() as root, closing(sqlite3.connect(Path(root) / "MyVideos131.db")) as db:
            library = Path(root) / "MyVideos131.db"
            db.executescript("CREATE TABLE episode (title TEXT); INSERT INTO episode VALUES ('Original title');")
            token = lambda: shelves.library_token(library.parent, ())
            with patch.object(shelves, "preview_shelves", return_value={"aired": [1]}) as rank:
                def load(selected=modes):
                    worker = shelves.ShelfLoad(root, selected, token, watch, use_cache=True)
                    worker.worker.join(2)
                    self.assertFalse(worker.worker.is_alive())
                    return worker.result

                self.assertEqual(load(), ({"aired": ([current], False)}, False))
                cache = Path(root) / "home-preview.json"
                self.assertEqual(json.loads(cache.read_text())["ids"], {"aired": [1]})
                self.assertNotIn("/fixture.mp4", cache.read_text())

                current["title"] = "Freshly fetched title"
                self.assertEqual(load(), ({"aired": ([current], False)}, False))
                self.assertEqual(rank.call_count, 1)
                self.assertEqual(details.call_count, 2)

                with db:
                    db.execute("UPDATE episode SET title = 'Changed title'")
                self.assertIsNotNone(load())
                self.assertEqual(rank.call_count, 2)
                self.assertIsNone(shelves.cached_ranks(cache, ("added",), token(), shelves.time()))
                self.assertIsNone(shelves.cached_ranks(cache, modes, token(), shelves.time() + 121))
                wal = library.with_suffix(".db-wal")
                wal.touch()
                self.assertIsNone(shelves.cached_ranks(cache, modes, token(), shelves.time()))
                advanced = library.parent / "advancedsettings.xml"
                advanced.touch()
                self.assertIsNone(shelves.library_token(library.parent, (advanced,)))

    def test_library_notification_discards_inflight_preview(self):
        details = MagicMock()
        shelves = with_addon("home_shelves", episode_details=details, rpc=MagicMock())
        watch = SimpleNamespace(library_revision=0, abortRequested=lambda: False)

        def changing_library(*args):
            watch.library_revision += 1
            return {"aired": [1]}

        with TemporaryDirectory() as root, patch.object(shelves, "preview_shelves", changing_library):
            worker = shelves.ShelfLoad(root, ("aired",), lambda: None, watch, use_cache=True)
            worker.worker.join(2)
            self.assertFalse(worker.worker.is_alive())
            self.assertIsNone(worker.result)
            details.assert_not_called()
