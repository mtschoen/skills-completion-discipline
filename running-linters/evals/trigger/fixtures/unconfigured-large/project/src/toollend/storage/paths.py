import os
from pathlib import Path

DEFAULT_NAME = "toollend.json"


def data_path(option: str | None) -> Path:
    return Path(option or os.environ.get("TOOLLEND_DATA") or DEFAULT_NAME)
