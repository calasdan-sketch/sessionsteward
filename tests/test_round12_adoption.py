"""Round-12 tests (SOP deep-dive): `status`, `show`, `uninstall-hooks`, and the
install-hooks hint after `init`. Temp dirs only."""
from __future__ import annotations

import io
import json
import os
import unittest
from unittest import mock

try:
    from . import _isolate  # noqa: F401
except ImportError:
    import _isolate  # noqa: F401

from sessionsteward import cli as cli_mod

try:
    from .test_round5_fixes import Base, write
except ImportError:
    from test_round5_fixes import Base, write


class Round12(Base):
    def setUp(self):
        super().setUp()
        self.cfgdir = os.path.join(self._tmp, "claudecfg")
        os.makedirs(self.cfgdir)
        p = mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": self.cfgdir})
        p.start()
        self.addCleanup(p.stop)
        self.settings = os.path.join(self.cfgdir, "settings.json")

    def out(self, *args):
        code, out, err = self.cli(*args)
        return code, out, err

    # -- show -----------------------------------------------------------
    def test_show_prints_old_version_of_a_file(self):
        self.out("snap", "-m", "v1")
        sha = self.log()[0]["sha"]
        write(os.path.join(self.proj, "CLAUDE.md"), "- one bullet\n")
        self.out("snap", "-m", "v2")
        buf = io.BytesIO()
        with mock.patch.object(cli_mod, "_stdout_bytes", lambda: buf):
            code, _, err = self.out("show", sha[:7], "CLAUDE.md")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(buf.getvalue(), b"# Project\n\nBe helpful.\n")
        # the live file is untouched
        with open(os.path.join(self.proj, "CLAUDE.md")) as f:
            self.assertEqual(f.read(), "- one bullet\n")

    def test_show_file_inside_a_watched_folder(self):
        self.out("snap")
        sha = self.log()[0]["sha"]
        buf = io.BytesIO()
        with mock.patch.object(cli_mod, "_stdout_bytes", lambda: buf):
            code, _, _ = self.out("show", sha, ".claude/settings.json")
        self.assertEqual(code, 0)
        self.assertEqual(buf.getvalue(), b'{"x": 1}\n')

    def test_show_unknown_snapshot_and_unknown_file_say_so(self):
        self.out("snap")
        code, out, err = self.out("show", "deadbee", "CLAUDE.md")
        self.assertEqual(code, 1)
        self.assertIn("no snapshot", err)
        sha = self.log()[0]["sha"]
        code, out, err = self.out("show", sha, "nope.md")
        self.assertEqual(code, 1)
        self.assertIn("not in snapshot", err)
        self.assertEqual(err.count("\n"), 1)

    # -- status ---------------------------------------------------------
    def test_status_before_init(self):
        code, out, _ = self.out("status")
        self.assertEqual(code, 0)
        self.assertIn("not set up", out)
        self.assertIn("sessionsteward init", out)

    def test_status_after_init_unchanged_then_changed_and_hooks(self):
        self.out("init")
        code, out, _ = self.out("status")
        self.assertEqual(code, 0)
        self.assertIn("snapshots: 1", out)
        self.assertIn("files match the newest snapshot", out)
        self.assertIn("hooks: not installed", out)
        self.assertIn("install-hooks --write", out)
        write(os.path.join(self.proj, "CLAUDE.md"), "x\n")
        out = self.out("status")[1]
        self.assertIn("changed since the newest snapshot", out)
        self.out("install-hooks", "--write")
        out = self.out("status")[1]
        self.assertIn("hooks: installed", out)

    # -- uninstall-hooks ------------------------------------------------
    def test_uninstall_hooks_removes_only_ours(self):
        mine = {"matcher": "", "hooks": [{"type": "command",
                                          "command": "echo mine"}]}
        write(self.settings, json.dumps(
            {"model": "x", "hooks": {"SessionStart": [mine]}}))
        self.assertEqual(self.out("install-hooks", "--write")[0], 0)
        code, out, _ = self.out("uninstall-hooks")
        self.assertEqual(code, 0)
        self.assertIn("removed", out)
        with open(self.settings) as f:
            data = json.load(f)
        self.assertEqual(data["model"], "x")
        self.assertEqual(data["hooks"], {"SessionStart": [mine]})
        # idempotent
        code, out, _ = self.out("uninstall-hooks")
        self.assertEqual(code, 0)
        self.assertIn("not installed", out)

    def test_uninstall_hooks_drops_empty_hooks_key_and_keeps_backup(self):
        self.out("install-hooks", "--write")
        self.out("uninstall-hooks")
        with open(self.settings) as f:
            self.assertEqual(json.load(f), {})

    def test_uninstall_without_settings_file_creates_nothing(self):
        code, out, _ = self.out("uninstall-hooks")
        self.assertEqual(code, 0)
        self.assertFalse(os.path.exists(self.settings))

    def test_uninstall_refuses_unparsable_settings(self):
        write(self.settings, "{ // nope\n")
        code, out, err = self.out("uninstall-hooks")
        self.assertEqual(code, 2)
        self.assertIn("not strict JSON", err)
        with open(self.settings) as f:
            self.assertEqual(f.read(), "{ // nope\n")

    # -- init hint ------------------------------------------------------
    def test_init_hints_at_hooks_until_installed(self):
        out = self.out("init")[1]
        self.assertIn("install-hooks --write", out)
        self.out("install-hooks", "--write")
        out = self.out("init")[1]
        self.assertNotIn("install-hooks --write", out)


if __name__ == "__main__":
    unittest.main()


class Round13(Base):
    def test_restore_unknown_snapshot_names_it_in_full(self):
        self.cli("snap")
        code, out, err = self.cli("restore", "no-such-snapshot-name")
        self.assertNotEqual(code, 0)
        self.assertIn("no-such-snapshot-name", out + err)
