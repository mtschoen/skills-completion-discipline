"""The disk section's cache-kind data table.

This is pure data: one :class:`CacheSpec` per single-directory cache kind, the
probe order, and the enumerating kinds' thresholds. Keeping it apart from
:mod:`mm.sections.disk` holds that module under the ~500-line budget and gives
the spec table one home. ``strict`` True reproduces audit.sh's ``>``; False
reproduces the Windows probe's ``>=``. ``human`` True uses the Windows
Format-Bytes evidence shape; False uses audit.sh's raw byte shape. ``clean``
True emits an "under threshold" line when the cache is resolved but small.
"""

from __future__ import annotations

from dataclasses import dataclass

MEGABYTE = 1024 * 1024
GIGABYTE = 1024 * MEGABYTE

BROWSER_CACHE_THRESHOLD = 250 * MEGABYTE
UNITY_EDITOR_COUNT_THRESHOLD = 2
UNITY_EDITOR_BYTES_THRESHOLD = 10 * GIGABYTE


@dataclass(frozen=True)
class CacheSpec:
    """One single-directory cache kind's finding shape and threshold."""

    name: str
    threshold: int
    strict: bool
    classification: str
    precondition: str
    rationale: str
    action: str
    recommendation: str
    human: bool
    clean: bool
    confidence: str = "high"


CACHE_SPECS: dict[str, CacheSpec] = {
    "cache_uv": CacheSpec(
        "uv cache",
        100 * MEGABYTE,
        True,
        "needs-judgment",
        "no_uv_lock",
        "Use uv cache prune only; never run uv cache clean because live venvs "
        "use ~/.cache/uv",
        "uv cache prune",
        "needs_human_judgment",
        False,
        True,
    ),
    "cache_pip": CacheSpec(
        "pip cache",
        100 * MEGABYTE,
        True,
        "needs-judgment",
        "process_stopped:pip",
        "Regenerable pip HTTP wheel cache; purge targets the configured cache, "
        "which may differ from the measured path",
        "pip cache purge",
        "needs_human_judgment",
        False,
        False,
    ),
    "cache_npm": CacheSpec(
        "npm cache",
        200 * MEGABYTE,
        True,
        "needs-judgment",
        "process_stopped:npm",
        "Regenerable npm cache; clean targets the configured cache, which may "
        "differ from the measured path",
        "npm cache clean --force",
        "needs_human_judgment",
        False,
        False,
    ),
    "cache_pnpm": CacheSpec(
        "pnpm store",
        200 * MEGABYTE,
        True,
        "needs-judgment",
        "process_stopped:pnpm",
        "Prune unreferenced content-addressed packages; prune targets the "
        "configured store, which may differ from the measured path",
        "pnpm store prune",
        "needs_human_judgment",
        False,
        False,
    ),
    "cache_pnpm_http": CacheSpec(
        "pnpm-cache",
        200 * MEGABYTE,
        False,
        "needs-judgment",
        "process_stopped:pnpm",
        "Regenerable pnpm metadata cache; the pnpm guard matches full command "
        "lines, including pnpm hosted under node",
        'rm -rf "{path}"',
        "needs_human_judgment",
        True,
        True,
    ),
    "cache_yarn": CacheSpec(
        "Yarn cache",
        200 * MEGABYTE,
        False,
        "needs-judgment",
        "none",
        "Yarn directory also holds Data/global and Config; run yarn cache clean "
        "rather than deleting the root",
        "yarn cache clean",
        "needs_human_judgment",
        True,
        True,
    ),
    "cache_go_build": CacheSpec(
        "Go build cache",
        500 * MEGABYTE,
        False,
        "safe-mechanical",
        "process_stopped:go",
        "Go incremental build cache",
        "go clean -cache",
        "delete",
        True,
        True,
    ),
    "cache_go_mod": CacheSpec(
        "Go module cache",
        1 * GIGABYTE,
        False,
        "needs-judgment",
        "process_stopped:go",
        "Go module download cache",
        "go clean -modcache",
        "needs_human_judgment",
        True,
        True,
    ),
    "cache_nuget": CacheSpec(
        "NuGet global packages",
        500 * MEGABYTE,
        False,
        "needs-judgment",
        "process_stopped:dotnet,MSBuild,VBCSCompiler",
        "NuGet package cache; locals all --clear purges every configured "
        "location, wider than this finding",
        "dotnet nuget locals all --clear",
        "needs_human_judgment",
        True,
        True,
    ),
    "cache_nuget_http": CacheSpec(
        "NuGet local http cache",
        200 * MEGABYTE,
        False,
        "needs-judgment",
        "process_stopped:dotnet,MSBuild,VBCSCompiler",
        "NuGet HTTP cache; clear targets the configured location, which may "
        "differ from the measured path",
        "dotnet nuget locals http-cache --clear",
        "needs_human_judgment",
        True,
        True,
    ),
    "cache_cargo": CacheSpec(
        "Cargo home",
        1 * GIGABYTE,
        False,
        "needs-judgment",
        "process_stopped:cargo,rustc",
        "Cargo binaries and registry cache",
        "Inspect {path}/registry/cache",
        "needs_human_judgment",
        True,
        True,
    ),
    "cache_rustup": CacheSpec(
        "Rustup toolchains",
        2 * GIGABYTE,
        False,
        "needs-judgment",
        "process_stopped:cargo,rustc",
        "Rustup installed toolchains",
        "rustup toolchain list",
        "needs_human_judgment",
        True,
        True,
    ),
    "cache_jetbrains": CacheSpec(
        "JetBrains local cache",
        2 * GIGABYTE,
        False,
        "needs-judgment",
        "process_stopped:rider64,idea64,pycharm64",
        "JetBrains IDE caches and indexes",
        "Inspect {path} for old IDE versions",
        "needs_human_judgment",
        True,
        True,
    ),
    "cache_unity": CacheSpec(
        "Unity local cache",
        2 * GIGABYTE,
        False,
        "needs-judgment",
        "process_stopped:Unity",
        "Unity package and GI cache",
        "Inspect {path}",
        "needs_human_judgment",
        True,
        True,
    ),
    "cache_sublime_index": CacheSpec(
        "Sublime Text Index",
        100 * MEGABYTE,
        False,
        "safe-mechanical",
        "process_stopped:sublime_text",
        "Sublime Text symbol index can be rebuilt; add .venv and node_modules "
        "to index_exclude_patterns",
        'rm -rf "{path}"',
        "delete",
        True,
        True,
    ),
    "cache_nvidia_glcache": CacheSpec(
        "NVIDIA GLCache",
        500 * MEGABYTE,
        False,
        "safe-mechanical",
        "none",
        "OpenGL shader cache",
        'rm -rf "{path}"/*',
        "delete",
        True,
        True,
    ),
    "cache_puppeteer": CacheSpec(
        "Puppeteer browser cache",
        200 * MEGABYTE,
        False,
        "safe-mechanical",
        "process_stopped:chrome,node",
        "Cached headless Chromium builds for Puppeteer",
        'rm -rf "{path}"',
        "delete",
        True,
        True,
    ),
}

# Probe order: the four audit.sh package caches first, then the ruling-2 kinds
# in resolver-table order, then the two enumerating kinds.
SINGLE_CACHE_ORDER: tuple[str, ...] = (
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
    "cache_sublime_index",
    "cache_nvidia_glcache",
    "cache_puppeteer",
)

BROWSER_PROCEDURE = {"chrome": "chrome", "edge": "msedge"}
