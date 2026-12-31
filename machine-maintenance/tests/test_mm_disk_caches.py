"""Per-kind legs for the cache checks ruling 2 added to Unix (design section 7).

Each new kind is exercised against a relocated cache root with the operating
system, the bounded runner, the tree measurer and directory existence all
injected, so the Linux and macOS columns run on this Linux host without touching
a real cache. The legs assert the resolved path, the threshold, the ``source:``
evidence tag, ``XDG_CACHE_HOME`` respect, and blocked-on-probe-failure.
"""

from __future__ import annotations

import shlex
from collections.abc import Callable
from pathlib import PurePosixPath

import pytest
from mm import locations
from mm.measure import TreeMeasure
from mm.proc import ProcResult
from mm.sections import cache_specs, disk, disk_caches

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

# Every case runs against a model home directory and an injected
# ``directory_exists``, never a real temporary directory: a Windows host's
# temporary path is not an absolute POSIX path, so a real one would resolve to
# nothing under the Linux and macOS columns this module exercises.
HOME = PurePosixPath("/model/home")


def _exists(*directories: PurePosixPath | str) -> Callable[[str], bool]:
    allowed = {str(directory) for directory in directories}
    return lambda value: value in allowed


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
    kind: str, os_name: str = "linux"
) -> tuple[locations.Environment, str, str, Callable[[str], bool]]:
    """Relocate one kind under the model home and report its directory exists."""
    env_var, source = NEW_SINGLE_KINDS[kind]
    home = HOME
    if os_name == "macos":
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
    environment = locations.Environment(
        os_name=os_name, home=str(home), variables=variables
    )
    return environment, target, source, _exists(target)


@pytest.mark.parametrize("kind", sorted(NEW_SINGLE_KINDS))
def test_new_unix_cache_kind_over_threshold_emits_a_finding(kind: str) -> None:
    environment, target, source, exists = _setup(kind)
    spec = cache_specs.CACHE_SPECS[kind]
    size = spec.threshold + 1
    result = disk.run(
        environment,
        runner=_fail_runner,
        measure=_measure_only(target, size),
        directory_exists=exists,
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


def _assert_glob_stays_inside(action: str, directory: str) -> None:
    """Prove the trailing star is the only unquoted glob and sits under ``directory``.

    ``shlex.split`` drops quoting, so it cannot tell a quoted star from a bare one.
    Stripping the final ``/*`` must leave a complete, balanced command whose one
    path word is the exact directory: if the star were inside quotes the strip
    would leave an unterminated quote and ``shlex.split`` would raise.
    """
    assert action.endswith("/*")
    assert shlex.split(action[:-2]) == ["rm", "-rf", directory]
    assert action == f"rm -rf {shlex.quote(directory)}/*"


@pytest.mark.parametrize(
    "kind",
    [
        "cache_pnpm_http",
        "cache_sublime_index",
        "cache_nvidia_glcache",
        "cache_puppeteer",
    ],
)
def test_cache_removal_suggestion_round_trips_special_path_issue_159(
    kind: str,
) -> None:
    environment, target, _source, _exists_cache = _setup(kind)
    special_target = f"{target} $dollar `touch injected` \"double' single"
    environment_override = NEW_SINGLE_KINDS[kind][0]
    if environment_override is not None:
        environment.variables[environment_override] = special_target
    else:
        special_cache_root = str(HOME / "xdg $dollar `touch injected` \"double' single")
        environment.variables["XDG_CACHE_HOME"] = special_cache_root
        special_target = str(PurePosixPath(special_cache_root) / "sublime-text/Index")
    spec = cache_specs.CACHE_SPECS[kind]

    result = disk.run(
        environment,
        runner=_fail_runner,
        measure=_measure_only(special_target, spec.threshold + 1),
        directory_exists=_exists(special_target),
    )
    finding = next(item for item in result.findings if item.kind == kind)

    if kind == "cache_nvidia_glcache":
        _assert_glob_stays_inside(finding.action_on_approval, special_target)
    else:
        assert shlex.split(finding.action_on_approval) == ["rm", "-rf", special_target]


@pytest.mark.parametrize("kind", sorted(NEW_SINGLE_KINDS))
def test_new_unix_cache_kind_under_threshold_is_clean_not_a_finding(
    kind: str,
) -> None:
    environment, target, _source, exists = _setup(kind)
    spec = cache_specs.CACHE_SPECS[kind]
    size = max(0, spec.threshold - 1)
    result = disk.run(
        environment,
        runner=_fail_runner,
        measure=_measure_only(target, size),
        directory_exists=exists,
    )
    assert not [finding for finding in result.findings if finding.kind == kind]
    assert spec.clean, "every ruling-2 kind records an under-threshold clean line"
    assert any(
        spec.name in line and "under threshold" in line for line in result.clean
    ), result.clean


def test_truncated_under_threshold_cache_is_blocked_never_clean() -> None:
    environment, target, _source, exists = _setup("cache_go_build")

    def measure(path, **kwargs) -> TreeMeasure:
        return TreeMeasure(
            path=path,
            exists=path == target,
            size_bytes=1024,
            file_count=3,
            truncated=True,
        )

    result = disk.run(
        environment, runner=_fail_runner, measure=measure, directory_exists=exists
    )
    assert any("Disk measurement capped" in line for line in result.blocked)
    assert not any("under threshold" in line for line in result.clean)


@pytest.mark.parametrize(
    "kind", ["cache_sublime_index", "cache_go_build", "cache_cargo"]
)
def test_new_unix_cache_kind_measure_failure_is_blocked(kind: str) -> None:
    environment, target, _source, exists = _setup(kind)
    result = disk.run(
        environment,
        runner=_fail_runner,
        measure=_measure_only(target, 0, error="could not inspect: permission denied"),
        directory_exists=exists,
    )
    assert not [finding for finding in result.findings if finding.kind == kind]
    assert any(f"could not measure {target}" in line for line in result.blocked)


def test_a_table_kind_follows_xdg_cache_home() -> None:
    environment, target, source, exists = _setup("cache_sublime_index")
    assert source == "table"
    assert target == str(HOME / "xdg" / "sublime-text" / "Index")
    spec = cache_specs.CACHE_SPECS["cache_sublime_index"]
    result = disk.run(
        environment,
        runner=_fail_runner,
        measure=_measure_only(target, spec.threshold + 1),
        directory_exists=exists,
    )
    finding = next(f for f in result.findings if f.kind == "cache_sublime_index")
    assert finding.path == target
    assert "source: table" in finding.evidence


def test_a_query_answer_tags_the_source_as_query() -> None:
    reported = HOME / "go-build"

    def runner(argv, *, timeout=15.0, env=None, cwd=None) -> ProcResult:
        if tuple(argv) == ("go", "env", "GOCACHE"):
            return ProcResult(
                argv=tuple(argv), exit_code=0, stdout=f"{reported}\n", stderr=""
            )
        return _fail_runner(argv, timeout=timeout, env=env, cwd=cwd)

    environment = locations.Environment(
        os_name="linux",
        home=str(HOME),
        variables={"HOME": str(HOME), "PATH": ""},
    )
    spec = cache_specs.CACHE_SPECS["cache_go_build"]
    result = disk.run(
        environment,
        runner=runner,
        measure=_measure_only(str(reported), spec.threshold + 1),
        directory_exists=_exists(reported),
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
    kind: str, expected_rel: str
) -> None:
    if kind in NEW_SINGLE_KINDS:
        environment, target, _source, exists = _setup(kind, os_name="macos")
    else:
        # cache_uv keeps its raw-byte evidence shape; relocate it through the table.
        environment = locations.Environment(
            os_name="macos", home=str(HOME), variables={"HOME": str(HOME), "PATH": ""}
        )
        target = str(HOME / expected_rel)
        exists = _exists(target)
    assert target == str(HOME / expected_rel)
    spec = cache_specs.CACHE_SPECS[kind]
    result = disk.run(
        environment,
        runner=_fail_runner,
        measure=_measure_only(target, spec.threshold + 1),
        directory_exists=exists,
    )
    finding = next(f for f in result.findings if f.kind == kind)
    assert finding.os == "macos"
    assert finding.path == target


def _chrome_profile(
    monkeypatch: pytest.MonkeyPatch, *leaves: str
) -> tuple[locations.Environment, PurePosixPath, Callable[[str], bool]]:
    """A model Chrome profile with the named cache leaves and a Cookies folder."""
    xdg = HOME / "xdg"
    root = xdg / "google-chrome"
    profile = root / "Default"
    # The profile listing reads the real directory, so it is replaced by the
    # one profile the model has.
    monkeypatch.setattr(
        disk_caches,
        "_profile_names",
        lambda path: ["Default"] if path == str(root) else [],
    )
    environment = locations.Environment(
        os_name="linux",
        home=str(HOME),
        variables={"HOME": str(HOME), "XDG_CACHE_HOME": str(xdg), "PATH": ""},
    )
    existing = [root, profile / "Cookies", *(profile / leaf for leaf in leaves)]
    return environment, profile, _exists(*existing)


def test_browser_cache_subdir_emits_one_finding_per_audited_leaf(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    leaves = ("Cache", "Code Cache", "GPUCache")
    environment, profile, exists = _chrome_profile(monkeypatch, *leaves)
    leaf_paths = {str(profile / leaf) for leaf in leaves}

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

    result = disk.run(
        environment, runner=_fail_runner, measure=measure, directory_exists=exists
    )
    browser = [f for f in result.findings if f.kind == "browser_cache_subdir"]
    assert {f.path for f in browser} == leaf_paths
    assert all(f.classification == "safe-mechanical" for f in browser)
    assert all("process_stopped:chrome" in f.precondition for f in browser)
    # A non-audited leaf under the profile is never a deletion target.
    assert all(str(profile / "Cookies") not in f.path for f in browser)


def test_browser_removal_suggestion_round_trips_special_path_issue_159(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    home = PurePosixPath("/model/home $dollar `touch injected` \"double' single")
    root = home / "google-chrome"
    profile = root / "Default"
    leaf = profile / "Cache"
    monkeypatch.setattr(
        disk_caches,
        "_profile_names",
        lambda path: ["Default"] if path == str(root) else [],
    )
    environment = locations.Environment(
        os_name="linux",
        home=str(home),
        variables={"HOME": str(home), "XDG_CACHE_HOME": str(home), "PATH": ""},
    )

    result = disk.run(
        environment,
        runner=_fail_runner,
        measure=_measure_only(str(leaf), 250 * 1024 * 1024),
        directory_exists=_exists(root, leaf),
    )
    finding = next(
        item for item in result.findings if item.kind == "browser_cache_subdir"
    )

    assert shlex.split(finding.action_on_approval) == ["rm", "-rf", str(leaf)]


def test_browser_cache_subdir_below_the_total_threshold_emits_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    environment, profile, exists = _chrome_profile(monkeypatch, "Cache")
    leaf = str(profile / "Cache")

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

    result = disk.run(
        environment, runner=_fail_runner, measure=measure, directory_exists=exists
    )
    assert not [f for f in result.findings if f.kind == "browser_cache_subdir"]


def test_xcode_removal_suggestion_round_trips_special_path_issue_159() -> None:
    home = PurePosixPath("/model/home $dollar `touch injected` \"double' single")
    derived = home / "Library/Developer/Xcode/DerivedData"
    environment = locations.Environment(
        os_name="macos", home=str(home), variables={"HOME": str(home), "PATH": ""}
    )

    result = disk.run(
        environment,
        runner=_fail_runner,
        measure=_measure_only(str(derived), disk.XCODE_DERIVEDDATA_THRESHOLD + 1),
        directory_exists=_exists(derived),
    )
    finding = next(
        item for item in result.findings if item.kind == "cache_xcode_deriveddata"
    )

    _assert_glob_stays_inside(finding.action_on_approval, str(derived))


def _unity_hub(
    monkeypatch: pytest.MonkeyPatch, *versions: str
) -> tuple[locations.Environment, PurePosixPath, Callable[[str], bool]]:
    """A model Unity Hub with the named Editor installs under the home."""
    editor_root = HOME / "Unity" / "Hub" / "Editor"
    # The install listing reads the real directory, so it is replaced.
    monkeypatch.setattr(
        disk_caches,
        "_list_dirs",
        lambda path: list(versions) if path == str(editor_root) else [],
    )
    environment = locations.Environment(
        os_name="linux", home=str(HOME), variables={"HOME": str(HOME), "PATH": ""}
    )
    return environment, editor_root, _exists(editor_root)


def test_unity_editors_over_the_cap_are_reported(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    environment, editor_root, exists = _unity_hub(
        monkeypatch, "2021.3.0f1", "2022.3.0f1", "2023.1.0f1"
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

    result = disk.run(
        environment, runner=_fail_runner, measure=measure, directory_exists=exists
    )
    unity = [f for f in result.findings if f.kind == "unity_multiple_editors"]
    assert len(unity) == 1
    assert unity[0].path == str(editor_root)
    assert "3 Unity Editor installs" in unity[0].what
    assert unity[0].precondition == "process_stopped:Unity"


def test_unity_editors_under_the_cap_are_not_reported(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    environment, editor_root, exists = _unity_hub(
        monkeypatch, "2021.3.0f1", "2022.3.0f1"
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

    result = disk.run(
        environment, runner=_fail_runner, measure=measure, directory_exists=exists
    )
    assert not [f for f in result.findings if f.kind == "unity_multiple_editors"]


def test_an_unformable_cache_location_is_blocked_never_clean() -> None:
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
