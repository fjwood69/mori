"""The shared denylist of sensitive file names and folders (consult file reads, standards, ingestion).

Moved out of ``main`` in v2.3.21 so ``ingest_paths`` can use it: ``main`` imports ``ingestion``, so ``ingestion``
can't import ``main``. ``main`` re-exports ``_is_sensitive_path``, so its callers are unchanged.
"""

from __future__ import annotations

from pathlib import Path

# Basenames (lowercased, exact match) that are always rejected regardless of
# location.  Lower-cased so the check is case-insensitive.
SENSITIVE_BASENAMES: frozenset[str] = frozenset(
    {
        ".env",
        ".secrets",
        ".credentials",
        ".netrc",
        ".htpasswd",
        "passwd",
        "shadow",
        "sudoers",
        "id_rsa",
        "id_ecdsa",
        "id_ed25519",
        "id_dsa",
    }
)

# Prefixes (lowercased) of basenames that are always rejected.
# Covers .env, .env.local, .env.production, etc.
SENSITIVE_BASENAME_PREFIXES: tuple[str, ...] = (".env",)

# Substrings (lowercased) that, when present in the lowercased basename, mark
# the file as sensitive.
SENSITIVE_BASENAME_SUBSTRINGS: tuple[str, ...] = ("secret", "credential")

# Suffixes (lowercased) that are always rejected.
SENSITIVE_SUFFIXES: frozenset[str] = frozenset(
    {
        ".key",
        ".pem",
        ".p12",
        ".pfx",
        ".crt",
        ".cer",
        ".der",
        ".sqlite",
        ".db",
        ".credentials",
    }
)

# Path segment (directory name) — reject any file whose resolved path passes
# through a directory with this name.
SENSITIVE_SEGMENTS: frozenset[str] = frozenset({".git", ".ssh", ".gnupg"})


def is_sensitive_path(resolved: Path, relative_to: Path | None = None) -> bool:
    """Return True if the resolved path matches any sensitive pattern.

    All checks are case-insensitive on the basename so that ``PASSWD``,
    ``Secrets.txt``, ``.Env.local``, etc. are caught alongside their
    lower-case siblings.

    ``relative_to`` (v2.3.21, ingestion): judge the directory segments only below that root, so a root that happens
    to sit under a ``.git``/``.ssh``/``.gnupg`` folder isn't refused wholesale. Consult and standards don't pass it,
    so their behaviour is unchanged.
    """
    name_lower = resolved.name.lower()

    # Exact basename match (case-insensitive).
    if name_lower in SENSITIVE_BASENAMES:
        return True

    # Prefix match — catches .env, .env.local, .env.production, etc.
    for prefix in SENSITIVE_BASENAME_PREFIXES:
        if name_lower.startswith(prefix):
            return True

    # Substring match — catches Secrets.txt, my-credentials.json, etc.
    for substr in SENSITIVE_BASENAME_SUBSTRINGS:
        if substr in name_lower:
            return True

    # Suffix match (already lowercased).
    suffix = resolved.suffix.lower()
    if suffix in SENSITIVE_SUFFIXES:
        return True

    # Directory segment match (e.g. .git/config, .ssh/id_rsa).
    parts = resolved.relative_to(relative_to).parts if relative_to is not None else resolved.parts
    for part in parts:
        if part.lower() in SENSITIVE_SEGMENTS:
            return True

    return False
