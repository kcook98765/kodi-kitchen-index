import importlib.util
from pathlib import Path
import sys
from unittest import TestCase
from unittest.mock import MagicMock, patch
from xml.etree import ElementTree


SKIN = Path(__file__).resolve().parents[1] / "plugin.video.kitchenindex/resources/skins/default/720p"


class SkinTests(TestCase):
    def test_navigation_buttons_leave_margins_with_existing_fonts(self):
        home = ElementTree.parse(SKIN / "KitchenHome.xml")
        index = ElementTree.parse(SKIN / "KitchenAlphabet.xml")
        for skin, minimum_widths, font, left_margin, right_margin in (
                (home, (180, 140, 110), "font13", 281, 765),
                (index, (180, 134, 70), "font12", 42, 450)):
            buttons = skin.findall("./controls/control[@type='button']")
            self.assertEqual(len(buttons), len(minimum_widths))
            right = left_margin - 5
            for button, minimum_width in zip(buttons, minimum_widths):
                left, width = (int(button.findtext(tag)) for tag in ("left", "width"))
                self.assertEqual(button.findtext("font"), font)
                self.assertGreaterEqual(width, minimum_width)
                self.assertGreaterEqual(left - right, 5)
                right = left + width
            self.assertLessEqual(right, right_margin)
        status = home.find("./controls/control[@id='109']")
        self.assertGreater(int(status.findtext("left")), 765)

    def test_terms_stay_visible_but_episode_pane_requires_term_context(self):
        root = ElementTree.parse(SKIN / "KitchenAlphabet.xml")
        terms = root.find(".//control[@id='110']")
        panes = root.find("./controls/control[@id='124']")
        context = "Control.HasFocus(110) | Control.HasFocus(120)"
        self.assertIsNone(terms.find("visible"))
        self.assertIsNone(root.find(".//control[@id='113']/visible"))
        self.assertEqual(terms.findtext("onright"), "110")
        self.assertEqual(terms.findtext("ondown"), "104")
        self.assertEqual(panes.findtext("visible"), context)
        self.assertEqual([c.get("id") for c in panes.findall("control[@id]")], ["121", "123", "120", "122", "125"])
        hint = panes.find("./control[@id='125']")
        self.assertEqual(hint.findtext("visible"), "Control.HasFocus(110) + Control.IsVisible(120)")
        self.assertIn("Right · Preview episodes", hint.findtext("label"))
        self.assertIn("OK · Full Kodi results", hint.findtext("label"))
        self.assertEqual(root.findtext(".//control[@id='100']/ondown"), "110")
        self.assertEqual(root.findtext(".//control[@id='100']/onup"), "104")
        for ident in (101, 103, 104):
            enter, stay = root.findall(f".//control[@id='{ident}']/onup")
            self.assertEqual((enter.get("condition"), enter.text, stay.text),
                             ("Control.IsVisible(110)", "110", str(ident)))
        scroll = panes.find("./control[@id='122']/autoscroll")
        self.assertEqual((scroll.attrib, scroll.text),
                         ({"delay": "4500", "time": "1100"}, "Control.HasFocus(120)"))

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
        self.assertEqual(root.findtext("./controls/control/texture"), "kitchen-index-illustrated-backdrop.jpg")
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

    def test_index_background_is_full_bleed_with_one_translucent_veil(self):
        root = ElementTree.parse(SKIN / "KitchenAlphabet.xml")
        controls = root.findall("./controls/control")
        art, veil = controls[:2]
        for layer in (art, veil):
            self.assertEqual([layer.findtext(k) for k in ("left", "top", "width", "height")],
                             ["0", "0", "1280", "720"])
        self.assertTrue((SKIN.parent / "media" / art.findtext("texture")).is_file())
        shade = veil.find("texture")
        self.assertEqual(shade.text, "panel.png")
        self.assertTrue(0x40 <= int(shade.attrib["colordiffuse"][:2], 16) <= 0xbc)
        pane = root.find(".//control[@id='124']/control/texture")
        self.assertTrue(0x40 <= int(pane.attrib["colordiffuse"][:2], 16) <= 0xbc)
        self.assertFalse(any(c.get("type") == "image" and c.findtext("height") == "720"
                             for c in controls[2:]))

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
            self.assertEqual(int(listing.findtext("onup")), control_id - 1 if control_id > 110 else 101)
            for layout in ("itemlayout", "focusedlayout"):
                images = {c.findtext("texture"): c for c in listing.findall(f"{layout}/control[@type='image']")}
                native = images["$INFO[ListItem.Property(ShelfArt)]"]
                fallback = images["kitchen-index-poster-fallback.jpg"]
                self.assertEqual(native.findtext("aspectratio"), "keep")
                self.assertEqual(native.findtext("visible"), "!String.IsEmpty(ListItem.Property(ShelfArt))")
                self.assertEqual(fallback.findtext("aspectratio"), "keep")
                self.assertGreater(int(native.findtext("height")), int(native.findtext("width")))
                self.assertEqual(fallback.findtext("visible"), "String.IsEmpty(ListItem.Property(ShelfAction))")
                labels = {c.findtext("label"): c for c in listing.findall(f"{layout}/control[@type='label']")}
                series, title, code = [labels[f"$INFO[ListItem.Property(Shelf{key})]"]
                                       for key in ("Series", "Title", "Code")]
                for first, second in zip((native, series, title), (series, title, code)):
                    self.assertLessEqual(int(first.findtext("top")) + int(first.findtext("height")),
                                         int(second.findtext("top")))
        group = root.find("./controls/control[@type='group']")
        third = group.find("control[@id='112']")
        third_bottom = int(third.findtext("top")) + int(third.findtext("height"))
        slide = group.find("animation")
        self.assertEqual(slide.get("condition"), "Control.HasFocus(112)")
        self.assertGreater(third_bottom, 720)
        self.assertLessEqual(third_bottom + int(slide.get("end").split(",")[1]), 720)
        hint = root.find("./controls/control[@id='130']")
        self.assertEqual(hint.findtext("visible"), "Control.IsVisible(112) + !Control.HasFocus(112)")
        second = group.find("control[@id='111']")
        self.assertGreaterEqual(int(hint.findtext("top")),
                                int(second.findtext("top")) + int(second.findtext("height")))
