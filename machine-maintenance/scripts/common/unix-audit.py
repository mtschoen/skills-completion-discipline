"""Read-only Unix audit, with explicit command status and lossless JSON paths."""

import json
import os
from pathlib import Path
import re
import shlex
import subprocess

from unix_audit_disk import DELETE_RECOMMENDATION, DiskAudit
from unix_audit_harness import HarnessAudit
from unix_audit_os import OperatingSystemAudit


class Audit(DiskAudit, HarnessAudit, OperatingSystemAudit):
    def __init__(self):
        self.output = Path(os.environ["MM_OUTPUT_DIR"])
        self.raw = self.output / "raw"
        self.raw.mkdir(parents=True, exist_ok=True)
        self.findings = []
        self.clean = []
        self.blocked = []
        self.home = Path.home()
        self.records = []
        uname = self.run(["uname", "-s"])
        if uname["status"] != 0 or uname["stdout"].strip() not in ("Linux", "Darwin"):
            raise RuntimeError("Cannot identify supported Unix platform")
        self.platform = "macos" if uname["stdout"].strip() == "Darwin" else "linux"

    def finding(self, section, kind, what, path="", evidence="", **extra):
        item = dict(
            section=section,
            kind=kind,
            what=what,
            path=str(path),
            evidence=evidence,
            recommendation="needs_human_judgment",
            confidence="high",
            rationale="Inspect retained audit evidence before making changes",
            action_on_approval="Inspect manually",
            classification="needs-judgment",
            reclaim_bytes=0,
            precondition="none",
            action="Inspect manually",
            os=self.platform,
        )
        item.update(extra)
        self.findings.append(item)

    def run(self, arguments, accepted=(0,)):
        try:
            completed = subprocess.run(
                arguments,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=30,
                check=False,
                env=os.environ | {"GIT_OPTIONAL_LOCKS": "0"},
            )
            record = dict(
                command=arguments,
                status=completed.returncode,
                stdout=completed.stdout.decode("utf-8", "surrogateescape"),
                stderr=completed.stderr.decode("utf-8", "surrogateescape"),
            )
        except subprocess.TimeoutExpired as error:
            record = dict(
                command=arguments,
                status=None,
                stdout=(error.stdout or b"").decode("utf-8", "surrogateescape"),
                stderr=(error.stderr or b"").decode("utf-8", "surrogateescape")
                + str(error),
            )
        except OSError as error:
            record = dict(command=arguments, status=None, stdout="", stderr=str(error))
        self.records.append(record)
        if record["status"] not in accepted:
            self.blocked.append(
                f"{shlex.join(arguments)}: status={record['status']}; {record['stderr']}"
            )
        return record

    def git(self, path, *arguments, accepted=(0,)):
        return self.run(["git", "-C", str(path), *arguments], accepted)

    def children(self, path):
        try:
            return sorted(path.iterdir())
        except OSError as error:
            self.blocked.append(f"Enumerate {path}: {error}")
            return []

    def worktree(self, path):
        status = self.git(
            path,
            "status",
            "--porcelain=v1",
            "-z",
            "--untracked-files=all",
            "--ignore-submodules=none",
        )
        head = self.git(path, "rev-parse", "--verify", "HEAD")
        branch = self.git(path, "symbolic-ref", "--quiet", "HEAD", accepted=(0, 1))
        merge_ref = "refs/remotes/origin/main"
        merge = self.git(path, "rev-parse", "--verify", merge_ref)
        directory = self.git(path, "rev-parse", "--absolute-git-dir")
        valid = all(item["status"] == 0 for item in (status, head, merge, directory))
        valid = valid and branch["status"] in (0, 1)
        if branch["status"] == 1 and (branch["stdout"] or branch["stderr"]):
            valid = False
            self.blocked.append(
                f"Ambiguous symbolic-ref failure for {path}: {branch['stderr']}"
            )
        locked = True
        if directory["status"] == 0:
            # Remove exactly Git's output terminator, never path whitespace/newlines.
            git_directory = Path(directory["stdout"].removesuffix("\n"))
            try:
                (git_directory / "locked").lstat()
            except FileNotFoundError:
                locked = False
            except OSError as error:
                self.blocked.append(f"Inspect worktree lock {git_directory}: {error}")
        ancestry = None
        if valid:
            ancestry = self.git(
                path,
                "merge-base",
                "--is-ancestor",
                head["stdout"].removesuffix("\n"),
                merge["stdout"].removesuffix("\n"),
                accepted=(0, 1),
            )
        safe = valid and not locked and not status["stdout"] and ancestry["status"] == 0
        evidence = dict(
            audited_head=head["stdout"].removesuffix("\n")
            if head["status"] == 0
            else "",
            audited_branch=branch["stdout"].removesuffix("\n")
            if branch["status"] == 0
            else "",
            merge_ref=merge_ref,
            merge_head=merge["stdout"].removesuffix("\n")
            if merge["status"] == 0
            else "",
        )
        self.finding(
            "repos",
            "worktree_merged_clean" if safe else "worktree_needs_review",
            f"{'Merged clean' if safe else 'Review required for'} worktree {path.name}",
            path,
            f"commands_succeeded={valid}, locked={locked}, dirty={bool(status['stdout'])}",
            recommendation=DELETE_RECOMMENDATION if safe else "needs_human_judgment",
            classification="safe-mechanical" if safe else "needs-judgment",
            precondition="worktree_clean" if safe else "none",
            action=f"git worktree remove -- {shlex.quote(str(path))}"
            if safe
            else "Inspect manually",
            **evidence,
        )

    def repos(self):
        if os.environ.get("MM_FORGE_REQUESTED") == "1":
            self.blocked.append(
                "Unix forge inspection is unavailable; worktree merge evidence uses local origin/main"
            )
        for root in os.environ["MM_REPO_ROOTS"].split(","):
            for path in self.children(Path(root)):
                if not path.is_dir():
                    continue
                if path.name.endswith("-worktrees"):
                    for worktree in self.children(path):
                        if worktree.is_dir():
                            self.worktree(worktree)
                elif (path / ".git").exists():
                    result = self.git(path, "worktree", "list", "--porcelain", "-z")
                    if result["status"] == 0:
                        count = sum(
                            field.startswith("prunable ")
                            for field in result["stdout"].split("\0")
                        )
                        if count:
                            self.finding(
                                "repos",
                                "worktree_prunable",
                                f"{count} prunable worktree(s)",
                                path,
                                "NUL-delimited git worktree list",
                                recommendation=DELETE_RECOMMENDATION,
                                classification="safe-mechanical",
                                action=f"git -C {shlex.quote(str(path))} worktree prune",
                            )

    def processes(self):
        if self.platform == "linux":
            for scope in ([], ["--user"]):
                result = self.run(
                    ["systemctl", *scope, "--failed", "--no-legend", "--no-pager"]
                )
                if result["status"] == 0:
                    if result["stdout"].strip():
                        self.finding(
                            "processes",
                            "systemd_failed_units",
                            "Failed systemd units",
                            evidence=result["stdout"],
                        )
                    else:
                        self.clean.append(
                            f"[processes] systemctl {' '.join(scope)} --failed: no failed units"
                        )
            self.run(["systemctl", "list-timers", "--all", "--no-pager"])
            listeners = self.run(["ss", "-tlnp"])
            result = self.run(["ps", "-eo", "pid=,ppid=,tty=,comm="])
            if result["status"] == 0:
                orphans = [
                    line
                    for line in result["stdout"].splitlines()
                    if re.match(
                        r"\s*\d+\s+1\s+\?\s+(node|python|pytest|pwsh|bash)\s*$", line
                    )
                ]
                if orphans:
                    self.finding(
                        "processes",
                        "orphan_processes",
                        "Possible orphaned background processes",
                        evidence="\n".join(orphans),
                    )
        else:
            result = self.run(["launchctl", "list"])
            if result["status"] == 0:
                failed = [
                    line
                    for line in result["stdout"].splitlines()
                    if re.match(r"\S+\s+-?[1-9]\d*\s+", line)
                ]
                if failed:
                    self.finding(
                        "processes",
                        "launchctl_failed_jobs",
                        "launchctl jobs exited nonzero",
                        evidence="\n".join(failed),
                    )
                else:
                    self.clean.append("[processes] No nonzero launchctl job exits")
            listeners = self.run(["lsof", "-iTCP", "-sTCP:LISTEN", "-n", "-P"])
        if listeners["status"] == 0:
            wildcard = [
                line
                for line in listeners["stdout"].splitlines()
                if re.search(r"(?:\*|0\.0\.0\.0|\[::\]):\d+", line)
            ]
            if wildcard:
                self.finding(
                    "processes",
                    "wildcard_tcp_listeners",
                    "TCP listeners bind all interfaces",
                    evidence="\n".join(wildcard),
                )

    def env(self):
        entries = os.environ.get("PATH", "").split(":")
        counts = dict(
            dead_path_entries=sum(bool(p) and not Path(p).is_dir() for p in entries),
            dupe_path_entries=len(entries) - len(set(entries)),
            empty_path_entries=entries.count(""),
            relative_path_entries=sum(
                bool(p) and not Path(p).is_absolute() for p in entries
            ),
        )
        if any(counts.values()):
            self.finding(
                "env",
                "path_hygiene",
                "PATH contains unsafe or redundant entries",
                self.home / ".profile",
                json.dumps(counts),
            )
        else:
            self.clean.append(
                "[env] All PATH entries are absolute, present, and unique"
            )
        result = self.run(
            ["git", "config", "--global", "--null", "--get-all", "safe.directory"],
            accepted=(0, 1),
        )
        no_match = (
            result["status"] == 1 and not result["stdout"] and not result["stderr"]
        )
        if result["status"] == 1 and not no_match:
            self.blocked.append(
                f"git config returned status 1 with diagnostics: {result['stderr']}"
            )
        if result["status"] == 0 or no_match:
            values = result["stdout"].split("\0")[:-1] if result["status"] == 0 else []
            invalid = [
                value
                for value in values
                if value != "*"
                and (
                    not os.path.isabs(value)
                    or "\n" in value
                    or "fatal:" in value
                    or "--global" in value
                )
            ]
            if len(values) > 50 or invalid:
                self.finding(
                    "env",
                    "gitconfig_safe_directory_bloat",
                    "Global safe.directory entries need review",
                    self.home / ".gitconfig",
                    f"count={len(values)}, invalid={invalid!r}",
                )
            else:
                self.clean.append(
                    f"[env] Global gitconfig safe.directory count is clean ({len(values)})"
                )
            counts["safe_directory_count"] = len(values)
        self.records.append(counts)

    def write(self):
        def display(value):
            # Keep control characters visible to the approving reader; only the
            # JSON manifest carries the original filesystem identity.
            return json.dumps(str(value), ensure_ascii=True)[1:-1] or "(none)"

        (self.output / "findings.json").write_text(
            json.dumps(self.findings, indent=2) + "\n"
        )
        lines = [
            "# Machine Maintenance Audit Report",
            "",
            "## Summary",
            "",
            f"- **OS:** {self.platform}",
            f"- **Total findings:** {len(self.findings)}",
            "",
            "## Findings",
            "",
        ]
        section = None
        if not self.findings:
            lines += ["No findings surfaced across the selected sections.", ""]
        for index, item in enumerate(self.findings, 1):
            if item["section"] != section:
                section = item["section"]
                lines += [f"### Section: {section}", ""]
            lines += [f"#### F{index}: {display(item['what'])}", ""]
            for label, key in (
                ("What", "what"),
                ("Classification", "classification"),
                ("Path", "path"),
                ("Evidence", "evidence"),
                ("Recommendation", "recommendation"),
                ("Confidence", "confidence"),
                ("Precondition", "precondition"),
                ("Action on approval", "action"),
            ):
                lines.append(f"- **{label}:** {display(item[key])}")
            lines.append(
                f"- **Impact:** {item['reclaim_bytes']} candidate bytes (upper bound)"
            )
            lines.append("")
        lines += [
            "## Checked and clean",
            "",
            *["- " + display(value) for value in (self.clean or ["None recorded."])],
            "",
            "## Blocked or skipped",
            "",
            *["- " + display(value) for value in (self.blocked or ["None."])],
            "",
        ]
        (self.output / "report.md").write_text(
            "\n".join(lines), errors="backslashreplace"
        )
        print(
            f"Audit complete. Findings: {len(self.findings)}. Report: {self.output / 'report.md'}"
        )


def main():
    audit = Audit()
    sections = [part.strip().lower() for part in os.environ["MM_SECTIONS"].split(",")]
    if "all" in sections:
        sections = ["disk", "repos", "processes", "env", "harness", "os"]
    for section in sections:
        if section not in ("disk", "repos", "processes", "env", "harness", "os"):
            raise ValueError(f"Unknown section: {section}")
        audit.records = []
        getattr(audit, section)()
        (audit.raw / (section + ".json")).write_text(
            json.dumps(audit.records, indent=2) + "\n"
        )
    audit.write()


if __name__ == "__main__":
    main()
