"""Cache location resolution: tool query, then env override, then the OS table.

One module resolves every cache path and both the audit sections and the
cleanup guards call it, so the audit always reports the path cleanup will
accept (owner ruling 1 on issue 145, design spec section 4). The first source
that yields an absolute existing directory wins:

1. the tool's own query, run bounded through :mod:`mm.proc`; output that is
   not one absolute path is a failed query, not an audit error;
2. the tool's documented environment override;
3. the per-OS fallback table below, taken verbatim from the spec.

The winning source is tagged ``source: query``, ``source: env`` or
``source: table`` for a finding's evidence, and the cleanup kinds that purge
through the tool itself (:data:`TOOL_PURGE_KINDS`) may act only on a
``source: query`` resolution. A formable candidate path that does not exist
means the cache is absent and the entry is skipped; an entry is blocked, never
clean, only when no candidate path can be formed at all.

The table is data, and every host fact it needs (operating system, home
directory, environment variables, whether a directory exists) is injected
through :class:`Environment` and the ``directory_exists`` callable, so the
Windows and macOS columns are testable on a Linux runner.
"""

from __future__ import annotations

import os
import re
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath, PureWindowsPath

from .proc import ProcResult, run_bounded

QUERY_TIMEOUT_SECONDS = 15.0
OPERATING_SYSTEMS = ("linux", "macos", "windows")

# Cleanup kinds whose handler purges through the tool itself, so cleanup must
# see ``source: query`` on the resolution before it acts (the PR 142 binding,
# generalized in design spec section 4). Audit still falls through to env and
# table for these kinds; only cleanup requires the tool's own answer.
TOOL_PURGE_KINDS = frozenset({"cache_pip", "cache_npm", "cache_uv"})

# Chromium-family profile caches are audited only at these exact leaves, on
# every operating system (design spec section 4, table note).
BROWSER_CACHE_LEAVES = ("Cache", "Code Cache", "GPUCache")

# The spec's table note: Edge substitutes its own profile roots for Chrome's.
EDGE_PROFILE_ROOTS: dict[str, tuple[str, ...]] = {
    "linux": ("{xdg_cache}/microsoft-edge", "{home}/.config/microsoft-edge"),
    "macos": ("{home}/Library/Caches/Microsoft Edge",),
    "windows": ("{local_appdata}/Microsoft/Edge/User Data",),
}


@dataclass(frozen=True)
class CacheLocation:
    """One row of the spec section 4 table.

    ``env`` pairs a variable name with the suffix its value needs, empty when
    the variable already is the cache directory (``GOPATH`` needs ``pkg/mod``,
    ``GOMODCACHE`` does not). A ``None`` cell is the spec's "not applicable":
    the kind is excluded from that operating system's probe set.
    """

    kind: str
    query: tuple[str, ...] = ()
    query_label: str = ""
    env: tuple[tuple[str, str], ...] = ()
    linux: tuple[str, ...] | None = None
    macos: tuple[str, ...] | None = None
    windows: tuple[str, ...] | None = None

    def candidates(self, os_name: str) -> tuple[str, ...] | None:
        """This kind's table cells for one operating system, None if excluded."""
        return {"linux": self.linux, "macos": self.macos, "windows": self.windows}[
            os_name
        ]


# kind, query argv, query label, env overrides, linux, macos, windows.
_TABLE: tuple[CacheLocation, ...] = (
    CacheLocation(
        "cache_uv",
        ("uv", "cache", "dir"),
        "",
        (("UV_CACHE_DIR", ""),),
        ("{xdg_cache}/uv", "{home}/.cache/uv"),
        ("{home}/Library/Caches/uv",),
        ("{local_appdata}/uv/cache",),
    ),
    CacheLocation(
        "cache_pip",
        ("pip", "cache", "dir"),
        "",
        (("PIP_CACHE_DIR", ""),),
        ("{xdg_cache}/pip", "{home}/.cache/pip"),
        ("{home}/Library/Caches/pip",),
        ("{local_appdata}/pip/Cache",),
    ),
    CacheLocation(
        "cache_npm",
        ("npm", "config", "get", "cache"),
        "",
        (("npm_config_cache", ""),),
        ("{home}/.npm",),
        ("{home}/.npm",),
        ("{local_appdata}/npm-cache",),
    ),
    CacheLocation(
        "cache_pnpm",
        ("pnpm", "store", "path"),
        "",
        (("PNPM_HOME", "store"), ("XDG_DATA_HOME", "pnpm/store")),
        ("{xdg_data}/pnpm/store", "{home}/.local/share/pnpm/store"),
        ("{home}/Library/pnpm/store",),
        ("{local_appdata}/pnpm/store",),
    ),
    CacheLocation(
        "cache_pnpm_http",
        ("pnpm", "config", "get", "cache-dir"),
        "",
        (
            ("pnpm_config_cache_dir", ""),
            ("XDG_CACHE_HOME", "pnpm"),
        ),
        ("{xdg_cache}/pnpm", "{home}/.cache/pnpm"),
        ("{home}/Library/Caches/pnpm",),
        ("{local_appdata}/pnpm-cache",),
    ),
    CacheLocation(
        "cache_yarn",
        ("yarn", "cache", "dir"),
        "",
        (("YARN_CACHE_FOLDER", ""),),
        ("{xdg_cache}/yarn", "{home}/.cache/yarn"),
        ("{home}/Library/Caches/Yarn",),
        ("{local_appdata}/Yarn/Cache/v6", "{local_appdata}/Yarn"),
    ),
    CacheLocation(
        "cache_go_build",
        ("go", "env", "GOCACHE"),
        "",
        (("GOCACHE", ""),),
        ("{xdg_cache}/go-build", "{home}/.cache/go-build"),
        ("{home}/Library/Caches/go-build",),
        ("{local_appdata}/go-build",),
    ),
    CacheLocation(
        "cache_go_mod",
        ("go", "env", "GOMODCACHE"),
        "",
        (("GOMODCACHE", ""), ("GOPATH", "pkg/mod")),
        ("{home}/go/pkg/mod",),
        ("{home}/go/pkg/mod",),
        ("{userprofile}/go/pkg/mod",),
    ),
    CacheLocation(
        "cache_nuget",
        ("dotnet", "nuget", "locals", "global-packages", "--list"),
        "global-packages",
        (("NUGET_PACKAGES", ""),),
        ("{home}/.nuget/packages",),
        ("{home}/.nuget/packages",),
        ("{userprofile}/.nuget/packages",),
    ),
    CacheLocation(
        "cache_nuget_http",
        ("dotnet", "nuget", "locals", "http-cache", "--list"),
        "http-cache",
        (("NUGET_HTTP_CACHE_PATH", ""),),
        ("{home}/.local/share/NuGet/http-cache", "{home}/.local/share/NuGet/v3-cache"),
        ("{home}/.local/share/NuGet/http-cache", "{home}/.local/share/NuGet/v3-cache"),
        ("{local_appdata}/NuGet/v3-cache",),
    ),
    CacheLocation(
        "cache_cargo",
        (),
        "",
        (("CARGO_HOME", ""),),
        ("{home}/.cargo",),
        ("{home}/.cargo",),
        ("{userprofile}/.cargo",),
    ),
    CacheLocation(
        "cache_rustup",
        (),
        "",
        (("RUSTUP_HOME", ""),),
        ("{home}/.rustup",),
        ("{home}/.rustup",),
        ("{userprofile}/.rustup",),
    ),
    CacheLocation(
        "cache_jetbrains",
        (),
        "",
        (),
        ("{xdg_cache}/JetBrains", "{home}/.cache/JetBrains"),
        ("{home}/Library/Caches/JetBrains",),
        ("{local_appdata}/JetBrains",),
    ),
    CacheLocation(
        "cache_unity",
        (),
        "",
        (("ASSETSTORE_CACHE_PATH", ""),),
        (
            "{xdg_cache}/Unity/upm",
            "{home}/.cache/Unity/upm",
            "{xdg_data}/unity3d/Asset Store-5.x",
            "{home}/.local/share/unity3d/Asset Store-5.x",
        ),
        ("{home}/Library/Caches/Unity/upm", "{home}/Library/Unity/Asset Store-5.x"),
        ("{local_appdata}/Unity/cache", "{appdata}/Unity/Asset Store-5.x"),
    ),
    CacheLocation(
        "unity_multiple_editors",
        (),
        "",
        (),
        ("{home}/Unity/Hub/Editor",),
        ("/Applications/Unity/Hub/Editor",),
        ("{program_files}/Unity/Hub/Editor",),
    ),
    CacheLocation(
        "cache_nvidia_glcache",
        (),
        "",
        (("__GL_SHADER_DISK_CACHE_PATH", ""),),
        (
            "{home}/.nv/GLCache",
            "{xdg_cache}/nvidia/GLCache",
            "{home}/.cache/nvidia/GLCache",
        ),
        None,
        ("{local_appdata}/NVIDIA/GLCache",),
    ),
    CacheLocation(
        "cache_nvidia_dxcache",
        (),
        "",
        (),
        None,
        None,
        ("{local_appdata}/NVIDIA/DXCache",),
    ),
    CacheLocation(
        "cache_d3dscache",
        (),
        "",
        (),
        None,
        None,
        ("{local_appdata}/D3DSCache",),
    ),
    CacheLocation(
        "cache_puppeteer",
        (),
        "",
        (("PUPPETEER_CACHE_DIR", ""),),
        ("{xdg_cache}/puppeteer", "{home}/.cache/puppeteer"),
        ("{home}/.cache/puppeteer",),
        ("{userprofile}/.cache/puppeteer",),
    ),
    CacheLocation(
        "browser_cache_subdir",
        (),
        "",
        (("XDG_CACHE_HOME", "google-chrome"),),
        ("{xdg_cache}/google-chrome", "{home}/.config/google-chrome"),
        ("{home}/Library/Caches/Google/Chrome",),
        ("{local_appdata}/Google/Chrome/User Data",),
    ),
    CacheLocation(
        "cache_sublime_index",
        (),
        "",
        (),
        ("{xdg_cache}/sublime-text/Index", "{home}/.cache/sublime-text/Index"),
        ("{home}/Library/Caches/Sublime Text/Index",),
        ("{local_appdata}/Sublime Text/Index",),
    ),
)

CACHE_LOCATIONS: dict[str, CacheLocation] = {
    location.kind: location for location in _TABLE
}
KINDS: tuple[str, ...] = tuple(CACHE_LOCATIONS)


@dataclass(frozen=True)
class Environment:
    """The injected host view every resolution decision is made against."""

    os_name: str
    home: str
    variables: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.os_name not in OPERATING_SYSTEMS:
            raise ValueError(
                f"os_name must be one of {list(OPERATING_SYSTEMS)}, got {self.os_name!r}"
            )


@dataclass(frozen=True)
class Resolution:
    """What one cache kind resolved to, and why.

    ``status`` is ``resolved`` when ``path`` is an existing directory,
    ``absent`` when every candidate path that could be formed named a
    directory that does not exist (the cache is absent, so the entry is
    skipped), and ``blocked`` when no candidate path could be formed at all
    (the entry is reported blocked, never clean). A resolution with
    ``applicable`` False excludes the kind from that operating system's probe
    set and emits no entry either way, so its ``status`` is empty.
    """

    kind: str
    os_name: str
    path: str | None
    source: str
    applicable: bool = True
    attempts: tuple[str, ...] = ()
    status: str = "resolved"

    @property
    def evidence_tag(self) -> str:
        """The ``source:`` tag a finding's evidence carries."""
        return f"source: {self.source}" if self.source else "source: none"

    def failure_text(self) -> str:
        """Blocked-entry text naming every source that was tried."""
        detail = "; ".join(self.attempts) if self.attempts else "no candidate resolved"
        return f"{self.kind} has no resolved location on {self.os_name}: {detail}"


def _detect_os_name() -> str:
    if sys.platform == "win32":
        return "windows"
    if sys.platform == "darwin":
        return "macos"
    return "linux"


def host_environment(os_name: str | None = None) -> Environment:
    """The running host's view, for the sections and the cleanup guards."""
    variables = dict(os.environ)
    detected_os = os_name or _detect_os_name()
    primary_home = "USERPROFILE" if detected_os == "windows" else "HOME"
    secondary_home = "HOME" if detected_os == "windows" else "USERPROFILE"
    home = (
        variables.get(primary_home) or variables.get(secondary_home) or str(Path.home())
    )
    return Environment(os_name=detected_os, home=home, variables=variables)


def _flavour(os_name: str) -> type[PurePosixPath] | type[PureWindowsPath]:
    return PureWindowsPath if os_name == "windows" else PurePosixPath


def is_absolute(value: str, os_name: str) -> bool:
    """Absolute under the injected operating system's own path rules."""
    return bool(value) and _flavour(os_name)(value).is_absolute()


def _native(value: str, os_name: str) -> str:
    """Rebuild a rendered template with the injected OS's separators."""
    if os_name != "windows" or not value:
        return value
    return str(PureWindowsPath(value))


def _join(value: str, suffix: str, os_name: str) -> str:
    if not suffix:
        return value
    flavour = _flavour(os_name)
    return str(flavour(value, *PurePosixPath(suffix).parts))


def _placeholders(environment: Environment) -> dict[str, str]:
    variables = environment.variables
    home = environment.home
    values = {"home": home}
    if environment.os_name == "windows":
        profile = variables.get("USERPROFILE") or home
        flavour = _flavour("windows")
        values["userprofile"] = profile
        values["local_appdata"] = variables.get("LOCALAPPDATA") or str(
            flavour(profile, "AppData", "Local")
        )
        values["appdata"] = variables.get("APPDATA") or str(
            flavour(profile, "AppData", "Roaming")
        )
        values["program_files"] = variables.get("ProgramFiles") or "C:\\Program Files"
        return values
    # XDG Base Directory Specification: an unset, empty or relative value falls
    # back to the default under the home directory. No macOS cell uses these
    # placeholders, so the Linux defaults are the only ones that matter.
    for name, variable, default in (
        ("xdg_cache", "XDG_CACHE_HOME", f"{home}/.cache"),
        ("xdg_data", "XDG_DATA_HOME", f"{home}/.local/share"),
    ):
        value = variables.get(variable, "")
        values[name] = value if is_absolute(value, environment.os_name) else default
    return values


def render(template: str, environment: Environment) -> str:
    """Expand one table cell against the injected host view."""
    return _native(template.format(**_placeholders(environment)), environment.os_name)


def _host_is_directory(value: str) -> bool:
    return Path(value).is_dir()


def _parse_query_output(
    location: CacheLocation, stdout: str, os_name: str
) -> str | None:
    lines = [line.strip() for line in stdout.splitlines() if line.strip()]
    if location.query_label:
        # NuGet's documentation shows an `info : ` log prefix on some hosts.
        lines = [re.sub(r"^info\s*:\s*", "", line) for line in lines]
        prefix = f"{location.query_label.lower()}:"
        matches = [line for line in lines if line.lower().startswith(prefix)]
        if len(matches) != 1:
            return None
        value = matches[0][len(prefix) :].strip()
        # dotnet ends the global-packages path with a separator.
        return str(_flavour(os_name)(value)) if is_absolute(value, os_name) else None
    if len(lines) != 1:
        return None
    value = lines[0]
    if value == "undefined":
        # `pnpm config get <key>` prints the literal word `undefined` and
        # exits 0 when the setting is unset, so it is a failed query, not a
        # path (design spec section 4, pnpm metadata row).
        return None
    return value if is_absolute(value, os_name) else None


def _query(
    location: CacheLocation,
    environment: Environment,
    runner: Callable[..., ProcResult],
    timeout_seconds: float,
) -> tuple[str | None, str]:
    """Run the tool's own location query. Returns (path, attempt evidence)."""
    command = " ".join(location.query)
    result = runner(
        tuple(location.query),
        timeout=timeout_seconds,
        env=dict(environment.variables),
    )
    if not result.ok:
        reason = result.error or f"exit {result.exit_code}"
        stderr = result.stderr.strip()
        return None, f"query {command} failed: {reason}" + (
            f": {stderr}" if stderr else ""
        )
    value = _parse_query_output(location, result.stdout, environment.os_name)
    if value is None:
        return None, (
            f"query {command} did not report one absolute path: "
            f"{result.stdout.strip()!r}"
        )
    return value, ""


def resolve(
    kind: str,
    environment: Environment,
    *,
    runner: Callable[..., ProcResult] | None = None,
    directory_exists: Callable[[str], bool] | None = None,
    timeout_seconds: float = QUERY_TIMEOUT_SECONDS,
) -> Resolution:
    """Resolve one cache kind against the injected host view."""
    location = CACHE_LOCATIONS[kind]
    os_name = environment.os_name
    cells = location.candidates(os_name)
    if cells is None:
        return Resolution(kind, os_name, None, "", applicable=False, status="")
    exists = directory_exists or _host_is_directory
    run = runner or run_bounded
    attempts: list[str] = []
    # True once any source produced an absolute candidate path, existing or
    # not: that is the line between an absent cache (skipped) and a blocked
    # entry (no candidate could be formed at all).
    formed = False
    if location.query:
        value, attempt = _query(location, environment, run, timeout_seconds)
        if value is not None:
            formed = True
            if exists(value):
                return Resolution(kind, os_name, value, "query")
            attempts.append(
                f"query reported {value}, which is not an existing directory"
            )
        else:
            attempts.append(attempt)
    for name, suffix in location.env:
        raw = environment.variables.get(name, "")
        if not raw:
            attempts.append(f"env {name} is unset")
            continue
        candidate = _join(raw, suffix, os_name)
        if not is_absolute(candidate, os_name):
            attempts.append(f"env {name}={raw} is not an absolute path")
            continue
        formed = True
        if exists(candidate):
            return Resolution(kind, os_name, candidate, "env", True, tuple(attempts))
        attempts.append(f"env {name}={candidate} does not exist")
    for cell in cells:
        candidate = render(cell, environment)
        if not is_absolute(candidate, os_name):
            attempts.append(f"table {cell} rendered to the relative path {candidate}")
            continue
        formed = True
        if exists(candidate):
            return Resolution(kind, os_name, candidate, "table", True, tuple(attempts))
        attempts.append(f"table {candidate} does not exist")
    return Resolution(
        kind,
        os_name,
        None,
        "",
        True,
        tuple(attempts),
        status="absent" if formed else "blocked",
    )


def browser_profile_roots(
    browser: str,
    environment: Environment,
    *,
    directory_exists: Callable[[str], bool] | None = None,
) -> tuple[str, ...]:
    """Every existing profile root for one Chromium-family browser.

    Unlike a single cache, a browser keeps one root per installation channel,
    so the section walks all of them and emits one finding per profile and
    per audited leaf in :data:`BROWSER_CACHE_LEAVES`.
    """
    if browser == "chrome":
        cells = CACHE_LOCATIONS["browser_cache_subdir"].candidates(environment.os_name)
    elif browser == "edge":
        cells = EDGE_PROFILE_ROOTS.get(environment.os_name)
    else:
        raise ValueError(f"unknown browser family: {browser!r}")
    if not cells:
        return ()
    exists = directory_exists or _host_is_directory
    return tuple(
        rendered
        for rendered in (render(cell, environment) for cell in cells)
        if is_absolute(rendered, environment.os_name) and exists(rendered)
    )
