"""Cache location resolution: query, env override, per-OS table, source tags.

Every case injects the operating system and the host view (home directory and
environment variables), so the Windows and macOS columns of the spec section 4
table are exercised on a Linux runner. Directory existence is injectable for
the same reason: a rendered Windows path cannot exist on this host.
"""

from __future__ import annotations

import os
from pathlib import Path, PurePosixPath

import pytest
from mm import locations, proc
from stubtools import write_stub_tool

DOCUMENTED_KINDS = frozenset(
    {
        "cache_uv",
        "cache_pip",
        "cache_npm",
        "cache_pnpm",
        "cache_pnpm_http",
        "cache_yarn",
        "cache_go_build",
        "cache_go_mod",
        "cache_nuget",
        "cache_nuget_http",
        "cache_cargo",
        "cache_rustup",
        "cache_jetbrains",
        "cache_unity",
        "unity_multiple_editors",
        "cache_nvidia_glcache",
        "cache_nvidia_dxcache",
        "cache_d3dscache",
        "cache_puppeteer",
        "browser_cache_subdir",
        "cache_sublime_index",
    }
)


# The Linux column is exercised with a model home directory and an injected
# ``directory_exists``, never a real temporary directory: a Windows host's
# temporary path is not an absolute POSIX path, so a real one would resolve to
# nothing there. Only the stub tool on ``PATH`` is a real file.
HOME = PurePosixPath("/model/home")


def _environment(
    os_name: str, home: Path | PurePosixPath, **variables: str
) -> locations.Environment:
    values = {"HOME": str(home), "USERPROFILE": str(home)}
    values.update({key: str(value) for key, value in variables.items()})
    return locations.Environment(os_name=os_name, home=str(home), variables=values)


def _write_stub(bin_dir: Path, name: str, output: str, exit_code: int = 0) -> Path:
    """A fake cache tool on a temporary PATH: answer the query, record nothing."""
    return write_stub_tool(
        bin_dir,
        name,
        stdout_lines=output.split("\n"),
        stderr_lines=["stub: cache location unavailable"] if exit_code else [],
        exit_code=exit_code,
    )


def _recording_runner(result: proc.ProcResult | None = None):
    calls: list[tuple[tuple[str, ...], float, dict[str, str] | None]] = []

    def runner(
        argv, *, timeout=proc.DEFAULT_TIMEOUT_SECONDS, env=None, cwd=None
    ) -> proc.ProcResult:
        calls.append((tuple(argv), timeout, env))
        if result is not None:
            return result
        return proc.ProcResult(
            argv=tuple(argv), exit_code=1, stdout="", stderr="", error="not reached"
        )

    runner.calls = calls  # type: ignore[attr-defined]
    return runner


def _argv_runner(outputs: dict[tuple[str, ...], str]):
    """A runner answering per command line, so single-target queries differ."""
    calls: list[tuple[str, ...]] = []

    def runner(
        argv, *, timeout=proc.DEFAULT_TIMEOUT_SECONDS, env=None, cwd=None
    ) -> proc.ProcResult:
        calls.append(tuple(argv))
        return proc.ProcResult(
            argv=tuple(argv), exit_code=0, stdout=outputs[tuple(argv)], stderr=""
        )

    runner.calls = calls  # type: ignore[attr-defined]
    return runner


def _exists(*directories: PurePosixPath | str):
    allowed = {str(directory) for directory in directories}
    return lambda value: value in allowed


def test_table_covers_every_documented_kind() -> None:
    assert frozenset(locations.CACHE_LOCATIONS) == DOCUMENTED_KINDS


def _os_view(os_name: str) -> locations.Environment:
    """A fully populated host view for one operating system, host independent."""
    if os_name == "windows":
        return locations.Environment(
            os_name="windows",
            home="C:\\Users\\me",
            variables={
                "USERPROFILE": "C:\\Users\\me",
                "LOCALAPPDATA": "C:\\Users\\me\\AppData\\Local",
                "APPDATA": "C:\\Users\\me\\AppData\\Roaming",
                "ProgramFiles": "C:\\Program Files",
            },
        )
    home = "/Users/me" if os_name == "macos" else "/home/me"
    return locations.Environment(os_name=os_name, home=home, variables={"HOME": home})


@pytest.mark.parametrize("kind", sorted(DOCUMENTED_KINDS))
def test_every_documented_cell_renders_an_absolute_path(kind: str) -> None:
    """No unexpanded placeholder and no relative table entry, on any OS."""
    for os_name in ("linux", "macos", "windows"):
        view = _os_view(os_name)
        cells = locations.CACHE_LOCATIONS[kind].candidates(os_name)
        if cells is None:
            continue
        assert cells, f"{kind} lists no candidate on {os_name}"
        for cell in cells:
            rendered = locations.render(cell, view)
            assert "{" not in rendered, (kind, os_name, rendered)
            assert locations.is_absolute(rendered, os_name), (kind, os_name, rendered)


def test_query_wins_over_the_env_override_and_the_table(tmp_path: Path) -> None:
    reported = HOME / "queried"
    override = HOME / "override"
    table = HOME / "cache" / "uv"
    bin_dir = tmp_path / "bin"
    _write_stub(bin_dir, "uv", str(reported))
    environment = _environment(
        "linux",
        HOME,
        PATH=f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        UV_CACHE_DIR=str(override),
        XDG_CACHE_HOME=str(HOME / "cache"),
    )
    resolution = locations.resolve(
        "cache_uv",
        environment,
        directory_exists=_exists(reported, override, table),
    )
    assert resolution.path == str(reported)
    assert resolution.source == "query"
    assert resolution.evidence_tag == "source: query"
    assert resolution.applicable is True
    assert resolution.status == "resolved"
    assert resolution.attempts == ()


def test_failed_query_falls_through_to_the_env_override(tmp_path: Path) -> None:
    override = HOME / "override"
    bin_dir = tmp_path / "bin"
    _write_stub(bin_dir, "uv", "", exit_code=3)
    environment = _environment(
        "linux",
        HOME,
        PATH=str(bin_dir),
        UV_CACHE_DIR=str(override),
    )
    resolution = locations.resolve(
        "cache_uv", environment, directory_exists=_exists(override)
    )
    assert resolution.path == str(override)
    assert resolution.source == "env"
    assert resolution.evidence_tag == "source: env"
    assert any("uv cache dir" in attempt for attempt in resolution.attempts)
    assert any("exit 3" in attempt for attempt in resolution.attempts)


@pytest.mark.parametrize("output", ["one\ntwo", "relative/uv", ""])
def test_query_output_must_be_one_absolute_path(tmp_path: Path, output: str) -> None:
    table = HOME / "cache" / "uv"
    bin_dir = tmp_path / "bin"
    _write_stub(bin_dir, "uv", output)
    environment = _environment(
        "linux",
        HOME,
        PATH=str(bin_dir),
        XDG_CACHE_HOME=str(HOME / "cache"),
    )
    resolution = locations.resolve(
        "cache_uv", environment, directory_exists=_exists(table)
    )
    assert resolution.path == str(table)
    assert resolution.source == "table"
    assert resolution.evidence_tag == "source: table"
    assert any("one absolute path" in attempt for attempt in resolution.attempts)


def test_absent_tool_is_a_failed_query_not_an_audit_error(tmp_path: Path) -> None:
    table = HOME / "cache" / "uv"
    environment = _environment(
        "linux",
        HOME,
        PATH=str(tmp_path / "empty-bin"),
        XDG_CACHE_HOME=str(HOME / "cache"),
    )
    resolution = locations.resolve(
        "cache_uv", environment, directory_exists=_exists(table)
    )
    assert resolution.path == str(table)
    assert resolution.source == "table"
    assert any("uv" in attempt and "PATH" in attempt for attempt in resolution.attempts)


def test_a_kind_without_a_query_never_spawns() -> None:
    cargo = HOME / ".cargo"
    runner = _recording_runner()
    environment = _environment("linux", HOME, CARGO_HOME=str(cargo))
    resolution = locations.resolve(
        "cache_cargo", environment, runner=runner, directory_exists=_exists(cargo)
    )
    assert runner.calls == []
    assert resolution.path == str(cargo)
    assert resolution.source == "env"


def test_relative_env_override_falls_through_to_the_table(tmp_path: Path) -> None:
    table = HOME / "cache" / "uv"
    environment = _environment(
        "linux",
        HOME,
        PATH=str(tmp_path / "empty-bin"),
        UV_CACHE_DIR="relative/uv",
        XDG_CACHE_HOME=str(HOME / "cache"),
    )
    resolution = locations.resolve(
        "cache_uv", environment, directory_exists=_exists(table)
    )
    assert resolution.source == "table"
    assert any("UV_CACHE_DIR" in attempt for attempt in resolution.attempts)


@pytest.mark.parametrize(
    ("os_name", "variables", "kind", "expected", "source"),
    [
        (
            "linux",
            {"XDG_CACHE_HOME": "/xdg/cache"},
            "cache_uv",
            "/xdg/cache/uv",
            "table",
        ),
        ("linux", {}, "cache_uv", "/home/u/.cache/uv", "table"),
        ("linux", {}, "cache_pnpm", "/home/u/.local/share/pnpm/store", "table"),
        # XDG_DATA_HOME and GOPATH are the spec's Env column for these kinds, so
        # they outrank the table even though they expand to a table-shaped path.
        (
            "linux",
            {"XDG_DATA_HOME": "/xdg/data"},
            "cache_pnpm",
            "/xdg/data/pnpm/store",
            "env",
        ),
        ("linux", {}, "cache_npm", "/home/u/.npm", "table"),
        (
            "linux",
            {},
            "cache_nuget_http",
            "/home/u/.local/share/NuGet/http-cache",
            "table",
        ),
        (
            "macos",
            {},
            "cache_nuget_http",
            "/Users/u/.local/share/NuGet/http-cache",
            "table",
        ),
        ("linux", {}, "cache_go_mod", "/home/u/go/pkg/mod", "table"),
        ("linux", {"GOPATH": "/gopath"}, "cache_go_mod", "/gopath/pkg/mod", "env"),
        (
            "linux",
            {},
            "cache_sublime_index",
            "/home/u/.cache/sublime-text/Index",
            "table",
        ),
        ("macos", {}, "cache_uv", "/Users/u/Library/Caches/uv", "table"),
        ("macos", {}, "cache_pnpm", "/Users/u/Library/pnpm/store", "table"),
        (
            "macos",
            {},
            "unity_multiple_editors",
            "/Applications/Unity/Hub/Editor",
            "table",
        ),
        ("windows", {}, "cache_uv", "C:\\Users\\u\\AppData\\Local\\uv\\cache", "table"),
        (
            "windows",
            {},
            "cache_pip",
            "C:\\Users\\u\\AppData\\Local\\pip\\Cache",
            "table",
        ),
        (
            "windows",
            {},
            "cache_npm",
            "C:\\Users\\u\\AppData\\Local\\npm-cache",
            "table",
        ),
        ("windows", {}, "cache_go_mod", "C:\\Users\\u\\go\\pkg\\mod", "table"),
        (
            "windows",
            {"LOCALAPPDATA": "C:/Users/u/AppData/Local"},
            "cache_uv",
            "C:\\Users\\u\\AppData\\Local\\uv\\cache",
            "table",
        ),
        ("windows", {}, "cache_nuget", "C:\\Users\\u\\.nuget\\packages", "table"),
        (
            "windows",
            {},
            "unity_multiple_editors",
            "C:\\Program Files\\Unity\\Hub\\Editor",
            "table",
        ),
        (
            "windows",
            {},
            "cache_nvidia_glcache",
            "C:\\Users\\u\\AppData\\Local\\NVIDIA\\GLCache",
            "table",
        ),
        (
            "windows",
            {},
            "cache_d3dscache",
            "C:\\Users\\u\\AppData\\Local\\D3DSCache",
            "table",
        ),
    ],
)
def test_fallback_cells_follow_the_injected_operating_system(
    os_name: str, variables: dict[str, str], kind: str, expected: str, source: str
) -> None:
    if os_name == "windows":
        home = "C:\\Users\\u"
    elif os_name == "macos":
        home = "/Users/u"
    else:
        home = "/home/u"
    values = {
        "LOCALAPPDATA": "C:\\Users\\u\\AppData\\Local",
        "APPDATA": "C:\\Users\\u\\AppData\\Roaming",
        "ProgramFiles": "C:\\Program Files",
    }
    values.update(variables)
    environment = locations.Environment(os_name=os_name, home=home, variables=values)
    resolution = locations.resolve(
        kind,
        environment,
        runner=_recording_runner(),
        directory_exists=lambda value: True,
    )
    assert resolution.path == expected
    assert resolution.source == source
    assert resolution.evidence_tag == f"source: {source}"


@pytest.mark.parametrize("os_name", ["linux", "macos"])
def test_a_not_applicable_cell_excludes_the_kind(os_name: str) -> None:
    environment = locations.Environment(
        os_name=os_name, home="/home/u", variables={"HOME": "/home/u"}
    )
    resolution = locations.resolve(
        "cache_nvidia_dxcache", environment, directory_exists=lambda value: True
    )
    assert resolution.applicable is False
    assert resolution.path is None
    assert resolution.source == ""
    assert resolution.status == ""
    assert resolution.attempts == ()


def test_nvidia_glcache_prefers_the_driver_directory(tmp_path: Path) -> None:
    driver = HOME / ".nv" / "GLCache"
    xdg = HOME / "cache" / "nvidia" / "GLCache"
    environment = _environment(
        "linux",
        HOME,
        PATH=str(tmp_path / "empty-bin"),
        XDG_CACHE_HOME=str(HOME / "cache"),
    )
    resolution = locations.resolve(
        "cache_nvidia_glcache", environment, directory_exists=_exists(driver, xdg)
    )
    assert resolution.path == str(driver)
    assert resolution.source == "table"


def test_formed_candidates_that_do_not_exist_mean_absent_not_blocked(
    tmp_path: Path,
) -> None:
    environment = _environment(
        "linux",
        HOME,
        PATH=str(tmp_path / "empty-bin"),
        XDG_CACHE_HOME=str(HOME / "cache"),
    )
    resolution = locations.resolve(
        "cache_jetbrains", environment, directory_exists=_exists()
    )
    assert resolution.path is None
    assert resolution.applicable is True
    assert resolution.status == "absent"
    assert resolution.evidence_tag == "source: none"
    text = resolution.failure_text()
    assert "cache_jetbrains" in text
    assert "table" in text
    assert "clean" not in text.lower()


def test_no_formable_candidate_path_is_blocked(tmp_path: Path) -> None:
    environment = locations.Environment(
        os_name="linux", home="relative/home", variables={}
    )
    resolution = locations.resolve(
        "cache_jetbrains", environment, runner=_recording_runner()
    )
    assert resolution.path is None
    assert resolution.applicable is True
    assert resolution.status == "blocked"
    assert any("relative" in attempt for attempt in resolution.attempts)


def test_a_failed_query_does_not_make_an_otherwise_absent_cache_blocked(
    tmp_path: Path,
) -> None:
    bin_dir = tmp_path / "bin"
    _write_stub(bin_dir, "uv", "", exit_code=3)
    environment = _environment("linux", HOME, PATH=str(bin_dir))
    resolution = locations.resolve("cache_uv", environment, directory_exists=_exists())
    assert resolution.path is None
    assert resolution.status == "absent"
    assert any("exit 3" in attempt for attempt in resolution.attempts)


def test_nuget_queries_are_single_target_and_parse_the_labelled_line(
    tmp_path: Path,
) -> None:
    packages = HOME / "packages"
    http_cache = HOME / "http-cache"
    runner = _argv_runner(
        {
            ("dotnet", "nuget", "locals", "global-packages", "--list"): (
                f"global-packages: {packages}\n"
            ),
            ("dotnet", "nuget", "locals", "http-cache", "--list"): (
                f"http-cache: {http_cache}\n"
            ),
        }
    )
    environment = _environment("linux", HOME, PATH=str(tmp_path / "empty-bin"))
    exists = _exists(packages, http_cache)
    packages_resolution = locations.resolve(
        "cache_nuget", environment, runner=runner, directory_exists=exists
    )
    http_resolution = locations.resolve(
        "cache_nuget_http", environment, runner=runner, directory_exists=exists
    )
    assert packages_resolution.path == str(packages)
    assert packages_resolution.source == "query"
    assert http_resolution.path == str(http_cache)
    assert http_resolution.source == "query"
    assert runner.calls == [
        ("dotnet", "nuget", "locals", "global-packages", "--list"),
        ("dotnet", "nuget", "locals", "http-cache", "--list"),
    ]


def test_nuget_query_rejects_a_labelled_line_for_another_local(
    tmp_path: Path,
) -> None:
    table = HOME / ".nuget" / "packages"
    runner = _argv_runner(
        {
            ("dotnet", "nuget", "locals", "global-packages", "--list"): (
                f"http-cache: {HOME}\n"
            ),
        }
    )
    environment = _environment("linux", HOME, PATH=str(tmp_path / "empty-bin"))
    resolution = locations.resolve(
        "cache_nuget", environment, runner=runner, directory_exists=_exists(table)
    )
    assert resolution.path == str(table)
    assert resolution.source == "table"


@pytest.mark.parametrize("os_name", ["linux", "macos"])
def test_nuget_http_fallback_is_the_http_cache_directory(os_name: str) -> None:
    home = "/Users/u" if os_name == "macos" else "/home/u"
    environment = locations.Environment(os_name=os_name, home=home, variables={})
    resolution = locations.resolve(
        "cache_nuget_http",
        environment,
        runner=_recording_runner(),
        directory_exists=lambda value: True,
    )
    assert resolution.path == f"{home}/.local/share/NuGet/http-cache"
    assert resolution.source == "table"


def test_pnpm_http_query_is_config_get_cache_dir(tmp_path: Path) -> None:
    reported = HOME / "metadata"
    runner = _recording_runner(
        proc.ProcResult(argv=("pnpm",), exit_code=0, stdout=f"{reported}\n", stderr="")
    )
    environment = _environment("linux", HOME, PATH=str(tmp_path / "bin"))
    resolution = locations.resolve(
        "cache_pnpm_http",
        environment,
        runner=runner,
        directory_exists=_exists(reported),
    )
    assert runner.calls[0][0] == ("pnpm", "config", "get", "cache-dir")
    assert resolution.path == str(reported)
    assert resolution.source == "query"


def test_pnpm_config_get_printing_undefined_counts_as_unset(tmp_path: Path) -> None:
    override = HOME / "cache" / "pnpm"
    bin_dir = tmp_path / "bin"
    _write_stub(bin_dir, "pnpm", "undefined")
    environment = _environment(
        "linux",
        HOME,
        PATH=str(bin_dir),
        XDG_CACHE_HOME=str(HOME / "cache"),
    )
    resolution = locations.resolve(
        "cache_pnpm_http", environment, directory_exists=_exists(override)
    )
    assert resolution.path == str(override)
    assert resolution.source == "env"
    assert any("undefined" in attempt for attempt in resolution.attempts)


def test_tool_purge_kinds_expose_their_source_for_cleanup(tmp_path: Path) -> None:
    assert sorted(locations.TOOL_PURGE_KINDS) == ["cache_npm", "cache_pip", "cache_uv"]
    for kind in sorted(locations.TOOL_PURGE_KINDS):
        assert locations.CACHE_LOCATIONS[kind].query, kind
    override = HOME / "pip-cache"
    environment = _environment(
        "linux",
        HOME,
        PATH=str(tmp_path / "empty-bin"),
        PIP_CACHE_DIR=str(override),
    )
    resolution = locations.resolve(
        "cache_pip", environment, directory_exists=_exists(override)
    )
    assert resolution.path == str(override)
    assert resolution.source == "env"
    assert resolution.evidence_tag == "source: env"


def test_pnpm_http_undefined_query_falls_through_to_the_table(tmp_path: Path) -> None:
    cache = HOME / ".cache" / "pnpm"
    environment = _environment("linux", HOME, PATH=str(tmp_path / "bin"))
    runner = _recording_runner(
        proc.ProcResult(argv=("pnpm",), exit_code=0, stdout="undefined\n")
    )
    resolution = locations.resolve(
        "cache_pnpm_http",
        environment,
        runner=runner,
        directory_exists=_exists(cache),
    )
    assert resolution.path == str(cache)
    assert resolution.source == "table"
    assert runner.calls[0][0] == ("pnpm", "config", "get", "cache-dir")


def test_pnpm_store_env_root_takes_its_documented_suffix(tmp_path: Path) -> None:
    store = HOME / "pnpm-home" / "store"
    environment = _environment(
        "linux",
        HOME,
        PATH=str(tmp_path / "empty-bin"),
        PNPM_HOME=str(HOME / "pnpm-home"),
    )
    resolution = locations.resolve(
        "cache_pnpm", environment, directory_exists=_exists(store)
    )
    assert resolution.path == str(store)
    assert resolution.source == "env"


def test_relative_xdg_value_is_ignored_per_the_basedir_spec(tmp_path: Path) -> None:
    default = HOME / ".cache" / "uv"
    environment = _environment(
        "linux",
        HOME,
        PATH=str(tmp_path / "empty-bin"),
        XDG_CACHE_HOME="relative/cache",
    )
    resolution = locations.resolve(
        "cache_uv", environment, directory_exists=_exists(default)
    )
    assert resolution.path == str(default)
    assert resolution.source == "table"


def test_query_runs_bounded_with_the_injected_environment(tmp_path: Path) -> None:
    reported = tmp_path / "queried"
    reported.mkdir()
    runner = _recording_runner(
        proc.ProcResult(argv=("uv",), exit_code=0, stdout=str(reported), stderr="")
    )
    environment = _environment("linux", tmp_path, PATH=str(tmp_path / "bin"))
    locations.resolve("cache_uv", environment, runner=runner)
    assert runner.calls == [
        (
            ("uv", "cache", "dir"),
            locations.QUERY_TIMEOUT_SECONDS,
            dict(environment.variables),
        )
    ]
    assert locations.QUERY_TIMEOUT_SECONDS > 0


def test_browser_profile_roots_and_audited_leaves(tmp_path: Path) -> None:
    chrome = HOME / "cache" / "google-chrome"
    legacy = HOME / ".config" / "google-chrome"
    edge = HOME / "cache" / "microsoft-edge"
    environment = _environment(
        "linux",
        HOME,
        PATH=str(tmp_path / "empty-bin"),
        XDG_CACHE_HOME=str(HOME / "cache"),
    )
    exists = _exists(chrome, legacy, edge)
    assert locations.browser_profile_roots(
        "chrome", environment, directory_exists=exists
    ) == (str(chrome), str(legacy))
    assert locations.browser_profile_roots(
        "edge", environment, directory_exists=exists
    ) == (str(edge),)
    assert locations.BROWSER_CACHE_LEAVES == ("Cache", "Code Cache", "GPUCache")


def test_unity_lists_both_documented_linux_locations(tmp_path: Path) -> None:
    asset_store = HOME / ".local" / "share" / "unity3d" / "Asset Store-5.x"
    environment = _environment(
        "linux",
        HOME,
        PATH=str(tmp_path / "empty-bin"),
        XDG_CACHE_HOME=str(HOME / "cache"),
        XDG_DATA_HOME=str(HOME / ".local" / "share"),
    )
    resolution = locations.resolve(
        "cache_unity", environment, directory_exists=_exists(asset_store)
    )
    assert resolution.path == str(asset_store)
    assert resolution.source == "table"


def test_host_environment_reads_the_running_process(tmp_path: Path) -> None:
    environment = locations.host_environment(os_name="linux")
    assert environment.os_name == "linux"
    assert environment.home
    assert "PATH" in environment.variables
    assert locations.host_environment().os_name in ("linux", "macos", "windows")


@pytest.mark.parametrize(
    ("os_name", "expected"),
    [("linux", "/home/posix"), ("windows", "C:\\Users\\inherited")],
)
def test_host_environment_prefers_the_native_home_variable(
    monkeypatch: pytest.MonkeyPatch, os_name: str, expected: str
) -> None:
    monkeypatch.setenv("HOME", "/home/posix")
    monkeypatch.setenv("USERPROFILE", "C:\\Users\\inherited")
    assert locations.host_environment(os_name=os_name).home == expected


@pytest.mark.parametrize("prefix", ["", "info : "])
def test_nuget_query_drops_the_log_prefix_and_trailing_separator(
    tmp_path: Path, prefix: str
) -> None:
    packages = HOME / "packages"
    runner = _argv_runner(
        {
            ("dotnet", "nuget", "locals", "global-packages", "--list"): (
                f"{prefix}global-packages: {packages}/\n"
            ),
        }
    )
    environment = _environment("linux", HOME, PATH=str(tmp_path / "empty-bin"))
    resolution = locations.resolve(
        "cache_nuget", environment, runner=runner, directory_exists=_exists(packages)
    )
    assert resolution.path == str(packages)
    assert resolution.source == "query"


def test_pnpm_cache_dir_variable_wins_over_xdg(tmp_path: Path) -> None:
    configured = HOME / "configured"
    xdg_pnpm = HOME / "xdg" / "pnpm"
    environment = _environment(
        "linux",
        HOME,
        PATH=str(tmp_path / "empty-bin"),
        pnpm_config_cache_dir=str(configured),
        XDG_CACHE_HOME=str(HOME / "xdg"),
    )
    resolution = locations.resolve(
        "cache_pnpm_http",
        environment,
        directory_exists=_exists(configured, xdg_pnpm),
    )
    assert resolution.path == str(configured)
    assert resolution.source == "env"
