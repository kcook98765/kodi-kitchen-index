"""Fixed-origin, credential-free HTTPS for the optional data-only catalog."""
from contextlib import closing
from http.client import HTTPException, HTTPResponse
from io import BufferedReader, RawIOBase
from ipaddress import ip_address
from os.path import isfile
from queue import Empty, Queue
import re
import socket
import ssl
import sys
from threading import Thread
from time import monotonic

from pack_catalog import ASSET_PATTERN, CATALOG_ASSET, CATALOG_LIMIT, PACK_LIMIT

HOST = "raw.githubusercontent.com"
CATALOG_SOURCE = ("kcook98765", "kodi-kitchen-index-packs", "main")
KODI_CA_BUNDLE = "special://xbmc/system/certs/cacert.pem"
REQUEST_SECONDS = 8
IO_SECONDS = 3
REPOSITORY_SEGMENT = r"[A-Za-z0-9][A-Za-z0-9_.-]{0,99}"


class PackDownloadError(ValueError):
    pass


def tls_context():
    if sys.platform != "win32":
        return ssl.create_default_context()
    # Avoid Windows platform certificate-store initialization and Python's
    # implicit SSLKEYLOGFILE handling. Kodi supplies the trusted CA bundle.
    try:
        from xbmcvfs import translatePath

        path = translatePath(KODI_CA_BUNDLE)
        if not isinstance(path, str) or not isfile(path):
            raise OSError("Kodi CA bundle missing")
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.verify_mode = ssl.CERT_REQUIRED
        context.check_hostname = True
        context.load_verify_locations(cafile=path)
        return context
    except (ImportError, OSError, ValueError) as exc:
        raise PackDownloadError(
            "Could not load Kodi's HTTPS certificates. Check your Kodi installation and try again."
        ) from exc


def remaining(deadline, cancelled):
    if cancelled():
        raise PackDownloadError("Food pack download canceled.")
    left = deadline - monotonic()
    if left <= 0:
        raise PackDownloadError("Food pack download timed out.")
    return min(left, IO_SECONDS)


def public_addresses(deadline, cancelled):
    results = Queue(maxsize=1)

    def resolve():
        try:
            results.put(socket.getaddrinfo(HOST, 443, type=socket.SOCK_STREAM))
        except OSError:
            results.put(())

    # DNS has no timeout parameter. The resolver cannot make HTTP requests.
    Thread(target=resolve, name="Kitchen Index catalog DNS", daemon=True).start()
    while True:
        try:
            addresses = results.get(timeout=min(.1, remaining(deadline, cancelled)))
            break
        except Empty:
            continue
    for family, kind, proto, _, address in addresses:
        if family in (socket.AF_INET, socket.AF_INET6):
            ip = ip_address(address[0])
            ip = getattr(ip, "ipv4_mapped", None) or ip
            if ip.is_global and not ip.is_multicast and not ip.is_reserved:
                yield family, kind, proto, address


class DeadlineReader(RawIOBase):
    def __init__(self, connection, deadline, cancelled):
        self.connection = connection
        self.deadline = deadline
        self.cancelled = cancelled

    def readable(self):
        return True

    def readinto(self, buffer):
        self.connection.settimeout(remaining(self.deadline, self.cancelled))
        return self.connection.recv_into(buffer)

    def makefile(self, mode):
        return BufferedReader(self)


class HttpsTransport:
    def __init__(self, owner, repository, ref):
        if not all(isinstance(piece, str) and re.fullmatch(REPOSITORY_SEGMENT, piece)
                   for piece in (owner, repository, ref)):
            raise ValueError("Invalid fixed Food pack repository.")
        self.base = f"/{owner}/{repository}/{ref}/"

    def get(self, asset, limit, cancelled):
        named_limit = CATALOG_LIMIT if asset == CATALOG_ASSET else PACK_LIMIT
        if (not isinstance(asset, str) or (asset != CATALOG_ASSET and not re.fullmatch(ASSET_PATTERN, asset))
                or type(limit) is not int or not 0 < limit <= named_limit):
            raise PackDownloadError("Invalid Food pack asset request.")
        deadline = monotonic() + REQUEST_SECONDS
        path = self.base + asset
        request = (f"GET {path} HTTP/1.1\r\nHost: {HOST}\r\nConnection: close\r\n"
                   "Accept: application/json\r\nAccept-Encoding: identity\r\n\r\n").encode("ascii")
        try:
            context = tls_context()
            for family, kind, proto, address in public_addresses(deadline, cancelled):
                with socket.socket(family, kind, proto) as raw:
                    raw.settimeout(remaining(deadline, cancelled))
                    try:
                        raw.connect(address)
                    except OSError:
                        continue
                    raw.settimeout(remaining(deadline, cancelled))
                    with context.wrap_socket(raw, server_hostname=HOST) as connection:
                        connection.settimeout(remaining(deadline, cancelled))
                        connection.sendall(request)
                        with closing(HTTPResponse(DeadlineReader(connection, deadline, cancelled))) as response:
                            return self.read(response, limit, deadline, cancelled)
        except (OSError, HTTPException) as exc:
            raise PackDownloadError("Could not read the official Food pack host.") from exc
        raise PackDownloadError("Could not connect to a public address for the Food pack host.")

    @staticmethod
    def read(response, limit, deadline, cancelled):
        response.begin()
        if response.status != 200:
            raise PackDownloadError(f"Food pack host returned HTTP {response.status}.")
        lengths = response.headers.get_all("Content-Length", [])
        encodings = response.headers.get_all("Content-Encoding", [])
        transfers = response.headers.get_all("Transfer-Encoding", [])
        if ((encodings and [value.lower() for value in encodings] != ["identity"])
                or (transfers and ([value.lower() for value in transfers] != ["chunked"] or lengths))
                or (lengths and (len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,10}", lengths[0])
                                 or int(lengths[0]) > limit))):
            raise PackDownloadError("Food pack response does not meet download limits.")
        data = bytearray()
        while len(data) <= limit:
            remaining(deadline, cancelled)
            block = response.read1(min(65536, limit + 1 - len(data)))
            if not block:
                if lengths and len(data) != int(lengths[0]):
                    raise PackDownloadError("Food pack download ended early.")
                return bytes(data)
            data.extend(block)
        raise PackDownloadError("Food pack response exceeds its byte limit.")


def configured_transport():
    return HttpsTransport(*CATALOG_SOURCE) if CATALOG_SOURCE is not None else None
