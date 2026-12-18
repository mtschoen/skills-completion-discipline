"""The manifest loop, the classification gate, the log writer and the exits.

Per item the runner keeps the cleanup CLI's gate order: the classification gate
(only ``safe-mechanical`` executes), the ``uv cache clean`` trap, the
absolute-path gate (the cleanup runner's, for every kind), the precondition
dispatch, and only under ``--execute`` the per-kind handler. A dry run is the
default and still evaluates preconditions, exactly as the cleanup CLI does, so a
dry run reports the same skips a real run would hit.
A refused or blocked item never stops the rest of the manifest.

``cleanup-log.jsonl`` records keep the pinned keys (``timestamp``, ``item``,
``kind``, ``path``, ``action``, ``bytes_before``, ``bytes_after``,
``outcome``, ``stderr``) plus the trailing ``volume_free_space`` record
(design spec section 2). Exit statuses: 2 when any item was refused, 1 when
any action failed and none was refused, 0 otherwise.
"""

from __future__ import annotations

import json
import shutil
import sys
from collections.abc import Callable, Mapping
from datetime import datetime, timezone
from pathlib import Path

from .. import locations, measure
from ..proc import ProcResult, run_bounded
from . import guards, handlers

Runner = Callable[..., ProcResult]

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_REFUSED = 2

SAFE_MECHANICAL = "safe-mechanical"


def _free_space(log_path: Path, environment: locations.Environment):
    if environment.os_name == "windows":
        from ..osprobes.win import WindowsProbes, fixed_volume_free_space

        probes = WindowsProbes()
        return fixed_volume_free_space(lambda: probes.query("volumes"))
    return shutil.disk_usage(str(log_path.parent)).free


def load_items(manifest_path: Path) -> list[Mapping[str, object]]:
    """The manifest's items: one JSON array, or one object as a single item.

    Raises OSError or ValueError before any action when the manifest cannot be
    read, is not an array or object, or holds an element that is not an
    object, so a malformed manifest never reaches a handler.
    """
    parsed = json.loads(manifest_path.read_text(encoding="utf-8"))
    items = [parsed] if isinstance(parsed, dict) else parsed
    if not isinstance(items, list):
        raise ValueError("manifest must be a JSON array of finding records")
    for position, item in enumerate(items):
        if not isinstance(item, dict):
            raise ValueError(f"manifest item {position} is not a JSON object")
    return items


def _record(
    now: str,
    what: str,
    kind: str,
    target_path: str,
    action: str,
    outcome: str,
    stderr_text: str,
    bytes_before: int = 0,
    bytes_after: int = 0,
) -> dict[str, object]:
    return {
        "timestamp": now,
        "item": what,
        "kind": kind,
        "path": target_path,
        "action": action,
        "bytes_before": bytes_before,
        "bytes_after": bytes_after,
        "outcome": outcome,
        "stderr": stderr_text,
    }


def _append(log_path: Path, record: Mapping[str, object]) -> None:
    with log_path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record) + "\n")


def _refuse(
    log_path: Path,
    now: str,
    what: str,
    kind: str,
    target_path: str,
    action: str,
    message: str,
) -> None:
    """One gate refusal: the message goes to stderr and into the log."""
    print(message, file=sys.stderr)
    _append(log_path, _record(now, what, kind, target_path, action, "refused", message))


def _gate_refusal(
    what: str,
    kind: str,
    classification: str,
    target_path: str,
    action: str,
) -> str:
    """The refusal message of the first failing item gate, or an empty string."""
    if classification != SAFE_MECHANICAL:
        return (
            f"REFUSED: '{what}' ({kind}) has classification "
            f"'{classification}'; only 'safe-mechanical' is allowed. "
            f"Suggested command to run manually if approved: {action}"
        )
    if "uv cache clean" in action:
        return (
            f"REFUSED: '{what}' ({kind}) attempted 'uv cache clean'; "
            "only 'uv cache prune' is permitted."
        )
    # A relative or empty path resolves against this process's working
    # directory, so cleanup cannot prove it would touch the approved target.
    # The runner refuses it for every kind before any precondition. The test
    # uses the host's own path syntax, as every handler does, so Windows also
    # refuses ``C:relative`` and ``\rooted``.
    if not target_path.strip() or not Path(target_path).is_absolute():
        return (
            f"REFUSED: '{what}' ({kind}) approved target path is not "
            f"absolute: '{target_path}'"
        )
    return ""


def run(
    manifest_path: Path,
    log_path: Path,
    execute: bool,
    environment: locations.Environment,
    runner: Runner = run_bounded,
) -> int:
    """Process one approved manifest. Returns the process exit status."""
    try:
        items = load_items(manifest_path)
    except (OSError, ValueError) as exc:
        print(f"Error: manifest could not be read: {exc}", file=sys.stderr)
        return EXIT_FAILED
    try:
        free_before = _free_space(log_path, environment)
    except OSError as exc:
        print(f"Error: volume free space is unreadable: {exc}", file=sys.stderr)
        return EXIT_FAILED

    had_refusal = False
    had_failure = False
    for item in items:
        kind = str(item.get("kind", "unknown"))
        what = str(item.get("what", kind))
        classification = str(item.get("classification", ""))
        target_path = str(item.get("path", ""))
        action = str(
            item.get("action") or item.get("action_on_approval") or target_path
        )
        precondition = str(item.get("precondition", "none"))
        now = datetime.now(timezone.utc).isoformat()

        refusal = _gate_refusal(what, kind, classification, target_path, action)
        if refusal:
            _refuse(log_path, now, what, kind, target_path, action, refusal)
            had_refusal = True
            continue

        allowed, reason = guards.check_precondition(
            precondition, target_path, item, environment, runner
        )
        if not allowed:
            if kind == "worktree_merged_clean":
                had_refusal = True
            _append(
                log_path,
                _record(
                    now, what, kind, target_path, action, "skipped_precondition", reason
                ),
            )
            continue

        bytes_before = measure.measure_tree(target_path).size_bytes
        if not execute:
            _append(
                log_path,
                _record(
                    now,
                    what,
                    kind,
                    target_path,
                    action,
                    "dry_run",
                    "",
                    bytes_before,
                    bytes_before,
                ),
            )
            continue

        try:
            outcome, stderr_text = handlers.handle_item(
                kind, item, target_path, environment, runner
            )
        except Exception as exc:
            # the cleanup CLI's broad catch: any handler crash is a failed item,
            # logged with its reason, and the rest of the manifest still runs.
            outcome, stderr_text = "failed", str(exc)
        if outcome == "failed":
            had_failure = True
        elif outcome == "refused":
            had_refusal = True
        bytes_after = measure.measure_tree(target_path).size_bytes
        _append(
            log_path,
            _record(
                now,
                what,
                kind,
                target_path,
                action,
                outcome,
                stderr_text,
                bytes_before,
                bytes_after,
            ),
        )

    try:
        free_after = _free_space(log_path, environment)
    except OSError:
        # An unreadable volume at the end is a failure, not a clean summary.
        free_after = free_before
        had_failure = True
    _append(
        log_path,
        {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "kind": "volume_free_space",
            "dry_run": not execute,
            "free_before": free_before,
            "free_after": free_after,
        },
    )
    if had_refusal:
        return EXIT_REFUSED
    if had_failure:
        return EXIT_FAILED
    return EXIT_OK
