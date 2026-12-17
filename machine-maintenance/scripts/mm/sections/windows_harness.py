"""Windows Claude, MCP, plugin, model and global npm audit."""

from __future__ import annotations

import json
import os
import re
import shutil
from collections.abc import Callable
from pathlib import Path

from .. import locations
from ..findings import Finding, format_bytes
from ..measure import TreeMeasure, measure_tree
from ..proc import ProcResult, run_bounded
from . import SectionResult
from .harness import CONFIG_RELPATHS, RETIRED_MODEL_PATTERN

SECTION = "harness"


def _finding(kind, what, path, evidence, confidence, rationale, action, **extra):
    return Finding(
        kind=kind,
        what=what,
        path=path,
        evidence=evidence,
        recommendation="needs_human_judgment",
        confidence=confidence,
        rationale=rationale,
        action_on_approval=action,
        section=SECTION,
        os="windows",
        classification="needs-judgment",
        **extra,
    )


def _load_json(path: str):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def _hooks(home):
    path = os.path.join(home, ".claude", "settings.json")
    missing, no_timeout, blocked = [], [], []
    failed = False
    if os.path.isfile(path):
        try:
            settings = _load_json(path)
            for event, groups in (settings.get("hooks") or {}).items():
                for group in groups:
                    for hook in group.get("hooks") or []:
                        command = str(hook.get("command") or "")
                        if (
                            not isinstance(hook.get("timeout"), (int, float))
                            or hook.get("timeout") <= 0
                        ):
                            no_timeout.append(f"{event}: {command}")
                        match = re.search(
                            r'([A-Za-z]:\\[^\s"\']+|\$HOME[/\\][^\s"\']+|~[/\\][^\s"\']+)',
                            command,
                        )
                        if match:
                            candidate = re.sub(
                                r"^(\$HOME|~)", lambda _: home, match.group(1)
                            ).replace("/", "\\")
                            if candidate.lower().endswith(
                                (".sh", ".ps1", ".py", ".exe", ".cmd", ".bat")
                            ) and not os.path.exists(candidate):
                                missing.append(f"{event}: {candidate}")
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            failed = True
            blocked.append(f"Failed to parse {path}: {exc}")
    findings = []
    if missing:
        findings.append(
            _finding(
                "claude_hook_missing_script",
                f"{len(missing)} Claude Code hook command(s) point to missing files",
                path,
                "; ".join(missing),
                "high",
                "Broken hook paths cause operations to fail",
                f"Fix or remove broken hook entries in {path}",
            )
        )
    elif not failed:
        pass
    if no_timeout:
        findings.append(
            _finding(
                "claude_hook_no_timeout",
                f"{len(no_timeout)} Claude Code hook(s) have no timeout configured",
                path,
                f"Missing timeout on {len(no_timeout)} hook(s)",
                "medium",
                "Hooks without a timeout can stall sessions",
                f"Add explicit timeout to hook entries in {path}",
            )
        )
    return (
        findings,
        None if failed else missing,
        None if failed else no_timeout,
        blocked,
    )


def _claude_json(home):
    path = os.path.join(home, ".claude.json")
    findings, blocked = [], []
    data = None
    parse_failed = False
    if os.path.isfile(path):
        try:
            data = _load_json(path)
        except (OSError, ValueError) as exc:
            parse_failed = True
            blocked.append(f"Failed to parse {path}: {exc}")
    unresolved, mcp_failed = [], False
    try:
        for name, server in ((data or {}).get("mcpServers") or {}).items():
            if "command" not in server:
                continue
            command = str(server["command"])
            if "\0" in command:
                raise ValueError("MCP command contains a NUL character")
            if (
                command.strip()
                and shutil.which(command) is None
                and not os.path.exists(command)
            ):
                unresolved.append(f"{name}: {command}")
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        mcp_failed = True
        blocked.append(f"MCP command inspection failed in {path}: {exc}")
    stale, project_failed = [], False
    try:
        for project in (data or {}).get("projects") or {}:
            if "\0" in project:
                raise ValueError("project key contains a NUL character")
            if not os.path.exists(project):
                stale.append(project)
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        project_failed = True
        blocked.append(f"Project key inspection failed in {path}: {exc}")
    if unresolved:
        findings.append(
            _finding(
                "mcp_command_unresolved",
                f"{len(unresolved)} MCP server command(s) in ~/.claude.json do not resolve",
                path,
                "; ".join(unresolved),
                "high",
                "Unresolvable MCP commands fail on launch",
                f"Fix MCP server command paths in {path}",
            )
        )
    if stale:
        findings.append(
            _finding(
                "claude_json_stale_projects",
                f"{len(stale)} stale project key(s) in ~/.claude.json point to deleted directories",
                path,
                "; ".join(stale),
                "medium",
                "Deleted project keys bloat ~/.claude.json",
                f"Back up {path} and remove deleted keys",
            )
        )
    return (
        findings,
        None if parse_failed or mcp_failed else unresolved,
        None if parse_failed or project_failed else stale,
        blocked,
    )


def _plugins(home, measure):
    plugins = os.path.join(home, ".claude", "plugins")
    registry_path = os.path.join(plugins, "installed_plugins.json")
    cache = os.path.join(plugins, "cache")
    install_paths = []
    blocked = []
    unverified = False
    if os.path.isfile(registry_path):
        try:
            registry = _load_json(registry_path)
            if not isinstance(registry, dict) or not isinstance(
                registry.get("plugins"), dict
            ):
                raise ValueError("unrecognized installed_plugins.json schema")
            for name, installations in registry["plugins"].items():
                for installation in installations:
                    path = str(installation.get("installPath") or "")
                    if not path.strip():
                        raise ValueError(
                            f"registry entry '{name}' carries no installPath"
                        )
                    install_paths.append(os.path.normcase(os.path.abspath(path)))
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            unverified = True
            blocked.append(f"Plugin registry could not be verified: {exc}")
    elif os.path.isdir(cache):
        unverified = True
        blocked.append(
            f"Plugin registry could not be verified: {registry_path} is missing while {cache} holds cache clones"
        )
    stale, findings = [], []
    if not unverified and os.path.isdir(cache):
        try:
            clones = [
                entry
                for entry in os.scandir(cache)
                if entry.is_dir() and entry.name.startswith("temp_git_")
            ]
        except OSError as exc:
            clones = []
            unverified = True
            blocked.append(f"Plugin cache could not be enumerated: {exc}")
        for clone in clones:
            if os.path.normcase(os.path.abspath(clone.path)) in install_paths:
                continue
            measured = measure(clone.path, timeout_seconds=2)
            if not measured.usable:
                blocked.append(f"could not measure {clone.path}: {measured.error}")
                continue
            stale.append(clone.path)
            findings.append(
                _finding(
                    "plugin_cache_stale",
                    f"Leftover plugin cache temp directory {clone.name}",
                    clone.path,
                    f"{clone.path}: {format_bytes(measured.size_bytes)}",
                    "medium",
                    "Unreferenced temp clone is not established as disposable",
                    f"Inspect clone work and active installation users in {clone.path}",
                    reclaim_bytes=measured.size_bytes,
                )
            )
    return findings, None if unverified else stale, blocked


def _npm(runner, environment):
    result = runner(
        ("npm", "outdated", "-g", "--json"), timeout=15, env=dict(environment.variables)
    )
    error = ""
    if result.timed_out or result.error:
        error = result.error
    elif result.exit_code not in (0, 1):
        error = f"exit {result.exit_code}: {result.stderr}"
    elif not result.stdout.strip():
        error = "empty JSON response"
    else:
        try:
            packages = json.loads(result.stdout)
            if not isinstance(packages, dict) or "error" in packages:
                error = "response is not an npm package map"
            elif any(
                not isinstance(value, dict)
                or not all(key in value for key in ("current", "wanted", "latest"))
                for value in packages.values()
            ):
                error = "response contains an invalid package entry"
            elif result.exit_code == 0 and packages:
                error = "exit 0 with a nonempty package map"
            elif result.exit_code == 1 and not packages:
                error = "exit 1 with an empty package map"
            else:
                return {
                    name: {key: value[key] for key in ("current", "wanted", "latest")}
                    for name, value in packages.items()
                }, ""
        except ValueError as exc:
            error = f"unrecognized JSON: {exc}"
    return None, error or "unrecognized result"


def run(
    environment: locations.Environment,
    *,
    runner: Callable[..., ProcResult] = run_bounded,
    measure: Callable[..., TreeMeasure] = measure_tree,
) -> SectionResult:
    findings, clean, blocked = [], [], []
    found, missing, no_timeout, failed = _hooks(environment.home)
    findings += found
    blocked += failed
    if (
        missing is not None
        and not missing
        and not any("settings.json" in line for line in failed)
    ):
        clean.append(
            "All referenced script/executable paths in ~/.claude/settings.json hooks exist"
        )
    if (
        no_timeout is not None
        and not no_timeout
        and not any("settings.json" in line for line in failed)
    ):
        clean.append(
            "All Claude Code hooks in ~/.claude/settings.json specify a timeout"
        )
    found, unresolved, stale, failed = _claude_json(environment.home)
    findings += found
    blocked += failed
    if unresolved == []:
        clean.append("All top-level MCP server commands in ~/.claude.json resolve")
    if stale == []:
        clean.append("No stale project keys in ~/.claude.json")
    found, stale_plugins, failed = _plugins(environment.home, measure)
    findings += found
    blocked += failed
    retired, model_failed = [], False
    for relative in CONFIG_RELPATHS:
        path = os.path.join(environment.home, *relative.split("/"))
        if not os.path.exists(path):
            continue
        try:
            text = Path(path).read_text(encoding="utf-8")
            match = RETIRED_MODEL_PATTERN.search(text)
            if match:
                retired.append(f"{path}: matches '{match.group(0)}'")
        except (OSError, UnicodeDecodeError) as exc:
            model_failed = True
            blocked.append(f"Failed to read {path}: {exc}")
    if retired:
        findings.append(
            _finding(
                "harness_retired_model_ids",
                f"{len(retired)} harness config file(s) reference retired or -fast model IDs",
                "",
                "; ".join(retired),
                "high",
                "Retired model variants must be replaced",
                "Update model pins in harness configs",
            )
        )
    elif not model_failed:
        clean.append(
            "No retired model IDs (gpt-5.6, terra, -fast) found in harness configs"
        )
    npm, npm_error = _npm(runner, environment)
    if npm_error:
        blocked.append(f"npm outdated -g --json could not be evaluated: {npm_error}")
    elif npm:
        findings.append(
            _finding(
                "npm_global_outdated",
                f"{len(npm)} global npm package(s) have newer versions",
                "",
                ", ".join(
                    f"{name} ({row['current']} -> {row['latest']})"
                    for name, row in npm.items()
                ),
                "medium",
                "Global CLI tools have updates available",
                "Review and update global npm packages when idle",
            )
        )
    else:
        clean.append("npm reported no outdated global packages")
    raw = {
        "missing_hook_paths": missing,
        "hooks_without_timeout": no_timeout,
        "unresolved_mcp": unresolved,
        "stale_project_keys": stale,
        "stale_plugin_cache": stale_plugins,
        "retired_model_hits": None if model_failed else retired,
        "npm_global_outdated": npm,
    }
    return SectionResult(tuple(findings), tuple(clean), tuple(blocked), raw)
