"""Optional Food pack actions and the opt-in check on opening Kitchen Index."""
from contextlib import contextmanager
import json
import sqlite3
from time import monotonic, time

import xbmc
import xbmcgui

from kitchen import write_local
from pack_catalog import CATALOG_ASSET, CATALOG_LIMIT, encode, installed_packs, local_series, plan, read_catalog
from pack_transport import configured_transport
from profile_index import check_cancelled, profile_writer

NAME = "Kitchen Index"
AUTO = "auto_update_food_packs"
CHECK_FILE = "hosted-food-pack-check.v1.json"
CHECK_LIMIT = 512
DAY, RETRY = 86400, 3600
MANUAL_BATCH, AUTO_BATCH = 8, 2
PRIVACY = ("GitHub receives requests for the public catalog and pack files. "
           "Kitchen Index matches your Food library on this device.")


class PackClient:
    def __init__(self, store, transport):
        self.store = store
        self.transport = transport

    def available(self, cancelled, installed_only=False):
        check_cancelled(cancelled)
        revisions = installed_packs(self.store.path).revisions
        local = local_series(self.store.call, cancelled)
        if not local or (installed_only and not local.intersection(revisions)):
            return (), (), False
        catalog = read_catalog(self.transport.get(CATALOG_ASSET, CATALOG_LIMIT, cancelled))
        updates, warnings = plan(catalog, revisions, local, selected=catalog, auto=installed_only, enabled=True)
        return tuple(sorted(updates, key=lambda pack: (pack.title.casefold(), pack.series))), warnings, True

    def apply(self, entries, cancelled, *, background=False):
        limit, seconds = (AUTO_BATCH, 30) if background else (MANUAL_BATCH, 90)
        stop = monotonic() + seconds
        installed, attempted, failures = 0, 0, []

        def canceled():
            return cancelled() or monotonic() >= stop

        for entry in entries[:limit]:
            if canceled():
                break
            attempted += 1
            try:
                payload = self.transport.get(entry.asset, entry.length, canceled)
                installed += self.store.install_hosted(entry, payload, canceled)
            except (ValueError, OSError, sqlite3.Error) as exc:
                if canceled():
                    attempted -= 1
                    break
                failures.append(f"{entry.series}: {exc if isinstance(exc, ValueError) else 'Could not save the pack.'}")
        return installed, len(entries) - attempted, tuple(failures)


def check_stamp(path):
    try:
        with path.open("rb") as handle:
            payload = handle.read(CHECK_LIMIT + 1)
    except FileNotFoundError:
        return 0, 0
    data = json.loads(payload) if len(payload) <= CHECK_LIMIT else None
    if (not isinstance(data, list) or len(data) != 2 or
            any(type(value) is not int or not 0 <= value <= 2**53 for value in data) or data[1] > data[0]):
        raise ValueError("Invalid automatic Food pack check state.")
    return tuple(data)


def claim_check(profile, now, cancelled):
    with profile_writer(profile):
        check_cancelled(cancelled)
        path = profile / CHECK_FILE
        last, successful = check_stamp(path)
        if (last and 0 <= now - last < RETRY) or (successful and 0 <= now - successful < DAY):
            return False
        write_local(path, encode([now, successful if successful <= now else 0]), CHECK_LIMIT, cancelled)
        return True


def automatic_check(addon, store, transport=None, clock=time):
    """Return a one-shot worker callback only when an official source is enabled."""
    if not addon.getSettingBool(AUTO):
        return None
    transport = transport if transport is not None else configured_transport()
    if transport is None:
        return None

    def update(cancelled):
        def disabled():
            return cancelled() or not addon.getSettingBool(AUTO)

        if disabled() or not installed_packs(store.path).revisions:
            return False
        now = int(clock())
        if not claim_check(store.path, now, disabled):
            return False
        client = PackClient(store, transport)
        entries, warnings, checked = client.available(disabled, installed_only=True)
        changed, _, failures = client.apply(entries, disabled, background=True)
        if warnings or failures:
            xbmc.log(f"{NAME} kept prior Food pack revisions for {len(warnings) + len(failures)} series.",
                     xbmc.LOGWARNING)
        elif checked and not disabled():
            # A valid catalog check is daily, even if another open is needed to
            # process further assets. A failed attempt backs off for an hour.
            try:
                with profile_writer(store.path, 2):
                    path = store.path / CHECK_FILE
                    if check_stamp(path)[0] == now:
                        write_local(path, encode([now, now]), CHECK_LIMIT, disabled)
            except (OSError, ValueError, sqlite3.Error):
                # A timestamp write must not hide episode data already committed.
                if not disabled():
                    xbmc.log(f"{NAME} could not save the automatic Food pack check time.", xbmc.LOGWARNING)
        return bool(changed)

    return update


@contextmanager
def progress(message):
    dialog = xbmcgui.DialogProgress()
    monitor = xbmc.Monitor()
    dialog.create(NAME, message)
    try:
        yield lambda: monitor.abortRequested() or dialog.iscanceled()
    finally:
        dialog.close()


def pack_menu(addon, store, transport=None):
    transport = transport if transport is not None else configured_transport()
    dialog = xbmcgui.Dialog()
    if transport is None:
        dialog.ok(NAME, "Food pack downloads are unavailable until an official catalog is configured.")
        return
    enabled = addon.getSettingBool(AUTO)
    choice = dialog.select("Food packs on GitHub", ["Browse matching packs", "Download all matching packs",
                                                 "Check installed packs for updates",
                                                 f"Auto-update installed packs · {'On' if enabled else 'Off'}"])
    if choice == 3:
        if enabled or dialog.yesno(NAME, PRIVACY + " Check installed packs when Kitchen Index opens?"):
            addon.setSettingBool(AUTO, not enabled)
        return
    if choice not in (0, 1, 2):
        return
    client = PackClient(store, transport)
    try:
        with progress("Checking public Food packs…") as cancelled:
            available, warnings, _ = client.available(cancelled, installed_only=choice == 2)
            if cancelled():
                return
        if warnings:
            dialog.ok(NAME, "Rejected a rollback or inconsistent revision for TVDB series " + ", ".join(warnings[:8]))
        if not available:
            dialog.notification(NAME, "No matching Food pack downloads are available.")
            return
        if choice == 0:
            labels = [f"{pack.title.replace('[', '(').replace(']', ')')} · TVDB {pack.series} · r{pack.revision}"
                      for pack in available]
            picked = dialog.multiselect("Choose Food packs", labels)
            if not picked:
                return
            available = tuple(available[pos] for pos in picked)
        else:
            count = min(MANUAL_BATCH, len(available))
            if not dialog.yesno(NAME, f"Download {count} matching Food pack(s)? " + PRIVACY):
                return
        with progress("Validating and applying Food packs…") as cancelled:
            changed, deferred, failures = client.apply(available, cancelled)
        if failures:
            dialog.ok(NAME, "Some Food packs were kept unchanged.\n" + "\n".join(failures[:3]))
        suffix = f" {deferred} still available. Open Food packs to continue." if deferred else ""
        dialog.notification(NAME, f"Updated {changed} Food pack(s).{suffix}")
    except ValueError as exc:
        dialog.notification(NAME, str(exc))
    except (OSError, sqlite3.Error):
        dialog.notification(NAME, "Could not check Food packs. Your existing index is still available.")
