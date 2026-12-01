"""ONE ANSWER PER GEOS CALL'S CONTENT (#2206, the 2026-11-30 profile, cut B).

A build asks GEOS for the same large union or buffer again and again: the
main pass, stage 1 and the late map cut the same pavement, and passes inside
one of them re-derive it.  While :func:`scope` is open, ``shapely.union_all``
and ``shapely.buffer`` (which ``ops.unary_union`` and ``geometry.buffer``
call) are served from a memo keyed on the CONTENT of the call: the function,
its scalar arguments, and each operand's type, precision grid and WKB, in
order.  Both are pure functions of exactly that: WKB leaves the grid of a
``set_precision`` out, and an operand's grid is the one GEOS answers on.

* Only calls of at least ``MIN_COORDS`` operand coordinates: below it the
  key costs what the call does.
* The memo holds the answer's WKB and grid, and a hit is a NEW geometry
  read back from them (coordinates, ring order, dimension and grid are
  exact; an answer whose grid does not read back so is not kept), so no
  object is ever shared between callers: one may prepare, mutate or key by
  ``id`` what it was given.
* At most ``MAX_BYTES`` of WKB a process, the least recently used dropped.
* Whatever is not of that form (an ``out=``, an ``axis``, an array of
  buffers, an SRID, a collection inside a collection) goes straight to GEOS.

Per process, per build (the outermost scope's end drops everything); safe on
threads, the lock is never held across a GEOS call.  ``geom`` imports
nothing of v2."""
from __future__ import annotations

import collections
import contextlib
import functools
import hashlib
import threading
import typing as _t

import numpy as np
import shapely

__all__ = ["MIN_COORDS", "MAX_BYTES", "scope", "stats"]

MIN_COORDS = 3000
MAX_BYTES = 256 * 1024 * 1024
_SCALARS = (type(None), bool, int, float, str, np.bool_, np.integer, np.floating)
_COLLECTION = int(shapely.GeometryType.GEOMETRYCOLLECTION)
_LINEARRING = int(shapely.GeometryType.LINEARRING)
#: the ``shapely`` functions served, and whether one takes a sequence
_SERVED = {"union_all": True, "buffer": False}

_LOCK = threading.Lock()


class _Store:
    """``digest -> (WKB, grid)`` of at most :data:`MAX_BYTES`, oldest use first."""

    def __init__(self) -> None:
        self.held: "collections.OrderedDict[bytes, tuple[bytes, float]]" = \
            collections.OrderedDict()
        self.bytes = self.peak = self.hit = self.miss = 0

    def get(self, key: bytes) -> tuple[bytes, float] | None:
        with _LOCK:
            got = self.held.get(key)
            if got is None:
                self.miss += 1
            else:
                self.hit += 1
                self.held.move_to_end(key)
            return got

    def put(self, key: bytes, wkb: bytes, grid: float = 0.0) -> None:
        if len(wkb) > MAX_BYTES:
            return
        with _LOCK:
            old = self.held.pop(key, None)
            self.bytes += len(wkb) - (0 if old is None else len(old[0]))
            self.held[key] = (wkb, grid)
            while self.bytes > MAX_BYTES:
                self.bytes -= len(self.held.popitem(last=False)[1][0])
            self.peak = max(self.peak, self.bytes)


#: the open scope's memo, how many scopes share it, the functions replaced
_STORE: list[_Store | None] = [None]
_DEPTH = [0]
_REAL: dict[str, _t.Callable] = {}


def _types(g: np.ndarray) -> bytes | None:
    """The operands' type ids: WKB writes a linear ring as a line string,
    and the two buffer differently.  ``None`` where that cannot be told."""
    kinds = shapely.get_type_id(g)
    inner = b""
    coll = g[kinds == _COLLECTION]
    if coll.size:
        parts = shapely.get_type_id(shapely.get_parts(coll))
        if (parts == _COLLECTION).any() or (parts == _LINEARRING).any():
            return None
        inner = b"c"
    return kinds.astype("<i4").tobytes() + inner


def _grids(g: np.ndarray) -> np.ndarray:
    """The precision grid of every operand, of its parts and of theirs (a
    collection holds multi-part members): each carries its own, and what
    GEOS is handed is the parts."""
    parts = shapely.get_parts(g)
    return np.concatenate([shapely.get_precision(v)
                           for v in (g, parts, shapely.get_parts(parts))])


def _read_back(wkb: bytes, grid: float) -> shapely.Geometry:
    """A new geometry of ``wkb`` on ``grid`` (0: floating)."""
    g = shapely.from_wkb(wkb)
    return shapely.set_precision(g, grid, mode="pointwise") if grid else g


def _kept(got: shapely.Geometry) -> tuple[bytes, float] | None:
    """``got`` as the memo holds it; ``None``: it does not read back."""
    wkb, grids = shapely.to_wkb(got), _grids(np.array([got], dtype=object))
    grid = float(grids[0])
    if (grids != grid).any():
        return None
    if grid and shapely.to_wkb(_read_back(wkb, grid)) != wkb:
        return None
    return wkb, grid


def _key(name: str, sequence: bool, geoms: _t.Any, args: tuple,
         kwargs: _t.Mapping[str, _t.Any]) -> bytes | None:
    """The call's content digest, or ``None``: not a call the memo serves."""
    if isinstance(geoms, shapely.Geometry):
        g = np.empty(1, dtype=object)
        g[0] = geoms
    elif sequence and isinstance(geoms, (list, tuple, np.ndarray)):
        g = np.asarray(geoms, dtype=object)
        if g.ndim != 1:
            return None
    else:
        return None
    if int(shapely.get_num_coordinates(g).sum()) < MIN_COORDS:
        return None
    if kwargs.get("axis") is not None or kwargs.get("out") is not None:
        return None
    if not all(isinstance(v, _SCALARS) for v in (*args, *kwargs.values())):
        return None
    types = _types(g)
    if types is None or (shapely.get_srid(g) > 0).any():
        return None
    h = hashlib.sha256(repr((name, args, sorted(kwargs.items()))).encode())
    h.update(types)
    h.update(_grids(g).tobytes())
    for wkb in shapely.to_wkb(g):
        # the length first, so two operand lists never share a stream
        h.update(b"none" if wkb is None else len(wkb).to_bytes(8, "little"))
        h.update(wkb or b"")
    return h.digest()


def _served(name: str, real: _t.Callable, sequence: bool) -> _t.Callable:
    @functools.wraps(real)
    def call(geoms, *args, **kwargs):
        store = _STORE[0]
        if store is None:
            return real(geoms, *args, **kwargs)
        try:
            key = _key(name, sequence, geoms, args, kwargs)
        except (TypeError, ValueError, shapely.errors.ShapelyError):
            key = None                      # GEOS says what is wrong with it
        if key is None:
            return real(geoms, *args, **kwargs)
        held = store.get(key)
        if held is not None:
            return _read_back(*held)
        got = real(geoms, *args, **kwargs)
        if isinstance(got, shapely.Geometry):
            kept = _kept(got)
            if kept is not None:
                store.put(key, *kept)
        return got
    return call


@contextlib.contextmanager
def scope(enabled: bool = True) -> _t.Iterator[None]:
    """Serve ``shapely`` from the memo until the block exits (a nested or
    concurrent scope shares the outer one's); ``enabled`` False: do nothing."""
    if not enabled:
        yield
        return
    with _LOCK:
        _DEPTH[0] += 1
        if _DEPTH[0] == 1:
            _STORE[0] = _Store()
            for name, sequence in _SERVED.items():
                _REAL[name] = getattr(shapely, name)
                setattr(shapely, name, _served(name, _REAL[name], sequence))
    try:
        yield
    finally:
        with _LOCK:
            _DEPTH[0] -= 1
            if _DEPTH[0] == 0:
                for name in _SERVED:
                    setattr(shapely, name, _REAL.pop(name))
                _STORE[0] = None


def stats() -> dict[str, int]:
    """The open scope's ``hit`` / ``miss`` counts and WKB bytes (``{}``
    outside one)."""
    s = _STORE[0]
    return {} if s is None else {"hit": s.hit, "miss": s.miss,
                                 "entries": len(s.held), "peak_bytes": s.peak}
