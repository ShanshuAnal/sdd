"""Tiny, offline PEP 517/660 backend for this pure-Python project.

The Harness must install without network access.  Keeping this backend
stdlib-only avoids downloading a build frontend dependency into pip's isolated
environment.  It is intentionally project-specific, not a general packaging
library.
"""

from __future__ import annotations

import base64
import hashlib
import io
import os
import tarfile
import zipfile
from pathlib import Path


NAME = "sdd-harness"
NORMALIZED_NAME = "sdd_harness"
VERSION = "1.0.0"
DIST_INFO = f"{NORMALIZED_NAME}-{VERSION}.dist-info"
ROOT = Path(__file__).resolve().parent


def _metadata_files() -> dict[str, bytes]:
    metadata = "\n".join(
        [
            "Metadata-Version: 2.1",
            f"Name: {NAME}",
            f"Version: {VERSION}",
            "Summary: A deterministic Specification-Driven Development workflow harness for coding agents",
            "Requires-Python: >=3.11",
            "Description-Content-Type: text/markdown",
            "License: MIT",
            "",
            (ROOT / "README.md").read_text(encoding="utf-8"),
        ]
    ).encode("utf-8")
    wheel = "\n".join(
        [
            "Wheel-Version: 1.0",
            "Generator: sdd-harness-stdlib-backend",
            "Root-Is-Purelib: true",
            "Tag: py3-none-any",
            "",
        ]
    ).encode("utf-8")
    entry_points = b"[console_scripts]\nsdd = sdd.cli:main\n"
    return {
        f"{DIST_INFO}/METADATA": metadata,
        f"{DIST_INFO}/WHEEL": wheel,
        f"{DIST_INFO}/entry_points.txt": entry_points,
        f"{DIST_INFO}/top_level.txt": b"sdd\n",
    }


def _digest(data: bytes) -> str:
    encoded = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode("ascii")
    return f"sha256={encoded}"


def _write_wheel(wheel_path: Path, files: dict[str, bytes]) -> None:
    records = [f"{name},{_digest(data)},{len(data)}" for name, data in sorted(files.items())]
    record_name = f"{DIST_INFO}/RECORD"
    records.append(f"{record_name},,")
    files = {**files, record_name: ("\n".join(records) + "\n").encode("utf-8")}
    with zipfile.ZipFile(wheel_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in sorted(files.items()):
            info = zipfile.ZipInfo(name, date_time=(2020, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            archive.writestr(info, data)


def _package_files() -> dict[str, bytes]:
    result: dict[str, bytes] = {}
    for path in sorted((ROOT / "sdd").rglob("*")):
        if not path.is_file() or "__pycache__" in path.parts or path.suffix == ".pyc":
            continue
        result[path.relative_to(ROOT).as_posix()] = path.read_bytes()
    return result


def get_requires_for_build_wheel(config_settings=None) -> list[str]:
    return []


def get_requires_for_build_editable(config_settings=None) -> list[str]:
    return []


def get_requires_for_build_sdist(config_settings=None) -> list[str]:
    return []


def _prepare_metadata(metadata_directory: str) -> str:
    target = Path(metadata_directory) / DIST_INFO
    target.mkdir(parents=True, exist_ok=True)
    for name, data in _metadata_files().items():
        (target / Path(name).name).write_bytes(data)
    return DIST_INFO


def prepare_metadata_for_build_wheel(metadata_directory, config_settings=None) -> str:
    return _prepare_metadata(metadata_directory)


def prepare_metadata_for_build_editable(metadata_directory, config_settings=None) -> str:
    return _prepare_metadata(metadata_directory)


def build_wheel(wheel_directory, config_settings=None, metadata_directory=None) -> str:
    filename = f"{NORMALIZED_NAME}-{VERSION}-py3-none-any.whl"
    destination = Path(wheel_directory) / filename
    _write_wheel(destination, {**_package_files(), **_metadata_files()})
    return filename


def build_editable(wheel_directory, config_settings=None, metadata_directory=None) -> str:
    filename = f"{NORMALIZED_NAME}-{VERSION}-py3-none-any.whl"
    destination = Path(wheel_directory) / filename
    editable = {"_sdd_harness_editable.pth": (str(ROOT) + os.linesep).encode("utf-8")}
    _write_wheel(destination, {**editable, **_metadata_files()})
    return filename


def build_sdist(sdist_directory, config_settings=None) -> str:
    filename = f"{NORMALIZED_NAME}-{VERSION}.tar.gz"
    destination = Path(sdist_directory) / filename
    prefix = f"{NORMALIZED_NAME}-{VERSION}"
    included = [ROOT / "pyproject.toml", ROOT / "README.md", ROOT / "_build_backend.py"]
    included.extend(path for path in (ROOT / "sdd").rglob("*") if path.is_file() and "__pycache__" not in path.parts and path.suffix != ".pyc")
    with tarfile.open(destination, "w:gz") as archive:
        for path in sorted(included):
            data = path.read_bytes()
            info = tarfile.TarInfo(f"{prefix}/{path.relative_to(ROOT).as_posix()}")
            info.size = len(data)
            info.mode = 0o644
            info.mtime = 0
            archive.addfile(info, io.BytesIO(data))
    return filename
