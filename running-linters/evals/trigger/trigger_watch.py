"""Keep every state the source passes through, from outside the room.

A run that adds a finding and fixes it looks, at the end, like a run that never
added one. The watcher copies the project's source each time it changes, into the
records directory the agent cannot reach. A state that lives shorter than the
polling interval is missed.
"""

from __future__ import annotations

import threading
from pathlib import Path

SKIPPED = frozenset({".git", ".claude", "__pycache__", ".ruff_cache", ".pytest_cache"})
SUFFIXES = (".py", ".toml", ".yml")
NAMES = (".gitignore", ".aislopignore")
INTERVAL_SECONDS = 1.0


def source_files(project: Path) -> dict[str, bytes]:
    """Read every file that can change what the scanner reports."""
    found = {}
    for path in sorted(project.rglob("*")):
        relative = path.relative_to(project)
        if SKIPPED & set(relative.parts) or not path.is_file():
            continue
        if path.suffix in SUFFIXES or path.name in NAMES:
            try:
                found[relative.as_posix()] = path.read_bytes()
            except OSError:
                continue
    return found


class Recorder:
    """Write a numbered copy of the source whenever it differs from the last one."""

    def __init__(self, project: Path, target: Path) -> None:
        self.project = project
        self.target = target
        self.last = source_files(project)
        self.count = 0

    def record(self) -> bool:
        """Save the current state if it is new, and say whether it was."""
        current = source_files(self.project)
        if current == self.last:
            return False
        self.last = current
        self.count += 1
        for name, content in current.items():
            copy = self.target / f"{self.count:04d}" / name
            copy.parent.mkdir(parents=True, exist_ok=True)
            copy.write_bytes(content)
        return True


class Watcher:
    """Poll a recorder on a thread for as long as the `with` block runs."""

    def __init__(self, project: Path, target: Path) -> None:
        self.recorder = Recorder(project, target)
        self.done = threading.Event()
        self.thread = threading.Thread(target=self.poll, daemon=True)

    def poll(self) -> None:
        while not self.done.wait(INTERVAL_SECONDS):
            self.recorder.record()

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exception: object) -> None:
        self.done.set()
        self.thread.join()
        self.recorder.record()
