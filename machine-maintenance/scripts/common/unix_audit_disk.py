"""Disk usage and cache discovery for the Unix audit."""

import os
from pathlib import Path
import re
import shutil


DELETE_RECOMMENDATION = "delete"


class DiskAudit:
    def disk(self):
        self.package_caches()
        self.system_caches()

    def package_caches(self):
        caches = []
        for name, query, threshold, action, precondition in (
            ("uv", ["uv", "cache", "dir"], 100, "uv cache prune", "no_uv_lock"),
            (
                "pip",
                ["pip", "cache", "dir"],
                100,
                "pip cache purge",
                "process_stopped:pip",
            ),
            (
                "npm",
                ["npm", "config", "get", "cache"],
                200,
                "npm cache clean --force",
                "process_stopped:npm",
            ),
            (
                "pnpm",
                ["pnpm", "store", "path"],
                200,
                "pnpm store prune",
                "process_stopped:pnpm",
            ),
        ):
            result = self.run(query)
            if result["status"] != 0:
                continue
            # CLI path queries terminate with one newline; preserve path whitespace.
            target = result["stdout"].removesuffix("\n")
            if not target or not os.path.isabs(target):
                self.blocked.append(f"Invalid effective {name} cache path: {target!r}")
                continue
            caches.append((name, Path(target), threshold, action, precondition))
        if self.platform == "macos":
            caches.append(
                (
                    "xcode_deriveddata",
                    self.home / "Library/Developer/Xcode/DerivedData",
                    500,
                    "Remove approved DerivedData contents",
                    "process_stopped:Xcode",
                )
            )
        for name, path, threshold, action, precondition in caches:
            if not path.exists():
                continue
            result = self.run(["du", "-sk", str(path)])
            if result["status"] != 0:
                continue
            match = re.match(r"(\d+)\s", result["stdout"])
            if not match:
                self.blocked.append(f"Unrecognized du output for {path}")
                continue
            size = int(match[1]) * 1024
            if size > threshold * 1048576:
                self.finding(
                    "disk",
                    "cache_" + name,
                    f"{name} cache ({size} bytes)",
                    path,
                    f"du measured {size} bytes",
                    recommendation=DELETE_RECOMMENDATION,
                    classification="safe-mechanical",
                    reclaim_bytes=size,
                    precondition=precondition,
                    action=action,
                    action_on_approval=action,
                )

    def system_caches(self):
        if self.platform == "linux":
            result = self.run(["journalctl", "--disk-usage"])
            if result["status"] == 0:
                if re.search(r"[0-9.]+G", result["stdout"]):
                    self.finding(
                        "disk",
                        "linux_journal_vacuum",
                        "Large systemd journal",
                        "/var/log/journal",
                        result["stdout"],
                        classification="needs-elevation",
                    )
                elif re.search(
                    r"\d.*bytes|take up\s+[0-9.]+[KMGT]?\s*(?:B|in the file system)",
                    result["stdout"],
                    re.I,
                ):
                    self.clean.append("[disk] systemd journal usage acceptable")
                else:
                    self.blocked.append("Unrecognized journalctl disk usage output")
            for path in (
                Path("/var/cache/apt/archives"),
                Path("/var/cache/dnf"),
                Path("/var/cache/pacman/pkg"),
            ):
                if not path.is_dir():
                    continue
                result = self.run(["du", "-sk", str(path)])
                if result["status"] == 0:
                    match = re.match(r"(\d+)\s", result["stdout"])
                    if match and int(match[1]) * 1024 > 524288000:
                        self.finding(
                            "disk",
                            "linux_pkg_cache",
                            "Large OS package cache",
                            path,
                            result["stdout"],
                            classification="needs-elevation",
                            reclaim_bytes=int(match[1]) * 1024,
                        )
        else:
            if shutil.which("brew"):
                result = self.run(["brew", "cleanup", "-n"])
                if result["status"] == 0 and result["stdout"].strip():
                    self.finding(
                        "disk",
                        "macos_brew_cleanup",
                        "Homebrew cleanup available",
                        evidence=result["stdout"],
                        classification="needs-judgment",
                        recommendation=DELETE_RECOMMENDATION,
                        action="brew cleanup",
                        action_on_approval="brew cleanup",
                    )
            if shutil.which("tmutil"):
                result = self.run(["tmutil", "listlocalsnapshots", "/"])
                if (
                    result["status"] == 0
                    and result["stdout"].count("com.apple.TimeMachine") > 5
                ):
                    self.finding(
                        "disk",
                        "macos_tm_snapshots",
                        "Many local Time Machine snapshots",
                        "/",
                        result["stdout"],
                        classification="needs-elevation",
                    )
