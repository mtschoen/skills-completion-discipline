"""Operating-system health probes for the Unix audit."""

import os
from pathlib import Path
import re
import shlex


class OperatingSystemAudit:
    def os(self):
        self.volume_capacity()
        self.clock_health()
        self.smart_health()

    def volume_capacity(self):
        result = self.run(["df", "-P"])
        if result["status"] == 0:
            parsed = False
            for line in result["stdout"].splitlines()[1:]:
                match = re.search(r"\s(\d+)%\s+(.+)$", line)
                if match:
                    parsed = True
                    if int(match[1]) >= 90:
                        self.finding(
                            "os",
                            "disk_fullness",
                            "Volume at least 90% full",
                            match[2],
                            line,
                        )
            if not parsed:
                self.blocked.append(
                    "df did not return recognizable volume capacity measurements"
                )

    def clock_health(self):
        if self.platform == "linux":
            result = self.run(
                ["timedatectl", "show", "--property=NTPSynchronized", "--value"]
            )
            if result["status"] == 0:
                value = result["stdout"].strip().lower()
                if value in ("no", "false"):
                    self.finding(
                        "os",
                        "clock_unsynchronized",
                        "System clock is not synchronized",
                        evidence=value,
                    )
                elif value not in ("yes", "true"):
                    self.blocked.append(
                        "Unrecognized timedatectl synchronization result"
                    )
            if Path("/var/run/reboot-required").exists():
                self.finding(
                    "os",
                    "os_pending_reboot",
                    "Pending reboot flag present",
                    "/var/run/reboot-required",
                )
        else:
            result = self.run(["systemsetup", "-getusingnetworktime"])
            if result["status"] == 0:
                if re.search(r"Network Time:\s*Off", result["stdout"], re.I):
                    self.finding(
                        "os",
                        "clock_unsynchronized",
                        "Network time is disabled",
                        evidence=result["stdout"],
                    )
                elif not re.search(r"Network Time:\s*On", result["stdout"], re.I):
                    self.blocked.append("Unrecognized systemsetup network time result")
            clock = self.run(["sntp", "-d", "time.apple.com"])
            if clock["status"] == 0:
                offset = re.search(
                    r"(?m)^\s*([+-]\d+(?:\.\d+)?)\s+\+/-", clock["stdout"]
                )
                if not offset:
                    self.blocked.append(
                        "sntp did not provide a recognizable clock offset"
                    )
                elif abs(float(offset[1])) > 1:
                    self.finding(
                        "os",
                        "clock_offset",
                        "System clock differs from network time by over one second",
                        evidence=clock["stdout"],
                    )
                else:
                    self.clean.append(
                        "[os] Measured network clock offset within one second"
                    )
            result = self.run(["diskutil", "info", "/"])
            if result["status"] == 0:
                match = re.search(r"SMART Status:\s*(.+)", result["stdout"], re.I)
                if match and match[1].strip().lower() not in (
                    "verified",
                    "not supported",
                ):
                    self.finding(
                        "os",
                        "disk_health",
                        "Disk SMART status requires attention",
                        "/",
                        match[1],
                    )
                if not match or match[1].strip().lower() == "not supported":
                    self.blocked.append(
                        "diskutil did not provide supported SMART health"
                    )

    def smart_health(self):
        if os.environ["MM_SKIP_ELEVATED"] == "1" or os.geteuid() != 0:
            self.blocked.append(
                "SMART health requires elevation: run sudo smartctl --scan and sudo smartctl -H <device>"
            )
            return
        scan = self.run(["smartctl", "--scan"])
        if scan["status"] != 0:
            return
        devices = []
        for line in scan["stdout"].splitlines():
            tokens = shlex.split(line.split("#", 1)[0])
            if tokens and tokens[0].startswith("/dev/"):
                devices.append(tokens)
        if not devices:
            self.blocked.append(
                "SMART scan returned no devices; health was not measured"
            )
        for device in devices:
            result = self.run(["smartctl", "-H", *device])
            if (
                result["status"] is not None
                and result["status"] >= 0
                and result["status"] & 8
            ) or re.search(
                r"(?:self-assessment test result|Health Status):\s*(?:FAILED|BAD)",
                result["stdout"],
                re.I,
            ):
                self.finding(
                    "os",
                    "smart_health_failed",
                    "SMART health check failed",
                    device[0],
                    result["stdout"],
                )
            elif result["status"] == 0:
                if re.search(r"PASSED|Health Status:\s*OK", result["stdout"], re.I):
                    self.clean.append(f"[os] SMART health passed for {device[0]}")
                else:
                    self.blocked.append(
                        f"SMART health unavailable or unrecognized for {device[0]}"
                    )
