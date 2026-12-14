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
from profile_index import HostedInstall, check_cancelled, profile_writer

NAME = "Kitchen Index"
AUTO = "auto_update_food_packs"
CHECK_FILE = "hosted-food-pack-check.v1.json"
CHECK_LIMIT = 512
DAY, RETRY = 86400, 3600
AUTO_BATCH = 2
PRIVACY = ("GitHub receives requests for the public catalog and pack files. "
           "Kitchen Index matches your Food library on this device.")
MATCH_NOTE = "A matching series may not have matching episodes in your library."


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

    def apply(self, entries, cancelled, *, background=False, progress_update=None):
        # One explicit batch can cover the whole bounded catalog. Each HTTP
        # request still has its own timeout, and the dialog remains cancellable.
        stop = monotonic() + 30 if background else None
        installed, future_only, attempted, failures = 0, 0, 0, []

        def canceled():
            return cancelled() or (stop is not None and monotonic() >= stop)

        for entry in (entries[:AUTO_BATCH] if background else entries):
            if canceled():
                break
            if progress_update is not None:
                progress_update(attempted, len(entries))
            attempted += 1
            try:
                payload = self.transport.get(entry.asset, entry.length, canceled)
                result = self.store.install_hosted(entry, payload, canceled)
                installed += bool(result)
                future_only += result == HostedInstall.FUTURE_ONLY
            except (ValueError, OSError, sqlite3.Error) as exc:
                if canceled():
                    attempted -= 1
                    break
                failures.append(f"{entry.series}: {exc if isinstance(exc, ValueError) else 'Could not save the pack.'}")
        return installed, len(entries) - attempted, tuple(failures), future_only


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
        changed, deferred, failures, _ = client.apply(entries, disabled, background=True)
        if warnings or failures:
            xbmc.log(f"{NAME} kept prior Food pack revisions for {len(warnings) + len(failures)} series.",
                     xbmc.LOGWARNING)
        elif checked and not deferred and not disabled():
            # Once caught up, check daily. Resume a partial batch or retry a
            # failed attempt after an hour, on the next eligible open.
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
def progress(message, *, report=False):
    dialog = xbmcgui.DialogProgress()
    monitor = xbmc.Monitor()
    dialog.create(NAME, message)
    try:
        cancelled = lambda: monitor.abortRequested() or dialog.iscanceled()
        if report:
            yield cancelled, lambda step, count: dialog.update(
                step * 100 // count, f"Validating and applying pack {step + 1} of {count}…")
        else:
            yield cancelled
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
                                                 f"Auto-update installed packs · {'On' if enabled else 'Off'}",
                                                 "Installed pack revisions"])
    if choice == 3:
        if enabled or dialog.yesno(NAME, PRIVACY + " Check installed packs when Kitchen Index opens?"):
            addon.setSettingBool(AUTO, not enabled)
        return
    client = PackClient(store, transport)
    try:
        if choice not in (0, 1, 2, 4):
            return
        revisions = installed_packs(store.path).revisions
        if choice == 4:
            if revisions:
                dialog.select("Installed revisions", [f"TVDB {series} · r{pair[0]}"
                                                        for series, pair in sorted(revisions.items())])
            else:
                dialog.notification(NAME, "No Food packs installed from GitHub.")
            return
        with progress("Checking public Food packs…") as cancelled:
            available, warnings, _ = client.available(cancelled, installed_only=choice == 2)
            if cancelled():
                return
        if warnings:
            dialog.ok(NAME, "Rejected a rollback or inconsistent revision for TVDB series " + ", ".join(warnings[:8]))
        if not available:
            dialog.notification(NAME, "No new or updated packs match your Food series.")
            return
        if choice == 0:
            labels = []
            for pack in available:
                title = pack.title.replace("[", "(").replace("]", ")")
                prior = revisions.get(pack.series)
                revision = f"r{prior[0]} → r{pack.revision}" if prior else f"New · r{pack.revision}"
                labels.append(f"{title} · {revision} · {pack.count} pack episodes")
            picked = dialog.multiselect("Choose matching series packs", labels)
            if not picked:
                return
            available = tuple(available[pos] for pos in picked)
        if not dialog.yesno(NAME, f"Download {len(available)} Food pack(s)? {MATCH_NOTE} {PRIVACY}"):
            return
        with progress("Validating and applying Food packs…", report=True) as (cancelled, update):
            changed, deferred, failures, future_only = client.apply(available, cancelled, progress_update=update)
        if failures:
            dialog.ok(NAME, "Some Food packs were kept unchanged.\n" + "\n".join(failures[:3]))
        suffix = f" {deferred} still available. Open Food packs to continue." if deferred else ""
        note = f" {future_only} updated pack(s) have no new local episode matches yet." if future_only else ""
        dialog.notification(NAME, f"Imported or updated {changed} pack(s).{note}{suffix}")
    except ValueError as exc:
        dialog.notification(NAME, str(exc))
    except (OSError, sqlite3.Error):
        dialog.notification(NAME, "Could not check Food packs. Your existing index is still available.")
