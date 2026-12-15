"""Open native directories while preserving the return point in a custom window."""
from urllib.parse import parse_qs, urlencode, urlsplit

import xbmc
import xbmcgui

BASE = "plugin://plugin.video.kitchenindex/"
BACK = (9, 10, 92)
VIDEOS = 10025
FULLSCREEN_VIDEO = 12005
VIDEO_ADDONS = ("addons", "sources", "/video", {})
HOME_DIRECTORY = ("plugin", "plugin.video.kitchenindex", "", {})
HOME_ENTRY = "KitchenIndex.DirectHomeEntry"
HOME_OPEN = "KitchenIndex.HomeOpen"
HOME_RETURN = "KitchenIndex.HomeReturnFrom"


def route(view, **values):
    return BASE + "?" + urlencode(dict(view=view, **values))


def location():
    return directory_path(xbmc.getInfoLabel("Container.FolderPath"))


def directory_path(url):
    path = urlsplit(url)
    return path.scheme, path.netloc, path.path.rstrip("/"), parse_qs(path.query)


def from_video_addons():
    return xbmcgui.getCurrentWindowId() == VIDEOS and location() == VIDEO_ADDONS


def direct_home_directory(entry):
    return (xbmcgui.getCurrentWindowId() == VIDEOS and location() == HOME_DIRECTORY
            and xbmc.getInfoLabel(f"Container.Property({HOME_ENTRY})") == entry)


def returning_home_entry():
    if xbmcgui.getCurrentWindowId() != VIDEOS:
        return None
    videos = xbmcgui.Window(VIDEOS)
    entry = videos.getProperty(HOME_OPEN)
    if not entry or entry == "1":
        return None
    # Kodi can fetch the uncached Home root again on Back from native results,
    # or refresh the current directory after playback changes the library.
    target = videos.getProperty(HOME_RETURN)
    if direct_home_directory(entry) or (target and location() == directory_path(target)):
        return entry


def wait_for_direct_home(entry, monitor):
    # RunScript can start before Kodi has installed the plugin's file list.
    for _ in range(40):
        if monitor.abortRequested() or xbmcgui.getCurrentWindowId() != VIDEOS:
            return False
        current = location()
        if current == HOME_DIRECTORY:
            return direct_home_directory(entry)
        if current != VIDEO_ADDONS or monitor.waitForAbort(.05):
            return False
    return False


def leave_direct_home(entry, monitor):
    if (entry and not monitor.abortRequested()
            and xbmc.getCondVisibility("Window.IsModalDialogTopmost(KitchenHome.xml)")
            and xbmcgui.getCurrentWindowId() == VIDEOS and location() == HOME_DIRECTORY):
        marker = xbmc.getInfoLabel(f"Container.Property({HOME_ENTRY})")
        if marker != entry:
            # Kodi can replace an uncached root list on playback stop. The active
            # owning script still has its launch token even if the file list lost it.
            if marker or xbmcgui.Window(VIDEOS).getProperty(HOME_OPEN) != entry:
                return
        # Keep Home modal during dispatch so a queued Back cannot hit the listing.
        # Target Kodi's native parent-folder action, which preserves selection history.
        xbmc.executebuiltin("Action(ParentFolder,videos)", True)


def open_directory(target):
    parent = location()
    videos = xbmcgui.Window(VIDEOS)
    entry = videos.getProperty(HOME_OPEN)
    track_return = entry and entry != "1" and direct_home_directory(entry)
    if track_return:
        videos.setProperty(HOME_RETURN, target)
    try:
        return wait_for_directory(target, parent)
    finally:
        if track_return:
            videos.clearProperty(HOME_RETURN)


def wait_for_directory(target, parent):
    xbmc.executebuiltin(f"Container.Update({target})")
    monitor = xbmc.Monitor()
    # Container.Update is asynchronous. Wait for the destination before
    # treating a return to the original directory as Back.
    for _ in range(120):
        if monitor.waitForAbort(0.1):
            return
        if location() != parent:
            break
    else:
        return xbmc.getCondVisibility(f"Window.IsActive({VIDEOS})") and location() == parent

    while not monitor.waitForAbort(0.15):
        if xbmc.getCondVisibility(f"Window.IsActive({VIDEOS})"):
            current = location()
            if current == parent:
                return True
            if current[1] != "plugin.video.kitchenindex":
                return
        elif not (xbmc.getCondVisibility(f"Window.IsActive({FULLSCREEN_VIDEO})")
                                or xbmc.getCondVisibility("Window.IsVisible(videos)")):
            return
