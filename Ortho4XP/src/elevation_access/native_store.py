"""Provider NATIVE files, downloaded once for every reader on this computer.

Owner 2026-11-30 (#2258): two adjacent tiles or airports never download the
same data twice.  A lidar sheet, a zipped tile or a LERC block is read by
every ring cell, band cell and inset that touches it; each used to GET it
into its own temporary.  :func:`obtain` gives a reader its file instead:

* one flight per URL across processes (``O4_Download_Manager.fetch``): a
  second reader waits, holding no scheduler slot, and takes the same file;
  a failure is shared with those who waited, a stopped or killed leader is
  taken over;
* the file is kept in :func:`store_root` and the reader gets a HARD LINK
  (a copy across volumes) at the path it asked for, so eviction never
  removes a file that is being read and the reader may delete its own.

THE BOUND: :data:`MAX_BYTES` and :data:`MAX_AGE_S`, oldest download first
(:func:`_trim`).  The store lies in the ``tmp`` folder, which the disk
budget sizes and clears first (``o4_engine.storage`` "Temporary files").
A user's refresh (:func:`refresh_from_now`) takes nothing older than it.
"""

from __future__ import annotations

import contextlib
import hashlib
import itertools
import os
import shutil
import threading
import time

import O4_Download_Manager as DOWNLOADS
import O4_File_Names as FNAMES
import O4_UI_Utils as UI

from elevation_access.base import ProviderUnavailable, TransientFetchError
from elevation_access.discovery import (
    discovery_status_is_transient,
    url_without_credentials,
)

__all__ = ["MAX_AGE_S", "MAX_BYTES", "STORE_ENV", "fetch_url", "forget",
           "obtain", "refresh_from_now", "store_root"]

#: Overrides the store's folder; empty: nothing is kept or shared.
STORE_ENV = "O4_NATIVE_STORE_DIR"
MAX_BYTES = 20 * 10**9
MAX_AGE_S = 7 * 24 * 3600.0
#: The store is measured at most this often per process.
TRIM_EVERY_S = 60.0
#: Passes this close together belong to one refresh.
REFRESH_S = 600.0

_LOCK = threading.Lock()
_STATE = {"not_before": 0.0, "trimmed": 0.0}


def store_root():
    """The store's folder, or ``None`` (nothing is shared)."""
    override = os.environ.get(STORE_ENV)
    if override is not None:
        return override or None
    return (os.path.join(FNAMES.Tmp_dir, "native_elevation")
            if FNAMES.Tmp_dir else None)


def refresh_from_now():
    """A refresh was asked for: nothing stored before now answers it (two
    seconds' grace for a coarse file clock).  The passes of one refresh
    (the insets, then the rings) share what the first of them fetched."""
    now = time.time()
    if now - _STATE["not_before"] > REFRESH_S:
        _STATE["not_before"] = now - 2.0


def _target(root, url):
    return os.path.join(root,
                        hashlib.sha256(url.encode("utf-8")).hexdigest()[:32])


def forget(url):
    """The stored bytes of ``url`` could not be read: drop them."""
    root = store_root()
    if root is not None:
        with contextlib.suppress(OSError):
            os.remove(_target(root, url))


def obtain(url, destination, transfer, validate=None):
    """Put the native file ``url`` at ``destination``: from the store, or
    by ``transfer(path)`` run once for every reader.  ``True``, or
    ``False`` when the transfer answers the file does not exist (a 404);
    raises what the transfer raises.  ``validate(path)`` returns ``None``
    for usable bytes (a stored file that fails it is transferred again).
    """
    root = store_root()
    if root is None:
        return transfer(destination)
    target = _target(root, url)

    def usable(path):
        stat = os.stat(path)
        return (stat.st_mtime >= _STATE["not_before"]
                and (validate is None or validate(path) is None))

    def move(temporary, _stop):
        try:
            present = transfer(temporary)
        except Exception:
            if UI.red_flag:            # a stopped flight answers nobody
                return DOWNLOADS.STOPPED
            raise
        return DOWNLOADS.READY if present else DOWNLOADS.INVALID

    result = DOWNLOADS.fetch(
        DOWNLOADS.Resource(url_without_credentials(url),
                           url_without_credentials(url), target,
                           is_valid=usable),
        should_stop=lambda: UI.red_flag, transfer=move)
    if result.status == DOWNLOADS.STOPPED:
        raise TransientFetchError("download stopped with the build")
    if result.status == DOWNLOADS.INVALID:
        return False
    if not result.ok:
        if result.error is not None and result.transferred:
            raise result.error
        if result.error is None:
            raise TransientFetchError(
                "the download of %s failed in the fetch this one waited for"
                % url_without_credentials(url))
        return transfer(destination)          # the store cannot be used
    if not _hand_out(target, destination):
        return transfer(destination)
    _trim(root)
    return True


def _hand_out(target, destination):
    """Link (else copy) the stored file to the reader's path."""
    with contextlib.suppress(OSError):
        os.remove(destination)
    try:
        os.makedirs(os.path.dirname(destination) or ".", exist_ok=True)
        try:
            os.link(target, destination)
        except OSError:
            shutil.copyfile(target, destination)
        return True
    except OSError:
        return False


def _trim(root, now=None):
    """Hold the store to its bound, oldest download first; a temporary of
    a running transfer is left to the manager."""
    now = time.time() if now is None else now
    with _LOCK:
        if now - _STATE["trimmed"] < TRIM_EVERY_S:
            return
        _STATE["trimmed"] = now
    files = []
    with contextlib.suppress(OSError):
        for entry in os.scandir(root):
            if ".tmp-" not in entry.name and entry.is_file():
                stat = entry.stat()
                files.append((stat.st_mtime, stat.st_size, entry.path))
    total = sum(size for (_at, size, _path) in files)
    for (at, size, path) in sorted(files):
        if total <= MAX_BYTES and now - at <= MAX_AGE_S:
            break
        total -= size
        with contextlib.suppress(OSError):
            os.remove(path)
    with contextlib.suppress(OSError):        # the flights' old records
        for entry in itertools.chain.from_iterable(
                os.scandir(folder) for folder in (
                    os.path.join(root, ".download_manager"),
                    os.path.join(root, "cells")) if os.path.isdir(folder)):
            if now - entry.stat().st_mtime > MAX_AGE_S:
                with contextlib.suppress(OSError):
                    os.remove(entry.path)


def fetch_url(url, destination, get=None, **request):
    """:func:`obtain` with one GET (``get``, default ``requests.get``, and
    its keyword arguments): ``False`` for a 404; a 429, a 5xx, a died or
    short transfer and a page instead of a file raise
    :class:`TransientFetchError`, any other status
    :class:`ProviderUnavailable`."""
    def transfer(path):
        _get_to(url, path, get, request)
        return os.path.isfile(path)

    return obtain(url, destination, transfer)


def _get_to(url, path, get, request):
    import requests

    shown = url_without_credentials(url)
    try:
        response = (get or requests.get)(url, **request)
        status = int(response.status_code)
        body = response.content if status == 200 else b""
    except Exception as error:
        raise TransientFetchError("%s: %s" % (shown, error)) from error
    if status == 404:
        return
    if status != 200:
        kind = (TransientFetchError if discovery_status_is_transient(status)
                else ProviderUnavailable)
        raise kind("asset download returned status %d (%s)" % (status, shown))
    headers = getattr(response, "headers", None) or {}
    length = str(headers.get("Content-Length") or "")
    if (length.isdigit() and not headers.get("Content-Encoding")
            and int(length) != len(body)):
        raise TransientFetchError("%s ended at %d of %s bytes"
                                  % (shown, len(body), length))
    if not body or body[:64].lstrip()[:1] in (b"<", b"{"):
        raise TransientFetchError("%s answered a page, not a file" % shown)
    with open(path, "wb") as handle:
        handle.write(body)
