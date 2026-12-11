"""Bounded regular-file reads and same-directory atomic JSON replacement."""

import json
import os
import stat
from pathlib import Path
from tempfile import NamedTemporaryFile

MAX_JSON_BYTES = 8 * 1024 * 1024


def open_regular(path: Path, flags: int, *, mode: int = 0o600) -> int:
    fd = os.open(path, flags | os.O_NOFOLLOW | os.O_NONBLOCK, mode)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError("Expected a regular file")
    except BaseException:
        os.close(fd)
        raise
    return fd


def read_json(path: Path) -> object:
    with os.fdopen(open_regular(path, os.O_RDONLY), "rb") as stream:
        raw = stream.read(MAX_JSON_BYTES + 1)
    if len(raw) > MAX_JSON_BYTES:
        raise ValueError("JSON file exceeds size limit")
    def unique(entries):
        result = dict(entries)
        if len(result) != len(entries):
            raise ValueError("Duplicate JSON object field")
        return result

    def reject_constant(_):
        raise ValueError("Nonfinite JSON number")

    return json.loads(raw, object_pairs_hook=unique, parse_constant=reject_constant)


def prepare_output(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise OSError("Output destination must be a regular file")
    with NamedTemporaryFile(dir=path.parent, prefix=".nav-probe-"):
        pass


def atomic_json(path: Path, value: object) -> None:
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise OSError("JSON destination must be a regular file")
    payload = json.dumps(value, allow_nan=False, ensure_ascii=True, indent=2) + "\n"
    temporary = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                prefix=".nav-json-", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        temporary = None
        fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            # Some filesystems provide atomic rename without directory fsync.
            try:
                os.fsync(fd)
            except OSError as exc:
                from errno import EINVAL, ENOTSUP

                if exc.errno not in (EINVAL, ENOTSUP):
                    raise
        finally:
            os.close(fd)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
