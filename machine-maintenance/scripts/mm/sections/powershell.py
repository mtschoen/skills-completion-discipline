"""Quoting for the PowerShell commands the Windows sections suggest."""

from __future__ import annotations

# PowerShell ends a single-quoted string at any of these, not only at the ASCII
# apostrophe. CodeGeneration.EscapeSingleQuotedStringContent doubles this set.
_SINGLE_QUOTES = "'\u2018\u2019\u201a\u201b"
_DOUBLED = str.maketrans({quote: quote * 2 for quote in _SINGLE_QUOTES})


def powershell_literal(value: str) -> str:
    """Return ``value`` as a single-quoted PowerShell string literal."""
    return "'" + value.translate(_DOUBLED) + "'"
