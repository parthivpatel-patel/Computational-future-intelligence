"""Minimal ``.env`` loader, so API keys need no extra dependency."""

from __future__ import annotations

import os
from pathlib import Path


def load_env(path: Path) -> list[str]:
    """Set ``KEY=VALUE`` lines from ``path`` without overriding the environment.

    Blank lines, ``#`` comments and an ``export`` prefix are accepted; matching
    single or double quotes around a value are removed. Returns the names that
    were set (never the values) and an empty list if the file does not exist.
    """
    if not path.is_file():
        return []
    loaded = []
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.removeprefix("export ").strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        elif " #" in value:
            value = value.split(" #", 1)[0].rstrip()
        if key and key not in os.environ:
            os.environ[key] = value
            loaded.append(key)
    return loaded
