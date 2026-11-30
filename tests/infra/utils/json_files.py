"""Reading and writing JSON files."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

from pydantic import TypeAdapter, ValidationError


class JsonFileError(Exception):
    """The message names the file."""


def read_json[T](path: Path, as_type: type[T]) -> T:
    """The file's content, validated as ``as_type`` (a pydantic model, dataclass or plain
    type)."""
    try:
        content = path.read_bytes()
    except OSError as exc:
        raise JsonFileError(f"cannot read {path}: {type(exc).__name__}") from None
    try:
        return TypeAdapter(as_type).validate_json(content)
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(map(str, error['loc'])) or '<file>'}: {error['msg']}"
            for error in exc.errors(include_input=False, include_url=False)
        )
        raise JsonFileError(f"invalid JSON in {path}: {problems}") from None


def write_json(path: Path, data: object) -> None:
    """Write atomically: a reader sees the old file or the new one, never a part of either.

    The temporary file has a unique name in the target's directory, so writers in parallel
    processes cannot share it, and ``os.replace`` stays on one filesystem. This does not merge:
    with several writers of one path, the last one wins.
    """
    content = json.dumps(data, indent=2) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            stream.write(content)
        os.chmod(temporary, 0o644)  # mkstemp creates 0600; CI artifacts are read by others
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)
