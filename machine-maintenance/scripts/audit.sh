#!/usr/bin/env bash
# Read-only Unix audit. Python 3 is required for lossless JSON and command evidence.
set -euo pipefail

OUTPUT_DIR=""
SECTIONS="disk,repos,processes,env,harness,os"
REPO_ROOTS="${HOME}"
MAX_DEPTH=1
SKIP_ELEVATED=0
FORGE_TOKEN=""

while [[ $# -gt 0 ]]; do
    case "$1" in
        --help|-h)
            echo "Usage: audit.sh --output-dir DIR [--sections LIST] [--repo-roots LIST] [--skip-elevated]"
            exit 0
            ;;
        --output-dir|-OutputDir|--sections|-Sections|--repo-roots|-RepoRoots|--max-depth|-MaxDepth|--forge-token|-ForgeToken)
            if [[ $# -lt 2 || -z "$2" || "$2" == -* ]]; then
                echo "Missing operand for $1" >&2
                exit 1
            fi
            case "$1" in
                --output-dir|-OutputDir) OUTPUT_DIR="$2" ;;
                --sections|-Sections) SECTIONS="$2" ;;
                --repo-roots|-RepoRoots) REPO_ROOTS="$2" ;;
                --max-depth|-MaxDepth) MAX_DEPTH="$2" ;;
                --forge-token|-ForgeToken) FORGE_TOKEN="$2" ;;
            esac
            shift 2
            ;;
        --skip-elevated|-SkipElevated) SKIP_ELEVATED=1; shift ;;
        --json|-Json) shift ;;
        *) echo "Unknown argument: $1" >&2; exit 1 ;;
    esac
done
[[ -n "$OUTPUT_DIR" ]] || { echo "--output-dir is required" >&2; exit 1; }
[[ "$MAX_DEPTH" =~ ^[0-9]+$ ]] || { echo "--max-depth must be a nonnegative integer" >&2; exit 1; }
command -v python3 >/dev/null || { echo "Python 3 is required" >&2; exit 1; }
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
export MM_OUTPUT_DIR="$OUTPUT_DIR" MM_SECTIONS="$SECTIONS" MM_REPO_ROOTS="$REPO_ROOTS"
export MM_MAX_DEPTH="$MAX_DEPTH" MM_SKIP_ELEVATED="$SKIP_ELEVATED"
if [[ -n "$FORGE_TOKEN" ]]; then
    export MM_FORGE_REQUESTED=1
else
    export MM_FORGE_REQUESTED=0
fi
exec python3 "$SCRIPT_DIR/common/unix-audit.py"
