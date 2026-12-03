"""v2.3.19: the Cline plugin needs nothing from Cline at runtime (board ruling, 3 Dec 2026).

Environment: the plugin is installed by path with `dist/` committed, so users run no npm. Threat model: known-vulnerable
third-party code shipped to users. The plugin imports only TYPES from `@cline/shared` (erased at compile time), so its
built file loads Node built-ins only, and `@cline/*` is a build-time devDependency. Until v2.3.19 `package.json` listed
`@cline/sdk` as a runtime dependency, which pulled 252 packages (9 critical Snyk findings) into every scan and any
`npm install --production`. These tests pin that it stays out.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parent.parent / "extensions" / "mori-cline-plugin"

_REQUIRE = re.compile(r"""\brequire\s*\(\s*(['"])([^'"]+)\1\s*\)""")
_DYNAMIC_IMPORT = re.compile(r"""(?<![\w$.])import\s*\(""")
_STATIC_IMPORT = re.compile(r"""^\s*(?:import|export)\s[^;]*?\bfrom\s*(['"])([^'"]+)\1""", re.M)


def _node_builtins() -> set[str]:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not on PATH (CI runners have it)")
    out = subprocess.run(
        [node, "-p", "JSON.stringify(require('module').builtinModules)"],
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    ).stdout
    return set(json.loads(out))


def runtime_violations(js: str, builtins: set[str]) -> list[str]:
    """Every module a built JS file could load at runtime that is not a Node built-in, plus any dynamic import()."""
    bad: list[str] = []
    specs = [m.group(2) for m in _REQUIRE.finditer(js)] + [
        m.group(2) for m in _STATIC_IMPORT.finditer(js)
    ]
    for spec in specs:
        name = spec[len("node:") :] if spec.startswith("node:") else spec
        if name not in builtins:
            bad.append(spec)
    if _DYNAMIC_IMPORT.search(js):
        bad.append("dynamic import()")
    return bad


def test_the_built_plugin_loads_only_node_builtins():
    builtins = _node_builtins()
    js = (PLUGIN / "dist" / "mori-plugin.js").read_text(encoding="utf-8")
    assert _REQUIRE.search(js), (
        "the scan found no require() at all — the pattern no longer matches the build output"
    )
    assert runtime_violations(js, builtins) == []


@pytest.mark.parametrize(
    "stub, expected",
    [
        ('const s = require("@cline/shared");', "@cline/shared"),
        ("const m = await import('@cline/sdk');", "dynamic import()"),
        ('import { x } from "@cline/sdk";', "@cline/sdk"),
    ],
)
def test_the_check_fails_on_a_runtime_cline_load(stub, expected):
    """Negative controls: the check must catch a stubbed require(), dynamic import() and static import."""
    builtins = _node_builtins()
    js = (PLUGIN / "dist" / "mori-plugin.js").read_text(encoding="utf-8") + "\n" + stub + "\n"
    assert expected in runtime_violations(js, builtins)


def test_node_prefixed_builtins_are_allowed():
    builtins = _node_builtins()
    assert runtime_violations('const fs = require("node:fs");', builtins) == []


def test_the_manifest_has_no_runtime_cline_dependency():
    pkg = json.loads((PLUGIN / "package.json").read_text(encoding="utf-8"))
    for section in ("dependencies", "peerDependencies", "optionalDependencies"):
        assert not any(name.startswith("@cline/") for name in pkg.get(section) or {}), section
    assert (
        pkg["devDependencies"].get("@cline/shared") == "0.0.41"
    )  # exact: the types tsc compiles against
    assert "@cline/sdk" not in pkg["devDependencies"]


def test_the_lockfile_carries_no_cline_sdk_tree():
    lock = json.loads((PLUGIN / "package-lock.json").read_text(encoding="utf-8"))
    names = set(lock.get("packages", {}))
    assert not any(
        n.endswith("/@cline/sdk") or "simple-git" in n or n.endswith("/cross-spawn") for n in names
    )
    assert lock["packages"][""].get("dependencies") in (None, {})
