#!/usr/bin/env bash
# Manifest-driven Linux and macOS cleanup runner. Executes only safe-mechanical items whose preconditions pass.
set -euo pipefail

MANIFEST=""
OUTPUT_DIR=""
EXECUTE=0

usage() {
    cat <<'USAGE'
Usage: cleanup.sh --manifest FILE [--output-dir DIR] [--dry-run | --execute]

Runs the safe-mechanical items of an approved manifest whose preconditions pass.
Defaults to a dry run; nothing is read or deleted until the whole command line
is accepted.

  --manifest, -Manifest FILE    Approved findings manifest (JSON). Required.
  --output-dir, -OutputDir DIR  Directory for cleanup-log.jsonl.
                                Defaults to the manifest's directory.
  --dry-run, -DryRun            Log what would happen without changing anything.
  --execute, -Execute           Apply the approved items.
  --help, -h                    Print this message and exit 0.

Exits 2 if any item was refused, 1 if any action failed and none was refused,
and 0 otherwise. An invalid command line exits 1 before the manifest is read.
USAGE
}

require_value() {
    # A flag-shaped operand is a missing operand, not a path. Without this,
    # "--manifest --execute" reached the file-exists check and reported a
    # missing manifest instead of naming the flag that lost its value.
    if [[ $# -lt 2 || -z "$2" || "$2" == -* ]]; then
        echo "Error: $1 requires a value." >&2
        exit 1
    fi
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --help|-h)
            usage
            exit 0
            ;;
        --manifest|-Manifest)
            require_value "$1" "${2:-}"
            MANIFEST="$2"
            shift 2
            ;;
        --output-dir|-OutputDir)
            require_value "$1" "${2:-}"
            OUTPUT_DIR="$2"
            shift 2
            ;;
        --dry-run|-DryRun)
            EXECUTE=0
            shift
            ;;
        --execute|-Execute)
            EXECUTE=1
            shift
            ;;
        *)
            echo "Unknown argument: $1" >&2
            exit 1
            ;;
    esac
done

if [[ -z "$MANIFEST" ]]; then
    echo "Error: --manifest / -Manifest is required." >&2
    exit 1
fi

if [[ ! -f "$MANIFEST" ]]; then
    echo "Error: manifest not found or not a file: $MANIFEST" >&2
    exit 1
fi

if [[ -z "$OUTPUT_DIR" ]]; then
    OUTPUT_DIR="$(dirname "$MANIFEST")"
fi
mkdir -p "$OUTPUT_DIR"
LOG_PATH="$OUTPUT_DIR/cleanup-log.jsonl"

PYTHON_BIN=""
if command -v python3 >/dev/null 2>&1; then
    PYTHON_BIN="python3"
elif command -v python >/dev/null 2>&1; then
    PYTHON_BIN="python"
else
    echo "Error: python3 or python is required to parse the JSON manifest." >&2
    exit 1
fi

 "$PYTHON_BIN" - "$MANIFEST" "$LOG_PATH" "$EXECUTE" <<'PYEOF'
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

manifest_path = Path(sys.argv[1])
log_path = Path(sys.argv[2])
execute = sys.argv[3] == "1"

EXACT_DELETE_DIR_KINDS = {"cache_xcode_deriveddata"}

# kind: (tool, cache-location query, clean command) for the package caches
# cleanup can bind to an approved path.
CACHE_TOOL_COMMANDS = {
    "cache_pip": ("pip", ("cache", "dir"), ("cache", "purge")),
    "cache_npm": ("npm", ("config", "get", "cache"), ("cache", "clean", "--force")),
    "cache_uv": ("uv", ("cache", "dir"), ("cache", "prune")),
}

items = json.loads(manifest_path.read_text(encoding="utf-8"))
if isinstance(items, dict):
    items = [items]

def measure_path_bytes(p: str) -> int:
    if not p or not os.path.exists(p):
        return 0
    path_obj = Path(p)
    if path_obj.is_file():
        return path_obj.stat().st_size
    total = 0
    for root, _dirs, files in os.walk(path_obj, followlinks=False):
        for f in files:
            try:
                total += (Path(root) / f).stat().st_size
            except OSError:
                pass
    return total

def worktree_locked(target_path: str) -> bool:
    res = subprocess.run(["git", "-C", target_path, "rev-parse", "--absolute-git-dir"], capture_output=True, text=True)
    if res.returncode != 0:
        return True
    return os.path.isfile(os.path.join(res.stdout.strip(), "locked"))

def worktree_verified(target_path: str, item: dict) -> tuple[bool, str]:
    def git(*arguments: str) -> subprocess.CompletedProcess:
        return subprocess.run(["git", "-C", target_path, *arguments], capture_output=True, text=True, timeout=30)

    try:
        status = git("status", "--porcelain", "--untracked-files=all", "--ignore-submodules=none")
        if status.returncode != 0 or status.stdout:
            return False, "Worktree is dirty or unreadable; re-run the audit"
        directory = git("rev-parse", "--absolute-git-dir")
        if directory.returncode != 0 or not directory.stdout.strip():
            return False, "Cannot resolve worktree administrative directory; re-run the audit"
        admin_dir = Path(directory.stdout.strip())
        if (admin_dir / "locked").exists() or any(admin_dir.glob("*.lock")):
            return False, "Worktree is locked; re-run the audit"
        for field, arguments in (
            ("audited_head", ("rev-parse", "HEAD")),
            ("audited_branch", ("symbolic-ref", "-q", "HEAD")),
            ("merge_head", ("rev-parse", "--verify", str(item.get("merge_ref", "")))),
        ):
            result = git(*arguments)
            detached = field == "audited_branch" and result.returncode == 1
            if field not in item or (result.returncode != 0 and not detached) or result.stdout.strip() != str(item[field]):
                return False, f"Worktree evidence missing or changed: {field}; re-run the audit"
        if not item.get("merge_ref") or not item.get("audited_head"):
            return False, "Worktree merge evidence is missing; re-run the audit"
        if git("merge-base", "--is-ancestor", str(item["audited_head"]), str(item["merge_head"])).returncode != 0:
            return False, "Audited commit is no longer merged; re-run the audit"
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"Worktree verification failed: {exc}; re-run the audit"
    return True, ""

def processes_stopped(names: list[str]) -> tuple[bool, str]:
    for name in names:
        # Full argv matching catches runtime-hosted forms that a name-only
        # pgrep misses: python -m pip, node npm-cli.js, uv and uvx shims. The
        # anchors keep an unrelated process that merely mentions a tool name
        # in an argument from blocking the item.
        operation = {
            "pip": r"pip([0-9]+(\.[0-9]+)*)?",
            "pytest": r"pytest(-[0-9]+(\.[0-9]+)*)?",
            "npm": r"(npm|npx)",
            "pnpm": r"(pnpm|pnpx)",
            "uv": r"(uv|uvx)",
        }.get(name, re.escape(name))
        pattern = r"(^|[/[:space:]])" + operation + r"(-cli\.[cm]?js|\.[cm]?js)?([[:space:]]|$)"
        try:
            res = subprocess.run(["pgrep", "-f", pattern], capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.SubprocessError) as exc:
            # A failed inspection is not evidence of inactivity; fail closed.
            return False, f"Process inspection for '{name}' failed: {exc}"
        if res.returncode == 0:
            return False, f"Protected operation '{name}' is running"
        if res.returncode != 1:
            return False, f"Process inspection failed ({res.returncode}): {res.stderr.strip()}"
    return True, ""

def check_precondition(pre: str, target_path: str, item: dict) -> tuple[bool, str]:
    if not pre or pre == "none":
        return True, ""
    if pre.startswith("process_stopped:"):
        names = [n.strip() for n in pre.split(":", 1)[1].split(",") if n.strip()]
        if not names:
            return False, "Empty process guard"
        return processes_stopped(names)
    if pre == "no_uv_lock":
        return processes_stopped(["uv"])
    if pre == "worktree_clean":
        if not target_path or not os.path.isdir(target_path):
            return False, f"Worktree path missing: {target_path}"
        return worktree_verified(target_path, item)
    if pre == "dir_empty":
        if not target_path or not os.path.isdir(target_path):
            return False, f"Directory missing: {target_path}"
        if any(Path(target_path).iterdir()):
            return False, "Directory is not empty"
        return True, ""
    return False, f"Unknown precondition: {pre}"

def cache_cleanup_command(kind: str, target_path: str) -> tuple[list[str] | None, str]:
    tool, query, clean = CACHE_TOOL_COMMANDS[kind]
    try:
        target = Path(target_path)
        if not target.is_absolute():
            return None, f"Approved cache path is not absolute: {target_path}"
        if target.is_symlink():
            return None, f"Approved cache path is a symlink: {target_path}"
        if not target.is_dir():
            return None, f"Approved cache path is not a directory: {target_path}"
        # The tool's own location query decides what its clean command clears, so
        # a cache that moved since the audit is refused rather than cleaned.
        result = subprocess.run([tool, *query], capture_output=True, text=True, timeout=30)
        if result.returncode != 0:
            return None, f"{tool} cache location query exited {result.returncode}: {result.stderr.strip()}"
        reported = result.stdout.removesuffix("\n")
        if not reported or "\n" in reported:
            return None, f"{tool} cache location query did not report one path: {result.stdout.strip()}"
        reported_path = Path(reported)
        if not reported_path.is_absolute():
            return None, f"{tool} reported a relative cache path: {reported}"
        if reported_path.resolve() != target.resolve():
            return None, f"{tool} cache resolves to '{reported}', not the approved '{target_path}'"
    except (OSError, subprocess.SubprocessError, RuntimeError, ValueError) as exc:
        return None, f"{tool} cache target could not be verified: {exc}"
    return [tool, *clean], ""

def append_log(record: dict) -> None:
    with log_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record) + "\n")

free_before = shutil.disk_usage(str(output_dir := log_path.parent)).free
had_refusal = False
had_failure = False

for item in items:
    kind = str(item.get("kind", "unknown"))
    what = str(item.get("what", kind))
    classification = str(item.get("classification", ""))
    target_path = str(item.get("path", ""))
    action = str(item.get("action") or item.get("action_on_approval") or target_path)
    precondition = str(item.get("precondition", "none"))
    now = datetime.now(timezone.utc).isoformat()

    if classification != "safe-mechanical":
        msg = f"REFUSED: '{what}' ({kind}) has classification '{classification}'; only 'safe-mechanical' is allowed. Suggested command to run manually if approved: {action}"
        sys.stderr.write(msg + "\n")
        append_log({
            "timestamp": now,
            "item": what,
            "kind": kind,
            "path": target_path,
            "action": action,
            "bytes_before": 0,
            "bytes_after": 0,
            "outcome": "refused",
            "stderr": msg,
        })
        had_refusal = True
        continue

    if "uv cache clean" in action:
        msg = f"REFUSED: '{what}' ({kind}) attempted 'uv cache clean'; only 'uv cache prune' is permitted."
        sys.stderr.write(msg + "\n")
        append_log({
            "timestamp": now,
            "item": what,
            "kind": kind,
            "path": target_path,
            "action": action,
            "bytes_before": 0,
            "bytes_after": 0,
            "outcome": "refused",
            "stderr": msg,
        })
        had_refusal = True
        continue

    ok, reason = check_precondition(precondition, target_path, item)
    if not ok:
        if kind == "worktree_merged_clean":
            had_refusal = True
        append_log({
            "timestamp": now,
            "item": what,
            "kind": kind,
            "path": target_path,
            "action": action,
            "bytes_before": 0,
            "bytes_after": 0,
            "outcome": "skipped_precondition",
            "stderr": reason,
        })
        continue

    bytes_before = measure_path_bytes(target_path)
    if not execute:
        append_log({
            "timestamp": now,
            "item": what,
            "kind": kind,
            "path": target_path,
            "action": action,
            "bytes_before": bytes_before,
            "bytes_after": bytes_before,
            "outcome": "dry_run",
            "stderr": "",
        })
        continue

    outcome = "executed"
    stderr_str = ""
    try:
        if kind == "macos_brew_cleanup":
            r = subprocess.run(["brew", "cleanup"], capture_output=True, text=True, timeout=120)
            if r.returncode != 0:
                outcome, stderr_str = "failed", r.stderr.strip()
        elif kind == "worktree_prunable":
            r = subprocess.run(["git", "-C", target_path, "worktree", "prune"], capture_output=True, text=True, timeout=30)
            if r.returncode != 0:
                outcome, stderr_str = "failed", r.stderr.strip()
        elif kind == "worktree_merged_clean":
            verified, reason = worktree_verified(target_path, item)
            if not verified:
                outcome, stderr_str = "refused", reason
                had_refusal = True
                append_log({
                    "timestamp": now, "item": what, "kind": kind, "path": target_path,
                    "action": action, "bytes_before": bytes_before,
                    "bytes_after": measure_path_bytes(target_path), "outcome": outcome, "stderr": stderr_str,
                })
                continue
            audited_tip = str(item.get("tip_sha", "")).strip()
            tip_res = subprocess.run(["git", "-C", target_path, "rev-parse", "HEAD"], capture_output=True, text=True, timeout=30)
            current_tip = tip_res.stdout.strip() if tip_res.returncode == 0 else ""
            if not audited_tip or current_tip != audited_tip:
                outcome, stderr_str = "refused", "Worktree tip changed since audit; re-run the audit before removal"
                had_refusal = True
            elif worktree_locked(target_path):
                outcome, stderr_str = "refused", "Worktree is locked; refusing removal"
                had_refusal = True
            else:
                # One --force keeps Git's own lock check for a lock taken after the precheck.
                git_env = {**os.environ, "LC_ALL": "C", "LANG": "C"}
                r = subprocess.run(["git", "-C", target_path, "worktree", "remove", "--force", target_path], capture_output=True, text=True, timeout=30, env=git_env)
                if r.returncode != 0:
                    outcome, stderr_str = "failed", r.stderr.strip()
                    if any(
                        line.startswith("fatal: cannot remove a locked working tree")
                        for line in r.stderr.splitlines()
                    ):
                        outcome = "refused"
                        had_refusal = True
        elif kind == "temp_file":
            p = Path(target_path)
            if p.is_symlink() or p.is_file():
                p.unlink()
            elif not p.exists():
                outcome = "skipped_missing"
            else:
                outcome, stderr_str = "refused", "temp_file target is a directory; refusing recursive delete"
                had_refusal = True
        elif kind in EXACT_DELETE_DIR_KINDS:
            if target_path and os.path.exists(target_path):
                p = Path(target_path)
                if p.is_dir() and not p.is_symlink():
                    shutil.rmtree(p)
                else:
                    p.unlink()
            else:
                outcome = "skipped_missing"
        elif kind in CACHE_TOOL_COMMANDS:
            command, reason = cache_cleanup_command(kind, target_path)
            if command is None:
                outcome, stderr_str = "refused", reason
                had_refusal = True
            else:
                r = subprocess.run(command, capture_output=True, text=True, timeout=120)
                if r.returncode != 0:
                    outcome, stderr_str = "failed", r.stderr.strip()
        else:
            outcome = "refused"
            stderr_str = f"No explicit cleanup handler for kind '{kind}'; not touching '{target_path}'"
            had_refusal = True
    except Exception as exc:
        outcome = "failed"
        stderr_str = str(exc)

    if outcome == "failed":
        had_failure = True
    bytes_after = measure_path_bytes(target_path)
    append_log({
        "timestamp": now,
        "item": what,
        "kind": kind,
        "path": target_path,
        "action": action,
        "bytes_before": bytes_before,
        "bytes_after": bytes_after,
        "outcome": outcome,
        "stderr": stderr_str,
    })

free_after = shutil.disk_usage(str(output_dir)).free
append_log({
    "timestamp": datetime.now(timezone.utc).isoformat(),
    "kind": "volume_free_space",
    "dry_run": not execute,
    "free_before": free_before,
    "free_after": free_after,
})

sys.exit(2 if had_refusal else 1 if had_failure else 0)
PYEOF
