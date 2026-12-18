"""Manifest-driven cleanup: the runner, the guards and the per-kind handlers.

``runner.py`` owns the manifest loop, the classification gate, the log writer
and the exit statuses; ``guards.py`` owns the precondition dispatch and the
PR 140, 142 and 143 safety re-checks; ``handlers.py`` performs the one
approved action per kind. Cleanup acts only on manifest items and never
re-derives findings. Windows targets also receive reparse-ancestor checks.
"""
