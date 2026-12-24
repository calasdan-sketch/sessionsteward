<!-- Image URLs are absolute on purpose: GitHub resolves relative paths, PyPI does not. -->
![sessionsteward: Undo for CLAUDE.md and your agent memory files.](https://raw.githubusercontent.com/calasdan-sketch/sessionsteward/main/docs/brand/sessionsteward-banner.png)

**Undo for CLAUDE.md: sessionsteward saves your agent memory files as git snapshots and brings them back with one command.**

```bash
pip install git+https://github.com/calasdan-sketch/sessionsteward && sessionsteward init
```

Needs Python 3.10 or newer and git. Nothing else to install.

Real output from a throwaway project and home folder (the snapshots path is shortened; an agent overwrites `CLAUDE.md`, then `undo`):

```text
$ sessionsteward init
snapshots repo: ~/.sessionsteward/snapshots
watching: CLAUDE.md, CLAUDE.local.md, .claude, AGENTS.md, ~/.claude/CLAUDE.md, ~/.claude/projects/<project>/memory
snapshot 406ef79 (initial)
add more: sessionsteward watch --add <path>
next: sessionsteward install-hooks --write   (snapshots on every session start and before compaction)
$ # the agent overwrites CLAUDE.md with one bullet
$ sessionsteward undo
undone 1 step(s) -> 406ef79  initial snapshot
  restored CLAUDE.md
$ cat CLAUDE.md
# Rules
- Always run the full test suite before you claim success.
- Never touch the payments module.
- Use pnpm, not npm.
```

- **Instant undo.** Every snapshot is a commit in a private git repo on your machine (`~/.sessionsteward/snapshots`). `undo` steps back one snapshot, `restore <sha>` goes to a specific one, and every undo can itself be undone.
- **Snapshots on their own.** `install-hooks --write` adds Claude Code hooks, so a snapshot is taken at every session start and before compaction. `watch` can also snapshot on change.
- **Warns when a file shrinks.** If a watched file loses more than half its size, or disappears, `snap`, `log` and the other commands flag it and tell you to run `undo`. `diet` shows what is eating your context window.

[![CI](https://github.com/calasdan-sketch/sessionsteward/actions/workflows/ci.yml/badge.svg)](https://github.com/calasdan-sketch/sessionsteward/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/sessionsteward)](https://pypi.org/project/sessionsteward/)
![License](https://img.shields.io/badge/license-MIT-blue)
![Python](https://img.shields.io/badge/python-%3E%3D3.10-blue)

---

## Quickstart

```bash
sessionsteward init                      # one-time: snapshots repo + first snapshot
sessionsteward install-hooks --write     # snapshot on every Claude Code session start and before compaction
sessionsteward status                    # one screen: snapshots, changes since the last one, hooks
sessionsteward undo                      # the agent clobbered CLAUDE.md? back it comes
```

Run `sessionsteward --help` for every command. To go back from the hooks: `sessionsteward uninstall-hooks`.

## Limits up front

- It protects agent *memory and instruction files* (`CLAUDE.md`, `.claude/`, `AGENTS.md`, `~/.claude/CLAUDE.md`, Claude Code's auto-memory directory), not your source code. Use git for that.
- Snapshots are taken at session start, before compaction, on `snap` and while `watch` runs. An edit made and clobbered between two snapshots is not recoverable.
- It does not rewind the conversation.
- **Snapshots store your memory files verbatim, so a secret pasted into one of them is kept in the snapshots repo too**, even after you delete it from the live file. The store is readable by you alone on Linux and macOS (mode 0700); on Windows it inherits your profile's permissions. Keep secrets out of `CLAUDE.md`, or delete the folder `~/.sessionsteward` if one slips in (that removes every snapshot).
- Scope: session *ops* (snapshots, undo, compaction guard), not memory *storage*; that is Monomem's job. Claude Code's own `/rewind` only tracks files Claude edited in the current session and misses Bash-made and outside edits ([checkpointing docs](https://code.claude.com/docs/en/checkpointing)); sessionsteward fills that gap for memory files.

Details for every command, the shrink guard, restore rules, Windows and macOS notes, hooks and the context diet follow below.

## Install (details)

Zero dependencies — Python 3.10+ stdlib only (uses your system's git; if
git is missing every command says so in one line and exits 2).

```bash
pip install git+https://github.com/calasdan-sketch/sessionsteward
```

Or from a clone (console script `sessionsteward`):

```bash
git clone https://github.com/calasdan-sketch/sessionsteward && cd sessionsteward
pip install .
```

pip installs the `sessionsteward` command on every OS. Install it before
running `install-hooks`: the hooks call the installed package with the
interpreter you ran it from.

## Usage (all commands)

```bash
sessionsteward init                        # set up the snapshots repo + take the first snapshot
sessionsteward watch --add NOTES.md ~/x.md # watch extra paths (defaults stay watched)
sessionsteward watch --remove AGENTS.md    # stop watching a path, defaults included

sessionsteward status                      # one screen: snapshots, changed since last, hooks
sessionsteward show <sha> CLAUDE.md        # print an old version of one file (changes nothing)
sessionsteward uninstall-hooks             # remove the hooks install-hooks --write added (yours stay)

sessionsteward snap -m "before refactor"   # snapshot now
sessionsteward precompact                  # snapshot before compaction
sessionsteward watch [--interval SECONDS]  # daemon: auto-snapshot on change (polls every 5 s)

sessionsteward log                         # list snapshots (this project only, local time)
sessionsteward diff                        # what changed (e.g. what compaction dropped)
sessionsteward undo [path...]              # step back one snapshot (--steps N for more); with paths, only those entries
sessionsteward restore <sha> [path...]     # restore a specific snapshot (or only those entries)
sessionsteward gc                          # pack the snapshots repo (history is kept)
sessionsteward diet                        # what's eating the context window
sessionsteward install-hooks               # print Claude Code hooks JSON
sessionsteward install-hooks --write       # merge it into settings.json (~/.claude, or CLAUDE_CONFIG_DIR)
```

Watched by default: `CLAUDE.md`, `CLAUDE.local.md`, `.claude/`, `AGENTS.md`
(project root), `~/.claude/CLAUDE.md` (your user-level memory) and Claude
Code's auto-memory directory for the project,
`~/.claude/projects/<project>/memory/` (`MEMORY.md` + topic files), when it
exists — `<project>` is Claude Code's name for the repository (the path
with non-alphanumerics turned into `-`). `CLAUDE_CONFIG_DIR`, when set, is
honoured for exactly three things: that memory directory, the user-level
`CLAUDE.md` (the entry is still listed as `~/.claude/CLAUDE.md`) and the
`settings.json` that `install-hooks --write` merges into. Unset, all three
live in `~/.claude`.
If yours is not picked up, add it explicitly:
`sessionsteward watch --add ~/.claude/projects/<project>/memory`.
`watch --add` adds to that list — it never replaces it; `watch --remove`
drops a path, a default included. Paths may be project-relative, `~/…`
(`~\…` on Windows) or absolute, including files on another drive.
`watch --add` refuses what could never be snapshotted - the project root
itself (`.`), your home directory (`~`), the root of a drive and
sessionsteward's own folder (`~/.sessionsteward`), also when a link leads
there - with one `error:` line (exit 2) that says what to name instead, and
changes nothing. An entry like that already in `config.json` (older versions
accepted them, and every snap, undo and restore then failed) is skipped: each
command says so in one `warning:` line per entry on stderr, naming the
command that drops it (`sessionsteward watch --remove .`), and snapshots
everything else as usual.

**Shrink guard:** when a snapshot shows a watched file lost more than half
its size since the previous snapshot (the "compaction ate my CLAUDE.md"
case), or a watched file disappeared altogether, `snap`, `precompact`, the
`watch` daemon and `log` flag it:

```
$ sessionsteward log
b81d0e4  2026-10-16 09:12  auto: files changed
  ! guard: CLAUDE.md shrank 2412 -> 18 bytes (-99%) — `sessionsteward undo` to recover
2f0c9aa  2026-10-16 08:40  session start
```

`diff` prints every added (`+`) and removed (`-`) line between two snapshots
across all watched files, each file's lines under a `## name  (+a/-b)` header
(names as `log` shows them), at most 200 changed lines (it says how many more
there are); when the only differences have no lines to show
(a binary file, or just a file mode) it says `no line changes` instead of
`(no changes)`.

Files are named as you know them: project-relative (`CLAUDE.md`,
`.claude/rules/testing.md`), `~/.claude/CLAUDE.md`, or absolute. The
"`undo` to recover" hint appears only while your files *are* that
shrunken top snapshot; once you have restored, older entries point at the
snapshot that holds the previous version (`restore <sha>`) instead.

Safety rules: snapshots are byte-exact (CRLF stays CRLF whatever your git's
`core.autocrlf` or `.gitattributes` say); identical content is never
re-committed — it is compared with *this project's* newest snapshot, so two
hooks snapping the same state, or another project snapping in between,
don't bury the good one. After `undo`/`restore` your watched files *are*
the target snapshot: whatever is watched now but didn't exist in it is
moved to `~/.sessionsteward/trash/` — never deleted, **directories
included** — and a file that cannot be written (read-only, or a directory
now sits in its place), or a path that cannot be moved to the trash, is
reported as `skipped … (left untouched)` with exit code 1 while the rest is
restored (a directory that was moved to the trash and could not be replaced
is moved back, never left missing). Symlinks are never written
through: the link stays where it is, and when what is behind it differs
from the snapshot that is `skipped … is a symlink` (exit 1). A path added
with `watch --add` *after* a snapshot was taken is outside that snapshot's
scope — restoring it leaves the path alone and says so (`kept NOTES.md:
not watched when snapshot a3f9c21 was taken`); every snapshot records its
watch list for this.
The trash keeps the 20 most recently trashed entries (ordered by when they
were moved there, never by the age of the file, and never including what the
restore in progress has just put there); paths that are already at the
snapshot's state are left alone (`unchanged .claude`) rather than swapped.
**What a snapshot holds:** the bytes of every regular file under the watched
paths (bar the ignored names and the oversized files described below),
whether it is executable (a hook script comes back runnable) and, on Linux
and macOS, the group and other permission bits of every path that has fewer
of them than git's own modes give back (0644 for a file, 0755 for a folder
or an executable): a 0600 token file, a 0700 `.claude`. A restore gives a
path those bits, less any the live path has lost since, so it is never more
open than the snapshot recorded or than the path is now: a `.claude` (0700)
holding a `secret.json` (0600) comes back 0700 and 0600, also when the agent
had rewritten the file 0644. A path that is gone has nothing to be compared
with and gets the recorded bits. A snapshot taken before 0.1.3 recorded none:
there the live path's bits are the only limit, and a path that is gone comes
back 0644 or 0755.
Nothing else is recorded: not bits wider than that (a group-writable file
loses its group write bit when its folder is restored), not the owner's
bits (a restored folder or executable is rwx for you, any other file rw; a
file written in place keeps its owner bits), owners or timestamps;
not empty directories; not symlinks (a link is stored as the content behind
it, and a restore keeps a link that is in place but never recreates one that
is gone); not special files (a named pipe, socket or device is skipped,
never read - reading a pipe would block for ever - and a restore never
writes onto one: `skipped ... is not a regular file`); not the ignored names
or oversized files listed below; not what a link that leads outside the
watched folder points at. A restore replaces a watched directory as a whole and
then puts back whatever a snapshot cannot hold (`kept ...: not part of any
snapshot`), so a skill you cloned into `.claude/skills/` keeps its `.git`. A
change that only toggles
a file's executable bit or narrows its permissions is recorded by `snap`, but
`undo` does not revert it.
`log`/`diff`/`undo`/`restore` are scoped to the current project (`--root`; without it
`$CLAUDE_PROJECT_DIR` if set, else the git top level of the current
directory, else the current directory, with a warning on stderr when that has
no `CLAUDE.md`, `AGENTS.md` or `.claude`): snapshots record their project root (one repo is shared by
all your projects and the whole history is scanned, so another project's
snapshots never hide yours), and a `restore` of a snapshot from another
project is refused rather than clobbering your files.
`undo` steps back from wherever you are: because a restore leaves your
files equal to its target, after one undo (or a `restore <sha>`) they match
that snapshot, and the next `undo` continues from there instead of
bringing the undone state back (`--steps N` stops at the oldest snapshot
and says so). Undoing or restoring with unsaved changes — a state that
matches no snapshot — first snapshots it as `pre-undo`/`pre-restore`, so
every undo is reversible: redo is `restore` of that snapshot (or of the
snapshot you came from).

Every watched file is stored whatever git's ignore rules say: a global
ignore file, or a `.gitignore` inside `.claude/`, never hides one from a
snapshot (a snapshot that git left a mirrored file out of is not committed
at all: `error: snapshot incomplete`). Each snapshot also records whether a
watched path was a file or a directory, and `undo`/`restore` check the
snapshot against that list *before* they touch a single file: a snapshot
that cannot supply everything it lists (a torn one, as older versions could
commit when two snaps raced) is refused — `error: refusing to restore
snapshot …`, exit 1, nothing changed — instead of replacing a file with an
empty directory. Snapshots taken by 0.1.0 do not say file or directory; for
those a path with no stored content is refused only when restoring it would
replace live content.

**Windows and macOS (case-insensitive file systems).** A file or directory
renamed by case alone (`Notes.md` to `notes.md`) is snapshotted under its new
name. Git treats such a rename as the entry it already has - it keeps the
old-case path and never records the new one - so the snapshots repo's index
is rebuilt from the files being mirrored on every snapshot instead of being
updated in place. Version 0.1.1 (which refused every snapshot, `undo` and
`restore` after such a rename, leaving a clobbered CLAUDE.md unrecoverable)
left exactly that state behind; the next `snap` heals it, and a
SessionStart hook is enough.

A watch-list entry is recorded under the spelling the file system gives the
path, not the one that was typed. That covers `watch --add claude.md` for the
file `CLAUDE.md`; the default `~/.claude/CLAUDE.md` when the file is
`.claude/claude.md` (your home directory as the project); `watch --add
.claude/rules/style.md` for `Style.md` inside the watched `.claude`; a
folder entry in the other case (`.claude/Rules`); and an entry that names a
file by the case it had before it was renamed. Every name below the project
root (below your home directory for a path outside the project, below the
drive for any other) is matched with the names its folder lists, the way the
file system matches them, and replaced by the listed one. The project root
itself is left as given. Two entries that name one file are one entry, the
first in the list; two files that merely differ by case, on a file system
that allows it, stay two. Before 0.1.3 these cases made `init`, `snap`, `undo`
and `restore` fail with `snapshot incomplete ... (first:
files/.claude/CLAUDE.md)` until the entry was removed; the next `snap` now
heals a store they had wedged. If a snapshot is refused all the same for a
file that a watch-list entry names, the message names the entry and the
command that drops it (`sessionsteward watch --remove <entry>`). A snapshot
taken by an older version holds the spelling the list had: `undo` and
`restore` write the file in place under the name it has now (it is not moved
to the trash and written again under the other one), but the first
snapshot after the upgrade records the other spelling, so `diff` shows the
old-case name removed and the new one added, and the guard line calls the
old-case path `deleted`, as it does after any case-only rename.

The check that a snapshot holds every mirrored file compares names exactly -
a name that differs in case is a different file - apart from one allowance:
a name macOS keeps decomposed on disk (an accented letter as a letter plus a
combining mark) counts as the file git recorded in composed form. The
comparison of your files with a snapshot, which tells `undo`, `restore` and
`log` where you are, makes the same allowance (a file named that way would
otherwise look changed for ever, and `undo` would take an extra `pre-undo`
snapshot every time - seen with hand-made names, not on a Mac); two files
that differ only that way are still two, never taken for one. One
limit remains: a project is identified by its path as it is spelled, so the
same folder reached as `C:\Users\Alice\Proj` and as `c:\users\alice\proj` is two
projects with two histories (`undo` from the second says `nothing to
restore`); start sessionsteward from the same spelling every time, or pass
`--root`. The tests reproduce the rename on any OS by telling git to ignore
case, emulate the lookup of a path in another case, and run again on the file
system itself wherever the temp directory is case-insensitive; they have been
run on Linux over a case-insensitive FUSE mount (ciopfs), not on a Windows or
macOS machine, and the macOS allowance is tested with hand-made names only (a
decomposed name on disk, the composed one in the snapshot), never on a Mac.

**Your git setup stays out of it.** The snapshots repo is private, and
every git command sessionsteward runs names that repo outright (a broken
`.git` there is an error, never an excuse to use whatever repository your
home directory is) and drops the `GIT_*` environment variables that could
point git somewhere else (`GIT_DIR`, `GIT_INDEX_FILE`, ... - git sets
several of them for its own hooks and aliases) or stamp another identity on
a snapshot (`GIT_AUTHOR_*`, `GIT_COMMITTER_*`). On its own command line
only, it also overrides the parts of *your* git configuration that would
change a snapshot or stop one from being made: commit signing, hooks
(`core.hooksPath`, and hooks a template dir copies into a new repo), a
global ignore file, `core.fsmonitor`, automatic gc and colour. Your config
files are never edited, and the variables that only say where they live
(`GIT_CONFIG_GLOBAL`, `GIT_CONFIG_SYSTEM`, `GIT_CONFIG_NOSYSTEM`) or where
git's programs are (`GIT_EXEC_PATH`) are kept. `diff` prints a plain unified
diff whatever your colour, external-diff or rename settings are. A snapshots
repo whose first commit never happened (a failed `init`) is finished by the
next command; one git cannot read is reported - `error: the snapshots repo
... cannot be used`, exit 2 - and left alone.

**One writer at a time.** All your projects, hooks and the `watch` daemon
share one snapshots repo, so every command that writes (`init`, `snap`,
`precompact`, `undo`, `restore`, `watch --add/--remove`, and each snapshot
the daemon takes) first takes a lock — a file lock on
`~/.sessionsteward/steward.lock`, dropped by the operating system the
moment the process ends, even under `kill -9`, so it can never go stale.
A second command simply waits its turn (up to 30 seconds; set
`SESSIONSTEWARD_LOCK_TIMEOUT` to change that) and then fails with a one-line
`error: another sessionsteward is still working …`, exit 2. The `watch`
daemon polls every `--interval` seconds (5 unless you say otherwise; from 0.1
to 86400 - anything else, `nan` and `0` included, is a one-line
`error: --interval must be ...`, exit 2). It keeps going when a snapshot fails
(busy lock, a git hiccup, a file that vanished mid-copy): it prints a
`warning: … will retry` line on stderr and tries again on the next tick.
A snapshot whose `manifest.json` cannot be read (older versions could
commit one when two snaps raced) is skipped by `log`/`undo` instead of
breaking them for every project, and refused by `restore`.

Ignored on every snap and by the watch daemon: `*.log`, `*transcript*`,
`__pycache__`, `.git`, `node_modules` (transcripts would otherwise balloon
the snapshots repo) and - directories only, so a script called `build` is
kept - Python virtual environments (`.venv`, or any directory with a
`pyvenv.cfg`) and the `dist`, `build` and `target` directories that sit next
to a build manifest (`package.json`, `pyproject.toml`, `setup.py`,
`setup.cfg`, `Cargo.toml`, `pom.xml`, `build.gradle`, `build.gradle.kts`,
`build.sbt`, `CMakeLists.txt`, `Makefile`, `meson.build`, `go.mod` or
`tsconfig.json`); a `rules/build/` of yours is never left out because of its
name.

A file found inside a watched directory that is bigger than 10 MB is left out
too: `init`, `snap`, `precompact` and the `watch` daemon say so in one
`warning:` line on stderr that names it, and `SESSIONSTEWARD_MAX_FILE_MB`
changes the limit (`0` lifts it, and so does a number too big to count, such
as `1e305`). A file you name yourself with `watch --add` is never left out
for its size, even where it lies inside a watched folder, and is never
reported as left out; naming the folder does not name the files in it. One
snapshot copies at most 500 MB out of watched folders
(`SESSIONSTEWARD_MAX_SNAPSHOT_MB`, `0` = no cap) and goes at most 64 folders
deep; what does not fit is named in a `warning:` line. A restore leaves the
things left out where they are.

**Links.** A link (on Windows also a junction) inside a watched folder is
followed only while it stays inside that folder, and never in a loop. One that
leads outside (`.claude/out -> ~/.ssh`) is not copied, and a `warning:` line
says so. If your commands or skills are linked in from elsewhere, for example
by a dotfiles manager, include them with `sessionsteward watch --follow-links`
(`--no-follow-links` turns it off again). A watched entry that is itself a
link, such as a linked `CLAUDE.md`, is always followed.

**Who can read the store.** `~/.sessionsteward` (the snapshots repo, the
trash, the config and the lock) is created readable by you alone (mode 0700),
and an older one that other users could enter is tightened the next time a
command that writes runs; a mirrored file never gets more access than your
own (a 0600 file is mirrored 0600), and a restore never gives your own files
more access than they had either (see what a snapshot holds). Everything you
watch is copied, so a secret in `CLAUDE.local.md` is in the store too. The one
exception is Claude Code's login file (`.credentials.json`), which is never
copied.
Windows has no such mode: the folder inherits the permissions of your
profile.

Mirrors live under `~/.sessionsteward/snapshots/files/` at their
project-relative path (`__home/…` for files elsewhere under your home
directory, `__abs/<drive>/…` for anything else), so a mirror can never
land outside the repo. On Windows that puts a few extra path components
under `%USERPROFILE%`: a very deeply nested project can hit the 260-char
`MAX_PATH` limit unless Windows' `LongPathsEnabled` is on (git itself is run
with `core.longpaths=true`; a `\\?\` prefix on a watched path is stripped). An
entry that still cannot be copied is reported by name with its path length
and the other entries are snapshotted. Restoring a folder
unpacks the copy next to it first, which adds about 20 characters to the
longest path inside it.

A corrupt `~/.sessionsteward/config.json` is reported with its path, as one
`error:` line (exit 2), and left in place - your watch list is never
silently replaced. Corrupt means: not JSON; not UTF-8 (UTF-16, which is what
PowerShell 5's `>` writes, gets a hint to save it as UTF-8; a UTF-8
byte-order mark is fine); or a `watch` or `unwatch` that is not a list of
paths (`"watch": "NOTES.md"` is refused, not read letter by letter).

## Claude Code hooks

```bash
sessionsteward install-hooks            # print the hooks JSON + where it goes
sessionsteward install-hooks --write   # merge into settings.json (~/.claude, or CLAUDE_CONFIG_DIR)
```

This wires **PreCompact** → `sessionsteward precompact --quiet` (snapshot before
compaction — run `sessionsteward diff` afterwards to see exactly what the
compaction dropped) and **SessionStart** → `sessionsteward snap --quiet -m
"session start"` (the first version wrote them without `--quiet`; those still
work, and `install-hooks --write` rewrites them). Recognised as its own:
`precompact --quiet`, `snap --quiet -m "session start"` and the older
`precompact` and `snap -m "session start"`. Point the steward at the same files your agent's memory hook
writes (`watch --add`) and those get the same protection.

**Upgrading from 0.1.6 or older: run `sessionsteward install-hooks --write`
once.** Those versions wrote hooks as `python -m sessionsteward ...`, which
looks for code in the project folder first, so a project you downloaded could
run its own code at session start. `sessionsteward status` says `UNSAFE` while
such a hook is installed.

The hooks call the installed `sessionsteward` command by absolute path (or,
from a source checkout, `python -I -m sessionsteward`), because hook shells
don't load your aliases or activate your venv — re-run `install-hooks --write`
if you move or recreate that environment: the hooks sessionsteward wrote
itself, in this form or an older one, are rewritten in place, never
duplicated. A hook that fails exits 1, never 2, which Claude Code would read as
"do not compact". Every other hook is yours and is left alone, even one that
mentions sessionsteward (`cd ~/code/sessionsteward && git pull`,
`sessionsteward snap -m checkpoint`); `--write` adds the two hooks beside
it. It merges into the existing settings file without clobbering your other
hooks, and re-running is a no-op (nothing is written when the hooks are
already there).

`--write` never guesses at a settings file it cannot read: one that is not
strict JSON (a comment, a trailing comma, a truncated file, broken UTF-8) or
whose `hooks` is not the usual shape is **refused** — `error: …`, exit 2, the
file untouched — and the hooks JSON is printed so you can paste it in by
hand. A UTF-8 BOM is accepted (and not written back). When it does write, it
writes atomically, keeps your previous file as `settings.json.bak` (the
state just before the latest write), keeps your line endings and
indentation, and writes through a symlinked `settings.json` instead of
replacing the link.

Note that what a SessionStart or PreCompact hook prints on stdout is
added to Claude's context. That is why the hooks pass `--quiet` (also
accepted by `snap` and `precompact`): the success line (`snapshot a3f9c21`)
is left out, so a normal run adds nothing to the context, while shrink-guard
warnings and errors still print. Without `--quiet` the output is one line plus
any guard warnings. Messages are ASCII-only (a piped Windows console would
garble anything else). sessionsteward reports the problems it
knows about as a single `error: …` line on stderr instead of a traceback:
exit code 2 for git (missing, unusable, a stale `index.lock`), a corrupt
config or manifest, or a busy lock; exit code 1 when the operating system
refuses a read or write (an unwritable home directory, a full disk, a file
where a directory belongs). Whatever else goes wrong - a bug in
sessionsteward, input nobody foresaw - is also one line, `error: unexpected
...`, exit code 1, never a traceback.

## Context diet

```
# Context diet

Files loaded into context: 3, total ~12,400 chars (~3,100 tokens)
(2 other watched file(s) - settings, commands, hooks - are not loaded into context and are not counted)

## Biggest files
| file | chars | lines |
...
## Duplicated content (1 lines repeated)
56 duplicate chars (~14 tokens) recoverable
- _Always run the full test suite before you claim success._ (saves 56 chars)
  - `.claude/rules/a.md`
  - `CLAUDE.md`
```

Counted: what Claude Code loads at session start — `CLAUDE.md`,
`CLAUDE.local.md`, `AGENTS.md`, `.claude/rules/**/*.md`, `~/.claude/CLAUDE.md`
and the auto-memory index `MEMORY.md`, plus the files they `@import`
(`@path`, outside code blocks and code spans; relative to the importing file,
`~/` or absolute), followed up to 4 hops, the depth the
[Claude Code memory docs](https://code.claude.com/docs/en/memory) give.
Only the loaded part of `MEMORY.md` counts: the first 200 lines or 25KB,
whichever comes first, per the same docs; block-level HTML comments in
`CLAUDE.md` / `CLAUDE.local.md` are not counted, as the docs say they are
stripped before injection; the rest is reported as not
loaded. A rules file whose frontmatter (first 20 lines) has `paths:` loads on
demand: it is listed separately and left out of the total. Duplicates ignore a
leading list marker, spacing and case, include repeats within one file (also
inside code fences, which load into context too), need at least 20 characters
after that, skip lines with no letter or digit (table rules, dash lines,
`<!-- ==== -->` banners), and show the chars (~tokens) recoverable, counted on
the normalised text. `snap` and `init` print a `note:` for
an `@imported` file that is not watched (`watch --add` it so `undo` covers it;
`--quiet` suppresses the note). File names are shown as `log` shows them.
Settings, commands/skills, hooks,
transcripts and logs are watched for undo but never counted.

## Snapshots repo size

`gc.auto` is off (a detached gc would outlive the lock), so sessionsteward
packs the repo itself: after a snapshot, when more than 500 loose objects
have piled up, it runs `git repack -d -q` in the foreground, inside the lock.
`sessionsteward gc` runs `git gc --prune=now -q` on demand. History is never
dropped by either.

## Tests

```bash
python3 -m unittest discover -s tests   # temp dirs only; never touches ~/.sessionsteward
```

Every test runs against a temporary HOME; the newer ones also give git a
private config and remove every `GIT_*` variable, and everything a run
creates sits in one directory under `TMPDIR` that is removed when the run
ends. The tests for read-only files and directories are skipped when run as
root, where permission bits don't bind; tests that need POSIX features
(symlinks, named pipes, execute and permission bits, shell-script hooks) are
skipped on Windows; the tests that rename a file by case alone, or list a
path in another case, on the file system itself are skipped wherever the temp
directory is case-sensitive (set `TMPDIR` to a case-insensitive mount to run
them on Linux: ciopfs, mounted with `-o
use_ino,entry_timeout=0,attr_timeout=0,negative_timeout=0` so that both
spellings of a file report one file id, as NTFS and APFS do, and nothing is
cached across a rename). The same cases also run everywhere with only the
lookup of a path in another case emulated.

## License

MIT — see [LICENSE](LICENSE).
