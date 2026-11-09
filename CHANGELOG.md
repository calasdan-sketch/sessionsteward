# Changelog

## Unreleased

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
