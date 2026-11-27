"""Round-9 tests (expert round 1): CLAUDE_CONFIG_DIR, --quiet hooks, repack
and gc, @imports in diet, MEMORY.md cap, path-scoped rules, duplicate
detection. Temp dirs only (hermetic Base from the round-5 tests)."""

from __future__ import annotations

import os
import unittest
from unittest import mock

try:
    from . import _isolate  # noqa: F401
except ImportError:
    import _isolate  # noqa: F401

from sessionsteward import core as core_mod
from sessionsteward import diet as diet_mod

try:
    from .test_round5_fixes import Base, write
except ImportError:
    from test_round5_fixes import Base, write


class TestConfigDir(Base):
    def test_hooks_and_user_memory_follow_claude_config_dir(self):
        cfg = os.path.join(self._tmp, "cfg")
        os.environ["CLAUDE_CONFIG_DIR"] = cfg
        write(os.path.join(cfg, "CLAUDE.md"), "user memory in cfg\n")
        self.assertEqual(self.cli("install-hooks", "--write")[0], 0)
        self.assertTrue(os.path.isfile(os.path.join(cfg, "settings.json")))
        self.assertFalse(
            os.path.exists(os.path.join(self._home, ".claude", "settings.json"))
        )
        self.assertEqual(self.cli("init")[0], 0)
        manifest = core_mod._manifest_at("HEAD")
        self.assertIn(os.path.join(cfg, "CLAUDE.md"), list(manifest["files"].values()))
        self.assertIn("~/.claude/CLAUDE.md", manifest["watch"])

    def test_unset_means_home_claude(self):
        self.assertEqual(self.cli("install-hooks", "--write")[0], 0)
        self.assertTrue(
            os.path.isfile(os.path.join(self._home, ".claude", "settings.json"))
        )


class TestQuiet(Base):
    def test_quiet_prints_nothing_but_guard_still_warns(self):
        big = os.path.join(self.proj, "CLAUDE.md")
        write(big, "x" * 2000 + "\n")
        self.cli("init")
        write(big, "x\n")
        code, out, err = self.cli("snap", "--quiet")
        self.assertEqual(code, 0)
        self.assertIn("guard", out)
        self.assertNotIn("snapshot ", out)
        write(big, "x\ny\n")
        code, out, err = self.cli("snap", "--quiet")
        self.assertEqual((code, out), (0, ""))
        write(big, "x\ny\nz\n")
        code, out, err = self.cli("precompact", "--quiet")
        self.assertEqual((code, out), (0, ""))

    def test_hooks_use_quiet_and_old_hooks_are_rewritten(self):
        self.assertIn("--quiet", core_mod.HOOK_PRECOMPACT_CMD)
        self.assertIn("--quiet", core_mod.HOOK_SESSIONSTART_CMD)
        old = {
            "hooks": {
                "PreCompact": [
                    {
                        "matcher": "",
                        "hooks": [
                            {"type": "command", "command": "sessionsteward precompact"}
                        ],
                    }
                ]
            }
        }
        merged = core_mod.merge_hooks(old)
        cmds = core_mod._hook_commands(merged["hooks"]["PreCompact"])
        self.assertEqual(cmds, [core_mod.HOOK_PRECOMPACT_CMD])


class TestRepack(Base):
    def count(self):
        out = core_mod._git(core_mod.REPO_DIR, "count-objects", "-v")
        return {
            k: int(v)
            for k, _, v in (ln.partition(": ") for ln in out.splitlines())
            if v.strip().isdigit()
        }

    def test_auto_repack_and_gc_keep_history(self):
        claude = os.path.join(self.proj, "CLAUDE.md")
        with mock.patch.object(core_mod, "REPACK_LOOSE", 5):
            self.cli("init")
            for i in range(6):
                write(claude, f"version {i}\n")
                self.assertEqual(self.cli("snap", "-m", f"v{i}")[0], 0)
        c = self.count()
        self.assertGreaterEqual(c["packs"], 1)
        self.assertLess(c["count"], 5)
        self.assertEqual(self.cli("gc")[0], 0)
        write(claude, "clobbered\n")
        self.assertEqual(self.cli("undo", "--steps", "3")[0], 0)
        with open(claude, encoding="utf-8") as f:
            self.assertEqual(f.read(), "version 3\n")


class TestDiet(Base):
    def put(self, rel, text):
        write(os.path.join(self.proj, rel), text)

    def names(self, report):
        return {f["name"]: f for f in report["files"]}

    def test_imports_followed_counted_and_noted(self):
        write(os.path.join(self._home, "x.md"), "home import\n" * 10)
        self.put("docs/big.md", "b" * 5000)
        self.put("CLAUDE.md", "See @docs/big.md and @~/x.md\n")
        rep = diet_mod.analyze(self.proj)
        files = self.names(rep)
        self.assertEqual(files["docs/big.md"]["imported_by"], "CLAUDE.md")
        self.assertIn("~/x.md", files)
        self.assertGreater(rep["total_chars"], 5000)
        self.assertIn("(imported by CLAUDE.md)", diet_mod.render(rep))
        code, out, _ = self.cli("snap")
        self.assertEqual(out.count("is @imported but not watched"), 2)
        self.assertIn("watch --add docs/big.md", out)
        self.assertNotIn("not watched", self.cli("snap", "--quiet")[1])

    def test_cycle_terminates_and_fenced_at_ignored(self):
        self.put("a.md", "@b.md\n")
        self.put("b.md", "@a.md\n")
        self.put("CLAUDE.md", "@a.md\n```\n@docs/nope.md\n```\n`@c.md`\n")
        self.put("c.md", "c\n")
        rep = diet_mod.analyze(self.proj)
        self.assertEqual(sorted(self.names(rep)), ["CLAUDE.md", "a.md", "b.md"])

    def test_memory_cap_and_path_scoped_rules(self):
        slug = core_mod._project_slug(os.path.abspath(self.proj))
        mem = os.path.join(self._home, ".claude", "projects", slug, "memory")
        write(
            os.path.join(mem, "MEMORY.md"), "".join(f"- line {i}\n" for i in range(250))
        )
        self.put(
            ".claude/rules/scoped.md", '---\npaths: ["src/**"]\n---\nonly for src\n'
        )
        rep = diet_mod.analyze(self.proj)
        entry = [f for f in rep["files"] if f["path"].endswith("MEMORY.md")][0]
        self.assertEqual(entry["not_loaded_lines"], 50)
        self.assertEqual(entry["chars"], sum(len(f"- line {i}\n") for i in range(200)))
        self.assertEqual(rep["on_demand"], [".claude/rules/scoped.md"])
        self.assertNotIn(".claude/rules/scoped.md", self.names(rep))
        text = diet_mod.render(rep)
        self.assertIn("50 lines past the cap are NOT loaded", text)
        self.assertIn("On-demand (path-scoped", text)

    def test_duplicates_normalised_in_file_and_savings(self):
        line = "Always run the full test suite before you claim success."
        self.put("CLAUDE.md", f"* {line}\n{line}\n")
        self.put(".claude/rules/a.md", f"{line}\n")
        rep = diet_mod.analyze(self.proj)
        self.assertEqual(rep["n_duplicates"], 1)
        d = rep["duplicates"][0]
        self.assertEqual(d["count"], 3)
        self.assertEqual(d["saved"], 2 * len(line.lower()))
        self.assertEqual(d["by_file"]["CLAUDE.md"], 2)
        text = diet_mod.render(rep)
        self.assertIn("duplicate chars", text)
        self.assertNotIn(" ...", text)
        self.assertNotIn(self.proj, text)
        self.assertIn("`CLAUDE.md`", text)

    def test_render_has_no_absolute_path(self):
        self.put("CLAUDE.md", "Some instructions that are long enough.\n")
        self.assertNotIn(str(self.proj), diet_mod.render(diet_mod.analyze(self.proj)))

    def test_truncated_dupe_line_gets_ellipsis(self):
        line = "w " * 80
        self.put("CLAUDE.md", line + "\n" + line + "\n")
        self.assertIn(" ...", diet_mod.render(diet_mod.analyze(self.proj)))


class TestAsciiMessages(unittest.TestCase):
    def test_no_non_ascii_in_user_facing_strings(self):
        import re

        here = os.path.dirname(os.path.dirname(__file__))
        for name in ("cli.py", "core.py"):
            with open(
                os.path.join(here, "sessionsteward", name), encoding="utf-8"
            ) as f:
                for n, ln in enumerate(f, 1):
                    code = ln.split("#")[0]
                    if re.search(
                        r"(print|raise|_warn|_fail)\(.*[^\x00-\x7f]", code
                    ) or re.search(r'^\s*f?"[^"]*[^\x00-\x7f]', code):
                        self.fail(f"{name}:{n}: {ln.strip()}")


if __name__ == "__main__":
    unittest.main()
