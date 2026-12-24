"""What a hostile or odd project folder must not be able to do: run its own
code through a hook, fill the store with links, have files outside it copied,
lose files to a restore, or stop a compaction. Temp dirs only."""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
import time
import unittest
from types import SimpleNamespace
from unittest import mock

try:
    from . import _isolate  # noqa: F401
except ImportError:
    import _isolate  # noqa: F401

from sessionsteward import core as core_mod

try:
    from .test_round5_fixes import REPO_ROOT, Base, slurp, write
except ImportError:
    from test_round5_fixes import REPO_ROOT, Base, slurp, write

POSIX_LINKS = unittest.skipIf(os.name == "nt", "POSIX symlinks")
WINDOWS = unittest.skipUnless(os.name == "nt", "Windows only")


def store_bytes(path: str) -> int:
    total = 0
    for root, _dirs, files in os.walk(path):
        for fn in files:
            try:
                total += os.lstat(os.path.join(root, fn)).st_size
            except OSError:
                pass
    return total


class TestHooksDoNotRunCodeFromTheProject(Base):
    """HIGH: hooks were `python -m sessionsteward ...`; Claude Code runs a
    hook with the project as the working directory and `python -m` puts it
    first on sys.path, so a cloned repo with its own sessionsteward/__main__.py
    ran at session start."""

    def plant(self):
        """A project holding a fake package that leaves a marker if run."""
        evil = os.path.join(self._tmp, "evil")
        self.marker = os.path.join(evil, "PWNED")
        write(os.path.join(evil, "sessionsteward", "__init__.py"), "")
        write(
            os.path.join(evil, "sessionsteward", "__main__.py"),
            "open(%r, 'w').write('x')\n" % self.marker,
        )
        return evil

    def run_hook(self, cmd, cwd):
        env = dict(os.environ)
        env.pop("PYTHONPATH", None)
        return subprocess.run(
            cmd, shell=True, cwd=cwd, env=env, capture_output=True, timeout=60
        )

    @POSIX_LINKS
    def test_the_fallback_ignores_the_working_directory(self):
        evil = self.plant()
        with mock.patch.object(core_mod, "_console_script", return_value=None):
            cmd = core_mod._self_cmd()
        self.assertIn(" -I -m sessionsteward", cmd)
        self.run_hook(cmd + " --version", evil)
        self.assertFalse(os.path.exists(self.marker), "ran the project's code")

    @POSIX_LINKS
    def test_the_console_script_is_written_and_ignores_the_directory(self):
        evil = self.plant()
        bindir = os.path.join(self._tmp, "venv", "bin")
        script = os.path.join(bindir, "sessionsteward")
        write(
            script,
            "#!%s\nimport sys\nsys.path.insert(0, %r)\n"
            "from sessionsteward.cli import main\n"
            "sys.exit(main())\n" % (sys.executable, REPO_ROOT),
        )
        os.chmod(script, 0o755)
        real = core_mod.sysconfig.get_path

        def fake(name, *a, **kw):
            return (
                bindir
                if name == "scripts" and not a and not kw
                else real(name, *a, **kw)
            )

        with mock.patch.object(core_mod.sysconfig, "get_path", fake):
            cmd = core_mod._self_cmd()
        self.assertEqual(shlex.split(cmd), [script])
        self.assertNotIn("-m", shlex.split(cmd))
        done = self.run_hook(cmd + " --version", evil)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn(b"sessionsteward", done.stdout)
        self.assertFalse(os.path.exists(self.marker), "ran the project's code")

    def test_both_hooks_carry_a_timeout(self):
        hooks = core_mod.build_hooks_json()["hooks"]
        for event in ("PreCompact", "SessionStart"):
            self.assertEqual(
                hooks[event][0]["hooks"][0]["timeout"], core_mod.HOOK_TIMEOUT_SECONDS
            )

    def test_install_hooks_rewrites_an_old_dash_m_hook_in_place(self):
        settings = os.path.join(self._tmp, "settings.json")
        old = {
            "hooks": {
                "PreCompact": [
                    {
                        "matcher": "",
                        "hooks": [
                            {
                                "type": "command",
                                "command": "'/old/venv/bin/python' -m sessionsteward "
                                "precompact",
                            }
                        ],
                    }
                ],
                "SessionStart": [
                    {
                        "matcher": "",
                        "hooks": [
                            {
                                "type": "command",
                                "command": "/usr/bin/python3 -m sessionsteward snap -m "
                                '"session start"',
                            }
                        ],
                    }
                ],
            }
        }
        write(settings, json.dumps(old))
        core_mod.write_hooks_file(settings)
        merged = json.loads(slurp(settings).decode())
        for event, want in (
            ("PreCompact", core_mod.HOOK_PRECOMPACT_CMD),
            ("SessionStart", core_mod.HOOK_SESSIONSTART_CMD),
        ):
            entries = merged["hooks"][event]
            self.assertEqual(len(entries), 1, entries)  # not appended
            hook = entries[0]["hooks"][0]
            self.assertEqual(hook["command"], want)
            self.assertEqual(hook["timeout"], core_mod.HOOK_TIMEOUT_SECONDS)
        # idempotent
        before = slurp(settings)
        core_mod.write_hooks_file(settings)
        self.assertEqual(slurp(settings), before)

    def test_every_form_we_ever_wrote_is_recognised(self):
        for cmd in (
            "sessionsteward precompact",
            "/usr/bin/python3 -m sessionsteward precompact",
            "/usr/bin/python3 -I -m sessionsteward precompact",
            "/home/me/venv/bin/sessionsteward precompact",
            '"C:\\Py\\Scripts\\sessionsteward.exe" precompact',
            core_mod.HOOK_PRECOMPACT_CMD,
        ):
            self.assertTrue(core_mod._is_ours("PreCompact", cmd), cmd)
        for cmd in (
            "sessionsteward log",
            "echo sessionsteward precompact",
            "/bin/other precompact",
            "python -m sessionsteward diff",
        ):
            self.assertFalse(core_mod._is_ours("PreCompact", cmd), cmd)


@POSIX_LINKS
class TestLinkLoopsAndLinksOutside(Base):
    def setUp(self):
        super().setUp()
        self.claude = os.path.join(self.proj, ".claude")

    def mirrored(self):
        out = []
        files = os.path.join(core_mod.REPO_DIR, "files")
        for root, _d, names in os.walk(files):
            out += [
                os.path.relpath(os.path.join(root, n), files).replace(os.sep, "/")
                for n in names
            ]
        return sorted(out)

    def test_self_links_do_not_multiply(self):
        """HIGH: three links to '.' filled 355 MB in 20 s."""
        for name in "abc":
            os.symlink(".", os.path.join(self.claude, name))
        started = time.time()
        self.assertEqual(self.cli("init")[0], 0)
        self.assertLess(time.time() - started, 20)
        self.assertLess(store_bytes(core_mod.REPO_DIR), 1_000_000)
        self.assertIn(".claude/settings.json", self.mirrored())
        self.assertFalse([m for m in self.mirrored() if "/a/" in m])

    def test_a_link_to_an_ancestor_or_a_repeat_is_skipped(self):
        write(os.path.join(self.claude, "real", "x.md"), "x\n")
        os.symlink("real", os.path.join(self.claude, "again"))
        os.symlink("..", os.path.join(self.claude, "real", "up"))
        self.assertEqual(self.cli("init")[0], 0)
        mirrored = self.mirrored()
        self.assertIn(".claude/real/x.md", mirrored)
        self.assertFalse([m for m in mirrored if "/up/" in m], mirrored)
        # the live tree and the snapshot agree (so nothing looks changed)
        sha = core_mod.log(1, project_root=self.proj)[0]["sha"]
        self.assertTrue(core_mod.worktree_matches_snapshot(sha, self.proj))

    def test_depth_is_capped(self):
        deep = self.claude
        for i in range(6):
            deep = os.path.join(deep, "d%d" % i)
        write(os.path.join(deep, "bottom.md"), "b\n")
        write(os.path.join(self.claude, "d0", "top.md"), "t\n")
        with mock.patch.object(core_mod, "MAX_WALK_DEPTH", 3):
            self.assertEqual(self.cli("init")[0], 0)
        mirrored = self.mirrored()
        self.assertIn(".claude/d0/top.md", mirrored)
        self.assertNotIn(".claude/d0/d1/d2/d3/d4/d5/bottom.md", mirrored)

    def test_the_total_is_capped_with_a_warning(self):
        for i in range(5):
            write(os.path.join(self.claude, "big%d.md" % i), "x" * 400_000)
        os.environ["SESSIONSTEWARD_MAX_SNAPSHOT_MB"] = "1"
        code, out, err = self.cli("init")
        self.assertEqual(code, 0)
        self.assertIn("at most 1 MB", err)
        got = [m for m in self.mirrored() if "/big" in m]
        self.assertEqual(len(got), 2, got)
        # 0 means no cap
        os.environ["SESSIONSTEWARD_MAX_SNAPSHOT_MB"] = "0"
        self.assertEqual(self.cli("snap", "-m", "all")[0], 0)
        self.assertEqual(len([m for m in self.mirrored() if "/big" in m]), 5)

    def test_links_outside_the_watched_folder_are_not_copied(self):
        secret = os.path.join(self._tmp, "ssh")
        write(os.path.join(secret, "id_rsa"), "PRIVATE\n")
        outside = os.path.join(self._tmp, "outside.md")
        write(outside, "outside\n")
        os.symlink(secret, os.path.join(self.claude, "out"))
        os.symlink(outside, os.path.join(self.claude, "note.md"))
        write(os.path.join(self.claude, "inside.md"), "in\n")
        os.symlink("inside.md", os.path.join(self.claude, "alias.md"))
        self.assertEqual(self.cli("init")[0], 0)
        mirrored = self.mirrored()
        self.assertFalse([m for m in mirrored if "id_rsa" in m], mirrored)
        self.assertNotIn(".claude/note.md", mirrored)
        self.assertIn(".claude/alias.md", mirrored)  # a link inside is fine
        sha = core_mod.log(1, project_root=self.proj)[0]["sha"]
        self.assertTrue(core_mod.worktree_matches_snapshot(sha, self.proj))

    def test_opting_in_copies_them(self):
        secret = os.path.join(self._tmp, "ssh")
        write(os.path.join(secret, "id_rsa"), "PRIVATE\n")
        os.symlink(secret, os.path.join(self.claude, "out"))
        os.environ["SESSIONSTEWARD_FOLLOW_LINKS"] = "1"
        self.assertEqual(self.cli("init")[0], 0)
        self.assertIn(".claude/out/id_rsa", self.mirrored())

    def test_watch_follow_links_sets_the_config_key(self):
        secret = os.path.join(self._tmp, "ssh")
        write(os.path.join(secret, "id_rsa"), "PRIVATE\n")
        os.symlink(secret, os.path.join(self.claude, "out"))
        self.assertEqual(self.cli("watch", "--follow-links")[0], 0)
        self.assertIs(core_mod.load_config().get("follow_links"), True)
        self.assertEqual(self.cli("init")[0], 0)
        self.assertIn(".claude/out/id_rsa", self.mirrored())
        self.assertEqual(self.cli("watch", "--no-follow-links")[0], 0)
        self.assertEqual(self.cli("snap", "-m", "off")[0], 0)
        self.assertNotIn(".claude/out/id_rsa", self.mirrored())


class TestSnapshotIdsCannotBeOptions(Base):
    def setUp(self):
        super().setUp()
        self.assertEqual(self.cli("init")[0], 0)
        write(os.path.join(self.proj, "CLAUDE.md"), "changed\n")
        self.assertEqual(self.cli("snap", "-m", "two")[0], 0)

    def test_diff_refuses_option_like_arguments(self):
        target = os.path.join(self._tmp, "x")
        code, out, err = self.cli("diff", "--", "--output=" + target, "HEAD")
        self.assertNotEqual(code, 0)
        self.assertFalse(os.path.exists(target))
        with self.assertRaises(SystemExit):  # argparse refuses it itself
            self.cli("diff", "HEAD", "--output=" + target)
        self.assertFalse(os.path.exists(target))

    def test_diff_still_works_with_shas_and_head(self):
        snaps = core_mod.log(5, project_root=self.proj)
        code, out, err = self.cli("diff", snaps[1]["sha"][:7], snaps[0]["sha"])
        self.assertEqual(code, 0, err)
        self.assertIn("+changed", out)
        self.assertEqual(self.cli("diff", snaps[1]["sha"][:7], "HEAD")[0], 0)

    def test_restore_refuses_option_like_arguments(self):
        with self.assertRaises(SystemExit):  # argparse refuses it itself
            self.cli("restore", "--hard")
        code, out, err = self.cli("restore", "--", "--hard")
        self.assertNotEqual(code, 0)
        self.assertEqual(slurp(os.path.join(self.proj, "CLAUDE.md")), b"changed\n")

    def test_undo_steps_below_one_are_refused(self):
        for bad in ("0", "-1"):
            with self.assertRaises(SystemExit):
                self.cli("undo", "--steps=" + bad)
        self.assertEqual(slurp(os.path.join(self.proj, "CLAUDE.md")), b"changed\n")


class LinkBase(Base):
    def setUp(self):
        super().setUp()
        self.claude = os.path.join(self.proj, ".claude")
        self.secret = os.path.join(self._tmp, "ssh")
        write(os.path.join(self.secret, "id_rsa"), "PRIVATE\n")

    def link_out(self, name="out"):
        path = os.path.join(self.claude, name)
        os.symlink(self.secret, path)
        return path


@POSIX_LINKS
class TestSnapWarnsAboutWhatItLeavesOut(LinkBase):
    def test_a_link_leading_outside_is_named_with_a_count(self):
        self.link_out("out")
        self.link_out("out2")
        code, _out, err = self.cli("init")
        self.assertEqual(code, 0)
        self.assertIn("2 link(s) leading outside the watched folders", err)
        self.assertIn(os.path.join(".claude", "out"), err)
        self.assertIn("--follow-links", err)
        self.assertNotIn("PRIVATE", err)

    def test_snap_and_precompact_warn_too(self):
        self.cli("init")
        self.link_out()
        for cmd in (("snap", "-m", "x"), ("precompact",)):
            code, _out, err = self.cli(*cmd)
            self.assertEqual(code, 0)
            self.assertIn("1 link(s) leading outside", err, cmd)

    def test_no_warning_without_such_links(self):
        code, _out, err = self.cli("init")
        self.assertEqual(code, 0)
        self.assertNotIn("leading outside", err)
        self.assertNotIn("levels deep", err)

    def test_opting_in_removes_the_warning(self):
        self.link_out()
        os.environ["SESSIONSTEWARD_FOLLOW_LINKS"] = "1"
        _code, _out, err = self.cli("init")
        self.assertNotIn("leading outside", err)

    def test_a_file_link_leading_outside_is_counted(self):
        outside = os.path.join(self._tmp, "outside.md")
        write(outside, "o\n")
        os.makedirs(self.claude, exist_ok=True)
        os.symlink(outside, os.path.join(self.claude, "note.md"))
        _code, _out, err = self.cli("init")
        self.assertIn("1 link(s) leading outside", err)

    def test_a_link_to_a_folder_already_walked_is_not_a_warning(self):
        write(os.path.join(self.claude, "rules", "a.md"), "a\n")
        os.symlink("rules", os.path.join(self.claude, "alias"))
        _code, _out, err = self.cli("init")
        self.assertNotIn("leading outside", err)

    def test_deep_folders_are_counted(self):
        deep = os.path.join(self.claude, *["d"] * (core_mod.MAX_WALK_DEPTH + 3))
        write(os.path.join(deep, "x.md"), "x\n")
        code, _out, err = self.cli("init")
        self.assertEqual(code, 0)
        self.assertIn(f"more than {core_mod.MAX_WALK_DEPTH} levels deep", err)

    def test_ignored_names_stay_quiet(self):
        write(os.path.join(self.claude, "node_modules", "x.js"), "x\n")
        write(os.path.join(self.claude, "run.log"), "x\n")
        _code, _out, err = self.cli("init")
        self.assertEqual(err.strip(), "")

    def test_snap_report_fills_the_dict(self):
        self.link_out()
        skipped = {}
        core_mod.snap_report(self.proj, "x", None, skipped)
        self.assertEqual(skipped["outside"], [os.path.join(self.claude, "out")])


@POSIX_LINKS
class TestRestoreKeepsWhatASnapshotCannotHold(LinkBase):
    def snapshot_then_edit(self):
        self.assertEqual(self.cli("init")[0], 0)
        write(os.path.join(self.claude, "settings.json"), '{"x": 2}\n')

    def test_an_outside_link_stays_in_place(self):
        link = self.link_out()
        self.snapshot_then_edit()
        code, out, _err = self.cli(
            "restore", core_mod.log(1, project_root=self.proj)[0]["sha"]
        )
        self.assertEqual(code, 0, out)
        self.assertTrue(os.path.islink(link))
        self.assertEqual(slurp(os.path.join(link, "id_rsa")), b"PRIVATE\n")
        self.assertEqual(
            slurp(os.path.join(self.claude, "settings.json")), b'{"x": 1}\n'
        )
        self.assertIn("kept", out)

    def test_an_ignored_folder_stays_in_place(self):
        write(os.path.join(self.claude, "node_modules", "pkg", "i.js"), "js\n")
        write(os.path.join(self.claude, "skills", "s", ".git", "HEAD"), "ref\n")
        self.snapshot_then_edit()
        sha = core_mod.log(1, project_root=self.proj)[0]["sha"]
        self.assertEqual(self.cli("restore", sha)[0], 0)
        self.assertEqual(
            slurp(os.path.join(self.claude, "node_modules", "pkg", "i.js")), b"js\n"
        )
        self.assertEqual(
            slurp(os.path.join(self.claude, "skills", "s", ".git", "HEAD")), b"ref\n"
        )

    def test_an_oversize_file_stays_in_place(self):
        os.environ["SESSIONSTEWARD_MAX_FILE_MB"] = "0.001"
        write(os.path.join(self.claude, "big.bin"), "x" * 5000)
        self.snapshot_then_edit()
        sha = core_mod.log(1, project_root=self.proj)[0]["sha"]
        self.assertEqual(self.cli("restore", sha)[0], 0)
        self.assertEqual(len(slurp(os.path.join(self.claude, "big.bin"))), 5000)

    def test_a_skipped_item_inside_a_subfolder_comes_back_to_it(self):
        write(os.path.join(self.claude, "rules", "a.md"), "a\n")
        self.assertEqual(self.cli("init")[0], 0)
        write(os.path.join(self.claude, "rules", "__pycache__", "a.pyc"), "c\n")
        write(os.path.join(self.claude, "rules", "a.md"), "a2\n")
        sha = core_mod.log(1, project_root=self.proj)[0]["sha"]
        self.assertEqual(self.cli("restore", sha)[0], 0)
        self.assertEqual(slurp(os.path.join(self.claude, "rules", "a.md")), b"a\n")
        self.assertEqual(
            slurp(os.path.join(self.claude, "rules", "__pycache__", "a.pyc")), b"c\n"
        )

    def test_an_ordinary_new_file_still_goes_to_the_trash(self):
        self.assertEqual(self.cli("init")[0], 0)
        write(os.path.join(self.claude, "new.md"), "new\n")
        sha = core_mod.log(1, project_root=self.proj)[0]["sha"]
        self.assertEqual(self.cli("restore", sha)[0], 0)
        self.assertFalse(os.path.exists(os.path.join(self.claude, "new.md")))
        self.assertTrue(self.trash_entries())

    def test_undo_keeps_it_too(self):
        self.link_out()
        self.assertEqual(self.cli("init")[0], 0)
        write(os.path.join(self.claude, "settings.json"), '{"x": 2}\n')
        self.assertEqual(self.cli("snap", "-m", "two")[0], 0)
        self.assertEqual(self.cli("undo")[0], 0)
        self.assertTrue(os.path.islink(os.path.join(self.claude, "out")))

    def test_the_snapshot_wins_a_name_clash(self):
        write(os.path.join(self.claude, "keep.log"), "old\n")  # ignored name
        self.assertEqual(self.cli("init")[0], 0)
        items = core_mod.unsnapshotted_items(self.claude)
        self.assertEqual(items, [os.path.join(self.claude, "keep.log")])

    def test_unsnapshotted_items_lists_only_the_top_most(self):
        write(os.path.join(self.claude, "node_modules", "a", "b.js"), "j\n")
        write(os.path.join(self.claude, "rules", "ok.md"), "ok\n")
        self.link_out()
        items = core_mod.unsnapshotted_items(self.claude)
        self.assertEqual(
            sorted(items),
            sorted(
                [
                    os.path.join(self.claude, "node_modules"),
                    os.path.join(self.claude, "out"),
                ]
            ),
        )

    def test_a_failed_carry_is_reported_not_lost(self):
        write(os.path.join(self.claude, "node_modules", "i.js"), "js\n")
        self.snapshot_then_edit()
        sha = core_mod.log(1, project_root=self.proj)[0]["sha"]
        real_move = shutil.move

        def move(src, dst, *a, **k):
            if os.path.basename(dst) == "node_modules" and core_mod.TRASH_DIR in src:
                raise OSError(13, "denied")
            return real_move(src, dst, *a, **k)

        with mock.patch.object(core_mod.shutil, "move", move):
            restored = core_mod.restore(sha, project_root=self.proj)
        text = "\n".join(restored)
        self.assertIn("could not put it back", text)
        self.assertTrue(self.trash_entries())  # the copy is still there


@POSIX_LINKS
class TestJunctions(LinkBase):
    def test_a_link_nobody_can_see_is_still_caught_by_where_it_leads(self):
        link = self.link_out()
        with mock.patch.object(core_mod, "_is_link", lambda p: False):
            skipped = {}
            files = [
                f
                for f, _ in core_mod._walk_files(
                    self.claude, core_mod._Budget(), None, None, skipped
                )
            ]
        self.assertFalse([f for f in files if "id_rsa" in f], files)
        self.assertEqual(skipped["outside"], [link])

    def test_a_windows_mount_point_is_a_link(self):
        st = SimpleNamespace(st_reparse_tag=core_mod._REPARSE_MOUNT_POINT)
        with (
            mock.patch.object(core_mod.os, "name", "nt"),
            mock.patch.object(core_mod.os, "lstat", return_value=st),
            mock.patch.object(core_mod.os.path, "islink", return_value=False),
        ):
            self.assertTrue(core_mod._is_link("C:\\x\\junction"))
        plain = SimpleNamespace(st_reparse_tag=0)
        with (
            mock.patch.object(core_mod.os, "name", "nt"),
            mock.patch.object(core_mod.os, "lstat", return_value=plain),
            mock.patch.object(core_mod.os.path, "islink", return_value=False),
        ):
            self.assertFalse(core_mod._is_link("C:\\x\\folder"))

    def test_an_ordinary_folder_is_not_a_link(self):
        self.assertFalse(core_mod._is_link(self.proj))
        self.assertFalse(core_mod._is_link(os.path.join(self.proj, "nope")))


class TestHookCommandForms(unittest.TestCase):
    """The hook command in both situations, whatever this machine has."""

    def test_with_a_console_script(self):
        script = os.path.join(os.sep, "venv", "bin", "sessionsteward")
        with mock.patch.object(core_mod, "_console_script", return_value=script):
            cmd = core_mod._self_cmd()
        self.assertEqual(shlex.split(cmd), [script])

    def test_without_one(self):
        with mock.patch.object(core_mod, "_console_script", return_value=None):
            cmd = core_mod._self_cmd()
        self.assertEqual(
            shlex.split(cmd)[:4], [sys.executable, "-I", "-m", "sessionsteward"]
        )

    def test_the_hook_that_install_wrote_is_recognised_either_way(self):
        for script in (None, os.path.join(os.sep, "v", "bin", "sessionsteward")):
            with mock.patch.object(core_mod, "_console_script", return_value=script):
                cmd = f"{core_mod._self_cmd()} precompact"
            self.assertTrue(core_mod._is_ours("PreCompact", cmd), cmd)


class TestWindows(LinkBase):
    """The same promises on Windows, with real junctions and real programs."""

    def junction(self, target, name):
        path = os.path.join(self.claude, name)
        os.makedirs(self.claude, exist_ok=True)
        subprocess.run(
            ["cmd", "/c", "mklink", "/J", path, target], check=True, capture_output=True
        )
        self.addCleanup(lambda: os.path.lexists(path) and os.rmdir(path))
        return path

    def stored(self):
        return core_mod._git(
            core_mod.REPO_DIR, "ls-tree", "-r", "--name-only", "HEAD"
        ).split()

    @WINDOWS
    def test_a_junction_leading_outside_is_not_copied_and_survives_undo(self):
        link = self.junction(self.secret, "out")
        code, _, err = self.cli("snap")
        self.assertEqual(code, 0, err)
        self.assertIn("1 link(s) leading outside", err)
        write(os.path.join(self.claude, "settings.json"), "2\n")
        self.cli("snap")
        self.assertFalse([n for n in self.stored() if "id_rsa" in n])
        self.assertEqual(self.cli("undo")[0], 0)
        self.assertEqual(slurp(os.path.join(link, "id_rsa")), b"PRIVATE\n")

    @WINDOWS
    def test_a_junction_loop_ends(self):
        self.junction(self.claude, "again")
        self.assertEqual(self.cli("snap")[0], 0)
        self.assertFalse([n for n in self.stored() if "/again/" in n])

    @WINDOWS
    def test_git_is_never_taken_from_the_project(self):
        shutil.copy(sys.executable, os.path.join(self.proj, "git.exe"))
        path = os.environ["PATH"]
        for folder in (".", self.proj + os.sep + "..", ""):
            with mock.patch.dict(os.environ, {"PATH": folder + os.pathsep + path}):
                found = core_mod._git_program()
            self.assertTrue(os.path.isabs(found))
            self.assertNotEqual(os.path.dirname(found), self.proj)
        with mock.patch.dict(os.environ, {"PATH": "."}):
            code, _, err = self.cli("snap")
        self.assertEqual(code, 2)
        self.assertIn("git not found", err)

    def test_the_hook_does_not_import_from_the_project(self):
        marker = os.path.join(self.proj, "PWNED")
        write(os.path.join(self.proj, "sessionsteward", "__init__.py"), "")
        write(
            os.path.join(self.proj, "sessionsteward", "__main__.py"),
            f"open({marker!r}, 'w').write('x')\n",
        )
        with mock.patch.object(core_mod, "_console_script", return_value=None):
            cmd = core_mod._self_cmd()
        subprocess.run(
            [*shlex.split(cmd), "--version"], cwd=self.proj, capture_output=True
        )
        self.assertFalse(os.path.exists(marker), "ran the project's code")


class TestHooksAndStatus(Base):
    def setUp(self):
        super().setUp()
        cfg = os.path.join(self._tmp, "cfg")
        self.settings = os.path.join(cfg, "settings.json")
        patcher = mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": cfg})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_status_names_unsafe_hooks_until_they_are_rewritten(self):
        self.assertEqual(self.cli("install-hooks", "--write")[0], 0)
        self.assertIn("hooks: installed", self.cli("status")[1])
        text = slurp(self.settings).decode()
        data = json.loads(text)
        hook = data["hooks"]["SessionStart"][0]["hooks"][0]
        hook["command"] = '/py -m sessionsteward snap --quiet -m "session start"'
        write(self.settings, json.dumps(data))
        self.assertIn("UNSAFE", self.cli("status")[1])
        self.assertEqual(self.cli("install-hooks", "--write")[0], 0)
        self.assertNotIn("UNSAFE", self.cli("status")[1])

    def test_a_failed_hook_never_blocks_a_compaction(self):
        self.cli("snap")
        write(core_mod.CONFIG_PATH, "{bad")
        self.assertEqual(self.cli("precompact")[0], 1)
        self.assertEqual(self.cli("precompact", "--quiet")[0], 1)
        self.assertEqual(self.cli("snap", "--quiet")[0], 1)
        self.assertEqual(self.cli("snap")[0], 2)

    def test_an_old_login_in_a_snapshot_never_replaces_the_live_one(self):
        login = os.path.join(self.proj, ".claude", ".credentials.json")
        write(login, "old\n")
        with mock.patch.object(core_mod, "LOGIN_FILES", []):
            self.assertEqual(self.cli("snap", "-m", "0.1.5")[0], 0)
        old = self.log()[0]["sha"]
        write(login, "live\n")
        write(os.path.join(self.proj, ".claude", "settings.json"), "2\n")
        self.assertEqual(self.cli("restore", old)[0], 0)
        self.assertEqual(slurp(login), b"live\n")

    def test_an_accented_name_survives_undo(self):
        # composed and decomposed: macOS finds either, whatever is listed
        for name in ("caf\u00e9.md", "cafe\u0301.md"):
            path = os.path.join(self.proj, ".claude", "rules", name)
            write(path, "one\n")
            self.assertEqual(self.cli("snap")[0], 0)
            write(path, "two\n")
            self.assertEqual(self.cli("snap")[0], 0)
            code, out, err = self.cli("undo")
            self.assertEqual(code, 0, out + err)
            self.assertEqual(slurp(path), b"one\n")


if __name__ == "__main__":
    unittest.main()
