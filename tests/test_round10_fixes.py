"""Round-10 tests (expert round 2): root resolution, long Windows paths,
file<->directory restore, per-path undo/restore, diff headers, CLI hygiene,
diet duplicate accuracy. Temp dirs only."""

from __future__ import annotations

import io
import os
import subprocess
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

try:
    from . import _isolate  # noqa: F401
except ImportError:
    import _isolate  # noqa: F401

from sessionsteward import cli as cli_mod
from sessionsteward import core as core_mod
from sessionsteward import diet as diet_mod

try:
    from .test_round5_fixes import Base, write
except ImportError:
    from test_round5_fixes import Base, write

BS = chr(92)
VERBATIM = BS * 2 + "?" + BS


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


class NoRootBase(Base):
    def cli_in(self, cwd, *args):
        """Run main() from cwd without --root."""
        old = os.getcwd()
        os.chdir(cwd)
        out, err = io.StringIO(), io.StringIO()
        try:
            with redirect_stdout(out), redirect_stderr(err):
                code = cli_mod.main(list(args))
        finally:
            os.chdir(old)
        return code, out.getvalue(), err.getvalue()


class TestRootResolution(NoRootBase):
    def test_git_toplevel_from_subdirectory_and_undo(self):
        subprocess.run(
            ["git", "init", "-q", self.proj], check=True, env=self.child_env()
        )
        deep = os.path.join(self.proj, "sub", "deep")
        os.makedirs(deep)
        self.assertEqual(self.cli_in(deep, "snap")[0], 0)
        files = core_mod._manifest_at("HEAD")["files"]
        claude = os.path.join(self.proj, "CLAUDE.md")
        self.assertTrue(
            any(
                os.path.samefile(p, claude) for p in files.values() if os.path.exists(p)
            )
        )
        write(claude, "clobbered\n")
        code, out, err = self.cli_in(os.path.join(self.proj, "sub"), "undo")
        self.assertEqual(code, 0, out + err)
        self.assertEqual(read(claude), "# Project\n\nBe helpful.\n")

    def test_claude_project_dir_wins_over_cwd(self):
        elsewhere = os.path.join(self._tmp, "elsewhere")
        os.makedirs(elsewhere)
        os.environ["CLAUDE_PROJECT_DIR"] = self.proj  # Base restores environ
        code, out, err = self.cli_in(elsewhere, "snap")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("CLAUDE.md", core_mod._manifest_at("HEAD")["files"])

    def test_empty_dir_warns_on_stderr(self):
        empty = os.path.join(self._tmp, "empty")
        os.makedirs(empty)
        code, out, err = self.cli_in(empty, "snap")
        self.assertIn("no CLAUDE.md, AGENTS.md or .claude", err)
        self.assertEqual(code, 0)

    def test_explicit_root_does_not_warn(self):
        empty = os.path.join(self._tmp, "empty2")
        os.makedirs(empty)
        self.assertNotIn("no CLAUDE.md", self.cli("snap", root=empty)[2])


class TestLongPaths(Base):
    def test_verbatim_prefix_is_stripped(self):
        self.assertEqual(
            core_mod._plain_path(VERBATIM + "C:" + BS + "a"), "C:" + BS + "a"
        )
        self.assertEqual(
            core_mod._plain_path(VERBATIM + "UNC" + BS + "h" + BS + "s"),
            BS * 2 + "h" + BS + "s",
        )
        self.assertEqual(core_mod._plain_path("C:" + BS + "a"), "C:" + BS + "a")
        self.assertIn(("core.longpaths", "true"), core_mod._GIT_CONFIG)

    @unittest.skipUnless(os.name == "nt", "Windows long paths")
    def test_long_watched_file_roundtrip(self):
        deep = os.path.join(self._tmp, "outside", *["d" * 40] * 7)
        target = os.path.join(deep, "note.md")
        try:
            os.makedirs(VERBATIM + deep)
            with open(VERBATIM + target, "w") as f:
                f.write("long\n")
        except OSError:
            self.skipTest("cannot create long paths here")
        self.assertGreater(len(target), 260)
        self.assertEqual(self.cli("watch", "--add", VERBATIM + target)[0], 0)
        self.assertNotIn("?", read(core_mod.CONFIG_PATH))
        code, out, err = self.cli("snap")
        self.assertEqual(code, 0, err)
        self.assertNotIn("Traceback", err)
        with open(VERBATIM + target, "w") as f:
            f.write("changed\n")
        self.assertEqual(self.cli("undo")[0], 0)
        self.assertEqual(read(VERBATIM + target), "long\n")

    def test_failing_entry_is_reported_others_snapshotted(self):
        write(os.path.join(self.proj, "NOTES.md"), "notes\n")
        self.cli("watch", "--add", "NOTES.md")
        real = core_mod._copy_content

        def flaky(src, dst, *a, **kw):
            if src.endswith("NOTES.md"):
                raise OSError(
                    123,
                    "The filename, directory name, or volume label syntax is incorrect",
                )
            return real(src, dst, *a, **kw)

        with mock.patch.object(core_mod, "_copy_content", flaky):
            code, out, err = self.cli("snap")
        self.assertEqual(code, 0, err)
        self.assertIn("not snapshotted", err)
        self.assertIn("NOTES.md", err)
        self.assertIn("LongPathsEnabled", err)
        files = core_mod._manifest_at("HEAD")["files"]
        self.assertIn("CLAUDE.md", files)
        self.assertNotIn("NOTES.md", files)


class TestTypeMismatch(Base):
    def test_dir_replaces_file_and_back(self):
        claude = os.path.join(self.proj, "CLAUDE.md")
        self.cli("init")
        os.remove(claude)
        write(os.path.join(claude, "inner.txt"), "inside\n")
        self.assertEqual(self.cli("snap", "-m", "dir")[0], 0)
        code, out, err = self.cli("undo")
        self.assertEqual(code, 0, out + err)
        self.assertTrue(os.path.isfile(claude))
        self.assertIn("moved", out)
        trash = [
            os.path.join(core_mod.TRASH_DIR, n) for n in os.listdir(core_mod.TRASH_DIR)
        ]
        self.assertTrue(
            any(
                os.path.isfile(os.path.join(t, "inner.txt"))
                for t in trash
                if os.path.isdir(t)
            )
        )
        # reverse: the snapshot holds the directory, the live path is a file
        dir_sha = [s for s in self.log() if s["message"] == "dir"][0]["sha"]
        code, out, err = self.cli("restore", dir_sha)
        self.assertEqual(code, 0, out + err)
        self.assertEqual(read(os.path.join(claude, "inner.txt")), "inside\n")


class TestPerPath(Base):
    def setUp(self):
        super().setUp()
        self.claude = os.path.join(self.proj, "CLAUDE.md")
        self.rule = os.path.join(self.proj, ".claude", "rules", "t.md")
        write(self.rule, "rule v1\n")
        self.cli("init")
        self.base = self.log()[0]["sha"]
        write(self.claude, "claude v2\n")
        write(self.rule, "rule v2\n")
        self.cli("snap", "-m", "v2")

    def test_undo_one_path(self):
        write(self.claude, "claude v3\n")
        write(self.rule, "rule v3\n")
        self.cli("snap", "-m", "v3")
        code, out, err = self.cli("undo", "CLAUDE.md")
        self.assertEqual(code, 0, out + err)
        self.assertEqual(read(self.claude), "claude v2\n")
        self.assertEqual(read(self.rule), "rule v3\n")
        self.assertNotIn("moved", out)

    def test_restore_sha_one_path(self):
        code, out, err = self.cli("restore", self.base, "CLAUDE.md")
        self.assertEqual(code, 0, out + err)
        self.assertEqual(read(self.claude), "# Project\n\nBe helpful.\n")
        self.assertEqual(read(self.rule), "rule v2\n")
        self.assertNotIn("moved", out)

    def test_unknown_path_exits_2_and_changes_nothing(self):
        before = len(self.log())
        for args in (("undo", "nope.md"), ("restore", self.base, "nope.md")):
            code, out, err = self.cli(*args)
            self.assertEqual(code, 2, (args, out, err))
            self.assertIn("not a watched entry", err)
        self.assertEqual(read(self.claude), "claude v2\n")
        self.assertEqual(len(self.log()), before)


class TestDiffHeaders(Base):
    def test_header_per_changed_file(self):
        agents = os.path.join(self.proj, "AGENTS.md")
        write(agents, "a\nb\n")
        self.cli("init")
        write(agents, "a\nb\nc\nd\n")
        write(os.path.join(self.proj, "CLAUDE.md"), "# Project\n")
        self.cli("snap")
        code, out, err = self.cli("diff")
        lines = out.splitlines()
        self.assertEqual(code, 0)
        self.assertEqual(lines.index("## AGENTS.md  (+2/-0)") + 1, lines.index("+c"))
        self.assertIn("## CLAUDE.md  (+0/-2)", lines)
        self.assertNotIn("settings.json", out)
        self.assertNotIn(self.proj, out)
        out.encode("ascii")


class TestHygiene(unittest.TestCase):
    def test_positive_ints(self):
        for args in (
            ("undo", "--steps", "0"),
            ("undo", "--steps", "-1"),
            ("log", "--limit", "0"),
            ("log", "--limit", "-2"),
        ):
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as cm:
                cli_mod.main(list(args))
            self.assertEqual(cm.exception.code, 2, args)

    def test_help_is_ascii(self):
        p = subprocess.run(
            [sys.executable, "-m", "sessionsteward", "--help"],
            capture_output=True,
            cwd=os.path.dirname(os.path.dirname(__file__)),
        )
        self.assertEqual(p.returncode, 0)
        p.stdout.decode("ascii")


class TestDietAccuracy(Base):
    def put(self, rel, text):
        write(os.path.join(self.proj, rel), text)

    def test_formatting_lines_are_not_dupes(self):
        junk = "|---|---|\n" + "-" * 50 + "\n<!-- ===== -->\n"
        self.put("CLAUDE.md", junk + "x\n")
        self.put(".claude/rules/a.md", junk + "y\n")
        self.assertEqual(diet_mod.analyze(self.proj)["n_duplicates"], 0)

    def test_normalised_length_and_marker_stripped(self):
        self.put("CLAUDE.md", "- Use pnpm not npm everywhere\n")
        self.put(".claude/rules/a.md", "- Use pnpm not npm everywhere\n")
        rep = diet_mod.analyze(self.proj)
        self.assertEqual(rep["n_duplicates"], 1)
        d = rep["duplicates"][0]
        self.assertEqual(d["line"], "Use pnpm not npm everywhere")
        self.assertEqual(d["saved"], len("use pnpm not npm everywhere"))

    def test_short_normalised_line_ignored(self):
        self.put("CLAUDE.md", "- Use pnpm only\n")
        self.put(".claude/rules/a.md", "- Use pnpm only\n")
        self.assertEqual(diet_mod.analyze(self.proj)["n_duplicates"], 0)


if __name__ == "__main__":
    unittest.main()
