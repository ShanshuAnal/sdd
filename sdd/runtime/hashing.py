"""SHA-256 helpers used for immutable approval baselines."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any, BinaryIO

from .io import canonical_json_bytes


DEFAULT_CHUNK_SIZE = 1024 * 1024


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    return sha256_bytes(text.encode("utf-8"))


def _hash_stream(stream: BinaryIO, chunk_size: int = DEFAULT_CHUNK_SIZE) -> str:
    digest = hashlib.sha256()
    while chunk := stream.read(chunk_size):
        digest.update(chunk)
    return digest.hexdigest()


def sha256_file(path: str | Path, *, chunk_size: int = DEFAULT_CHUNK_SIZE) -> str:
    with Path(path).open("rb") as stream:
        return _hash_stream(stream, chunk_size)


def sha256_json(value: Any) -> str:
    """Hash a JSON value independently of dictionary insertion order."""

    return sha256_bytes(canonical_json_bytes(value))


# Backwards-friendly names for simple integrations.
hash_file = sha256_file
hash_json = sha256_json

