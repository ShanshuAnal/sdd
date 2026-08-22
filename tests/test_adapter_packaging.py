from __future__ import annotations

import ast
from pathlib import Path
import tarfile
import tempfile
import unittest
import zipfile

import _build_backend as build_backend


ROOT = Path(__file__).resolve().parents[1]
REQUIRED_ADAPTER_MODULES = {
    "sdd/adapters/__init__.py",
    "sdd/adapters/base.py",
    "sdd/adapters/workflow.py",
    "sdd/adapters/qoder.py",
    "sdd/adapters/claude_compatible.py",
    "sdd/adapters/profiles.py",
    "sdd/adapters/registry.py",
    "sdd/adapters/generic/__init__.py",
}


def _adapter_source_modules() -> set[str]:
    return {
        path.relative_to(ROOT).as_posix()
        for path in (ROOT / "sdd" / "adapters").rglob("*.py")
    }


def _repository_build_artifacts() -> dict[str, bytes | None]:
    paths = set(ROOT.glob("*.whl")) | set(ROOT.glob("*.tar.gz"))
    for egg_info in ROOT.glob("*.egg-info"):
        paths.add(egg_info)
        if egg_info.is_dir():
            paths.update(egg_info.rglob("*"))
    for directory_name in ("build", "dist"):
        directory = ROOT / directory_name
        if directory.exists():
            paths.add(directory)
            paths.update(directory.rglob("*"))
    return {
        path.relative_to(ROOT).as_posix(): (
            None if path.is_dir() else path.read_bytes()
        )
        for path in paths
    }


class AdapterPackagingTests(unittest.TestCase):
    def test_wheel_contains_every_host_adapter_module(self) -> None:
        repository_artifacts_before = _repository_build_artifacts()
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary)
            filename = build_backend.build_wheel(str(output))
            artifact = output / filename

            with zipfile.ZipFile(artifact) as archive:
                members = set(archive.namelist())

            source_modules = _adapter_source_modules()
            self.assertEqual(REQUIRED_ADAPTER_MODULES - source_modules, set())
            self.assertEqual(source_modules - members, set())
            self.assertFalse(artifact.resolve().is_relative_to(ROOT))
        self.assertEqual(_repository_build_artifacts(), repository_artifacts_before)

    def test_sdist_contains_every_host_adapter_module(self) -> None:
        repository_artifacts_before = _repository_build_artifacts()
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary)
            filename = build_backend.build_sdist(str(output))
            artifact = output / filename
            prefix = f"{build_backend.NORMALIZED_NAME}-{build_backend.VERSION}/"

            with tarfile.open(artifact, "r:gz") as archive:
                members = set(archive.getnames())

            source_modules = _adapter_source_modules()
            self.assertEqual(REQUIRED_ADAPTER_MODULES - source_modules, set())
            expected = {prefix + path for path in source_modules}
            self.assertEqual(expected - members, set())
            self.assertFalse(artifact.resolve().is_relative_to(ROOT))
        self.assertEqual(_repository_build_artifacts(), repository_artifacts_before)

    def test_all_python_sources_parse_with_python_3_11_grammar(self) -> None:
        sources = [ROOT / "_build_backend.py"]
        sources.extend(sorted((ROOT / "sdd").rglob("*.py")))
        sources.extend(sorted((ROOT / "tests").rglob("*.py")))

        for path in sources:
            with self.subTest(path=path.relative_to(ROOT).as_posix()):
                ast.parse(
                    path.read_text(encoding="utf-8"),
                    filename=str(path),
                    feature_version=(3, 11),
                )


if __name__ == "__main__":
    unittest.main()
