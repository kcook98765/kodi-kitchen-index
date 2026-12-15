"""Build a byte-reproducible Kitchen Index install ZIP."""
from hashlib import sha256
import json
from pathlib import Path
import stat
from xml.etree import ElementTree
from zipfile import ZIP_STORED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "plugin.video.kitchenindex"
INSTALL_FILES = (
    "LICENSE",
    "addon.py",
    "addon.xml",
    "alphabet.py",
    "context.py",
    "edits.py",
    "episode_pane.py",
    "explore.py",
    "foodpacks.py",
    "home.py",
    "home_shelves.py",
    "index_watch.py",
    "kitchen.py",
    "local_dictionary.py",
    "navigation.py",
    "pack_catalog.py",
    "pack_transport.py",
    "personal.py",
    "profile_index.py",
    "seeds.py",
    "vocabulary.py",
    "resources/icon.png",
    "resources/language/resource.language.en_gb/strings.po",
    "resources/screenshots/episode-pane.png",
    "resources/screenshots/kitchen-home.png",
    "resources/settings.xml",
    "resources/skins/default/ARTWORK.md",
    "resources/skins/default/720p/KitchenAlphabet.xml",
    "resources/skins/default/720p/KitchenHome.xml",
    "resources/skins/default/media/cookbook.png",
    "resources/skins/default/media/hero.jpg",
    "resources/skins/default/media/kitchen-index-poster-fallback.jpg",
    "resources/skins/default/media/kitchen-index-window-background.jpg",
    "resources/skins/default/media/kitchen-index-illustrated-backdrop.jpg",
    "resources/skins/default/media/panel.png",
    "resources/skins/default/media/tab.png",
    "resources/terms.json",
)


def verify_archive(archive):
    """Require the install files, declared artwork, and a generic vocabulary."""
    expected = sorted(f"{PACKAGE.name}/{name}" for name in INSTALL_FILES)
    with ZipFile(archive) as bundle:
        if sorted(bundle.namelist()) != expected:
            raise ValueError("Unexpected Kitchen Index archive contents")
        addon = ElementTree.fromstring(bundle.read(f"{PACKAGE.name}/addon.xml"))
        assets = addon.findall("./extension[@point='xbmc.addon.metadata']/assets/*")
        if (sum(asset.tag == "icon" for asset in assets) != 1
                or not 2 <= sum(asset.tag == "screenshot" for asset in assets) <= 3
                or any(f"{PACKAGE.name}/{asset.text}" not in expected for asset in assets)
                or len({asset.text for asset in assets}) != len(assets)):
            raise ValueError("Expected distinct, packaged metadata assets")
        terms = json.loads(bundle.read(f"{PACKAGE.name}/resources/terms.json"))
        if not isinstance(terms, dict) or not terms or any(
            not isinstance(aliases, list) or not all(isinstance(alias, str) for alias in aliases)
            for aliases in terms.values()
        ):
            raise ValueError("Expected a generic vocabulary in resources/terms.json")


def build(destination):
    addon = ElementTree.parse(PACKAGE / "addon.xml").getroot()
    version = addon.attrib["version"]
    destination.mkdir(parents=True, exist_ok=True)
    archive = destination / f"{PACKAGE.name}-{version}.zip"
    with ZipFile(archive, "w", compression=ZIP_STORED) as bundle:
        for name in sorted(INSTALL_FILES):
            path = PACKAGE / name
            if path.resolve() != path:
                raise ValueError(f"Unexpected symlink {path}")
            entry = ZipInfo(path.relative_to(ROOT).as_posix(), (1980, 1, 1, 0, 0, 0))
            entry.create_system = 3
            entry.external_attr = (stat.S_IFREG | 0o644) << 16
            bundle.writestr(entry, path.read_bytes())
    verify_archive(archive)
    digest = sha256(archive.read_bytes()).hexdigest()
    archive.with_suffix(".zip.sha256").write_text(f"{digest}  {archive.name}\n", encoding="ascii")
    return archive, digest


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "dist")
    parser.add_argument("--verify", type=Path, metavar="ZIP")
    args = parser.parse_args()
    if args.verify:
        verify_archive(args.verify)
        print(f"Verified install archive {args.verify}")
    else:
        archive, digest = build(args.output)
        print(f"{digest}  {archive}")
