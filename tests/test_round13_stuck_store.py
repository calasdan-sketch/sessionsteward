"""A save that is cut off must not block every later save, login files are
never stored, and `status` says when saving fails. Temp dirs only."""

from __future__ import annotations

import json
import os
import subprocess
import time
import unittest
from unittest import mock

try:
    from . import _isolate  # noqa: F401
except ImportError:
    import _isolate  # noqa: F401

from sessionsteward import core as core_mod

try:
    from .test_round5_fixes import Base, write
except ImportError:
    from test_round5_fixes import Base, write


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


class StuckStore(Base):
    def setUp(self):
        super().setUp()
        self.claude = os.path.join(self.proj, "CLAUDE.md")
        self.login = os.path.join(self.proj, ".claude", ".credentials.json")
        self.files = os.path.join(core_mod.REPO_DIR, "files")

    @property
    def index_lock(self):
        return os.path.join(core_mod.REPO_DIR, ".git", "index.lock")

    def stored_names(self):
        return core_mod._git(
            core_mod.REPO_DIR, "log", "--all", "--name-only", "--format="
        )

    def leave_lock(self, age):
        write(self.index_lock, "")
        then = time.time() - age
        os.utime(self.index_lock, (then, then))

    # -- cut-off saves --------------------------------------------------
    def test_old_index_lock_is_cleared(self):
        self.cli("snap")
        self.leave_lock(core_mod.STALE_INDEX_LOCK + 60)
        write(self.claude, "changed\n")
        code, _, err = self.cli("snap", "-m", "after")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.log()[0]["message"], "after")

    def test_fresh_index_lock_is_left_alone(self):
        self.cli("snap")
        self.leave_lock(0)
        write(self.claude, "changed\n")
        self.assertEqual(self.cli("snap")[0], 2)
        self.assertTrue(os.path.exists(self.index_lock))

    def test_timed_out_save_cleans_up_and_the_next_one_works(self):
        self.cli("snap")
        write(self.claude, "changed\n")
        real = subprocess.run

        def slow_add(cmd, *a, **kw):
            if "add" in cmd:
                real(cmd, *a, **kw)  # the blobs are written ...
                write(self.index_lock, "")  # ... then it is killed
                raise subprocess.TimeoutExpired(cmd, 60)
            return real(cmd, *a, **kw)

        with mock.patch.object(core_mod.subprocess, "run", slow_add):
            code, _, err = self.cli("snap")
        self.assertEqual(code, 2)
        self.assertIn("did not finish", err)
        self.assertFalse(os.path.exists(self.index_lock))
        self.assertFalse(os.path.exists(self.files))
        fsck = core_mod._git(core_mod.REPO_DIR, "fsck", "--unreachable")
        self.assertNotIn("unreachable", fsck)
        self.assertEqual(self.cli("snap", "-m", "ok")[0], 0)
        self.assertEqual(self.log()[0]["message"], "ok")

    # -- login files ----------------------------------------------------
    def test_login_file_is_never_stored(self):
        write(self.login, "token\n")
        self.cli("snap")
        self.assertIn(".claude/settings.json", self.stored_names())
        self.assertNotIn(".credentials.json", self.stored_names())
        self.assertFalse(
            os.path.exists(os.path.join(self.files, ".claude", ".credentials.json"))
        )

    def test_login_file_cannot_be_watched_by_name(self):
        write(self.login, "token\n")
        code, _, err = self.cli("watch", "--add", ".claude/.credentials.json")
        self.assertEqual(code, 2)
        self.assertIn("login file", err)
        core_mod.init_repo()
        core_mod.save_config({"watch": [".claude/.credentials.json"]})
        self.assertEqual(self.cli("snap")[0], 0)
        self.assertNotIn(".credentials.json", self.stored_names())

    def test_undo_keeps_the_live_login_file(self):
        write(self.login, "token\n")
        settings = os.path.join(self.proj, ".claude", "settings.json")
        before = read(settings)
        self.cli("snap")
        write(settings, "clobbered\n")
        self.cli("snap")
        self.assertEqual(self.cli("undo")[0], 0)
        self.assertEqual(read(settings), before)
        self.assertEqual(read(self.login), "token\n")
        for _, _, names in os.walk(core_mod.TRASH_DIR):
            self.assertNotIn(".credentials.json", names)

    # -- Claude's own folder ---------------------------------------------
    def test_claude_home_folder_is_not_copied_whole(self):
        # With the home directory as the project, `.claude` is the folder
        # where Claude Code keeps every transcript, plugin and cache.
        cfg = os.path.join(self.proj, ".claude")
        write(os.path.join(cfg, "CLAUDE.md"), "user rules\n")
        with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": cfg}):
            self.assertEqual(self.cli("snap")[0], 0)
            names = self.stored_names()
            self.assertIn(".claude/CLAUDE.md", names)
            self.assertNotIn(".claude/settings.json", names)
            # named by the user, a folder in it is still watched
            write(os.path.join(cfg, "rules", "a.md"), "a\n")
            self.assertEqual(self.cli("watch", "--add", ".claude/rules")[0], 0)
            self.assertEqual(self.cli("snap")[0], 0)
            self.assertIn(".claude/rules/a.md", self.stored_names())

    def test_project_claude_folder_is_still_saved(self):
        self.cli("snap")
        self.assertIn(".claude/settings.json", self.stored_names())

    # -- status ---------------------------------------------------------
    def test_status_reports_a_failed_save_until_one_works(self):
        self.cli("snap")
        self.leave_lock(0)
        write(self.claude, "changed\n")
        self.cli("snap")
        out = self.cli("status")[1]
        self.assertIn("last save FAILED", out)
        self.assertIn("index.lock", out)
        os.unlink(self.index_lock)
        self.cli("snap")
        self.assertNotIn("FAILED", self.cli("status")[1])

    def test_status_reports_a_save_that_was_killed(self):
        self.cli("snap")
        with mock.patch.object(core_mod, "_snap_files", side_effect=SystemExit):
            with self.assertRaises(SystemExit):
                core_mod.snap(self.proj, "x")
        self.assertIn("did not finish", self.cli("status")[1])

    def test_status_reports_a_leftover_lock(self):
        self.cli("snap")
        self.leave_lock(core_mod.STALE_INDEX_LOCK + 60)
        self.assertIn("index.lock", self.cli("status")[1])

    def test_status_with_a_store_but_no_snapshot_here(self):
        core_mod.init_repo()
        out = self.cli("status")[1]
        self.assertIn("none for this project yet", out)
        self.assertNotIn("sessionsteward init", out)

    def test_damaged_save_record_does_not_break_anything(self):
        self.cli("snap")
        write(core_mod.save_record_path(), json.dumps([1]))
        self.assertEqual(self.cli("status")[0], 0)
        self.assertEqual(self.cli("snap")[0], 0)


if __name__ == "__main__":
    unittest.main()
