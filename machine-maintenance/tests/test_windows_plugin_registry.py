"""The Windows plugin-cache check must not proceed on an unverifiable registry.

Without a readable ``installed_plugins.json`` the check cannot tell an aborted
``temp_git_*`` clone from a live plugin checkout, so it has to report blocked
instead of emitting a finding. These cases call the Python section with a
synthetic home directory, so no host cache or plugin registry is touched.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from mm import locations
from mm.sections import windows_harness

CLONE = "temp_git_deadbeef"
OTHER_CLONE = "temp_git_cafebabe"
NEEDLE = "Plugin registry could not be verified"

# id: registry shape, cache clones, clones the registry installs, the clones the
# check may still report, and whether the check has to report blocked.
CASES: dict[str, dict[str, Any]] = {
    "registry-installs-the-clone": {
        "registry": "installed",
        "clones": (CLONE,),
        "installed": (CLONE,),
        "stale": (),
        "blocked": False,
    },
    "registry-installs-nothing": {
        "registry": "installed",
        "clones": (CLONE,),
        "installed": (),
        "stale": (CLONE,),
        "blocked": False,
    },
    "registry-installs-one-of-two": {
        "registry": "installed",
        "clones": (CLONE, OTHER_CLONE),
        "installed": (CLONE,),
        "stale": (OTHER_CLONE,),
        "blocked": False,
    },
    "registry-is-not-json": {
        "registry": "not-json",
        "clones": (CLONE,),
        "installed": (),
        "stale": (),
        "blocked": True,
    },
    "registry-lacks-a-plugins-object": {
        "registry": "no-plugins",
        "clones": (CLONE,),
        "installed": (),
        "stale": (),
        "blocked": True,
    },
    "registry-plugins-is-a-list": {
        "registry": "plugins-list",
        "clones": (CLONE,),
        "installed": (),
        "stale": (),
        "blocked": True,
    },
    "registry-entry-lacks-install-path": {
        "registry": "no-install-path",
        "clones": (CLONE,),
        "installed": (),
        "stale": (),
        "blocked": True,
    },
    "registry-file-is-missing": {
        "registry": "missing",
        "clones": (CLONE,),
        "installed": (),
        "stale": (),
        "blocked": True,
    },
    "cache-directory-is-missing": {
        "registry": "installed",
        "clones": (),
        "installed": (),
        "stale": (),
        "blocked": False,
    },
}


def _registry_document(shape: str, installed: tuple[Path, ...]) -> str | None:
    if shape == "missing":
        return None
    if shape == "not-json":
        return "{ truncated mid-object"
    if shape == "no-plugins":
        return json.dumps({"version": 1})
    if shape == "plugins-list":
        return json.dumps(
            {"plugins": [{"installPath": str(path)} for path in installed]}
        )
    if shape == "no-install-path":
        return json.dumps({"plugins": {"marketplace-a": [{"version": "1.0.0"}]}})
    return json.dumps(
        {
            "plugins": {
                "marketplace-a": [{"installPath": str(path)} for path in installed],
            }
        }
    )


def _build_fixture(tmp_path: Path, case: str) -> tuple[Path, dict[str, Path]]:
    """Create a home directory holding the plugin registry and cache clones."""
    spec = CASES[case]
    home = tmp_path / "home"
    plugins = home / ".claude" / "plugins"
    cache = plugins / "cache"
    clones: dict[str, Path] = {}
    if spec["clones"]:
        cache.mkdir(parents=True)
    else:
        plugins.mkdir(parents=True)
    for name in spec["clones"]:
        clone = cache / name
        clone.mkdir()
        (clone / "plugin.json").write_text("{}", encoding="utf-8")
        (clone / "blob.bin").write_bytes(b"x" * 4096)
        clones[name] = clone
    installed = tuple(clones[name] for name in spec["installed"])
    document = _registry_document(spec["registry"], installed)
    if document is not None:
        (plugins / "installed_plugins.json").write_text(document, encoding="utf-8")
    return home, clones


def _run_harness(home: Path):
    environment = locations.Environment(
        "windows", str(home), {"HOME": str(home), "USERPROFILE": str(home)}
    )
    return windows_harness.run(environment)


@pytest.mark.parametrize("case", sorted(CASES), ids=sorted(CASES))
def test_plugin_cache_check_requires_a_verifiable_registry(
    tmp_path: Path, case: str
) -> None:
    home, clones = _build_fixture(tmp_path, case)

    result = _run_harness(home)

    findings = [item for item in result.findings if item.kind == "plugin_cache_stale"]
    blocked = [entry for entry in result.blocked if NEEDLE in entry]
    stale = result.raw["stale_plugin_cache"]
    spec = CASES[case]
    if spec["blocked"]:
        # An unverifiable registry stops the check: it reports blocked, emits no
        # finding, and the raw export reads null rather than an empty collection.
        assert blocked, result.blocked
        assert findings == [], findings
        assert stale is None, stale
        for clone in clones.values():
            assert (clone / "blob.bin").exists()
    else:
        assert blocked == [], blocked
        assert sorted(item.path for item in findings) == sorted(
            str(clones[name]) for name in spec["stale"]
        ), (findings, result.blocked)
        assert stale == [str(clones[name]) for name in spec["stale"]], stale
        for name in spec["stale"]:
            finding = next(item for item in findings if item.path == str(clones[name]))
            assert finding.reclaim_bytes == 4096 + len("{}"), finding
