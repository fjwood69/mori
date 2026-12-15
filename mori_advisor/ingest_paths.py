"""Containment for server-path ingestion (v2.3.21).

Every local file that ``mori_ingest`` or ``mori_ingest_preview`` reads goes through :func:`expand`; there is no other
way in. Path ingestion is OFF unless ``MORI_INGEST_ROOT`` names a dedicated folder, and inside it:

- a source is resolved (``..`` and every symlink settled) and must stay inside the root;
- any part starting with ``.`` below the root, and any name on the shared sensitive-path denylist, is refused;
- only regular files are read (``os.stat`` on the resolved path, ``S_ISREG``), so FIFOs and devices never block;
- a directory is walked entry by entry, each entry resolved and re-checked, so a symlink out of the root is refused
  where it is found, a symlink inside it is followed once, and a loop ends;
- the caller gets one message for every refusal reason; the reason goes only to the server log.

The root itself is refused (path ingestion stays off) when it is ``/``, ``/proc``, ``/sys``, ``/dev``, ``/etc``,
``/run`` or anything inside them, the process home directory, the data directory, an ancestor of it, or anything inside it.

Precondition, not enforced here: the root must be owned by the service user and not writable by anyone else. The
check-then-open race and hard links both need local write access to the root, which a remote key doesn't have.
"""

from __future__ import annotations

import logging
import os
import re
import stat
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from mori_advisor.sensitive_paths import is_sensitive_path

logger = logging.getLogger(__name__)

ROOT_ENV = "MORI_INGEST_ROOT"
DATA_ENV = "MORI_ADVISOR_DATA"
DEFAULT_DATA_DIR = "/data/mori-advisor"  # the same default as main.DATA_DIR
# Never a root, nor anything inside them: pseudo-filesystems, system config, and /run (container secrets are
# mounted at /run/secrets). The last two guard against operator error (board, 14 Dec).
SYSTEM_DIRS = (Path("/proc"), Path("/sys"), Path("/dev"), Path("/etc"), Path("/run"))

REFUSED_MSG = "refused or not found"
DISABLED_MSG = "Path ingestion is disabled on this server (MORI_INGEST_ROOT unset or invalid). Use the upload API."
GIT_MSG = "git ingestion of a local path is not supported; use the webhook"

_ECHO_MAX = 200
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")


class IngestPathRefused(Exception):
    """A source refused by containment. ``str()`` is the server-log reason, never shown to the caller."""


@dataclass
class Expansion:
    """What :func:`expand` allows: the files to read, and one caller-facing line per refused source."""

    files: list[Path] = field(default_factory=list)
    refused: list[str] = field(default_factory=list)
    refused_count: int = 0
    root: Path | None = None


def _data_dir() -> Path:
    return Path(os.environ.get(DATA_ENV, DEFAULT_DATA_DIR)).resolve(strict=False)


def _home() -> Path | None:
    try:
        return Path.home().resolve(strict=False)
    except (RuntimeError, OSError):
        return None


def root_problem(root: Path) -> str | None:
    """Why ``root`` (already resolved) can't be an ingestion root, or None if it can."""
    if root == Path("/"):
        return "the filesystem root"
    for system_dir in SYSTEM_DIRS:
        if root.is_relative_to(system_dir):
            return f"inside {system_dir}"
    data = _data_dir()
    if data.is_relative_to(root):
        return "the data directory or an ancestor of it"
    if root.is_relative_to(data):
        return "inside the data directory"
    if root == _home():
        return "the process home directory"
    return None


def ingest_root() -> Path | None:
    """``MORI_INGEST_ROOT``, read on every call and validated. None means path ingestion is off."""
    raw = os.environ.get(ROOT_ENV, "").strip()
    if not raw:
        return None
    try:
        root = Path(raw).resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        logger.error("%s=%r can't be resolved (%s); path ingestion is OFF", ROOT_ENV, raw, exc)
        return None
    if not root.is_dir():
        logger.error("%s=%r is not a directory; path ingestion is OFF", ROOT_ENV, raw)
        return None
    problem = root_problem(root)
    if problem:
        logger.error("%s=%r is refused (%s); path ingestion is OFF", ROOT_ENV, raw, problem)
        return None
    return root


def sanitise(raw: object) -> str:
    """A caller-supplied source made safe to echo: format characters to spaces, control characters dropped, cut."""
    text = "".join(
        " " if unicodedata.category(ch) == "Cf" else ch
        for ch in str(raw if raw is not None else "")
    )
    return _CONTROL.sub("", text)[:_ECHO_MAX]


def display(path: Path | str, root: Path | None) -> str:
    """A path as shown to the caller or the model: relative to the root when it's inside it, never the root's prefix."""
    p = Path(path)
    if root is not None and p.is_absolute():
        for base in _root_spellings(root):
            if p.is_relative_to(base):
                return p.relative_to(base).as_posix() or "."
    return str(path)


def _root_spellings(root: Path) -> list[Path]:
    """The resolved root, plus the root as configured (they differ when it sits under a symlink)."""
    spellings = [root]
    configured = os.environ.get(ROOT_ENV, "").strip()
    if configured and Path(configured).is_absolute() and Path(configured) != root:
        spellings.append(Path(configured))
    return spellings


def _refusal(raw: object, root: Path | None) -> str:
    shown = display(raw, root) if isinstance(raw, str) and raw and "\x00" not in raw else raw
    return f"{REFUSED_MSG}: {sanitise(shown)}"


def contain(raw: str, root: Path) -> Path:
    """Resolve one caller-supplied source inside ``root``, or raise :class:`IngestPathRefused`.

    Existence isn't checked here: that comes after containment, so "not found" is only ever learned about paths
    inside the root, and reads the same as a refusal.
    """
    if not isinstance(raw, str) or not raw.strip():
        raise IngestPathRefused("empty source")
    if "\x00" in raw:
        raise IngestPathRefused("NUL in source")
    if raw.startswith("~"):
        raise IngestPathRefused("home-relative source")
    candidate = Path(raw)
    if not candidate.is_absolute():
        candidate = root / candidate
    try:
        resolved = candidate.resolve(strict=False)
    except (OSError, RuntimeError) as exc:
        raise IngestPathRefused(f"can't resolve: {exc}") from exc
    if not resolved.is_relative_to(root):
        raise IngestPathRefused(f"outside the root: {resolved}")
    if any(part.startswith(".") for part in resolved.relative_to(root).parts):
        raise IngestPathRefused(f"dot-path: {resolved}")
    if is_sensitive_path(resolved, relative_to=root):
        raise IngestPathRefused(f"sensitive name: {resolved}")
    return resolved


def expand(sources: list[str]) -> Expansion:
    """Every regular, contained, non-sensitive file the sources name, each once; plus one line per refused source."""
    root = ingest_root()
    out = Expansion(root=root)
    if not sources:
        return out
    if root is None:
        out.refused = [DISABLED_MSG]
        out.refused_count = len(sources)
        return out

    seen_files: set[Path] = set()
    seen_dirs: set[Path] = set()

    def refuse(raw: object, reason: str) -> None:
        logger.warning("ingestion refused %r: %s", raw, reason)
        out.refused.append(_refusal(raw, root))
        out.refused_count += 1

    def add(path: Path) -> None:
        if path not in seen_files:
            seen_files.add(path)
            out.files.append(path)

    def walk(directory: Path) -> None:
        if directory in seen_dirs:
            return
        seen_dirs.add(directory)
        try:
            entries = sorted(os.scandir(directory), key=lambda e: e.name)
        except OSError as exc:
            logger.warning("ingestion can't list %s: %s", directory, exc)
            return
        for entry in entries:
            if entry.name.startswith("."):
                continue  # dot-files and dot-folders are skipped silently while walking, as before v2.3.21
            shown = (directory / entry.name).relative_to(root).as_posix()
            try:
                resolved = contain(str(directory / entry.name), root)
                mode = os.stat(resolved).st_mode
            except IngestPathRefused as exc:
                refuse(shown, str(exc))
                continue
            except OSError as exc:
                refuse(shown, f"stat failed: {exc}")
                continue
            if stat.S_ISDIR(mode):
                walk(resolved)
            elif stat.S_ISREG(mode):
                add(resolved)
            else:
                refuse(shown, "not a regular file")

    for raw in sources:
        try:
            resolved = contain(raw, root)
            mode = os.stat(resolved).st_mode
        except IngestPathRefused as exc:
            refuse(raw, str(exc))
            continue
        except OSError as exc:
            refuse(raw, f"stat failed: {exc}")
            continue
        if stat.S_ISDIR(mode):
            walk(resolved)
        elif stat.S_ISREG(mode):
            add(resolved)
        else:
            refuse(raw, "not a regular file")
    return out
