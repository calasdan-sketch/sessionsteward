"""Round-11 tests (expert round 3): diff binary message, diet comments and
fenced duplicates. Temp dirs only."""
from __future__ import annotations

import io
import os
import unittest
from contextlib import redirect_stdout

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


class TestRound11(Base):
    def put(self, rel, text):
        write(os.path.join(self.proj, rel), text)

    def run_cli(self, *args):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = cli_mod.main(["--root", self.proj, *args])
        return code, buf.getvalue()

    def test_diff_binary_message_closed_and_identical(self):
        b = os.path.join(self.proj, ".claude", "b.bin")
        write(b, b"\x00\x01", binary=True)
        self.assertEqual(self.run_cli("snap")[0], 0)
        write(b, b"\x00\x02\x03", binary=True)
        self.assertEqual(self.run_cli("snap")[0], 0)
        self.assertEqual(self.run_cli("diff"),
                         (0, "(no line changes - binary files or file "
                             "modes only)\n"))
        sha = core_mod.log(1, project_root=self.proj)[0]["sha"]
        self.assertEqual(self.run_cli("diff", sha, sha),
                         (0, "(no changes)\n"))

    def test_block_comments_not_counted_or_duplicated(self):
        c = "<!-- maintainer note that is long enough to count -->\n"
        fenced = "```\n" + c + "```\n"
        self.put("CLAUDE.md", c + c + "<!--\nmulti line\nnote\n-->\n"
                 + fenced + "keep this line\n")
        rep = diet_mod.analyze(self.proj)
        self.assertEqual(rep["n_duplicates"], 0)
        self.assertEqual(rep["files"][0]["chars"],
                         len(fenced + "keep this line\n"))

    def test_fenced_lines_not_duplicates(self):
        code = "run the build script with flags now\n"
        prose = "always run the full test suite first\n"
        self.put("CLAUDE.md", f"```\n{code}{code}```\n{prose}{prose}")
        rep = diet_mod.analyze(self.proj)
        self.assertEqual([d["line"] for d in rep["duplicates"]],
                         [prose.strip()])
        self.assertEqual(rep["duplicate_chars"], len(prose.strip()))


if __name__ == "__main__":
    unittest.main()
