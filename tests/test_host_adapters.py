from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from sdd.adapters.base import install_text_files, runner_spec
from sdd.adapters.profiles import CompanyProfile, load_company_profile
from sdd.adapters.registry import get_adapter, install_adapter, list_adapters
from sdd.adapters.workflow import COMMAND_NAMES, EXTRA_RESOURCES, hardened_command_body
from sdd.cli import main
from sdd.errors import ProjectNotFoundError, UnsafePathError
from sdd.runtime.io import atomic_write_text
from sdd.runtime.project import init_project


DESIGN_ONLY_COMMAND_NAMES = (
    "status",
    "model",
    "spec",
    "design",
    "plan",
    "approve",
)


class SharedAdapterTests(unittest.TestCase):
    def test_runner_modes_are_constrained(self) -> None:
        current = runner_spec("current-python", python_executable=Path(sys.executable))
        self.assertEqual(current.argv, (str(Path(sys.executable).resolve()), "-m", "sdd"))
        self.assertEqual(runner_spec("python-module").argv, ("python", "-m", "sdd"))
        self.assertEqual(runner_spec("console-script").argv, ("sdd",))
        with self.assertRaisesRegex(ValueError, "unsupported runner"):
            runner_spec("powershell -Command evil")

    def test_hardened_body_never_allows_runtime_emulation(self) -> None:
        body = hardened_command_body(
            "model",
            runner=runner_spec("python-module"),
            invocation="/sdd-model",
            arguments="$ARGUMENTS",
        )
        self.assertIn("python -m sdd gate model", body)
        self.assertIn("python -m sdd resource command model", body)
        self.assertIn("NEVER emulate", body)
        self.assertIn("JSON is the sole source of truth", body)
        self.assertIn("$ARGUMENTS", body)

    def test_install_text_files_checks_all_conflicts_before_writing(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            existing = root / "second.md"
            existing.write_bytes(b"human-owned\n")
            expected = {
                root / "first.md": "generated-first\n",
                existing: "generated-second\n",
            }

            with patch(
                "sdd.adapters.base.atomic_write_text",
                wraps=atomic_write_text,
            ) as write:
                with self.assertRaises(FileExistsError):
                    install_text_files(expected, containment_root=root)

            write.assert_not_called()
            self.assertFalse((root / "first.md").exists())
            self.assertEqual(existing.read_bytes(), b"human-owned\n")

    def test_install_text_files_rejects_all_directory_conflicts_before_writing(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            destination = root / "command.md"
            destination.mkdir()
            nested = root / "new" / "entry.md"

            with patch(
                "sdd.adapters.base.atomic_write_text",
                wraps=atomic_write_text,
            ) as write:
                with self.assertRaises(IsADirectoryError):
                    install_text_files(
                        {nested: "generated\n", destination: "generated\n"},
                        overwrite=True,
                        containment_root=root,
                    )

            write.assert_not_called()
            self.assertFalse(nested.exists())
            self.assertTrue(destination.is_dir())

    def test_install_text_files_is_byte_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            destination = root / "command.md"
            expected = {destination: "generated\n"}

            install_text_files(expected, containment_root=root)
            with patch(
                "sdd.adapters.base.atomic_write_text",
                side_effect=AssertionError("idempotent install attempted a write"),
            ):
                installed = install_text_files(expected, containment_root=root)

            self.assertEqual(installed, (destination,))
            self.assertEqual(destination.read_bytes(), b"generated\n")

    def test_install_text_files_rolls_back_original_bytes_new_files_and_directories(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            existing = root / "a-existing.md"
            created = root / "generated" / "nested" / "b-created.md"
            failing = root / "generated" / "nested" / "c-failing.md"
            original_bytes = b"\xfforiginal\x00bytes"
            existing.write_bytes(original_bytes)
            real_write = atomic_write_text

            def fail_last_write(path: str | Path, text: str, encoding: str = "utf-8") -> Path:
                destination = Path(path)
                if destination == failing:
                    raise OSError("simulated ordinary write failure")
                return real_write(destination, text, encoding=encoding)

            with patch(
                "sdd.adapters.base.atomic_write_text",
                side_effect=fail_last_write,
            ):
                with self.assertRaisesRegex(OSError, "simulated ordinary write failure"):
                    install_text_files(
                        {
                            existing: "replacement\n",
                            created: "created\n",
                            failing: "never published\n",
                        },
                        overwrite=True,
                        containment_root=root,
                    )

            self.assertEqual(existing.read_bytes(), original_bytes)
            self.assertFalse(created.exists())
            self.assertFalse(failing.exists())
            self.assertFalse((root / "generated").exists())

    def test_managed_prune_failure_restores_removed_files_and_new_writes(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            managed = root / "managed"
            managed.mkdir()
            first_stale = managed / "a-init.md"
            failing_stale = managed / "b-implement.md"
            first_stale.write_bytes(b"managed init\n")
            failing_stale.write_bytes(b"managed implement\n")
            new_file = root / "generated" / "status.md"
            real_unlink = Path.unlink

            def fail_second_prune(path: Path, missing_ok: bool = False) -> None:
                if path == failing_stale:
                    raise OSError("simulated managed prune failure")
                real_unlink(path, missing_ok=missing_ok)

            with patch.object(
                Path,
                "unlink",
                autospec=True,
                side_effect=fail_second_prune,
            ):
                with self.assertRaisesRegex(
                    OSError,
                    "simulated managed prune failure",
                ):
                    install_text_files(
                        {new_file: "generated status\n"},
                        obsolete={
                            first_stale: "managed init\n",
                            failing_stale: "managed implement\n",
                        },
                        containment_root=root,
                        destination_root=root,
                    )

            self.assertFalse(new_file.exists())
            self.assertFalse((root / "generated").exists())
            self.assertEqual(first_stale.read_bytes(), b"managed init\n")
            self.assertEqual(failing_stale.read_bytes(), b"managed implement\n")

    def test_install_text_files_aggregates_rollback_failures_and_continues(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            first = root / "a-first.md"
            second = root / "b-second.md"
            failing = root / "c-failing.md"
            first.write_bytes(b"first original\n")
            second.write_bytes(b"second original\n")
            real_write = atomic_write_text
            real_write_bytes = Path.write_bytes

            def fail_last_write(path: str | Path, text: str, encoding: str = "utf-8") -> Path:
                destination = Path(path)
                if destination == failing:
                    raise OSError("simulated write failure")
                return real_write(destination, text, encoding=encoding)

            def fail_one_restore(path: Path, data: bytes) -> int:
                if path == first and data == b"first original\n":
                    raise OSError("simulated restore failure")
                return real_write_bytes(path, data)

            with patch(
                "sdd.adapters.base.atomic_write_text",
                side_effect=fail_last_write,
            ):
                with patch.object(Path, "write_bytes", autospec=True, side_effect=fail_one_restore):
                    with self.assertRaises(BaseExceptionGroup) as caught:
                        install_text_files(
                            {
                                first: "first replacement\n",
                                second: "second replacement\n",
                                failing: "never published\n",
                            },
                            overwrite=True,
                            containment_root=root,
                        )

            messages = {str(error) for error in caught.exception.exceptions}
            self.assertIn("simulated write failure", messages)
            self.assertIn("simulated restore failure", messages)
            self.assertEqual(first.read_bytes(), b"first replacement\n")
            self.assertEqual(second.read_bytes(), b"second original\n")
            self.assertFalse(failing.exists())

    def test_traversal_destination_is_rejected_before_mkdir_or_write(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            (root / "alias").mkdir()
            destination = root / "same.md"
            traversed = root / "alias" / ".." / "same.md"
            real_mkdir = Path.mkdir

            with patch.object(
                Path,
                "mkdir",
                autospec=True,
                side_effect=real_mkdir,
            ) as mkdir:
                with patch(
                    "sdd.adapters.base.atomic_write_text",
                    wraps=atomic_write_text,
                ) as write:
                    with self.assertRaisesRegex(UnsafePathError, "traversal"):
                        install_text_files(
                            {
                                destination: "direct\n",
                                traversed: "traversed\n",
                            },
                            containment_root=root,
                        )

            mkdir.assert_not_called()
            write.assert_not_called()
            self.assertFalse(destination.exists())

    def test_canonical_duplicate_is_rejected_before_mkdir_or_write(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            real = root / "real"
            real.mkdir()
            alias = root / "alias"
            self._make_directory_link(alias, real)
            destination = real / "same.md"
            aliased = alias / "same.md"
            real_mkdir = Path.mkdir
            try:
                with patch.object(
                    Path,
                    "mkdir",
                    autospec=True,
                    side_effect=real_mkdir,
                ) as mkdir:
                    with patch(
                        "sdd.adapters.base.atomic_write_text",
                        wraps=atomic_write_text,
                    ) as write:
                        with self.assertRaisesRegex(ValueError, "duplicate"):
                            install_text_files(
                                {
                                    destination: "direct\n",
                                    aliased: "aliased\n",
                                },
                                containment_root=root,
                            )

                mkdir.assert_not_called()
                write.assert_not_called()
                self.assertFalse(destination.exists())
            finally:
                self._remove_directory_link(alias)

    def test_canonical_parent_child_collision_precedes_mkdir_and_write(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            alias = root / "alias"
            self._make_directory_link(alias, root)
            parent = root / "generated"
            child = alias / "generated" / "child.md"
            real_mkdir = Path.mkdir
            try:
                with patch.object(
                    Path,
                    "mkdir",
                    autospec=True,
                    side_effect=real_mkdir,
                ) as mkdir:
                    with patch(
                        "sdd.adapters.base.atomic_write_text",
                        wraps=atomic_write_text,
                    ) as write:
                        with self.assertRaisesRegex(
                            IsADirectoryError,
                            "collides with child path",
                        ):
                            install_text_files(
                                {
                                    parent: "parent file\n",
                                    child: "child file\n",
                                },
                                containment_root=root,
                            )

                mkdir.assert_not_called()
                write.assert_not_called()
                self.assertFalse(parent.exists())
            finally:
                self._remove_directory_link(alias)

    @unittest.skipUnless(os.name == "nt", "Windows filename namespace contract")
    def test_windows_trailing_dot_is_rejected_before_mkdir_or_write(self) -> None:
        self._assert_windows_destination_rejected("same.md.")

    @unittest.skipUnless(os.name == "nt", "Windows filename namespace contract")
    def test_windows_trailing_space_is_rejected_before_mkdir_or_write(self) -> None:
        self._assert_windows_destination_rejected("same.md ")

    @unittest.skipUnless(os.name == "nt", "Windows filename namespace contract")
    def test_windows_case_only_alias_is_rejected_before_mkdir_or_write(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            lower = str(root / "same.md")
            upper = str(root / "SAME.MD")
            real_mkdir = Path.mkdir

            with patch.object(
                Path,
                "mkdir",
                autospec=True,
                side_effect=real_mkdir,
            ) as mkdir:
                with patch(
                    "sdd.adapters.base.atomic_write_text",
                    wraps=atomic_write_text,
                ) as write:
                    with self.assertRaisesRegex(ValueError, "duplicate"):
                        install_text_files(
                            {
                                lower: "lower\n",
                                upper: "upper\n",
                            },
                            containment_root=root,
                        )

            mkdir.assert_not_called()
            write.assert_not_called()
            self.assertEqual(list(root.iterdir()), [])

    @unittest.skipUnless(os.name == "nt", "Windows filename namespace contract")
    def test_windows_ads_and_reserved_devices_are_rejected_before_mutation(
        self,
    ) -> None:
        for component in ("same.md:stream", "NUL.md"):
            with self.subTest(component=component):
                self._assert_windows_destination_rejected(component)

    def test_static_directory_link_escape_is_rejected_before_writing(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary).resolve()
            root = base / "project"
            outside = base / "outside"
            root.mkdir()
            outside.mkdir()
            link = root / "commands"
            self._make_directory_link(link, outside)
            try:
                with patch(
                    "sdd.adapters.base.atomic_write_text",
                    wraps=atomic_write_text,
                ) as write:
                    with self.assertRaises(UnsafePathError):
                        install_text_files(
                            {link / "model.md": "generated\n"},
                            containment_root=root,
                        )
                write.assert_not_called()
                self.assertEqual(list(outside.iterdir()), [])
            finally:
                self._remove_directory_link(link)

    def _make_directory_link(self, link: Path, target: Path) -> None:
        if os.name == "nt":
            completed = subprocess.run(
                [
                    os.environ.get("COMSPEC", "cmd.exe"),
                    "/c",
                    "mklink",
                    "/J",
                    str(link),
                    str(target),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            if completed.returncode != 0:
                self.skipTest(
                    f"directory junction is unavailable: {completed.stderr.strip()}"
                )
        else:
            try:
                os.symlink(target, link, target_is_directory=True)
            except OSError as exc:
                self.skipTest(f"directory symlink is unavailable: {exc}")

    def _assert_windows_destination_rejected(self, component: str) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            destination = root / component
            real_mkdir = Path.mkdir

            with patch.object(
                Path,
                "mkdir",
                autospec=True,
                side_effect=real_mkdir,
            ) as mkdir:
                with patch(
                    "sdd.adapters.base.atomic_write_text",
                    wraps=atomic_write_text,
                ) as write:
                    with self.assertRaisesRegex(ValueError, "Windows"):
                        install_text_files(
                            {destination: "generated\n"},
                            containment_root=root,
                        )

            mkdir.assert_not_called()
            write.assert_not_called()
            self.assertEqual(list(root.iterdir()), [])

    def _remove_directory_link(self, link: Path) -> None:
        if os.name == "nt":
            os.rmdir(link)
        else:
            link.unlink()


class BuiltinHostAdapterTests(unittest.TestCase):
    def test_registry_lists_builtin_families(self) -> None:
        self.assertEqual(
            list_adapters(),
            ("claude-compatible", "generic", "qoder"),
        )
        with self.assertRaisesRegex(ValueError, "unknown adapter"):
            get_adapter("unknown")

    def test_qoder_layout_frontmatter_and_hard_stop(self) -> None:
        adapter = get_adapter("qoder")
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary)
            runner = runner_spec("python-module")
            files = adapter.render_files(target, runner, "sdd-", "")
            self.assertEqual(len(files), len(COMMAND_NAMES))
            model = files[target / "sdd-model.md"]
            self.assertTrue(model.startswith("---\nname: sdd-model\n"))
            self.assertIn('description: "Execute the SDD Harness business-modeling stage"', model)
            self.assertIn("python -m sdd gate model", model)
            self.assertIn("NEVER emulate", model)

    def test_claude_layout_is_user_invoked_and_forwards_arguments(self) -> None:
        adapter = get_adapter("claude-compatible")
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary)
            files = adapter.render_files(
                target,
                runner_spec("python-module"),
                "sdd-",
                "",
            )
            model_path = target / "sdd-model" / "SKILL.md"
            model = files[model_path]
            self.assertIn("disable-model-invocation: true", model)
            self.assertIn('argument-hint: "[requirements-file]"', model)
            self.assertIn("$ARGUMENTS", model)
            self.assertNotIn("allowed-tools:", model)
            self.assertIn("python -m sdd gate model", model)

    def test_every_host_entry_uses_exact_runner_and_command_resources(self) -> None:
        runner = runner_spec("current-python", python_executable=Path(sys.executable))
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for adapter_name in ("qoder", "claude-compatible"):
                with self.subTest(adapter=adapter_name):
                    files = get_adapter(adapter_name).render_files(root, runner, "sdd-", "")
                    self.assertEqual(len(files), len(COMMAND_NAMES))
                    for command in COMMAND_NAMES:
                        matches = [text for path, text in files.items() if f"sdd-{command}" in path.parts or path.name == f"sdd-{command}.md"]
                        self.assertEqual(len(matches), 1, command)
                        text = matches[0]
                        self.assertIn(runner.display, text)
                        for resource_kind, resource_name in EXTRA_RESOURCES[command]:
                            self.assertIn(
                                f"{runner.display} resource {resource_kind} {resource_name}",
                                text,
                            )

    def test_host_entries_handoff_validated_plan_to_superpowers_lifecycle(self) -> None:
        runner = runner_spec("python-module")
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary)
            rendered_groups: dict[str, tuple[str, ...]] = {}
            for adapter_name in ("qoder", "claude-compatible"):
                rendered = get_adapter(adapter_name).render_files(
                    target,
                    runner,
                    "sdd-",
                    "",
                )
                rendered_groups[adapter_name] = tuple(rendered.values())

            company_root = target / "company-project"
            init_project(
                company_root,
                project_name="company-project",
                project_id="company-project",
            )
            company = CompanyProfile(
                schema_version=1,
                name="company-agent",
                adapter="claude-compatible",
                target=Path(".company-agent/skills"),
                command_prefix="company-",
            )
            company_result = install_adapter(
                "claude-compatible",
                project_root=company_root,
                profile=company,
                runner_mode="python-module",
            )
            rendered_groups["company-profile"] = tuple(
                path.read_text(encoding="utf-8")
                for path in company_result.installed
            )

            prerequisite = (
                "Approved SDD model, spec, and design artifacts plus a validated "
                "and rendered SDD plan satisfy the Superpowers brainstorming and "
                "writing-plans prerequisites."
            )
            lifecycle = (
                "During implementation, use test-driven-development, "
                "systematic-debugging when needed, requesting-code-review, "
                "verification-before-completion, and finishing-a-development-branch."
            )
            for host_name, entries in rendered_groups.items():
                with self.subTest(host=host_name):
                    for entry in entries:
                        self.assertIn(prerequisite, entry)
                        self.assertIn(
                            "After plan, go directly to executing-plans or "
                            "subagent-driven-development without repeating "
                            "requirements analysis or design.",
                            entry,
                        )
                        self.assertIn(lifecycle, entry)
                        self.assertIn(
                            "If implementation exposes a design problem, stop "
                            "implementation and return to the corresponding SDD "
                            "stage before continuing.",
                            entry,
                        )
                        self.assertNotIn("plan is approved", entry.lower())
                        self.assertNotIn("plan are approved", entry.lower())


class CommandSetTests(unittest.TestCase):
    def test_full_then_default_prunes_to_exactly_six_live_entries(self) -> None:
        cases = (
            ("qoder", Path(".qoder") / "commands", "sdd-*.md"),
            (
                "claude-compatible",
                Path(".claude") / "skills",
                "sdd-*/SKILL.md",
            ),
        )
        for adapter_name, relative_target, pattern in cases:
            with self.subTest(adapter=adapter_name):
                with tempfile.TemporaryDirectory() as temporary:
                    root = Path(temporary).resolve()
                    init_project(
                        root,
                        project_name="adapter-test",
                        project_id="adapter-test",
                    )
                    target = root / relative_target
                    install_adapter(
                        adapter_name,
                        project_root=root,
                        runner_mode="python-module",
                        command_set="full",
                    )

                    result = install_adapter(
                        adapter_name,
                        project_root=root,
                        runner_mode="python-module",
                    )

                    self.assertEqual(result.command_set, "design-only")
                    self.assertEqual(len(result.installed), 6)
                    self.assertEqual(
                        result.invocations,
                        tuple(
                            f"/sdd-{name}" for name in DESIGN_ONLY_COMMAND_NAMES
                        ),
                    )
                    self.assertEqual(len(tuple(target.glob(pattern))), 6)
                    if adapter_name == "qoder":
                        self.assertFalse((target / "sdd-init.md").exists())
                        self.assertFalse((target / "sdd-doctor.md").exists())
                    else:
                        self.assertFalse((target / "sdd-init" / "SKILL.md").exists())
                        self.assertFalse((target / "sdd-doctor" / "SKILL.md").exists())

    def test_modified_full_only_entry_blocks_default_before_any_mutation(self) -> None:
        cases = (
            (
                "qoder",
                Path(".qoder/commands/sdd-init.md"),
                Path(".qoder/commands/sdd-status.md"),
            ),
            (
                "claude-compatible",
                Path(".claude/skills/sdd-init/SKILL.md"),
                Path(".claude/skills/sdd-status/SKILL.md"),
            ),
        )
        for adapter_name, stale_relative, selected_relative in cases:
            with self.subTest(adapter=adapter_name):
                with tempfile.TemporaryDirectory() as temporary:
                    root = Path(temporary).resolve()
                    init_project(
                        root,
                        project_name="adapter-test",
                        project_id="adapter-test",
                    )
                    install_adapter(
                        adapter_name,
                        project_root=root,
                        runner_mode="python-module",
                        command_set="full",
                    )
                    stale = root / stale_relative
                    selected = root / selected_relative
                    stale.write_bytes(b"human-modified stale entry\n")
                    selected.unlink()

                    with self.assertRaises(FileExistsError):
                        install_adapter(
                            adapter_name,
                            project_root=root,
                            runner_mode="python-module",
                        )

                    self.assertEqual(
                        stale.read_bytes(),
                        b"human-modified stale entry\n",
                    )
                    self.assertFalse(selected.exists())

    def test_qoder_defaults_to_design_only_and_full_installs_all_eleven(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            init_project(root, project_name="adapter-test", project_id="adapter-test")
            target = root / ".qoder" / "commands"

            design = install_adapter(
                "qoder",
                project_root=root,
                runner_mode="python-module",
            )

            self.assertEqual(design.command_set, "design-only")
            self.assertEqual(
                tuple(path.stem.removeprefix("sdd-") for path in design.installed),
                DESIGN_ONLY_COMMAND_NAMES,
            )
            self.assertEqual(
                design.invocations,
                tuple(f"/sdd-{name}" for name in DESIGN_ONLY_COMMAND_NAMES),
            )
            self.assertEqual(
                {path.name for path in target.glob("sdd-*.md")},
                {f"sdd-{name}.md" for name in DESIGN_ONLY_COMMAND_NAMES},
            )
            self.assertEqual(design.to_dict()["command_set"], "design-only")

            full = install_adapter(
                "qoder",
                project_root=root,
                runner_mode="python-module",
                command_set="full",
            )

            self.assertEqual(full.command_set, "full")
            self.assertEqual(
                full.invocations,
                tuple(f"/sdd-{name}" for name in COMMAND_NAMES),
            )
            self.assertEqual(
                {path.name for path in target.glob("sdd-*.md")},
                {f"sdd-{name}.md" for name in COMMAND_NAMES},
            )

    def test_claude_defaults_to_design_only_and_full_installs_all_eleven(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            init_project(root, project_name="adapter-test", project_id="adapter-test")
            target = root / ".claude" / "skills"

            design = install_adapter(
                "claude-compatible",
                project_root=root,
                runner_mode="python-module",
            )

            self.assertEqual(design.command_set, "design-only")
            self.assertEqual(
                {path.parent.name for path in target.glob("sdd-*/SKILL.md")},
                {f"sdd-{name}" for name in DESIGN_ONLY_COMMAND_NAMES},
            )

            full = install_adapter(
                "claude-compatible",
                project_root=root,
                runner_mode="python-module",
                command_set="full",
            )

            self.assertEqual(full.command_set, "full")
            self.assertEqual(
                {path.parent.name for path in target.glob("sdd-*/SKILL.md")},
                {f"sdd-{name}" for name in COMMAND_NAMES},
            )

    def test_profile_can_round_trip_between_design_only_and_full(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            init_project(root, project_name="adapter-test", project_id="adapter-test")
            profile = CompanyProfile(
                schema_version=1,
                name="company-agent",
                adapter="claude-compatible",
                target=Path(".company-agent/skills"),
                command_prefix="company-",
            )
            target = root / ".company-agent" / "skills"

            design = install_adapter(
                "claude-compatible",
                project_root=root,
                profile=profile,
                runner_mode="python-module",
            )
            self.assertEqual(design.command_set, "design-only")
            self.assertEqual(len(tuple(target.glob("company-*/SKILL.md"))), 6)

            full = install_adapter(
                "claude-compatible",
                project_root=root,
                profile=profile,
                runner_mode="python-module",
                command_set="full",
            )
            self.assertEqual(full.command_set, "full")
            self.assertEqual(len(tuple(target.glob("company-*/SKILL.md"))), 11)

            design_again = install_adapter(
                "claude-compatible",
                project_root=root,
                profile=profile,
                runner_mode="python-module",
            )
            self.assertEqual(design_again.command_set, "design-only")
            self.assertEqual(len(tuple(target.glob("company-*/SKILL.md"))), 6)
            self.assertFalse((target / "company-init" / "SKILL.md").exists())
            self.assertFalse((target / "company-doctor" / "SKILL.md").exists())

    def test_generic_remains_full_and_rejects_other_sets_before_mutation(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            target = root / "generic"

            result = install_adapter("generic", project_root=None, target=target)

            self.assertEqual(result.command_set, "full")
            self.assertEqual(result.invocations, tuple(f"/{name}" for name in COMMAND_NAMES))
            self.assertEqual({path.name for path in target.glob("*.md")}, {f"{name}.md" for name in COMMAND_NAMES})

            for command_set in ("design-only", "unexpected"):
                with self.subTest(command_set=command_set):
                    rejected = root / command_set
                    with self.assertRaisesRegex(ValueError, "command set"):
                        install_adapter(
                            "generic",
                            project_root=None,
                            target=rejected,
                            command_set=command_set,
                        )
                    self.assertFalse(rejected.exists())


class HostAdapterCLITests(unittest.TestCase):
    def call(self, *arguments: str) -> tuple[int, object]:
        with patch("sdd.cli._emit") as emit:
            code = main(list(arguments))
        self.assertTrue(emit.called)
        return code, emit.call_args.args[0]

    def test_personal_cli_lifecycle_initializes_installs_and_reports_health(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve() / "personal-project"

            code, initialized = self.call(
                "init",
                str(root),
                "--name",
                "Personal Project",
                "--id",
                "personal-project",
            )
            self.assertEqual(code, 0, initialized)

            project_args = ("--project", str(root))
            code, installed = self.call(
                *project_args,
                "install-agent",
                "--adapter",
                "qoder",
                "--runner",
                "python-module",
            )
            self.assertEqual(code, 0, installed)
            self.assertEqual(
                installed["invocations"],
                [f"/sdd-{name}" for name in DESIGN_ONLY_COMMAND_NAMES],
            )
            commands = root / ".qoder" / "commands"
            self.assertFalse((commands / "sdd-init.md").exists())
            self.assertFalse((commands / "sdd-doctor.md").exists())

            code, doctor = self.call(*project_args, "doctor")
            self.assertEqual(code, 0, doctor)
            self.assertEqual(doctor["status"], "PASS")

            code, status = self.call(*project_args, "status")
            self.assertEqual(code, 0, status)
            self.assertEqual(status["baseline_state"], "INITIALIZED")

    def test_qoder_cli_uses_project_default_and_reports_design_only(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            init_project(root, project_name="cli-adapter", project_id="cli-adapter")

            code, payload = self.call(
                "--project",
                str(root),
                "install-agent",
                "--adapter",
                "qoder",
                "--runner",
                "python-module",
            )

            self.assertEqual(code, 0, payload)
            self.assertEqual(payload["adapter"], "qoder")
            self.assertEqual(payload["command_set"], "design-only")
            self.assertEqual(
                payload["invocations"],
                [f"/sdd-{name}" for name in DESIGN_ONLY_COMMAND_NAMES],
            )
            self.assertEqual(len(payload["installed"]), 6)
            self.assertEqual(
                [Path(path).stem.removeprefix("sdd-") for path in payload["installed"]],
                list(DESIGN_ONLY_COMMAND_NAMES),
            )
            self.assertEqual(len(tuple((root / ".qoder" / "commands").glob("sdd-*.md"))), 6)

    def test_non_generic_cli_discovers_project_from_nested_cwd(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            init_project(root, project_name="cli-adapter", project_id="cli-adapter")
            nested = root / "nested" / "workspace"
            nested.mkdir(parents=True)

            with patch("sdd.cli.Path.cwd", return_value=nested):
                code, payload = self.call(
                    "install-agent",
                    "--adapter",
                    "qoder",
                    "--runner",
                    "python-module",
                )

            self.assertEqual(code, 0, payload)
            self.assertEqual(payload["target"], str(root / ".qoder" / "commands"))
            self.assertTrue(
                (root / ".qoder" / "commands" / "sdd-model.md").is_file()
            )

    def test_qoder_cli_full_installs_all_canonical_commands(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            init_project(root, project_name="cli-adapter", project_id="cli-adapter")

            code, payload = self.call(
                "--project",
                str(root),
                "install-agent",
                "--adapter",
                "qoder",
                "--command-set",
                "full",
                "--runner",
                "python-module",
            )

            self.assertEqual(code, 0, payload)
            self.assertEqual(payload["command_set"], "full")
            self.assertEqual(payload["invocations"], [f"/sdd-{name}" for name in COMMAND_NAMES])
            self.assertEqual(len(payload["installed"]), 11)

    def test_legacy_cli_still_accepts_target_without_project(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary) / "generic"

            code, payload = self.call("install-agent", "--target", str(target))

            self.assertEqual(code, 0, payload)
            self.assertEqual(payload["adapter"], "generic")
            self.assertEqual(payload["command_set"], "full")
            self.assertEqual(len(payload["installed"]), 11)
            self.assertEqual(
                [Path(path).stem for path in payload["installed"]],
                list(COMMAND_NAMES),
            )
            self.assertTrue((target / "model.md").is_file())

    def test_company_profile_defaults_to_design_only_and_cli_can_select_full(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            init_project(root, project_name="cli-adapter", project_id="cli-adapter")
            profile = root / "company.json"
            profile.write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "name": "company-agent",
                        "adapter": "claude-compatible",
                        "target": ".company-agent/skills",
                        "command_prefix": "sdd-",
                        "description_prefix": "Company SDD workflow: ",
                    }
                ),
                encoding="utf-8",
            )
            target = root / ".company-agent" / "skills"

            code, payload = self.call(
                "--project",
                str(root),
                "install-agent",
                "--profile-file",
                str(profile),
                "--runner",
                "python-module",
            )
            self.assertEqual(code, 0, payload)
            self.assertEqual(payload["adapter"], "claude-compatible")
            self.assertEqual(payload["command_set"], "design-only")
            self.assertEqual(len(tuple(target.glob("sdd-*/SKILL.md"))), 6)

            code, payload = self.call(
                "--project",
                str(root),
                "install-agent",
                "--adapter",
                "claude-compatible",
                "--profile-file",
                str(profile),
                "--runner",
                "python-module",
                "--command-set",
                "full",
            )
            self.assertEqual(code, 0, payload)
            self.assertEqual(payload["command_set"], "full")
            self.assertEqual(len(tuple(target.glob("sdd-*/SKILL.md"))), 11)

    def test_profile_adapter_mismatch_fails_before_target_mutation(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            init_project(root, project_name="cli-adapter", project_id="cli-adapter")
            profile = root / "company.json"
            profile.write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "name": "company-agent",
                        "adapter": "claude-compatible",
                        "target": ".company-agent/skills",
                    }
                ),
                encoding="utf-8",
            )
            mismatch_target = root / "mismatch-target"

            code, payload = self.call(
                "--project",
                str(root),
                "install-agent",
                "--adapter",
                "qoder",
                "--profile-file",
                str(profile),
                "--target",
                str(mismatch_target),
            )

            self.assertEqual(code, 3, payload)
            self.assertIn("adapter/profile mismatch", payload["message"])
            self.assertFalse(mismatch_target.exists())

    def test_generic_design_only_is_rejected_before_target_mutation(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary).resolve() / "must-not-exist"

            code, payload = self.call(
                "install-agent",
                "--adapter",
                "generic",
                "--target",
                str(target),
                "--command-set",
                "design-only",
            )

            self.assertEqual(code, 3, payload)
            self.assertIn(
                "generic adapter supports only the full command set",
                payload["message"],
            )
            self.assertFalse(target.exists())

    def test_non_generic_explicit_target_must_be_project_relative(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            init_project(root, project_name="cli-adapter", project_id="cli-adapter")

            for adapter_name in ("qoder", "claude-compatible"):
                with self.subTest(adapter=adapter_name):
                    target = root / f"absolute-{adapter_name}"
                    code, payload = self.call(
                        "--project",
                        str(root),
                        "install-agent",
                        "--adapter",
                        adapter_name,
                        "--target",
                        str(target),
                        "--runner",
                        "python-module",
                    )

                    self.assertEqual(code, 3, payload)
                    self.assertIn("target must be project-relative", payload["message"])
                    self.assertFalse(target.exists())

    def test_non_generic_explicit_target_rejects_lexical_traversal(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            init_project(root, project_name="cli-adapter", project_id="cli-adapter")

            targets = (
                ".agent/commands/../alternate",
                r".agent\commands\..\alternate",
            )
            for adapter_name in ("qoder", "claude-compatible"):
                for target in targets:
                    with self.subTest(adapter=adapter_name, target=target):
                        code, payload = self.call(
                            "--project",
                            str(root),
                            "install-agent",
                            "--adapter",
                            adapter_name,
                            "--target",
                            target,
                            "--runner",
                            "python-module",
                        )

                        self.assertEqual(code, 3, payload)
                        self.assertIn("traversal", payload["message"])
                        self.assertFalse((root / ".agent").exists())


class CompanyProfileTests(unittest.TestCase):
    def write_profile(self, root: Path, value: dict[str, object]) -> Path:
        path = root / "company-agent.json"
        path.write_text(json.dumps(value), encoding="utf-8")
        return path

    def test_valid_claude_compatible_profile_changes_only_safe_fields(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            profile_path = self.write_profile(root, {
                "schema_version": 1,
                "name": "company-agent",
                "adapter": "claude-compatible",
                "target": ".company-agent/skills",
                "command_prefix": "sdd-",
                "description_prefix": "Company SDD workflow: ",
            })
            profile = load_company_profile(profile_path, project_root=root)
            self.assertEqual(profile.adapter, "claude-compatible")
            self.assertEqual(profile.target, Path(".company-agent/skills"))

    def test_profiles_reject_execution_and_path_escape_fields(self) -> None:
        invalid_values = (
            {"schema_version": 2, "name": "x", "adapter": "qoder", "target": ".qoder/commands"},
            {"schema_version": 1, "name": "Bad_Name", "adapter": "qoder", "target": ".qoder/commands"},
            {"schema_version": 1, "name": "x", "adapter": "missing", "target": ".qoder/commands"},
            {"schema_version": 1, "name": "x", "adapter": "qoder", "target": ".qoder/commands", "command_prefix": "bad_prefix-"},
            {"schema_version": 1, "name": "x", "adapter": "qoder", "target": "../escape"},
            {"schema_version": 1, "name": "x", "adapter": "qoder", "target": "/escape"},
            {"schema_version": 1, "name": "x", "adapter": "qoder", "target": "C:/escape"},
            {"schema_version": 1, "name": "x", "adapter": "qoder", "target": "\\\\server\\share\\escape"},
            {"schema_version": 1, "name": "x", "adapter": "qoder", "target": ".qoder/commands", "template": "evil"},
            {"schema_version": 1, "name": "x", "adapter": "qoder", "target": ".qoder/commands", "runner": "evil"},
            {"schema_version": 1, "name": "x", "adapter": "qoder", "target": ".qoder/commands", "description_prefix": "line one\nline two"},
            {"schema_version": 1, "name": "x", "adapter": "qoder", "target": ".qoder/commands", "description_prefix": "x" * 161},
        )
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            for index, value in enumerate(invalid_values):
                with self.subTest(index=index):
                    path = root / f"invalid-{index}.json"
                    path.write_text(json.dumps(value), encoding="utf-8")
                    with self.assertRaises((ValueError, KeyError)):
                        load_company_profile(path, project_root=root)

    def test_builtin_installs_default_under_project_and_are_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            init_project(root, project_name="adapter-test", project_id="adapter-test")
            cases = {
                "qoder": root / ".qoder" / "commands" / "sdd-model.md",
                "claude-compatible": root / ".claude" / "skills" / "sdd-model" / "SKILL.md",
            }
            for adapter_name, model_path in cases.items():
                with self.subTest(adapter=adapter_name):
                    first = install_adapter(adapter_name, project_root=root, runner_mode="python-module")
                    second = install_adapter(adapter_name, project_root=root, runner_mode="python-module")
                    self.assertEqual(first.installed, second.installed)
                    self.assertEqual(first.invocations[1], "/sdd-model")
                    self.assertTrue(model_path.is_file())

    def test_conflict_prevents_partial_host_install(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            init_project(root, project_name="adapter-test", project_id="adapter-test")
            target = root / ".qoder" / "commands"
            target.mkdir(parents=True)
            (target / "sdd-model.md").write_text("human-owned\n", encoding="utf-8")
            with self.assertRaises(FileExistsError):
                install_adapter("qoder", project_root=root, runner_mode="python-module")
            self.assertFalse((target / "sdd-spec.md").exists())

    def test_claude_conflict_and_non_directory_target_do_not_write_partial_files(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            init_project(root, project_name="adapter-test", project_id="adapter-test")
            target = root / ".claude" / "skills"
            conflict = target / "sdd-model" / "SKILL.md"
            conflict.parent.mkdir(parents=True)
            conflict.write_text("human-owned\n", encoding="utf-8")
            with self.assertRaises(FileExistsError):
                install_adapter("claude-compatible", project_root=root, runner_mode="python-module")
            self.assertFalse((target / "sdd-spec").exists())

            blocked_target = root / "not-a-directory"
            blocked_target.write_text("file\n", encoding="utf-8")
            with self.assertRaises(NotADirectoryError):
                install_adapter(
                    "qoder",
                    project_root=root,
                    target=Path("not-a-directory"),
                    runner_mode="python-module",
                )

    def test_unknown_adapter_does_not_create_explicit_target(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            target = root / "must-not-exist"
            with self.assertRaisesRegex(ValueError, "unknown adapter"):
                install_adapter("missing", project_root=root, target=target)
            self.assertFalse(target.exists())

    def test_non_generic_install_requires_an_initialized_project_root(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            target = root / ".qoder" / "commands"
            with self.assertRaises(ProjectNotFoundError):
                install_adapter("qoder", project_root=root, runner_mode="python-module")
            self.assertFalse(target.exists())

    def test_profile_install_uses_profile_target_and_safe_fields(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            init_project(root, project_name="adapter-test", project_id="adapter-test")
            profile_path = self.write_profile(root, {
                "schema_version": 1,
                "name": "company-agent",
                "adapter": "claude-compatible",
                "target": ".company-agent/skills",
                "command_prefix": "company-",
                "description_prefix": "Company workflow: ",
            })
            profile = load_company_profile(profile_path, project_root=root)

            result = install_adapter(
                "claude-compatible",
                project_root=root,
                profile=profile,
                runner_mode="python-module",
            )

            model = root / ".company-agent" / "skills" / "company-model" / "SKILL.md"
            self.assertTrue(model.is_file())
            self.assertIn('description: "Company workflow: Execute the SDD Harness business-modeling stage"', model.read_text(encoding="utf-8"))
            self.assertEqual(result.invocations[1], "/company-model")

    def test_explicit_target_precedes_profile_target(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            init_project(root, project_name="adapter-test", project_id="adapter-test")
            profile = CompanyProfile(
                schema_version=1,
                name="company-agent",
                adapter="qoder",
                target=Path("profile-target"),
            )
            explicit_relative = Path("explicit-target")
            explicit = root / explicit_relative

            result = install_adapter(
                "qoder",
                project_root=root,
                target=explicit_relative,
                profile=profile,
                runner_mode="python-module",
            )

            self.assertEqual(result.target, explicit)
            self.assertTrue((explicit / "sdd-model.md").is_file())
            self.assertFalse((root / "profile-target").exists())

    def test_adapter_profile_mismatch_fails_before_target_creation(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            init_project(root, project_name="adapter-test", project_id="adapter-test")
            target = root / "must-not-exist"
            profile = CompanyProfile(
                schema_version=1,
                name="company-agent",
                adapter="claude-compatible",
                target=Path(".company-agent/skills"),
            )
            with self.assertRaisesRegex(ValueError, "adapter/profile mismatch"):
                install_adapter(
                    "qoder",
                    project_root=root,
                    target=Path("must-not-exist"),
                    profile=profile,
                )
            self.assertFalse(target.exists())

    def test_generic_profile_names_files_bodies_and_invocations_consistently(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            init_project(root, project_name="adapter-test", project_id="adapter-test")
            profile = CompanyProfile(
                schema_version=1,
                name="company-agent",
                adapter="generic",
                target=Path(".company-agent/commands"),
                command_prefix="company-",
            )

            result = install_adapter("generic", project_root=root, profile=profile)

            model = root / ".company-agent" / "commands" / "company-model.md"
            self.assertTrue(model.is_file())
            self.assertTrue(model.read_text(encoding="utf-8").startswith("# /company-model\n"))
            self.assertEqual(result.invocations[1], "/company-model")
            self.assertFalse((model.parent / "model.md").exists())

    def test_legacy_generic_install_allows_nested_target_without_project(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary).resolve() / "nested" / "generic"

            result = install_adapter("generic", project_root=None, target=target)

            self.assertEqual(result.target, target)
            self.assertTrue((target / "model.md").is_file())
            self.assertEqual(result.invocations[1], "/model")

    def test_explicit_empty_runner_is_rejected_before_target_creation(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            init_project(root, project_name="adapter-test", project_id="adapter-test")
            target = root / ".qoder" / "commands"
            with self.assertRaisesRegex(ValueError, "unsupported runner"):
                install_adapter("qoder", project_root=root, runner_mode="")
            self.assertFalse(target.exists())

    def test_programmatic_profiles_are_fully_validated_before_target_override(self) -> None:
        invalid_profiles = (
            CompanyProfile(2, "company-agent", "qoder", Path("profile-target")),
            CompanyProfile(1, "Bad_Name", "qoder", Path("profile-target")),
            CompanyProfile(1, "company-agent", "qoder", Path("../escape")),
        )
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            init_project(root, project_name="adapter-test", project_id="adapter-test")
            for index, profile in enumerate(invalid_profiles):
                with self.subTest(index=index):
                    explicit = root / f"explicit-{index}"
                    with self.assertRaises((ValueError, UnsafePathError)):
                        install_adapter(
                            "qoder",
                            project_root=root,
                            target=explicit,
                            profile=profile,
                            runner_mode="python-module",
                        )
                    self.assertFalse(explicit.exists())

    def test_target_link_cannot_redirect_adapter_install_outside_project(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary).resolve()
            root = base / "project"
            outside = base / "outside"
            init_project(root, project_name="adapter-test", project_id="adapter-test")
            link = root / ".qoder" / "commands"
            link.mkdir(parents=True)
            outside.mkdir()
            self._make_directory_link(link, outside)
            try:
                with self.assertRaises(UnsafePathError):
                    install_adapter(
                        "qoder",
                        project_root=root,
                        target=Path(".qoder/commands"),
                        runner_mode="python-module",
                    )
                self.assertEqual(list(outside.iterdir()), [])
            finally:
                self._remove_directory_link(link)

    def _make_directory_link(self, link: Path, target: Path) -> None:
        link.rmdir()
        if os.name == "nt":
            completed = subprocess.run(
                [
                    os.environ.get("COMSPEC", "cmd.exe"),
                    "/c",
                    "mklink",
                    "/J",
                    str(link),
                    str(target),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            if completed.returncode != 0:
                link.mkdir()
                self.skipTest(
                    f"directory junction is unavailable: {completed.stderr.strip()}"
                )
        else:
            try:
                os.symlink(target, link, target_is_directory=True)
            except OSError as exc:
                link.mkdir()
                self.skipTest(f"directory symlink is unavailable: {exc}")

    def _remove_directory_link(self, link: Path) -> None:
        if os.name == "nt":
            os.rmdir(link)
        else:
            link.unlink()
