"""Windows persisted PATH, environment guard and gitconfig audit."""

from __future__ import annotations

import ntpath
import os
import re
from collections.abc import Callable
from pathlib import PureWindowsPath

from .. import locations
from ..findings import Finding
from ..osprobes.win import ProbeError, RegistryMissing, WindowsProbes
from ..proc import ProcResult, run_bounded
from . import SectionResult

SECTION = "env"
USER_KEY = "Environment"
MACHINE_KEY = r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"


def _path_value(probes, hive, path, label):
    try:
        value, kind = probes.registry_value(hive, path, "Path")
        return str(value or ""), kind, []
    except ProbeError as exc:
        return "", "Unknown", [f"Could not read {label} Environment Path: {exc}"]


def _guard(probes, hive, path):
    try:
        value, _ = probes.registry_value(hive, path, "DOTNET_ADD_GLOBAL_TOOLS_TO_PATH")
        return (str(value) if value is not None else ""), []
    except RegistryMissing:
        return "", []
    except ProbeError as exc:
        return None, [
            f"Could not read {hive} {path} DOTNET_ADD_GLOBAL_TOOLS_TO_PATH: {exc}"
        ]


def _entries(raw: str):
    return [entry for entry in raw.split(";") if entry.strip()]


def _hygiene(raw, machine_norm=None):
    seen = set()
    dead, duplicates, wrong_scope = [], [], []
    normalized = set()
    for entry in _entries(raw):
        expanded = ntpath.expandvars(entry.strip())
        norm = expanded.rstrip("\\").casefold()
        normalized.add(norm)
        if norm in seen:
            duplicates.append(entry)
        seen.add(norm)
        if not os.path.isdir(expanded):
            dead.append(entry)
        if re.match(r"^[A-Za-z]:\\Users\\", expanded, re.IGNORECASE):
            wrong_scope.append(entry)
    cross = (
        [
            entry
            for entry in _entries(raw)
            if ntpath.expandvars(entry.strip()).rstrip("\\").casefold()
            in (machine_norm or set())
        ]
        if machine_norm is not None
        else []
    )
    return normalized, dead, duplicates, wrong_scope, cross


def _kind_finding(scope, kind, path, classification):
    title = scope.capitalize()
    return Finding(
        kind=f"path_{scope}_kind_flattened",
        what=f"{title} Path registry kind is {kind} instead of ExpandString (REG_EXPAND_SZ)",
        path=path,
        evidence=f"{title} Path GetValueKind() returned {kind}",
        recommendation="needs_human_judgment",
        confidence="high",
        rationale="Path must remain REG_EXPAND_SZ so persisted environment references expand",
        action_on_approval=f"Rewrite {title} Path with Set-ItemProperty -Type ExpandString",
        section=SECTION,
        os="windows",
        classification=classification,
    )


def run(
    environment: locations.Environment,
    *,
    probes: WindowsProbes | None = None,
    runner: Callable[..., ProcResult] = run_bounded,
) -> SectionResult:
    native = probes or WindowsProbes(runner=runner)
    findings, clean, blocked = [], [], []
    user_raw, user_kind, failed = _path_value(native, "HKCU", USER_KEY, "HKCU")
    blocked += failed
    machine_raw, machine_kind, failed = _path_value(native, "HKLM", MACHINE_KEY, "HKLM")
    blocked += failed
    user_path = r"HKCU:\Environment"
    machine_path = f"HKLM:\\{MACHINE_KEY}"
    if user_kind == "ExpandString":
        clean.append("User Path registry value kind is ExpandString (REG_EXPAND_SZ)")
    elif user_kind != "Unknown":
        findings.append(_kind_finding("user", user_kind, user_path, "needs-judgment"))
    if machine_kind == "ExpandString":
        clean.append("Machine Path registry value kind is ExpandString (REG_EXPAND_SZ)")
    elif machine_kind != "Unknown":
        findings.append(
            _kind_finding("machine", machine_kind, machine_path, "needs-elevation")
        )
    machine_norm, machine_dead, machine_dupes, machine_wrong, _ = _hygiene(machine_raw)
    if machine_dead or machine_dupes or machine_wrong:
        findings.append(
            Finding(
                kind="path_machine_hygiene",
                what=f"Machine Path has {len(machine_dead)} dead dir(s), {len(machine_dupes)} duplicate(s), and {len(machine_wrong)} user-profile entry/entries",
                path=machine_path,
                evidence=f"Dead: {'; '.join(machine_dead)} | Dupes: {'; '.join(machine_dupes)} | User-scope in Machine: {'; '.join(machine_wrong)}",
                recommendation="needs_human_judgment",
                confidence="high",
                rationale="Machine Path should contain existing unique machine-wide directories",
                action_on_approval="Deduplicate and clean Machine Path with Set-ItemProperty -Type ExpandString",
                section=SECTION,
                os="windows",
                classification="needs-elevation",
            )
        )
    elif machine_kind != "Unknown":
        clean.append(
            "Machine Path entries all exist and have no duplicates or user-profile leaks"
        )
    user_norm, user_dead, user_dupes, _, user_cross = _hygiene(user_raw, machine_norm)
    if user_dead or user_dupes:
        findings.append(
            Finding(
                kind="path_user_hygiene",
                what=f"User Path has {len(user_dead)} dead dir(s) and {len(user_dupes)} duplicate(s)",
                path=user_path,
                evidence=f"Dead: {'; '.join(user_dead)} | Dupes: {'; '.join(user_dupes)}",
                recommendation="needs_human_judgment",
                confidence="high",
                rationale="Dead or duplicated entries waste PATH length",
                action_on_approval="Clean User Path with Set-ItemProperty -Type ExpandString",
                section=SECTION,
                os="windows",
                classification="needs-judgment",
            )
        )
    elif user_kind != "Unknown":
        clean.append("User Path has no dead directories or internal duplicates")
    persisted = machine_norm | user_norm
    live_extra = (
        None
        if "Unknown" in (user_kind, machine_kind)
        else [
            entry
            for entry in environment.variables.get("PATH", "").split(";")
            if entry.strip() and entry.strip().rstrip("\\").casefold() not in persisted
        ]
    )
    user_guard, failed = _guard(native, "HKCU", USER_KEY)
    blocked += failed
    machine_guard, failed = _guard(native, "HKLM", MACHINE_KEY)
    blocked += failed
    for scope, value, classification in (
        ("user", user_guard, "needs-judgment"),
        ("machine", machine_guard, "needs-elevation"),
    ):
        if value is None:
            continue
        if value == "false":
            clean.append(
                f"{scope.capitalize()} DOTNET_ADD_GLOBAL_TOOLS_TO_PATH is set to false"
            )
        else:
            findings.append(
                Finding(
                    kind=f"dotnet_path_guard_{scope}_missing",
                    what=f"DOTNET_ADD_GLOBAL_TOOLS_TO_PATH=false is not persisted at {scope.capitalize()} scope",
                    path=user_path if scope == "user" else machine_path,
                    evidence=f"{scope.capitalize()} DOTNET_ADD_GLOBAL_TOOLS_TO_PATH is '{value}'",
                    recommendation="needs_human_judgment",
                    confidence="high" if scope == "user" else "medium",
                    rationale="The guard prevents dotnet first-run from appending temporary profile tool paths",
                    action_on_approval=f"Persist DOTNET_ADD_GLOBAL_TOOLS_TO_PATH=false at {scope.capitalize()} scope",
                    section=SECTION,
                    os="windows",
                    classification=classification,
                )
            )
    safe = runner(
        ("git", "config", "--global", "--get-all", "safe.directory"),
        env=dict(environment.variables),
    )
    safe_dirs = safe.stdout.splitlines() if safe.ok else []
    safe_count = (
        len(safe_dirs)
        if safe.exit_code in (0, 1) and not safe.error and not safe.timed_out
        else None
    )
    corrupt = [
        entry
        for entry in safe_dirs
        if re.search(r"fatal:|error:|--global|\r|\n", entry, re.IGNORECASE)
    ]
    if safe_count is None:
        blocked.append(
            f"git config --global --get-all safe.directory failed (exit {safe.exit_code}): {safe.error or safe.stderr}"
        )
    elif safe_count > 50 or corrupt:
        findings.append(
            Finding(
                kind="gitconfig_safe_directory_bloat",
                what=f"~/.gitconfig has {safe_count} safe.directory entries ({len(corrupt)} corrupted)",
                path=str(PureWindowsPath(environment.home, ".gitconfig")),
                evidence=f"safe.directory count={safe_count}, corrupt={len(corrupt)}",
                recommendation="needs_human_judgment",
                confidence="medium",
                rationale="Accumulated entries usually come from test or container leaks",
                action_on_approval=f"Prune stale or corrupted safe.directory entries in {environment.home}\\.gitconfig",
                section=SECTION,
                os="windows",
                classification="needs-judgment",
            )
        )
    else:
        clean.append(f"~/.gitconfig safe.directory count is clean ({safe_count})")
    raw = {
        "user_path_kind": user_kind,
        "user_path_length": len(user_raw),
        "user_path_entries": len(_entries(user_raw)),
        "user_dead_entries": None if user_kind == "Unknown" else user_dead,
        "user_dupe_entries": None if user_kind == "Unknown" else user_dupes,
        "user_cross_dupes": None
        if "Unknown" in (user_kind, machine_kind)
        else user_cross,
        "machine_path_kind": machine_kind,
        "machine_path_length": len(machine_raw),
        "machine_path_entries": len(_entries(machine_raw)),
        "machine_dead_entries": None if machine_kind == "Unknown" else machine_dead,
        "machine_dupe_entries": None if machine_kind == "Unknown" else machine_dupes,
        "machine_wrong_scope": None if machine_kind == "Unknown" else machine_wrong,
        "live_extra_entries": live_extra,
        "user_dotnet_guard": user_guard or None,
        "machine_dotnet_guard": machine_guard or None,
        "gitconfig_safe_dirs": safe_count,
        "gitconfig_corrupt_sds": corrupt,
    }
    return SectionResult(tuple(findings), tuple(clean), tuple(blocked), raw)
