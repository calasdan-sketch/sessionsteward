# Changelog

## 0.1.7 - 2026-12-24

**Security release. After upgrading, run `sessionsteward install-hooks --write`
once**; it rewrites the hooks in place. `status` says `UNSAFE` until you do.

- Security: the hooks ran `python -m sessionsteward`, which imports from the
  project folder first, so a cloned repository could run its own code at session
  start. They now call the installed command by absolute path.
- Security (Windows): `git` was looked up in the current folder before `PATH`,
  so a project holding a `git.exe` could have it run. It is now taken from
  `PATH` only.
- Security: a link or junction that leads outside a watched folder
  (`.claude/out -> ~/.ssh`) is no longer copied into the store. Behaviour
  change: if you link commands or skills in from elsewhere, turn it back on with
  `watch --follow-links`. Link loops no longer multiply a snapshot, and one
  snapshot copies at most 500 MB (`SESSIONSTEWARD_MAX_SNAPSHOT_MB`).
- `undo` and `restore` no longer move what a snapshot cannot hold
  (`node_modules`, `.venv`, a skill's own `.git`, oversized files) to the trash.
- A failed `precompact` hook exits 1 instead of 2, which Claude Code reads as
  "do not compact". The hooks have a 60 second timeout.
- The auto-memory folder is found when the project path has two spellings
  (macOS `/var` and `/private/var`, Windows short names).
- `diff` accepts only snapshot ids and `HEAD`.
- A leftover `index.lock` is cleared after 2 minutes instead of 10.

## 0.1.6 - 2026-12-24

- Fixed: a snapshot that was cut off left git's `index.lock` behind, and every
  later snapshot failed on it. A lock older than 10 minutes is now cleared, and
  a git call that times out cleans up after itself (lock, copies, loose objects).
- Login files (`.credentials.json*`) are never put in a snapshot, not even when
  named with `watch --add`. A restore leaves the live one in place.
- With the home directory as the project, `.claude` is Claude Code's own folder
  (transcripts, plugins, caches) and is no longer copied whole. Its `CLAUDE.md`
  and memory folder still are; `watch --add .claude/rules` adds a part of it.
- The source package now holds the test helpers, so its tests run.
- `status` says when the last save failed or did not finish, and no longer
  advises `init` when the store exists but this project has no snapshot yet.

## 0.1.5 - 2026-11-27

- `restore` / `undo` with an unknown snapshot name now repeats the name as typed in full. Before it cut the name to 7 characters (`no such snapshot: yesterd`).

## 0.1.4 - 2026-11-27

- Docs: branded README with a banner, a real demo transcript, a "Limits up front" section that says snapshots hold memory files verbatim (a pasted secret persists), and project URLs in the package metadata. The `--help` scope note now says Monomem (was OneMemory).
- New `status`: one screen with the snapshot count, whether your files changed
  since the newest snapshot, what is watched, and whether the hooks are
  installed (with the command to fix it).
- New `show <sha> <path>`: print one file as an old snapshot held it, without
  restoring anything (pipe it to `diff` or a file). Works for files inside a
  watched folder (`.claude/settings.json`).
- New `uninstall-hooks`: removes only the hooks `install-hooks --write` added
  (settings.json.bak is kept; your own hooks and other settings are untouched;
  an unreadable settings file is refused and left alone).
- `init` now says when the hooks are not installed yet and prints the command.

- Fixed: the `diff` message for binary or mode-only changes lost its closing
  `)`.
- `diet`: block-level HTML comments in `CLAUDE.md` / `CLAUDE.local.md` are not
  counted (the Claude Code memory docs say they are stripped before injection;
  comments inside code fences are kept). Lines inside code fences still count
  toward the total but are no longer reported as duplicates.
- Without `--root`, the project is `$CLAUDE_PROJECT_DIR` (if set), else the git
  top level of the current directory, else the current directory; so hooks and
  commands work from a subdirectory. A warning on stderr says when that
  folder has no `CLAUDE.md`, `AGENTS.md` or `.claude`. Explicit `--root` is
  unchanged.
- Long Windows paths: a `\\?\` prefix on a watched path (config, `watch
  --add`) is stripped, git runs with `core.longpaths=true`, and a watched entry
  that cannot be copied is reported by name (with its path length and the
  `LongPathsEnabled` hint) while the other entries are snapshotted.
- `undo [path...]` and `restore <sha> [path...]` restore only the named
  watched entries (names as `log` shows them); an unknown path exits 2 and
  changes nothing.
- `undo`/`restore` replace a directory that sits where the snapshot has a file
  (and the reverse) by moving it to the trash, instead of reporting
  "Permission denied".
- `diff` prints a `## name  (+a/-b)` header before each changed file.
- `diet`: duplicates ignore lines with no letter or digit (table rules, dash
  lines, banners), need 20 characters after normalising (was 40 raw), are
  shown without the list marker, and the saved figure is counted on the
  normalised text.
- `undo --steps` and `log --limit` reject 0 and negative numbers (exit 2);
  `--help` is ASCII-only.
- README: hook and `diet` examples match the real output.

- `CLAUDE_CONFIG_DIR` is now honoured for the user-level `CLAUDE.md` and for
  the `settings.json` that `install-hooks --write` merges into (it already
  was for the auto-memory directory).
- `snap` and `precompact` take `--quiet` (no success line; guard warnings and
  errors still print). The installed hooks use it, so a normal hook run adds
  nothing to Claude's context. Hooks written by earlier versions still work.
- Messages use ASCII ` - ` instead of an em dash.
- The snapshots repo is repacked after a snapshot once it holds more than 500
  loose objects; new `gc` command (`git gc --prune=now`). History is kept.
- `diet`: follows `@imports` (up to 4 hops, as the Claude Code docs say);
  counts only the loaded part of `MEMORY.md` (200 lines / 25KB); lists
  path-scoped rules (`paths:` frontmatter) as on-demand; duplicate detection
  ignores list markers and catches repeats within a file, and reports the
  recoverable chars; file names are short; the ` ...` after a dupe line only
  appears when it was cut.
- `snap` and `init` note `@imported` files that are not watched.
- Tests: the composed/decomposed name test is skipped where the lookup
  emulation cannot fold Unicode composition (Windows).
