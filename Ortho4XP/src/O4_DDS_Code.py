"""THE DDS CACHE'S CODE HALF: the in-process encoder's modules and one
digest of their source bytes — of the sources in a checkout, else of the
file the FREEZE wrote (``dds_code.sha256``).

Before, a frozen engine keyed its cached textures on the whole tree, so
every app update reconverted every texture.  The bytes of a texture are
the encoder's alone: what it is handed and the library versions are in
``O4_DDS_Cache``'s key already.

STDLIB ONLY, NO RELATIVE IMPORT: the specs execute this file with
``runpy``; ``O4_Code_Closure.py`` beside it is then loaded by path.
"""
from __future__ import annotations

import os

__all__ = ["ENCODER_MODULES", "DIGEST_FILENAME", "write_freeze_digest",
           "runtime_digest"]

#: The in-process encoder's modules (``O4_DDS_Encode`` and what it calls).
ENCODER_MODULES: tuple[str, ...] = (
    "O4_DDS_Encode", "O4_DDS_Mips", "O4_DDS_Refine", "O4_DDS_File")

#: The file the freeze writes beside this module (one line: the digest).
DIGEST_FILENAME = "dds_code.sha256"

_HERE = os.path.dirname(os.path.abspath(__file__))

try:
    import O4_Code_Closure as _closure_module
    _CLOSURE = vars(_closure_module)
except ImportError:
    import runpy as _runpy
    _CLOSURE = _runpy.run_path(os.path.join(_HERE, "O4_Code_Closure.py"))


def write_freeze_digest(src_root: str, out_dir: str) -> str:
    """THE FREEZE'S ACT: write the digest to ``out_dir/``
    :data:`DIGEST_FILENAME` and return that path; RAISES ``SystemExit``
    when a listed module has no source."""
    return _CLOSURE["write_digest_file"](
        out_dir, DIGEST_FILENAME,
        _CLOSURE["modules_digest"](src_root, ENCODER_MODULES),
        "ERROR: could not digest the DDS encoder's modules under "
        f"{src_root!r} — refusing to freeze an engine whose DDS cache "
        "would have no code identity.")


def runtime_digest(directory: str = _HERE) -> "str | None":
    """This engine's encoder digest, or ``None`` (the cache is then off)."""
    return (_CLOSURE["modules_digest"](directory, ENCODER_MODULES)
            or _CLOSURE["read_digest"](directory, DIGEST_FILENAME))
