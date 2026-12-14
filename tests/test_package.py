from hashlib import sha256
import json
from pathlib import Path
from struct import unpack
from tempfile import TemporaryDirectory
from unittest import TestCase
from xml.etree import ElementTree
from zipfile import ZipFile

from tools.package import build, verify_archive


class ArchiveTests(TestCase):
    def test_metadata_points_to_packaged_artwork_and_video_entrypoint(self):
        with TemporaryDirectory() as output:
            archive, _ = build(Path(output))
            with ZipFile(archive) as bundle:
                root = "plugin.video.kitchenindex/"
                addon = ElementTree.fromstring(bundle.read(root + "addon.xml"))
                self.assertEqual(addon.attrib["id"], root.rstrip("/"))
                self.assertRegex(addon.attrib["version"], r"^[0-9]+\.[0-9]+\.[0-9]+$")
                plugin = addon.find("extension[@point='xbmc.python.pluginsource']")
                self.assertEqual((plugin.attrib["library"], plugin.findtext("provides")), ("addon.py", "video"))
                self.assertIn(root + "addon.py", bundle.namelist())
                self.assertIn(b'MIT License', bundle.read(root + 'LICENSE'))
                self.assertEqual(addon.findtext("extension[@point='xbmc.addon.metadata']/license"), "MIT")
                assets = addon.find("extension[@point='xbmc.addon.metadata']/assets")
                icon = "resources/icon.png"
                home = "resources/screenshots/kitchen-home.png"
                pane = "resources/screenshots/episode-pane.png"
                fanart = "resources/skins/default/media/kitchen-index-window-background.jpg"
                self.assertEqual([(asset.tag, asset.text) for asset in assets], [
                    ("icon", icon), ("fanart", fanart), ("screenshot", home), ("screenshot", pane),
                ])
                for path, dimensions, size in (
                    (icon, (256, 256), 10324),
                    (home, (1280, 720), 233916),
                    (pane, (1280, 720), 357141),
                ):
                    with self.subTest(path=path):
                        data = bundle.read(root + path)
                        self.assertEqual(data[:16], b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR")
                        self.assertEqual(unpack(">II", data[16:24]), dimensions)
                        self.assertEqual(len(data), size)
                self.assertEqual(len(bundle.read(root + fanart)), 106297)

    def test_reproducible_archive_contains_only_install_files(self):
        with TemporaryDirectory() as first, TemporaryDirectory() as second:
            archive, digest = build(Path(first))
            rebuild, rebuilt_digest = build(Path(second))
            self.assertEqual(digest, rebuilt_digest)
            self.assertEqual(archive.read_bytes(), rebuild.read_bytes())
            verify_archive(archive)
            with ZipFile(archive) as bundle:
                skin = "plugin.video.kitchenindex/resources/skins/default"
                provenance = bundle.read(f"{skin}/ARTWORK.md").decode()
                for name, art_digest in (
                    ("kitchen-index-poster-fallback.jpg", "6b1c7bac12b11066c25aa70c7247b7be44105d46765ddea761c6dee8dc9ffad0"),
                    ("kitchen-index-window-background.jpg", "f529ccc42c8218a0430057e9650b15c7994962b939a7a5ebdcd2dbec72a950b3"),
                ):
                    self.assertEqual(sha256(bundle.read(f"{skin}/media/{name}")).hexdigest(), art_digest)
                    self.assertIn(name, provenance)
                    self.assertIn(art_digest, provenance)
                data_files = [name for name in bundle.namelist() if name.endswith(".json")]
                self.assertEqual(data_files, ["plugin.video.kitchenindex/resources/terms.json"])
                terms = json.loads(bundle.read(data_files[0]))
                self.assertEqual((len(terms), sum(map(len, terms.values()))), (843, 298))
            for name in ("resources/food-seed.v1.json", "resources/personal-links.json",
                         "resources/catalog.v1.json", "profile/local-dictionary.json",
                         "profile/MyVideos.db", "__pycache__/addon.cpython-38.pyc"):
                with self.subTest(name=name):
                    rebuild.write_bytes(archive.read_bytes())
                    with ZipFile(rebuild, "a") as bundle:
                        bundle.writestr(f"plugin.video.kitchenindex/{name}", "{}")
                    with self.assertRaisesRegex(ValueError, "Unexpected Kitchen Index archive contents"):
                        verify_archive(rebuild)
