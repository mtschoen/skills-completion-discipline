"""Per-kind legs for the cache checks ruling 2 added to Unix (design section 7).

Each new kind is exercised against a relocated cache root with the operating
system, the bounded runner, the tree measurer and directory existence all
injected, so the Linux and macOS columns run on this Linux host without touching
a real cache. The legs assert the resolved path, the threshold, the ``source:``
evidence tag, ``XDG_CACHE_HOME`` respect, and blocked-on-probe-failure.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path

import pytest
from mm import locations
from mm.measure import TreeMeasure
from mm.proc import ProcResult
from mm.sections import disk

# kind -> (environment override that relocates it, expected source tag). The two
# kinds with no documented override relocate through the per-OS table instead.
NEW_SINGLE_KINDS: dict[str, tuple[str | None, str]] = {
    "cache_pnpm_http": ("pnpm_config_cache_dir", "env"),
    "cache_yarn": ("YARN_CACHE_FOLDER", "env"),
    "cache_go_build": ("GOCACHE", "env"),
    "cache_go_mod": ("GOMODCACHE", "env"),
    "cache_nuget": ("NUGET_PACKAGES", "env"),
    "cache_nuget_http": ("NUGET_HTTP_CACHE_PATH", "env"),
    "cache_cargo": ("CARGO_HOME", "env"),
    "cache_rustup": ("RUSTUP_HOME", "env"),
    "cache_unity": ("ASSETSTORE_CACHE_PATH", "env"),
    "cache_puppeteer": ("PUPPETEER_CACHE_DIR", "env"),
    "cache_nvidia_glcache": ("__GL_SHADER_DISK_CACHE_PATH", "env"),
    "cache_jetbrains": (None, "table"),
    "cache_sublime_index": (None, "table"),
}

MTIME = "2026-01-01T00:00:00Z"


def _fail_runner(argv, *, timeout=15.0, env=None, cwd=None) -> ProcResult:
    """Every tool query and OS probe is absent, so nothing resolves by query."""
    return ProcResult(
        argv=tuple(argv), exit_code=-1, error=f"{argv[0]} was not found on PATH"
    )


def _measure_only(
    target: str, size: int, error: str = ""
) -> Callable[..., TreeMeasure]:
    """A measurer that answers only for ``target`` and reports nothing elsewhere."""

    def measure(path, **kwargs) -> TreeMeasure:
        if path != target:
            return TreeMeasure(path=path, exists=False, size_bytes=0, file_count=0)
        if error:
            return TreeMeasure(
                path=path, exists=True, size_bytes=0, file_count=0, error=error
            )
        return TreeMeasure(
            path=path,
            exists=True,
            size_bytes=size,
            file_count=3,
            newest_mtime=MTIME,
        )

    return measure


def _setup(
    kind: str, tmp_path: Path, os_name: str = "linux"
) -> tuple[locations.Environment, str, str]:
    """Relocate one kind under ``tmp_path`` and create its cache directory."""
    env_var, source = NEW_SINGLE_KINDS[kind]
    home = tmp_path
    if os_name == "windows":
        variables: dict[str, str] = {"USERPROFILE": str(home), "PATH": ""}
    elif os_name == "macos":
        variables = {"HOME": str(home), "PATH": ""}
    else:
        variables = {
            "HOME": str(home),
            "XDG_CACHE_HOME": str(home / "xdg"),
            "XDG_DATA_HOME": str(home / "data"),
            "PATH": "",
        }
    if env_var is not None:
        target = str(home / "relocated" / kind)
        variables[env_var] = target
    else:
        probe = locations.Environment(
            os_name=os_name, home=str(home), variables=variables
        )
        cell = locations.CACHE_LOCATIONS[kind].candidates(os_name)
        assert cell is not None
        target = locations.render(cell[0], probe)
    os.makedirs(target, exist_ok=True)
    environment = locations.Environment(
        os_name=os_name, home=str(home), variables=variables
    )
    return environment, target, source


@pytest.mark.parametrize("kind", sorted(NEW_SINGLE_KINDS))
def test_new_unix_cache_kind_over_threshold_emits_a_finding(
    kind: str, tmp_path: Path
) -> None:
    environment, target, source = _setup(kind, tmp_path)
    spec = disk.CACHE_SPECS[kind]
    size = spec.threshold + 1
    result = disk.run(
        environment, runner=_fail_runner, measure=_measure_only(target, size)
    )
    matches = [finding for finding in result.findings if finding.kind == kind]
    assert len(matches) == 1, result.findings
    finding = matches[0]
    assert finding.path == target
    assert finding.section == "disk"
    assert finding.os == environment.os_name
    assert finding.classification == spec.classification
    assert finding.precondition == spec.precondition
    assert finding.reclaim_bytes == size
    assert finding.action_on_approval
    assert f"source: {source}" in finding.evidence


@pytest.mark.parametrize("kind", sorted(NEW_SINGLE_KINDS))
def test_new_unix_cache_kind_under_threshold_is_clean_not_a_finding(
    kind: str, tmp_path: Path
) -> None:
    environment, target, _source = _setup(kind, tmp_path)
    spec = disk.CACHE_SPECS[kind]
    size = max(0, spec.threshold - 1)
    result = disk.run(
        environment, runner=_fail_runner, measure=_measure_only(target, size)
    )
    assert not [finding for finding in result.findings if finding.kind == kind]
    assert spec.clean, "every ruling-2 kind records an under-threshold clean line"
    assert any(
        spec.name in line and "under threshold" in line for line in result.clean
    ), result.clean


def test_truncated_under_threshold_cache_is_blocked_never_clean(
    tmp_path: Path,
) -> None:
    environment, target, _source = _setup("cache_go_build", tmp_path)

    def measure(path, **kwargs) -> TreeMeasure:
        return TreeMeasure(
            path=path,
            exists=path == target,
            size_bytes=1024,
            file_count=3,
            truncated=True,
        )

    result = disk.run(environment, runner=_fail_runner, measure=measure)
    assert any("Disk measurement capped" in line for line in result.blocked)
    assert not any("under threshold" in line for line in result.clean)


@pytest.mark.parametrize(
    "kind", ["cache_sublime_index", "cache_go_build", "cache_cargo"]
)
def test_new_unix_cache_kind_measure_failure_is_blocked(
    kind: str, tmp_path: Path
) -> None:
    environment, target, _source = _setup(kind, tmp_path)
    result = disk.run(
        environment,
        runner=_fail_runner,
        measure=_measure_only(target, 0, error="could not inspect: permission denied"),
    )
    assert not [finding for finding in result.findings if finding.kind == kind]
    assert any(f"could not measure {target}" in line for line in result.blocked)


def test_a_table_kind_follows_xdg_cache_home(tmp_path: Path) -> None:
    environment, target, source = _setup("cache_sublime_index", tmp_path)
    assert source == "table"
    assert target == str(tmp_path / "xdg" / "sublime-text" / "Index")
    spec = disk.CACHE_SPECS["cache_sublime_index"]
    result = disk.run(
        environment,
        runner=_fail_runner,
        measure=_measure_only(target, spec.threshold + 1),
    )
    finding = next(f for f in result.findings if f.kind == "cache_sublime_index")
    assert finding.path == target
    assert "source: table" in finding.evidence


def test_a_query_answer_tags_the_source_as_query(tmp_path: Path) -> None:
    reported = tmp_path / "go-build"
    reported.mkdir()

    def runner(argv, *, timeout=15.0, env=None, cwd=None) -> ProcResult:
        if tuple(argv) == ("go", "env", "GOCACHE"):
            return ProcResult(
                argv=tuple(argv), exit_code=0, stdout=f"{reported}\n", stderr=""
            )
        return _fail_runner(argv, timeout=timeout, env=env, cwd=cwd)

    environment = locations.Environment(
        os_name="linux",
        home=str(tmp_path),
        variables={"HOME": str(tmp_path), "PATH": ""},
    )
    spec = disk.CACHE_SPECS["cache_go_build"]
    result = disk.run(
        environment,
        runner=runner,
        measure=_measure_only(str(reported), spec.threshold + 1),
    )
    finding = next(f for f in result.findings if f.kind == "cache_go_build")
    assert finding.path == str(reported)
    assert "source: query" in finding.evidence


@pytest.mark.parametrize(
    ("kind", "expected_rel"),
    [
        ("cache_sublime_index", "Library/Caches/Sublime Text/Index"),
        ("cache_jetbrains", "Library/Caches/JetBrains"),
        ("cache_uv", "Library/Caches/uv"),
    ],
)
def test_the_macos_column_resolves_on_a_linux_runner(
    kind: str, expected_rel: str, tmp_path: Path
) -> None:
    if kind in NEW_SINGLE_KINDS:
        environment, target, _source = _setup(kind, tmp_path, os_name="macos")
    else:
        # cache_uv keeps its audit.sh shape; relocate it through the table.
        home = tmp_path
        environment = locations.Environment(
            os_name="macos", home=str(home), variables={"HOME": str(home), "PATH": ""}
        )
        target = str(home / expected_rel)
        os.makedirs(target, exist_ok=True)
    assert target == str(tmp_path / expected_rel)
    spec = disk.CACHE_SPECS[kind]
    result = disk.run(
        environment,
        runner=_fail_runner,
        measure=_measure_only(target, spec.threshold + 1),
    )
    finding = next(f for f in result.findings if f.kind == kind)
    assert finding.os == "macos"
    assert finding.path == target


def test_browser_cache_subdir_emits_one_finding_per_audited_leaf(
    tmp_path: Path,
) -> None:
    home = tmp_path
    xdg = home / "xdg"
    profile = xdg / "google-chrome" / "Default"
    leaves = ("Cache", "Code Cache", "GPUCache")
    for leaf in leaves:
        (profile / leaf).mkdir(parents=True)
    (profile / "Cookies").mkdir(parents=True, exist_ok=True)
    leaf_paths = {str(profile / leaf) for leaf in leaves}
    environment = locations.Environment(
        os_name="linux",
        home=str(home),
        variables={"HOME": str(home), "XDG_CACHE_HOME": str(xdg), "PATH": ""},
    )

    def measure(path, **kwargs) -> TreeMeasure:
        if path in leaf_paths:
            return TreeMeasure(
                path=path,
                exists=True,
                size_bytes=100 * 1024 * 1024,
                file_count=2,
                newest_mtime=MTIME,
            )
        return TreeMeasure(path=path, exists=False, size_bytes=0, file_count=0)

    result = disk.run(environment, runner=_fail_runner, measure=measure)
    browser = [f for f in result.findings if f.kind == "browser_cache_subdir"]
    assert {f.path for f in browser} == leaf_paths
    assert all(f.classification == "safe-mechanical" for f in browser)
    assert all("process_stopped:chrome" in f.precondition for f in browser)
    # A non-audited leaf under the profile is never a deletion target.
    assert all(str(profile / "Cookies") not in f.path for f in browser)


def test_browser_cache_subdir_below_the_total_threshold_emits_nothing(
    tmp_path: Path,
) -> None:
    home = tmp_path
    xdg = home / "xdg"
    profile = xdg / "google-chrome" / "Default"
    (profile / "Cache").mkdir(parents=True)
    leaf = str(profile / "Cache")
    environment = locations.Environment(
        os_name="linux",
        home=str(home),
        variables={"HOME": str(home), "XDG_CACHE_HOME": str(xdg), "PATH": ""},
    )

    def measure(path, **kwargs) -> TreeMeasure:
        if path == leaf:
            return TreeMeasure(
                path=path,
                exists=True,
                size_bytes=1024,
                file_count=1,
                newest_mtime=MTIME,
            )
        return TreeMeasure(path=path, exists=False, size_bytes=0, file_count=0)

    result = disk.run(environment, runner=_fail_runner, measure=measure)
    assert not [f for f in result.findings if f.kind == "browser_cache_subdir"]


def test_unity_editors_over_the_cap_are_reported(tmp_path: Path) -> None:
    home = tmp_path
    editor_root = home / "Unity" / "Hub" / "Editor"
    for version in ("2021.3.0f1", "2022.3.0f1", "2023.1.0f1"):
        (editor_root / version).mkdir(parents=True)
    environment = locations.Environment(
        os_name="linux", home=str(home), variables={"HOME": str(home), "PATH": ""}
    )

    def measure(path, **kwargs) -> TreeMeasure:
        if path.startswith(str(editor_root)):
            return TreeMeasure(
                path=path,
                exists=True,
                size_bytes=4 * 1024**3,
                file_count=10,
                newest_mtime=MTIME,
            )
        return TreeMeasure(path=path, exists=False, size_bytes=0, file_count=0)

    result = disk.run(environment, runner=_fail_runner, measure=measure)
    unity = [f for f in result.findings if f.kind == "unity_multiple_editors"]
    assert len(unity) == 1
    assert unity[0].path == str(editor_root)
    assert "3 Unity Editor installs" in unity[0].what
    assert unity[0].precondition == "process_stopped:Unity"


def test_unity_editors_under_the_cap_are_not_reported(tmp_path: Path) -> None:
    home = tmp_path
    editor_root = home / "Unity" / "Hub" / "Editor"
    for version in ("2021.3.0f1", "2022.3.0f1"):
        (editor_root / version).mkdir(parents=True)
    environment = locations.Environment(
        os_name="linux", home=str(home), variables={"HOME": str(home), "PATH": ""}
    )

    def measure(path, **kwargs) -> TreeMeasure:
        if path.startswith(str(editor_root)):
            return TreeMeasure(
                path=path,
                exists=True,
                size_bytes=4 * 1024**3,
                file_count=10,
                newest_mtime=MTIME,
            )
        return TreeMeasure(path=path, exists=False, size_bytes=0, file_count=0)

    result = disk.run(environment, runner=_fail_runner, measure=measure)
    assert not [f for f in result.findings if f.kind == "unity_multiple_editors"]


def test_an_unformable_cache_location_is_blocked_never_clean(tmp_path: Path) -> None:
    # A relative home means no absolute candidate can be formed for any kind, so
    # each applicable cache reports blocked and none reports clean.
    environment = locations.Environment(
        os_name="linux", home="relative/home", variables={}
    )
    result = disk.run(
        environment,
        runner=_fail_runner,
        measure=lambda path, **kwargs: TreeMeasure(
            path=path, exists=False, size_bytes=0, file_count=0
        ),
    )
    blocked_text = "\n".join(result.blocked)
    assert "cache_jetbrains" in blocked_text
    assert "unity_multiple_editors" in blocked_text
    assert "no resolved location" in blocked_text
    assert not [f for f in result.findings if f.kind == "cache_jetbrains"]
    assert not any("JetBrains" in line for line in result.clean)
