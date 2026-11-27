"""Context diet: what's eating the agent's context window.

Reports per-file sizes of the watched files Claude Code actually loads
into context — CLAUDE.md / CLAUDE.local.md / AGENTS.md, `.claude/rules/`
(and `~/.claude/rules/`) markdown, the files they `@import`, and the
auto-memory index MEMORY.md —
and finds duplicated content across them (the same instructions pasted
into CLAUDE.md and a rules file). Settings, commands, hooks and other
files under .claude/ are watched for undo but are not context, so they
are not counted.
"""

from __future__ import annotations

import os
import re
from collections import Counter

from . import core as core_mod

MIN_LINE_LEN = 20  # ignore short (normalized) lines when hunting duplicates

# Files loaded into context at session start (per the Claude Code memory
# docs). Skills/commands and memory topic files load on demand only.
CONTEXT_NAMES = {"CLAUDE.md", "CLAUDE.local.md", "AGENTS.md", "MEMORY.md"}

# Claude Code docs (code.claude.com/docs/en/memory): "The first 200 lines of
# MEMORY.md, or the first 25KB, whichever comes first, are loaded"; imports
# recurse "with a maximum depth of four hops".
MEMORY_MAX_LINES = 200
MEMORY_MAX_BYTES = 25 * 1024
MAX_IMPORT_HOPS = 4

_FENCE = re.compile(r"^\s*(```|~~~)")
_CODE_SPAN = re.compile(r"`[^`\n]*`")
_IMPORT = re.compile(r"(?:^|(?<=[\s(]))@([^\s)\]>,;]+)")
_BULLET = re.compile(r"^(?:[-*+]|\d+\.)\s+")


def loads_into_context(path: str) -> bool:
    return os.path.basename(path) in CONTEXT_NAMES or _in_rules(path)


def _in_rules(path: str) -> bool:
    parents = os.path.dirname(path).replace(os.sep, "/").split("/")
    return os.path.basename(path).endswith(".md") and "rules" in parents


def _read_text(path: str) -> str | None:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return None


def _is_path_scoped(path: str, text: str) -> bool:
    """A rules file whose YAML frontmatter (first 20 lines) has `paths:`
    loads on demand, not at startup."""
    if not _in_rules(path):
        return False
    head = text.splitlines()[:20]
    if not head or head[0].strip() != "---":
        return False
    for ln in head[1:]:
        if ln.strip() == "---":
            return False
        if re.match(r"paths\s*:", ln):
            return True
    return False


def _import_paths(path: str, text: str) -> list[str]:
    """Existing regular files `@imported` by text, outside code."""
    out, in_fence = [], False
    for ln in text.splitlines():
        if _FENCE.match(ln):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        for m in _IMPORT.finditer(_CODE_SPAN.sub("", ln)):
            tok = m.group(1).rstrip(".:!?")
            if tok.startswith("~/"):
                cand = os.path.expanduser(tok)
            elif os.path.isabs(tok):
                cand = tok
            else:
                cand = os.path.join(os.path.dirname(path), tok)
            cand = os.path.normpath(cand)
            if os.path.isfile(cand):
                out.append(cand)
    return out


def _key(path: str) -> str:
    return os.path.normcase(os.path.realpath(path))


def collect(project_root: str) -> tuple[int, list[str], dict[str, str]]:
    """(number of watched files, context files, {imported file: first
    importer}). Imports are followed up to MAX_IMPORT_HOPS; cycles and
    repeats are skipped; path-scoped rules import nothing at startup."""
    paths = core_mod.watched_paths(project_root)
    files = list(core_mod.iter_files(paths))  # honours IGNORE_PATTERNS
    context = [fp for fp in files if loads_into_context(fp)]
    seen = {_key(fp) for fp in context}
    imported: dict[str, str] = {}
    queue = [(fp, 0) for fp in context]
    while queue:
        fp, hops = queue.pop(0)
        text = _read_text(fp)
        if text is None or hops >= MAX_IMPORT_HOPS or _is_path_scoped(fp, text):
            continue
        for cand in _import_paths(fp, text):
            if _key(cand) not in seen:
                seen.add(_key(cand))
                imported[cand] = fp
                queue.append((cand, hops + 1))
    return len(files), context, imported


def _name(path: str, project_root: str) -> str:
    """The name `log` and the shrink guard use for a path."""
    return core_mod.display_rel(core_mod._rel(os.path.abspath(path), project_root))


def unwatched_imports(project_root: str) -> list[str]:
    """Names of @imported files that no watch-list entry covers."""
    _, _, imported = collect(project_root)
    watched = [os.path.abspath(p) for p in core_mod.watched_paths(project_root)]
    return [
        _name(fp, project_root)
        for fp in imported
        if not any(core_mod._inside(os.path.abspath(fp), w) for w in watched)
    ]


def _loaded_part(text: str) -> str:
    """The part of MEMORY.md Claude Code loads at session start."""
    kept = "".join(text.splitlines(keepends=True)[:MEMORY_MAX_LINES])
    raw = kept.encode("utf-8")
    if len(raw) > MEMORY_MAX_BYTES:
        kept = raw[:MEMORY_MAX_BYTES].decode("utf-8", errors="ignore")
    return kept


def _strip_block_comments(text: str) -> str:
    """Drop block-level HTML comments (a line starting with `<!--`, one or
    many lines), outside code fences. An unclosed comment is kept."""
    out, in_fence, lines, i = [], False, text.splitlines(keepends=True), 0
    while i < len(lines):
        ln = lines[i]
        if _FENCE.match(ln):
            in_fence = not in_fence
        elif not in_fence and ln.lstrip().startswith("<!--"):
            j = i
            first = ln.lstrip()[4:]
            while "-->" not in (first if j == i else lines[j]):
                j += 1
                if j == len(lines):
                    break
            if j < len(lines):
                rest = (first if j == i else lines[j]).split("-->", 1)[1]
                if rest.strip():
                    out.append(rest)
                i = j + 1
                continue
        out.append(ln)
        i += 1
    return "".join(out)


def analyze(project_root: str, top_dupes: int = 10) -> dict:
    n_files, context, imported = collect(project_root)
    per_file, on_demand = [], []
    dupe_lines: dict[str, dict] = {}
    for fp in [*context, *imported]:
        text = _read_text(fp)
        if text is None:
            continue
        name = _name(fp, project_root)
        if _is_path_scoped(fp, text):
            on_demand.append(name)
            continue
        entry = {"path": fp, "name": name, "lines": len(text.splitlines())}
        if os.path.basename(fp) == "MEMORY.md":
            text = _loaded_part(text)
            entry["not_loaded_lines"] = entry["lines"] - len(text.splitlines())
        # Claude Code docs (code.claude.com/docs/en/memory): "Block-level HTML
        # comments (`<!-- maintainer notes -->`) in CLAUDE.md files are
        # stripped before the content is injected into Claude's context."
        # "Comments inside code blocks are preserved."
        if os.path.basename(fp).startswith("CLAUDE"):
            text = _strip_block_comments(text)
        entry["chars"] = len(text)
        if fp in imported:
            entry["imported_by"] = _name(imported[fp], project_root)
        per_file.append(entry)
        in_fence = False
        for ln in text.splitlines():
            if _FENCE.match(ln):
                in_fence = not in_fence
                continue
            if in_fence:  # loaded, but not a duplicate instruction
                continue
            key = " ".join(_BULLET.sub("", ln.strip()).split()).lower()
            # no letter or digit: a table rule, a dash line, a banner
            if len(key) >= MIN_LINE_LEN and re.search(r"[^\W_]", key):
                d = dupe_lines.setdefault(
                    key,
                    {
                        "line": _BULLET.sub("", ln.strip()),
                        "key": key,
                        "by_file": Counter(),
                    },
                )
                d["by_file"][name] += 1
    dupes = []
    for d in dupe_lines.values():
        copies = sum(d["by_file"].values())
        if copies > 1:
            dupes.append(
                {
                    "line": d["line"][:100],
                    "truncated": len(d["line"]) > 100,
                    "files": sorted(d["by_file"]),
                    "by_file": dict(d["by_file"]),
                    "count": copies,
                    "saved": (copies - 1) * len(d["key"]),
                }
            )
    dupes.sort(key=lambda d: (-d["saved"], d["line"]))
    per_file.sort(key=lambda f: -f["chars"])
    return {
        "files": per_file,
        "total_chars": sum(f["chars"] for f in per_file),
        "duplicates": dupes[:top_dupes],
        "n_duplicates": len(dupes),
        "duplicate_chars": sum(d["saved"] for d in dupes),
        "on_demand": sorted(on_demand),
        "n_not_context": n_files - len(context),
    }


def render(report: dict) -> str:
    lines = [
        "\n# Context diet\n",
        f"Files loaded into context: {len(report['files'])}, "
        f"total ~{report['total_chars']:,} chars "
        f"(~{report['total_chars'] // 4:,} tokens)",
    ]
    if report.get("n_not_context"):
        lines.append(
            f"({report['n_not_context']} other watched file(s) - "
            f"settings, commands, hooks - are not loaded into "
            f"context and are not counted)"
        )
    if report.get("on_demand"):
        lines.append(
            "On-demand (path-scoped, not in the total): "
            + ", ".join(report["on_demand"])
        )
    lines += ["", "## Biggest files", "| file | chars | lines |", "|---|---|---|"]
    for f in report["files"][:10]:
        label = f"`{f['name']}`"
        if f.get("imported_by"):
            label += f" (imported by {f['imported_by']})"
        lines.append(f"| {label} | {f['chars']:,} | {f['lines']} |")
    for f in report["files"]:
        if f.get("not_loaded_lines"):
            lines.append(
                f"\n{f['name']}: {f['not_loaded_lines']} lines past "
                f"the cap are NOT loaded; move detail to topic files"
            )
    lines.append("")
    if report["duplicates"]:
        lines.append(f"## Duplicated content ({report['n_duplicates']} lines repeated)")
        lines.append(
            f"{report['duplicate_chars']:,} duplicate chars "
            f"(~{report['duplicate_chars'] // 4:,} tokens) "
            f"recoverable"
        )
        for d in report["duplicates"]:
            lines.append(
                f"- _{d['line']}_{' ...' if d['truncated'] else ''}"
                f" (saves {d['saved']:,} chars)"
            )
            for fp in d["files"]:
                n = d["by_file"][fp]
                lines.append(f"  - `{fp}`" + (f" x{n}" if n > 1 else ""))
    else:
        lines.append("No significant duplication across context files.")
    lines.append("")
    return "\n".join(lines)
