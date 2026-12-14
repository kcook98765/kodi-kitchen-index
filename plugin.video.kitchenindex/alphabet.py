"""Optional remote-friendly alphabet picker; results stay native Kodi lists."""
from pathlib import Path
from urllib.parse import urlencode

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

from addon import DICT, displayed_index
from kitchen import group_terms, load_index
from personal import read_links


class Alphabet(xbmcgui.WindowXMLDialog):
    groups = ()
    choice = None

    def onInit(self):
        strip = self.getControl(100)
        strip.addItems([xbmcgui.ListItem(label=letter, label2=str(len(terms)))
                        for letter, terms in self.groups])
        self.setFocusId(100)

    def onClick(self, control_id):
        if control_id == 100:
            position = self.getControl(100).getSelectedPosition()
            if 0 <= position < len(self.groups):
                self.choice = self.groups[position][0]
                self.close()
        elif control_id == 101:
            self.close()

    def onAction(self, action):
        if action.getId() in (9, 10, 92):
            self.close()


def main():
    addon = xbmcaddon.Addon("plugin.video.kitchenindex")
    base = Path(xbmcvfs.translatePath(addon.getAddonInfo("path")))
    profile = Path(xbmcvfs.translatePath(addon.getAddonInfo("profile")))
    show_empty = addon.getSettingBool("show_terms_without_matches")
    personal = read_links(profile)
    index, _ = displayed_index(profile, load_index(profile / "index.json", DICT, personal), show_empty, personal)
    groups = tuple(group_terms(index, show_empty).items())
    if not groups:
        return
    dialog = Alphabet("KitchenAlphabet.xml", str(base), "default", "720p")
    dialog.groups = groups
    dialog.doModal()
    letter = dialog.choice
    del dialog
    if letter:
        target = "plugin://plugin.video.kitchenindex/?" + urlencode({"view": "letter", "value": letter})
        xbmc.executebuiltin(f"Container.Update({target})")


if __name__ == "__main__":
    main()
