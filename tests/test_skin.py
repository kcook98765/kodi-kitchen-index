import importlib.util
from pathlib import Path
import sys
from unittest import TestCase
from unittest.mock import MagicMock, patch
from xml.etree import ElementTree


SKIN = Path(__file__).resolve().parents[1] / "plugin.video.kitchenindex/resources/skins/default/720p"


class SkinTests(TestCase):
    def test_index_panes_render_only_in_term_context_without_hidden_focus(self):
        root = ElementTree.parse(SKIN / "KitchenAlphabet.xml")
        terms = root.find(".//control[@id='110']")
        panes = root.find("./controls/control[@id='124']")
        context = "Control.HasFocus(110) | Control.HasFocus(120)"
        self.assertEqual(terms.findtext("visible"),
                         context + " | String.IsEqual(Window.Property(KitchenIndexEnterTerms),1)")
        self.assertNotIn("allowhiddenfocus", terms.find("visible").attrib)
        self.assertEqual(terms.findtext("onright"), "110")
        self.assertEqual(terms.findtext("ondown"), "104")
        self.assertEqual(panes.findtext("visible"), context)
        self.assertEqual([c.get("id") for c in panes.findall("control[@id]")], ["121", "123", "120", "122"])
        entry_action = "SetProperty(KitchenIndexBrowseTerms,1)"
        self.assertEqual(root.findtext(".//control[@id='100']/ondown"), entry_action)
        self.assertEqual(root.findtext(".//control[@id='100']/onup"), "104")
        for ident in (101, 103, 104):
            enter, stay = root.findall(f".//control[@id='{ident}']/onup")
            self.assertEqual((enter.get("condition"), enter.text, stay.text),
                             ("Control.IsVisible(100)", entry_action, str(ident)))

    def test_native_episode_item_preserves_rich_art_and_falls_back_to_parent_slots(self):
        modules = {name: MagicMock() for name in ("xbmc", "xbmcaddon", "xbmcgui", "xbmcplugin", "xbmcvfs")}
        spec = importlib.util.spec_from_file_location("kodi_art_under_test", SKIN.parents[3] / "addon.py")
        addon = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, modules):
            spec.loader.exec_module(addon)
        rich = {"thumb": "thumb.jpg", "season.poster": "season.jpg", "tvshow.poster": "show.jpg",
                "fanart": "episode-fanart.jpg", "tvshow.fanart": "show-fanart.jpg",
                "season.landscape": "landscape.jpg", "tvshow.banner": "banner.jpg",
                "tvshow.clearlogo": "logo.png", "season.clearart": "season-clearart.png"}
        row = {"episodeid": 1, "file": "/fixture.mp4", "title": "Fixture"}
        item = addon.episode_item(dict(row, art={**rich, "poster": "", "invalid": None}))
        item.setArt.assert_called_once_with({**rich, "poster": "season.jpg", "landscape": "landscape.jpg",
                                             "banner": "banner.jpg", "clearlogo": "logo.png"})
        item.setArt.reset_mock()
        addon.episode_item(row)
        item.setArt.assert_not_called()

    def test_alphabet_layouts_center_only_letters_and_terms_have_counts(self):
        root = ElementTree.parse(SKIN / "KitchenAlphabet.xml")
        self.assertEqual(root.findtext("./controls/control/texture"), "kitchen-index-window-background.jpg")
        strip = root.find(".//control[@id='100']")
        terms = root.find(".//control[@id='110']")
        for layout in ("itemlayout", "focusedlayout"):
            labels = strip.findall(f"{layout}/control[@type='label']")
            self.assertTrue(labels)
            for label in labels:
                self.assertEqual(label.findtext("label"), "$INFO[ListItem.Label]")
                self.assertEqual(label.findtext("align"), "center")
                self.assertEqual(label.findtext("aligny"), "center")
            self.assertIn("$INFO[ListItem.Label2]", [n.text for n in terms.findall(f"{layout}/control/label")])

    def test_home_navigation_keeps_hidden_shelves_out_of_dpad_path(self):
        root = ElementTree.parse(SKIN / "KitchenHome.xml")
        self.assertEqual(root.findtext("./controls/control/texture"), "hero.jpg")
        self.assertEqual(root.findtext("defaultcontrol"), "101")
        self.assertEqual([c.findtext("label") for c in root.findall(".//control[@type='button']")],
                         ["Browse Index", "Search", "More"])
        for control_id in (101, 102, 104, 110, 111):
            down, fallback = root.findall(f".//control[@id='{control_id}']/ondown")
            self.assertEqual(down.attrib["condition"], f"Control.IsVisible({down.text})")
            self.assertEqual(fallback.text, str(control_id))
        for control_id in (110, 111, 112):
            listing = root.find(f".//control[@id='{control_id}']")
            self.assertEqual(listing.findtext("orientation"), "horizontal")
            for layout in ("itemlayout", "focusedlayout"):
                images = {c.findtext("texture"): c for c in listing.findall(f"{layout}/control[@type='image']")}
                native = images["$INFO[ListItem.Property(ShelfArt)]"]
                fallback = images["kitchen-index-poster-fallback.jpg"]
                self.assertEqual(native.findtext("aspectratio"), "keep")
                self.assertEqual(native.findtext("visible"), "!String.IsEmpty(ListItem.Property(ShelfArt))")
                self.assertEqual(fallback.findtext("aspectratio"), "keep")
                self.assertEqual(fallback.findtext("visible"),
                                 "!String.IsEqual(ListItem.Property(ShelfAction),1) + "
                                 "String.IsEmpty(ListItem.Property(ShelfArt))")
