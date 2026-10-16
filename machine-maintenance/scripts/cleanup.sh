#!/usr/bin/env bash
# Manifest-driven Linux and macOS cleanup runner. Executes only safe-mechanical items whose preconditions pass.
set -euo pipefail

MANIFEST=""
OUTPUT_DIR=""
EXECUTE=0

while [[ $# -gt 0 ]]; do
    case "$1" in
        --manifest|-Manifest|--output-dir|-OutputDir)
            if [[ $# -lt 2 || -z "$2" || "$2" == -* ]]; then
                echo "Missing operand for $1" >&2
                exit 1
            fi
            ;;
    esac
    case "$1" in
        --help|-h)
            echo "Usage: cleanup.sh --manifest FILE [--output-dir DIR] [--dry-run|--execute]"
            exit 0
            ;;
        --manifest|-Manifest)
            MANIFEST="${2:-}"
            shift 2
            ;;
        --output-dir|-OutputDir)
            OUTPUT_DIR="${2:-}"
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

if [[ -z "$MANIFEST" || ! -f "$MANIFEST" ]]; then
    echo "Error: valid --manifest / -Manifest file is required." >&2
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

def processes_stopped(names: list[str]) -> tuple[bool, str]:
    for name in names:
        # Full argv catches Python modules, Node shims and process titles.
        operation = {
            "pip": r"pip([0-9]+(\.[0-9]+)*)?",
            "pytest": r"pytest(-[0-9]+(\.[0-9]+)*)?",
            "npm": r"(npm|npx)",
            "pnpm": r"(pnpm|pnpx)",
            "uv": r"(uv|uvx)",
        }.get(name, re.escape(name))
        pattern = r"(^|[/[:space:]])" + operation + r"(-cli\.[cm]?js|\.[cm]?js)?([[:space:]]|$)"
        result = subprocess.run(["pgrep", "-f", pattern], capture_output=True, text=True, timeout=30)
        if result.returncode == 0:
            return False, f"Protected operation '{name}' is running"
        if result.returncode != 1:
            return False, f"Process inspection failed ({result.returncode}): {result.stderr.strip()}"
    return True, ""


def worktree_verified(target_path: str, item: dict) -> tuple[bool, str]:
    def git(*arguments):
        return subprocess.run(["git", "-C", target_path, *arguments], capture_output=True,
                              text=True, timeout=30)

    status = git("status", "--porcelain", "--untracked-files=all", "--ignore-submodules=none")
    if status.returncode or status.stdout:
        return False, "Worktree is dirty or unreadable"
    directory = git("rev-parse", "--absolute-git-dir")
    if directory.returncode or not directory.stdout:
        return False, "Cannot resolve worktree administrative directory"
    lock = Path(directory.stdout.removesuffix("\n")) / "locked"
    try:
        lock.lstat()
    except FileNotFoundError:
        pass
    else:
        return False, "Worktree is locked"
    for field, arguments in (
        ("audited_head", ("rev-parse", "HEAD")),
        ("audited_branch", ("symbolic-ref", "-q", "HEAD")),
        ("merge_head", ("rev-parse", "--verify", "refs/remotes/origin/main")),
    ):
        result = git(*arguments)
        detached = field == "audited_branch" and result.returncode == 1
        if field not in item or (result.returncode and not detached) or result.stdout.rstrip("\n") != item[field]:
            return False, f"Worktree evidence missing or changed: {field}"
    if item.get("merge_ref") != "refs/remotes/origin/main" or not item.get("audited_head"):
        return False, "Missing verified merge reference"
    if git("merge-base", "--is-ancestor", item["audited_head"], item["merge_head"]).returncode:
        return False, "Audited commit is not merged"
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


def cache_command(kind: str, target_path: str) -> list[str]:
    target = Path(target_path)
    if not target.is_absolute() or not target.is_dir() or target.is_symlink():
        raise ValueError("Cache target must be an existing absolute non-symlink directory")
    tool = kind.removeprefix("cache_")
    option = {"uv": "--cache-dir", "pip": "--cache-dir", "npm": "--cache", "pnpm": "--store-dir"}[tool]
    # pnpm's store path is versioned beneath the configured store root.
    configured = target.parent if tool == "pnpm" and re.fullmatch(r"v\d+", target.name) else target
    prefix = [tool, option, str(configured)]
    query, action = {
        "uv": (["cache", "dir"], ["cache", "prune"]),
        "pip": (["cache", "dir"], ["cache", "purge"]),
        "npm": (["config", "get", "cache"], ["cache", "clean", "--force"]),
        "pnpm": (["store", "path"], ["store", "prune"]),
    }[tool]
    result = subprocess.run(prefix + query, capture_output=True, text=True, timeout=30)
    # Remove the command's single line terminator, not whitespace belonging to a path.
    resolved = result.stdout.removesuffix("\n")
    if result.returncode or not resolved or Path(resolved).resolve() != target.resolve():
        raise ValueError(f"Cannot bind {tool} cleanup to approved target: {result.stderr.strip()}")
    return prefix + action

def append_log(record: dict) -> None:
    with log_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record) + "\n")

free_before = shutil.disk_usage(str(output_dir := log_path.parent)).free
had_refusal = False

for item in items:
    kind = str(item.get("kind", "unknown"))
    what = str(item.get("what", kind))
    classification = str(item.get("classification", ""))
    target_path = str(item.get("path", ""))
    action = str(item.get("action") or item.get("action_on_approval") or target_path)
    precondition = str(item.get("precondition", "none"))
    now = datetime.now(timezone.utc).isoformat()

    if classification != "safe-mechanical":
        msg = f"REFUSED: '{what}' ({kind}) has classification '{classification}'; only 'safe-mechanical' is allowed."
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

    try:
        required = {
            "cache_uv": "no_uv_lock", "cache_pip": "process_stopped:pip",
            "cache_npm": "process_stopped:npm", "cache_pnpm": "process_stopped:pnpm",
            "worktree_merged_clean": "worktree_clean",
            "cache_xcode_deriveddata": "process_stopped:Xcode",
        }.get(kind, precondition)
        ok, reason = check_precondition(required, target_path, item)
        if ok and required != precondition:
            ok, reason = check_precondition(precondition, target_path, item)
    except (OSError, subprocess.SubprocessError) as exc:
        ok, reason = False, f"Precondition inspection failed: {exc}"
    if not ok:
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
        if kind in {"cache_uv", "cache_pip", "cache_npm", "cache_pnpm"}:
            r = subprocess.run(cache_command(kind, target_path), capture_output=True, text=True, timeout=60)
            if r.returncode != 0:
                outcome, stderr_str = "failed", r.stderr.strip()
        elif kind == "worktree_prunable":
            r = subprocess.run(["git", "-C", target_path, "worktree", "prune"], capture_output=True, text=True, timeout=30)
            if r.returncode != 0:
                outcome, stderr_str = "failed", r.stderr.strip()
        elif kind == "worktree_merged_clean":
            ok, reason = worktree_verified(target_path, item)
            if not ok:
                raise ValueError(reason)
            r = subprocess.run(["git", "-C", target_path, "worktree", "remove", "--force", "--force", target_path], capture_output=True, text=True, timeout=30)
            if r.returncode != 0:
                outcome, stderr_str = "failed", r.stderr.strip()
        elif kind in {"temp_scratch", "temp_scratch_file"} and target_path and os.path.isfile(target_path):
            Path(target_path).unlink()
        elif kind == "cache_xcode_deriveddata" and Path(target_path) == Path.home() / "Library/Developer/Xcode/DerivedData":
            p = Path(target_path)
            if p.is_dir() and not p.is_symlink():
                shutil.rmtree(p)
            else:
                p.unlink()
        else:
            outcome, stderr_str = "refused", "Unsupported cleanup kind or target shape"
    except Exception as exc:
        outcome = "failed"
        stderr_str = str(exc)

    if outcome in {"failed", "refused"}:
        had_refusal = True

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

sys.exit(2 if had_refusal else 0)
PYEOF
