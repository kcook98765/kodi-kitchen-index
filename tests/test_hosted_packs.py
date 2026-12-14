from dataclasses import replace
from hashlib import sha256
from http.client import HTTPResponse
from importlib.util import module_from_spec, spec_from_file_location
from io import BytesIO
import json
import os
from pathlib import Path
import socket
import ssl
import sys
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic
from types import SimpleNamespace
from unittest import TestCase, mock

from edits import fingerprint, overlay, read_edits, write_edit
from pack_catalog import (CATALOG_ASSET, CATALOG_LIMIT, INSTALLED_FILE, installed_packs,
                          local_series, plan, read_catalog, validate_payload)
from pack_transport import HOST, HttpsTransport, PackDownloadError, configured_transport, public_addresses, tls_context
import profile_index
from profile_index import INDEX, PENDING, HostedInstall, ProfileIndex
from seeds import SEED_FILE, seed_bytes
from test_profile_index import Library, PACKAGE, SHOW, record, row
from test_seeds import kodi_addon

OTHER = {"tvshowid": 30, "genre": ["Cooking"], "uniqueid": {"tvdb": "9003"}}
SERIES = SHOW["uniqueid"]["tvdb"]
OTHER_SERIES = OTHER["uniqueid"]["tvdb"]


def catalog(*entries):
    return json.dumps({"format": "kitchen-index-catalog-v1", "packs": entries}).encode()


def asset(revision, *records, series=SERIES):
    raw = seed_bytes(records)
    digest = sha256(raw).hexdigest()
    entry = {"series_ids": {"tvdb": series}, "revision": revision, "title": "Synthetic cooking show",
             "asset": f"tvdb-{series}-{digest[:16]}.json", "sha256": digest, "bytes": len(raw),
             "episode_count": len(records)}
    return entry, raw


def entry_from(entry):
    return read_catalog(catalog(entry))[entry["series_ids"]["tvdb"]]


class FixtureTransport:
    def __init__(self, *releases):
        self.calls = []
        self.files = {entry["asset"]: raw for entry, raw in releases}
        self.files[CATALOG_ASSET] = catalog(*(entry for entry, _ in releases))

    def get(self, name, limit, cancelled):
        assert not cancelled()
        self.calls.append((name, limit))
        return self.files[name]


class HostedLibrary(Library):
    def __init__(self):
        super().__init__()
        self.rows.append(row(30, "Pantry showcase", show=OTHER))

    def __call__(self, method, **params):
        if method == "VideoLibrary.GetTVShows":
            result = super().__call__(method, **params)
            result["tvshows"].append(dict(OTHER, episode=1))
            result["limits"].update(end=3, total=3)
            return result
        if params.get("tvshowid") == OTHER["tvshowid"]:
            self.reads.append((method, params))
            assert method == "VideoLibrary.GetEpisodes"
            return {"episodes": [self.rows[-1]], "limits": {"start": 0, "end": 1, "total": 1}}
        return super().__call__(method, **params)


class CatalogTests(TestCase):
    def test_plans_only_local_requested_and_strictly_new_revisions(self):
        a, raw = asset(2, record(row(1, "Dinner"), "Fixture flavor"))
        b, _ = asset(1, record(row(30, "Pantry showcase", show=OTHER), "Second flavor", show=OTHER),
                     series=OTHER_SERIES)
        packs = read_catalog(catalog(a, b))
        self.assertEqual(plan(packs, {}, [SERIES], selected=packs), ((packs[SERIES],), ()))
        tracked = {SERIES: (1, "0" * 64)}
        self.assertEqual(plan(packs, tracked, packs, auto=True), ((), ()))
        self.assertEqual(plan(packs, tracked, packs, auto=True, enabled=True), ((packs[SERIES],), ()))
        for prior in ((2, "0" * 64), (3, a["sha256"]), (1, a["sha256"])):
            self.assertEqual(plan(packs, {SERIES: prior}, [SERIES], selected=packs), ((), (SERIES,)))
        self.assertEqual(plan(packs, {SERIES: (2, a["sha256"])}, [SERIES], selected=packs), ((), ()))
        self.assertEqual(validate_payload(packs[SERIES], raw).terms, {"Fixture flavor"})

    def test_catalog_and_payload_reject_invalid_or_private_data(self):
        a, raw = asset(1, record(row(1, "Dinner"), "Fixture flavor"))
        for data in (catalog(a, a), catalog(dict(a, asset="https://127.0.0.1/file.json")),
                     catalog(dict(a, asset="../file.json")), catalog(dict(a, revision=True)),
                     catalog(dict(a, bytes=2 * 1024**2 + 1)), b" " * (CATALOG_LIMIT + 1),
                     b'{"format":"first","format":"second","packs":[]}'):
            with self.subTest(data=data[:100]), self.assertRaises(ValueError):
                read_catalog(data)
        entry = entry_from(a)
        for invalid in (raw[:-1], b"x" + raw[1:]):
            with self.assertRaisesRegex(ValueError, "checksum or size"):
                validate_payload(entry, invalid)
        with self.assertRaisesRegex(ValueError, "episode count"):
            validate_payload(replace(entry, count=2), raw)
        valid = record(row(1, "Dinner"), "Fixture flavor")
        for bad in (dict(valid, show_ids={"tvdb": OTHER_SERIES}),
                    dict(valid, episode_ids={"imdb": "tt1234567"}),
                    dict(valid, title_key="invalid"), dict(valid, file="/private/library"),
                    dict(valid, terms=["/private/library"]), dict(valid, terms=["One", "One"])):
            descriptor, payload = asset(1, bad)
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate_payload(entry_from(descriptor), payload)

    def test_series_matching_ignores_non_food_non_tvdb_and_duplicate_series(self):
        shows = [SHOW, dict(SHOW, tvshowid=9),
                 {"tvshowid": 10, "genre": ["Food"], "uniqueid": {"tmdb": "123"}},
                 {"tvshowid": 11, "genre": ["Travel"], "uniqueid": {"tvdb": "9002"}}, OTHER]
        rpc = mock.Mock(return_value={"tvshows": shows, "limits": {"start": 0, "end": 5, "total": 5}})
        self.assertEqual(local_series(rpc, lambda: False), {OTHER_SERIES})
        self.assertEqual(rpc.call_args.kwargs["properties"], ["genre", "uniqueid"])


class TransportTests(TestCase):
    def test_windows_uses_only_kodi_ca_and_ignores_inherited_tls_key_logging(self):
        ca = r"C:\Kodi\system\certs\cacert.pem"
        vfs = SimpleNamespace(translatePath=mock.Mock(return_value=ca))
        with mock.patch("pack_transport.sys.platform", "win32"), \
             mock.patch.dict(sys.modules, {"xbmcvfs": vfs}), \
             mock.patch.dict(os.environ, {"SSLKEYLOGFILE": "must-not-open.txt"}), \
             mock.patch("pack_transport.isfile", return_value=True) as exists, \
             mock.patch("pack_transport.ssl.SSLContext") as context_factory, \
             mock.patch("pack_transport.ssl.create_default_context") as default_context:
            ctx = tls_context()
            self.assertIs(ctx, context_factory.return_value)
            vfs.translatePath.assert_called_once_with("special://xbmc/system/certs/cacert.pem")
            exists.assert_called_once_with(ca)
            context_factory.assert_called_once_with(ssl.PROTOCOL_TLS_CLIENT)
            ctx.load_verify_locations.assert_called_once_with(cafile=ca)
            self.assertEqual(ctx.verify_mode, ssl.CERT_REQUIRED)
            self.assertIs(ctx.check_hostname, True)
            self.assertNotIn("keylog_filename", vars(ctx))
            self.assertEqual(os.environ["SSLKEYLOGFILE"], "must-not-open.txt")
            default_context.assert_not_called()

    def test_windows_bundle_failure_aborts_before_dns_and_never_falls_back(self):
        ca = r"C:\Kodi\system\certs\cacert.pem"
        for available in (False, True):
            vfs = SimpleNamespace(translatePath=mock.Mock(return_value=ca))
            with self.subTest(available=available), \
                 mock.patch("pack_transport.sys.platform", "win32"), \
                 mock.patch.dict(sys.modules, {"xbmcvfs": vfs}), \
                 mock.patch("pack_transport.isfile", return_value=available), \
                 mock.patch("pack_transport.public_addresses") as addresses, \
                 mock.patch("pack_transport.ssl.SSLContext") as context_factory, \
                 mock.patch("pack_transport.ssl.create_default_context") as default_context:
                load = context_factory.return_value.load_verify_locations
                load.side_effect = OSError("bad PEM")
                with self.assertRaisesRegex(PackDownloadError, "Could not load Kodi's HTTPS certificates"):
                    configured_transport().get(CATALOG_ASSET, CATALOG_LIMIT, lambda: False)
                addresses.assert_not_called()
                default_context.assert_not_called()
                if available:
                    load.assert_called_once_with(cafile=ca)
                else:
                    context_factory.assert_not_called()

    def test_non_windows_keeps_standard_verification_context(self):
        with mock.patch("pack_transport.sys.platform", "linux"), \
             mock.patch("pack_transport.isfile") as exists, \
             mock.patch("pack_transport.ssl.create_default_context") as context:
            self.assertIs(tls_context(), context.return_value)
            context.assert_called_once_with()
            exists.assert_not_called()

    @staticmethod
    def response(wire):
        stream = mock.Mock()
        stream.makefile.return_value = BytesIO(wire)
        return HTTPResponse(stream)

    def test_http_status_encoding_length_and_stream_are_enforced(self):
        def read(start, body, limit=4):
            with self.response(start + b"\r\n\r\n" + body) as response:
                return HttpsTransport.read(response, limit, monotonic() + 1, lambda: False)

        self.assertEqual(read(b"HTTP/1.1 200 OK\r\nContent-Length: 4", b"data"), b"data")
        self.assertEqual(read(b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked", b"4\r\ndata\r\n0\r\n\r\n"), b"data")
        for headers, body in ((b"302 Found\r\nLocation: https://example.invalid", b""),
                              (b"200 OK\r\nContent-Encoding: gzip", b"data"),
                              (b"200 OK\r\nContent-Length: 99", b""),
                              (b"200 OK\r\nContent-Length: 4", b"cut"),
                              (b"200 OK\r\nContent-Length: 4\r\nContent-Length: 4", b"data"),
                              (b"200 OK", b"excess")):
            with self.subTest(headers=headers), self.assertRaises(PackDownloadError):
                read(b"HTTP/1.1 " + headers, body)

    def test_https_uses_one_fixed_public_origin_and_never_follows_redirects(self):
        def address(host, family=socket.AF_INET):
            address = (host, 443, 0, 0) if family == socket.AF_INET6 else (host, 443)
            return family, socket.SOCK_STREAM, 6, "", address

        with mock.patch("pack_transport.socket.getaddrinfo", return_value=[
            address("127.0.0.1"), address("10.0.0.8"), address("169.254.169.254"), address("224.0.0.5"),
            address("::ffff:192.168.0.1", socket.AF_INET6), address("::1", socket.AF_INET6), address("8.8.8.8")
        ]) as dns:
            self.assertEqual([item[-1] for item in public_addresses(monotonic() + 1, lambda: False)],
                             [("8.8.8.8", 443)])
            dns.assert_called_once_with(HOST, 443, type=socket.SOCK_STREAM)

        self.assertEqual(configured_transport().base, "/kcook98765/kodi-kitchen-index-packs/main/")
        with self.assertRaises(ValueError):
            HttpsTransport("owner", "repository", "../ref")
        transport = HttpsTransport("owner", "repository", "main")
        with mock.patch("pack_transport.public_addresses", return_value=[address("8.8.8.8")[:3] + (("8.8.8.8", 443),)]), \
             mock.patch("pack_transport.socket.socket") as raw, mock.patch("pack_transport.ssl.create_default_context") as tls:
            with self.assertRaises(PackDownloadError):
                transport.get("http://127.0.0.1/secret", 10, lambda: False)
            raw.assert_not_called()
            connection = tls.return_value.wrap_socket.return_value.__enter__.return_value
            wire = BytesIO(b"HTTP/1.1 302 Found\r\nLocation: http://127.0.0.1/private\r\n\r\n")
            connection.recv_into.side_effect = wire.readinto
            with self.assertRaisesRegex(PackDownloadError, "302"):
                transport.get(CATALOG_ASSET, CATALOG_LIMIT, lambda: False)
            raw.assert_called_once()
            raw.return_value.__enter__.return_value.connect.assert_called_once_with(("8.8.8.8", 443))
            tls.return_value.wrap_socket.assert_called_once_with(raw.return_value.__enter__.return_value,
                                                                  server_hostname=HOST)
            request = connection.sendall.call_args.args[0]
            self.assertIn(b"GET /owner/repository/main/catalog.v1.json HTTP/1.1", request)
            self.assertIn(f"Host: {HOST}".encode(), request)
            self.assertNotIn(b"private", request)
            self.assertNotIn(b"Authorization", request)


class IntegrationTests(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)
        self.library = HostedLibrary()
        self.store = self.open_store()
        self.first, self.second, *_ = self.library.rows
        self.other = self.library.rows[-1]
        self.a = asset(1, record(self.first, "First hosted flavor"))
        self.b = asset(2, record(self.first, "Later hosted flavor"), record(self.second, "Hosted empty lock flavor"))
        self.other_pack = asset(1, record(self.other, "Second show flavor", show=OTHER), series=OTHER_SERIES)
        self.app = kodi_addon()
        self.app.xbmcvfs.translatePath.return_value = str(self.path)
        self.addon = self.app.xbmcaddon.Addon.return_value
        self.addon.getSettingBool.return_value = False

    def open_store(self):
        return ProfileIndex(self.path, PACKAGE / "resources/terms.json", self.library)

    def install(self, release):
        entry, payload = release
        return self.store.install_hosted(entry_from(entry), payload, lambda: False)

    def route(self, view, transport=None):
        with mock.patch.object(self.app, "rpc", self.library):
            self.app.main(1, f"?view={view}", transport)

    def test_pack_menu_selected_all_and_manual_check_keep_locks_and_local_import(self):
        dialog = self.app.xbmcgui.Dialog.return_value
        self.route("packs")
        self.assertTrue(any("view=hosted-packs" in call.args[1]
                            for call in self.app.xbmcplugin.addDirectoryItem.call_args_list))
        # URL parameters cannot replace the trusted source. Cancel without network.
        dialog.select.return_value = -1
        with mock.patch.dict(self.app.pack_menu.__globals__, {"configured_transport": mock.Mock()}) as target:
            self.route("hosted-packs&url=http://127.0.0.1")
            target["configured_transport"].assert_called_once_with()
            target["configured_transport"].return_value.get.assert_not_called()
        self.assertFalse((self.path / INSTALLED_FILE).exists())

        # The normal file picker loads a manual seed that uses another public provider.
        manual = seed_bytes([dict(record(self.first, "Manual fixture tag"), episode_ids={"imdb": "tt1234567"})])
        dialog.browseSingle.return_value = "/fixture/selected.json"
        self.app.xbmcvfs.File.return_value.__enter__.return_value.readBytes.return_value = manual
        transport = FixtureTransport(self.a, self.other_pack)
        self.route("seed", transport)
        self.assertEqual(transport.calls, [])
        self.assertEqual((self.path / SEED_FILE).read_bytes(), manual)
        self.store.add_term("Fixture compound", "Market Supper", lambda: False)

        dialog.select.return_value = 0
        dialog.multiselect.return_value = [0]
        dialog.yesno.return_value = True
        self.route("hosted-packs", transport)
        self.assertEqual(transport.calls, [(CATALOG_ASSET, CATALOG_LIMIT), (self.a[0]["asset"], len(self.a[1]))])
        self.assertEqual(self.store.snapshot()[2]["First hosted flavor"], [1])
        self.assertEqual(set(installed_packs(self.path).revisions), {SERIES})

        write_edit(self.path, 1, fingerprint(self.first), "lock", automatic={"First hosted flavor", "Manual fixture tag"})
        write_edit(self.path, 2, fingerprint(self.second), "lock", automatic=set())
        dialog.select.return_value = 2
        dialog.yesno.return_value = True
        updates = FixtureTransport(self.b, self.other_pack)
        self.route("hosted-packs", updates)
        self.assertEqual([name for name, _ in updates.calls], [CATALOG_ASSET, self.b[0]["asset"]])
        dictionary, _, automatic = self.open_store().snapshot()
        display = overlay(automatic, read_edits(self.path))
        self.assertEqual(dictionary.canonical("Market Supper"), "Fixture compound")
        self.assertTrue(read_edits(self.path)[2].locked)
        self.assertEqual(display["First hosted flavor"], [1])
        self.assertEqual(display["Manual fixture tag"], [1])
        self.assertNotIn("Later hosted flavor", display)
        self.assertFalse(any(2 in ids for ids in display.values()))
        self.assertEqual(automatic["Hosted empty lock flavor"], [2])
        self.assertEqual((self.path / SEED_FILE).read_bytes(), manual)
        self.assertEqual(installed_packs(self.path).revisions[SERIES], (2, self.b[0]["sha256"]))
        manual_mtime = (self.path / SEED_FILE).stat().st_mtime_ns
        downloaded = list(updates.calls)
        self.route("seed", updates)
        self.assertEqual(updates.calls, downloaded)
        self.assertEqual((self.path / SEED_FILE).stat().st_mtime_ns, manual_mtime)

        dialog.select.return_value = 1
        updates.calls.clear()
        self.route("hosted-packs", updates)
        self.assertEqual([name for name, _ in updates.calls], [CATALOG_ASSET, self.other_pack[0]["asset"]])
        self.assertEqual(self.store.snapshot()[2]["Second show flavor"], [30])
        before = (self.path / INSTALLED_FILE).stat().st_mtime_ns
        updates.calls.clear()
        self.route("hosted-packs", updates)
        self.assertEqual([name for name, _ in updates.calls], [CATALOG_ASSET])
        self.assertEqual((self.path / INSTALLED_FILE).stat().st_mtime_ns, before)

    def test_cancel_browse_then_multiselect_and_installed_status(self):
        dialog = self.app.xbmcgui.Dialog.return_value
        transport = FixtureTransport(self.a, self.other_pack)
        dialog.select.return_value = 0
        dialog.multiselect.return_value = [0, 1]
        dialog.yesno.return_value = False
        self.route("hosted-packs", transport)
        self.assertEqual([name for name, _ in transport.calls], [CATALOG_ASSET])
        self.assertFalse((self.path / INSTALLED_FILE).exists())
        dialog.yesno.return_value = True
        self.route("hosted-packs", transport)
        self.assertEqual(set(installed_packs(self.path).revisions), {SERIES, OTHER_SERIES})
        downloaded = list(transport.calls)
        dialog.select.return_value = 4
        self.route("hosted-packs", transport)
        self.assertEqual(transport.calls, downloaded)
        self.assertIn(f"TVDB {SERIES} · r1", dialog.select.call_args.args[1])
        dialog.select.return_value = 0
        dialog.multiselect.return_value = None
        self.route("hosted-packs", FixtureTransport(self.b, self.other_pack))
        self.assertIn("r1 → r2", dialog.multiselect.call_args.args[1][0])

    def test_explicit_all_batch_has_no_eight_pack_truncation(self):
        program = self.app.pack_menu.__globals__
        transport = mock.Mock()
        fake_store = mock.Mock()
        fake_store.install_hosted.return_value = True
        client = program["PackClient"](fake_store, transport)
        entries = tuple(replace(entry_from(self.a[0]), series=str(number)) for number in range(100, 124))
        update = mock.Mock()
        self.assertEqual(client.apply(entries, lambda: False, progress_update=update), (24, 0, (), 0))
        self.assertEqual(transport.get.call_count, 24)
        update.assert_called_with(23, 24)
        self.assertEqual(client.apply(entries, lambda: True), (0, 24, (), 0))

    def test_zero_match_first_install_rejected_future_update_kept_and_scanned_later(self):
        future = row(500, "Future Supper")
        unmatched_first = asset(1, record(future, "Future fixture flavor"))
        with self.assertRaisesRegex(ValueError, "No new pack records matched"):
            self.install(unmatched_first)
        self.assertFalse((self.path / INSTALLED_FILE).exists())
        self.assertEqual(self.install(self.a), HostedInstall.APPLIED)
        later = asset(2, record(future, "Future fixture flavor"))
        dialog = self.app.xbmcgui.Dialog.return_value
        dialog.select.return_value = 2
        dialog.yesno.return_value = True
        self.route("hosted-packs", FixtureTransport(later))
        self.assertIn("no new local episode matches yet", dialog.notification.call_args.args[1])
        revision = installed_packs(self.path).revisions[SERIES]
        self.assertEqual(revision[0], 2)
        self.assertNotIn("Future fixture flavor", self.open_store().snapshot()[2])
        self.library.rows.insert(-1, future)
        self.open_store().refresh(lambda: False)
        self.assertEqual(self.open_store().snapshot()[2]["Future fixture flavor"], [500])

    def test_interruption_before_and_after_commit_reopens_consistent_index_and_revision(self):
        self.assertTrue(self.install(self.a))
        old = (self.path / INSTALLED_FILE).read_bytes(), (self.path / INDEX).read_bytes()
        replace_file = profile_index.os.replace

        def interrupt_before(src, dst):
            if Path(dst).name == INSTALLED_FILE:
                raise SystemExit("before atomic replace")
            return replace_file(src, dst)

        with mock.patch.object(profile_index.os, "replace", side_effect=interrupt_before), self.assertRaises(SystemExit):
            self.install(self.b)
        self.assertEqual(((self.path / INSTALLED_FILE).read_bytes(), (self.path / INDEX).read_bytes()), old)
        self.assertNotIn("Later hosted flavor", self.open_store().snapshot()[2])

        def interrupt_after(src, dst):
            if Path(src).name == PENDING:
                raise SystemExit("after atomic replace")
            return replace_file(src, dst)

        with mock.patch.object(profile_index.os, "replace", side_effect=interrupt_after), self.assertRaises(SystemExit):
            self.install(self.b)
        self.assertEqual((self.path / INDEX).read_bytes(), old[1])
        self.assertEqual(installed_packs(self.path).revisions[SERIES], (2, self.b[0]["sha256"]))
        self.store = self.open_store()
        self.assertEqual(self.store.snapshot()[2]["Later hosted flavor"], [1])
        self.assertEqual(self.store.snapshot()[2]["First hosted flavor"], [1])
        self.assertFalse(self.install(self.b))
        with self.assertRaisesRegex(ValueError, "revision or checksum"):
            self.install(self.a)
        self.store.refresh(lambda: False)
        self.assertFalse((self.path / PENDING).exists())

    def test_conflicts_wrong_series_and_failed_download_keep_the_installed_snapshot(self):
        self.assertTrue(self.install(self.a))
        before = (self.path / INSTALLED_FILE).read_bytes(), (self.path / INDEX).read_bytes()
        bad_number = asset(2, dict(record(self.first, "Conflicting number"), episode=77))
        with self.assertRaisesRegex(ValueError, "Conflicting public IDs"):
            self.install(bad_number)
        false_scope = asset(2, record(self.first, "Invalid scope"), series=OTHER_SERIES)
        with self.assertRaisesRegex(ValueError, "another series"):
            self.install(false_scope)
        with self.assertRaisesRegex(ValueError, "Conflicting public IDs"):
            self.store.import_bytes("seed", bad_number[1])
        transport = FixtureTransport(self.b)
        transport.files[self.b[0]["asset"]] = self.b[1][:-1]
        dialog = self.app.xbmcgui.Dialog.return_value
        dialog.select.return_value, dialog.yesno.return_value = 1, True
        self.route("hosted-packs", transport)
        self.assertIn("checksum or size", dialog.ok.call_args.args[1])
        self.assertEqual(((self.path / INSTALLED_FILE).read_bytes(), (self.path / INDEX).read_bytes()), before)
        self.assertFalse((self.path / SEED_FILE).exists())

    def test_direct_id_cannot_bind_to_a_show_without_that_public_tvdb_id(self):
        source, raw = self.a
        seed = validate_payload(entry_from(source), raw)
        self.assertIsNotNone(seed.match(SHOW, self.first))
        self.assertIsNone(seed.match(OTHER, self.first))
        self.assertIsNone(seed.match(dict(SHOW, uniqueid={}), self.first))

    def test_automatic_check_is_off_tracks_only_installed_and_has_daily_failure_backoff(self):
        module = self.app.pack_menu.__globals__
        automatic_check = module["automatic_check"]
        self.assertTrue(self.install(self.a))
        transport = FixtureTransport(self.b, self.other_pack)
        self.assertIsNone(automatic_check(self.addon, self.store, transport))
        self.assertEqual(transport.calls, [])
        path = self.path / module["CHECK_FILE"]
        self.assertFalse(path.exists())
        self.addon.getSettingBool.return_value = True

        def attempt(now, source=transport):
            return automatic_check(self.addon, self.store, source, lambda: now)(lambda: False)

        start = 1_000_000
        self.assertTrue(attempt(start))
        self.assertEqual([name for name, _ in transport.calls], [CATALOG_ASSET, self.b[0]["asset"]])
        self.assertFalse(attempt(start + module["DAY"] - 1))
        self.assertEqual(len(transport.calls), 2)
        self.assertEqual(installed_packs(self.path).revisions, {SERIES: (2, self.b[0]["sha256"])})
        broken = FixtureTransport(self.b)
        broken.files[CATALOG_ASSET] = b"{"
        with self.assertRaises(ValueError):
            attempt(start + module["DAY"], broken)
        self.assertFalse(attempt(start + module["DAY"] + module["RETRY"] - 1, broken))
        self.assertEqual(len(broken.calls), 1)
        self.assertFalse(attempt(start + module["DAY"] + module["RETRY"]))
        self.assertEqual(len(transport.calls), 3)

    def test_background_open_worker_refreshes_the_visible_snapshot_once(self):
        self.assertTrue(self.install(self.a))
        self.addon.getSettingBool.return_value = True
        transport = FixtureTransport(self.b)
        update = self.app.pack_menu.__globals__["automatic_check"](self.addon, self.store, transport)
        arrived = Event()

        def on_open(cancelled):
            changed = update(cancelled)
            arrived.set()
            return changed

        class Monitor:
            def abortRequested(self):
                return False

        spec = spec_from_file_location("hosted_watch_test", PACKAGE / "index_watch.py")
        module = module_from_spec(spec)
        with mock.patch.dict(sys.modules, {"xbmc": SimpleNamespace(Monitor=Monitor, log=mock.Mock(), LOGWARNING=2)}):
            spec.loader.exec_module(module)
        with module.IndexWatch(self.store, on_open) as watch:
            self.assertTrue(arrived.wait(2))
            self.assertEqual(watch.store.snapshot()[2]["Later hosted flavor"], [1])
            self.assertIsNone(watch.on_open)
            watch.check()
        self.assertEqual(watch.revision, 1)
        self.assertEqual([name for name, _ in transport.calls], [CATALOG_ASSET, self.b[0]["asset"]])

    def test_only_new_bytes_with_the_same_records_advance_revision_without_index_rewrite(self):
        self.assertTrue(self.install(self.a))
        prior = (self.path / INDEX).stat().st_mtime_ns
        metadata, raw = self.a
        alternative = raw.strip()
        digest = sha256(alternative).hexdigest()
        next_revision = dict(metadata, revision=2, asset=f"tvdb-{SERIES}-{digest[:16]}.json",
                             bytes=len(alternative), sha256=digest)
        self.assertTrue(self.install((next_revision, alternative)))
        self.assertEqual(installed_packs(self.path).revisions[SERIES], (2, digest))
        self.assertEqual(self.open_store().snapshot()[2]["First hosted flavor"], [1])
        self.assertEqual((self.path / INDEX).stat().st_mtime_ns, prior)
