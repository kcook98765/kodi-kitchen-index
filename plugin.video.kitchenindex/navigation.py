"""Open native directories while preserving the return point in a custom window."""
from urllib.parse import parse_qs, urlencode, urlsplit

import xbmc

BASE = "plugin://plugin.video.kitchenindex/"
BACK = (9, 10, 92)
VIDEOS = 10025
FULLSCREEN_VIDEO = 12005


def route(view, **values):
    return BASE + "?" + urlencode(dict(view=view, **values))


def location():
    path = urlsplit(xbmc.getInfoLabel("Container.FolderPath"))
    return path.scheme, path.netloc, path.path.rstrip("/"), parse_qs(path.query)


def open_directory(target):
    parent = location()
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
