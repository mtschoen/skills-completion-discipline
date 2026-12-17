"""The harness section: retired model IDs in agent config files.

audit.sh grepped four config files for ``gpt-5.6``, ``terra`` and ``-fast``
model IDs; this reads the same files and applies the same case-insensitive
pattern in Python, reporting blocked on a read failure instead of treating it
as a clean scan (design spec section 1). The hook-validation, MCP-resolution
and stale-project checks stay unimplemented blocked stubs (non-goals).
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable
from pathlib import Path, PurePosixPath

from .. import locations
from ..findings import Finding
from ..proc import run_bounded
from . import SectionResult

SECTION = "harness"
RETIRED_MODEL_PATTERN = re.compile(r"gpt-5\.6|terra|[a-z0-9.]+-fast\b", re.IGNORECASE)
CONFIG_RELPATHS = (
    ".config/opencode/opencode.json",
    ".qwen/settings.json",
    ".codex/config.toml",
    ".pr-crew/config.toml",
)
UNIMPLEMENTED = (
    "Unix hook validation is not implemented; skipped hook health check",
    "Unix MCP command resolution is not implemented; skipped MCP health check",
    "Unix stale-project evaluation is not implemented; skipped project health check",
)


def _read_text(path: str) -> str:
    return Path(path).read_text(encoding="utf-8")


def run(
    environment: locations.Environment,
    *,
    read_text: Callable[[str], str] = _read_text,
    runner: Callable[..., object] = run_bounded,
) -> SectionResult:
    """Scan the supported harness config files for retired model IDs."""
    if environment.os_name == "windows":
        from . import windows_harness

        return windows_harness.run(environment, runner=runner)
    home = environment.home
    findings: list[Finding] = []
    clean: list[str] = []
    blocked: list[str] = []
    retired_hits = 0
    config_files = 0
    inspected_count = 0
    inspected_configs: list[str] = []
    for rel in CONFIG_RELPATHS:
        config_path = str(PurePosixPath(home, rel))
        if not os.path.isfile(config_path):
            continue
        config_files += 1
        try:
            text = read_text(config_path)
        except (OSError, UnicodeDecodeError) as exc:
            blocked.append(f"Failed to inspect model IDs in {config_path}: {exc}")
            continue
        if RETIRED_MODEL_PATTERN.search(text):
            retired_hits += 1
            inspected_count += 1
            findings.append(
                Finding(
                    kind="harness_retired_model_ids",
                    what=f"Retired or -fast model ID in {os.path.basename(config_path)}",
                    path=config_path,
                    evidence=f"Matched gpt-5.6, terra, or -fast in {config_path}",
                    recommendation="needs_human_judgment",
                    confidence="high",
                    rationale="gpt-5.6, terra, and -fast model variants are retired by policy",
                    action_on_approval=f"Update model pins in {config_path}",
                    section=SECTION,
                    os=environment.os_name,
                    classification="needs-judgment",
                )
            )
        else:
            inspected_count += 1
            inspected_configs.append(config_path)
    if retired_hits == 0 and inspected_count > 0:
        clean.append(
            "No retired model IDs (gpt-5.6, terra, -fast) found in inspected "
            f"harness configs: {', '.join(inspected_configs)}"
        )
    elif config_files == 0:
        blocked.append(
            "No supported harness model config files were found; model-ID check "
            "not evaluated"
        )
    blocked.extend(UNIMPLEMENTED)
    raw = {
        "retired_model_hits": retired_hits,
        "inspected_config_count": inspected_count,
    }
    return SectionResult(
        findings=tuple(findings), clean=tuple(clean), blocked=tuple(blocked), raw=raw
    )
