"""Keep persistent application data separate from the baked /app image."""
import os
from pathlib import Path


def runtime_path(path: str) -> str:
    configured = os.environ.get("GUMINAI_DATA_DIR")
    if not configured:
        return path
    root = Path(configured)
    if not root.is_absolute() or not root.is_dir():
        raise ValueError("GUMINAI_DATA_DIR must be an existing absolute directory")
    root = root.resolve()
    rel = Path(path)
    if rel.is_absolute() or ".." in rel.parts or not rel.parts:
        raise ValueError("Runtime filename must be relative to GUMINAI_DATA_DIR")
    actual = (root / rel).resolve()
    if not actual.is_relative_to(root):
        raise ValueError("Runtime filename escapes GUMINAI_DATA_DIR")
    return str(actual)
