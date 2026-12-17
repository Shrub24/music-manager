# music-manager

CLI worker for synchronizing Traktor Pro playlist collections (`collection.nml`) and standard
UTF-8 `.m3u8` playlists through a local store, with additional export to iTunes XML, rekordbox
XML and an Engine DJ media database for DJ software.

## Status

**Store-mediated bridge** — every format talks to one internal playlist model through adapters:

```
collection.nml ──import──▶ SQLite store ──export──▶ .m3u8 / iTunes XML / rekordbox XML / Engine m.db
       .m3u8   ──import──▶            ◀──export──  collection.nml
```

`import` reads a whole source into the store (wholesale rebuild). `export` writes the store to a
whole target and never reads another format. The store is a rebuildable cache: delete it and
re-import at any time.

Current limitations:

- smartlists are skipped with warnings during NML import
- Engine export is M-only: it writes one media-drive `m.db` and mirrors no L: main-library database
- Engine export inserts tracks Engine has not discovered yet only when `[engine].check_base_path` can see the file; it writes their tags, embedded album art and artwork thumbnail but no analysis (Engine analyzes inserted tracks on its next start)
- sanitized-name mismatch is a documented limitation (original names are not restored on import)
- reporting is structured stdout/stderr only for now
- no incremental sync; every import replaces the whole snapshot

## Quick start

```bash
# enter the dev environment (Nix + direnv)
direnv allow   # or: nix develop

# install deps and hooks
just setup

# run all checks
just check
```

## Configuration

Create a TOML config file such as `music-manager.toml`. Sections are per format, not per
command direction, and each format owns its library root. Commands validate only the fields of
the formats they select — M3U-to-iTunes needs no NML configuration:

```toml
[store]
path = "~/.local/state/music-manager/store.db"   # optional, this is the default

[nml]
collection_path = "/path/to/collection.nml"
library_root = "C:/Music"                           # Traktor library root (Windows path format); NML commands only
sandbox_name = "Imported Playlists"                 # optional, this is the default

[m3u]
library_root = "../music"                           # M3U library root (absolute or relative); M3U commands only
output_dir = "/path/to/playlists"                   # required for `export --format m3u`
import_dir = "/path/to/incoming"                    # required for `import --format m3u`

[itunes]
output_file = "/path/to/iTunes Music Library.xml"   # required for `export --format itunes`
location_base = "file://localhost/M:/Music"         # consumer-facing library root as a full `file:` URI, ditto
check_base_path = "/path/to/music"                  # optional worker mount, used only for file-missing warnings

[rekordbox]                                         # same keys as [itunes]; required for `export --format rekordbox`
output_file = "/path/to/rekordbox.xml"
location_base = "file://localhost/M:/Music"
check_base_path = "/path/to/music"

[engine]
database_path = "/path/to/Engine Library/Database2/m.db"  # existing Engine DJ 5.0 media database; required for `export --format engine`
track_path_prefix = ".."                            # optional, this is the default; prepended to store-relative paths when matching tracks
check_base_path = "/path/to/music"                  # optional worker mount: file-missing warnings, and the source for inserting unknown tracks
managed_root = "Playlist Sync"                      # optional, this is the default; the only playlist subtree export owns

[runs]
dir = "/var/lib/playlist-sync/runs"                  # required by refresh and the USB commands: where run records are written
```

`refresh` and the USB commands record every action as a run: one directory per run under
`[runs].dir` holding `request.json` (command, arguments, requester, start time), an
append-only `events.jsonl` and the final `report.json`. A run directory without a report
was interrupted. `music-manager usb push` previews and applies as separate runs; an apply
run names the preview run it followed in `report.json`.

> **Breaking migration (format-path-mappings):** the global `[library]` table is gone — move
> `traktor_root` to `[nml].library_root` and `m3u_root` to `[m3u].library_root`. `[itunes].base_path`
> is replaced by `location_base`, a complete `file:` URI of the library root *as the DJ consumer sees
> it* (`file://localhost/M:/Music`, `file:///srv/music`, or UNC `file://server/share/music`); track
> Locations are rendered from it regardless of the worker's own filesystem. Add `check_base_path`
> only if the worker has a local mount worth warning on.

## Commands

```bash
# source -> store
music-manager import --format nml --config music-manager.toml
music-manager import --format m3u --config music-manager.toml

# store -> target (fails fast if the store is empty: run an import first)
music-manager export --format m3u --config music-manager.toml
music-manager export --format nml --config music-manager.toml
music-manager export --format itunes --config music-manager.toml
music-manager export --format rekordbox --config music-manager.toml
music-manager export --format engine --config music-manager.toml

# which managed Engine tracks have saved analysis (read-only; safe while Engine is open)
music-manager engine-analysis --config music-manager.toml
```

Per-command overrides:

```bash
music-manager import --format m3u \
  --config music-manager.toml \
  --store /tmp/store.db \
  --collection /path/to/collection.nml \
  --import-dir /path/to/incoming

music-manager export --format nml \
  --config music-manager.toml \
  --collection /path/to/collection.nml \
  --sandbox-name "My Sandbox"

music-manager export --format itunes \
  --config music-manager.toml \
  --output-file "/path/to/iTunes Music Library.xml" \
  --location-base "file://localhost/M:/Music" \
  --check-base-path /path/to/music

# --output-file, --location-base and --check-base-path apply to the selected format
# (itunes or rekordbox) and leave the other section unchanged.

music-manager export --format engine \
  --config music-manager.toml \
  --engine-database "/mnt/engine/Engine Library/Database2/m.db" \
  --engine-track-prefix ".." \
  --engine-managed-root "Playlist Sync"
```

A store written by an older schema version is rejected with a structured error pointing at
re-import; there are no migrations.

## Operational flags

- `export --dry-run` (all formats): validates config and store state, then runs the real
  exporter against isolated temporary targets — a temporary directory (M3U), a temporary XML
  file (iTunes, rekordbox), a temporary copy of the collection (NML), or a temporary copy of the database
  (Engine). Output, warnings, and the summary are identical to a real run; the configured
  target, any backup beside it, and the store are left unchanged.
- `--fail-on-warning` (import and export, opt-in): the command still prints its normal
  summary and warnings, then exits `2` when at least one warning was emitted.

Exit statuses: `0` success (including warnings by default), `1` any error, `2` completed
with warnings under `--fail-on-warning`.

M3U, iTunes and rekordbox generated targets are published atomically: each write goes to a same-directory
temporary file and only replaces the target after serialization succeeds. A failed write leaves
a prior target byte-for-byte unchanged and removes its temporary file. Engine publication is
stricter because its target is not disposable; see below.

## Deployment (Nix)

The flake exposes a runtime package, an app shortcut, and a NixOS module.
See [docs/nix-deployment.md](docs/nix-deployment.md) for the full Nix reference
(flake outputs, module options, the Engine export run order, configFile behavior,
systemd timer examples, and `traktor-nml-utils` packaging notes).

### Build the package

```bash
nix build .#packages.x86_64-linux.music-manager
./result/bin/music-manager --help
```

### Run via `nix run`

```bash
nix run .#default -- import --format nml --config music-manager.toml
nix run .#default -- export --format m3u --config music-manager.toml
```

### NixOS module

The flake exposes `nixosModules.music-manager` with declarative service
configuration. The module renders one TOML config per job into the Nix store
and runs a systemd template-instance service per declared job
(`music-manager-<action>@<job>.service`). See
[docs/nix-deployment.md](docs/nix-deployment.md) for the option reference.

#### Config override

Set a job's `configFile` to use an externally managed TOML file instead of
rendering from Nix options:

```nix
services.music-manager = {
  enable = true;
  states.library.path = "/var/lib/playlist-sync/library.db";
  jobs.export-m3u = {
    action = "export";
    state = "library";
    format = "m3u";
    configFile = "/etc/music-manager/config.toml";
  };
};
```

When `configFile` is set for a job, the module uses it directly instead of
generating a TOML file; such a job must not also set its selected-format
settings. The job `format` is still required — it is passed to the CLI as
`--format`.

#### Downstream orchestration

#### Refresh

`refresh.<name>.units` generates `music-manager-refresh-<name>.service`, which starts
the listed units in order and stops at the first failure. Each unit keeps its own identity
and conflicts; a polkit rule lets the worker identity start only those units. USB build
units write `build-report.json` in their output directory, attached to their step, so a
format that failed while another published reports `partial`. Each run's request, event log
and report go under `runsDir`.

```nix
services.music-manager.refresh.dj = {
  units = [
    "music-manager-import@navidrome.service"
    "music-manager-export@engine.service"
    "engine-dj-analysis.service"
    "music-manager-usb-build@dj.service"
  ];
};
```

Job services are oneshot units with no implicit triggers — no timers, path
triggers, or Syncthing hooks are bundled. Attach scheduling or filesystem
triggers in your own NixOS config (e.g. `systemd.timers` or Syncthing folder
watch hooks) as downstream orchestration policy. Operational flags such as
`--fail-on-warning` go in `jobs.<name>.extraArgs` (see
[docs/nix-deployment.md](docs/nix-deployment.md)).

## Commands

| Command           | What it does                                               |
| ----------------- | ---------------------------------------------------------- |
| `just setup`      | sync Python deps (`uv sync --dev`) and install git hooks   |
| `just fmt`        | auto-format all files (`nix fmt`)                          |
| `just fmt-check`  | check formatting without rewriting (`nix flake check`)     |
| `just lint`       | run Ruff linter                                            |
| `just type`       | run Pyright type checker                                   |
| `just test`       | run pytest                                                 |
| `just run-export` | run the export CLI with the local config                   |
| `just check`      | all of the above (fmt-check + lint + type + test)          |
| `just lock`       | regenerate `uv.lock`                                       |
| `just pkg-build`  | build the Nix runtime package                              |
| `just app-run`    | run the CLI via `nix run`                                  |
| `just module-check` | evaluate the NixOS module with a minimal config          |

## NML import behavior (`import --format nml`)

- reads every standard playlist from `collection.nml`, preserving folder hierarchy and `$ROOT` omission
- prefers `PRIMARYKEY` for track paths and falls back to reconstructed `LOCATION`
- stores track duration in seconds (Traktor's `PLAYTIME` milliseconds are converted at the adapter)
- emits structured warnings for skipped smartlists and unmappable paths

## M3U export behavior (`export --format m3u`)

- writes one UTF-8 `.m3u8` file per playlist, mirroring the stored folder hierarchy
- renders paths from `[m3u].library_root` only, without consulting NML configuration
- minimally sanitizes filesystem-invalid playlist and folder names
- skips stored tracks with no resolvable path, with structured warnings

## M3U import behavior (`import --format m3u`)

- reads a directory tree of `.m3u8` files: nested directories become playlist folders
- a flat directory becomes playlists directly under the sandbox root
- no hierarchy is inferred from filenames

## NML export behavior (`export --format nml`)

- rebuilds a single managed sandbox folder inside `collection.nml` from stored state
- matches stored tracks against existing collection entries by normalizing them through `[nml].library_root`
- writes playlist entries as `PRIMARYKEY` references only (no metadata duplication)
- creates a timestamped backup of `collection.nml` before every save
- validates the saved file reloads and the sandbox structure is correct, restoring the backup on failure
- skips unmatched tracks with structured warnings rather than failing
- idempotent: running the same export twice produces the same result

## Engine export behavior (`export --format engine`)

Engine DJ 5.0 keeps playlists in SQLite, so this export mutates a database instead of writing a file.

- requires Engine DJ closed; stopping the Windows VM is sufficient but not required. A non-empty
  `-journal` sidecar or any `-wal`/`-shm` file fails the run before anything is written
- targets only the media-drive database named by `[engine].database_path`; the L: main-library
  database is never mirrored
- matches store paths as `<track_path_prefix>/<store-relative-path>` against `Track` rows that
  already exist in that database; when `[engine].check_base_path` can see an unmatched file it
  inserts the track with its tags and embedded art, writing any missing thumbnail to the sibling
  `Engine Library/Artwork` directory before publishing; other missing, unresolved, ambiguous, and
  duplicate references warn and skip
- never creates a database or modifies existing Engine tracks, analysis, cues, waveforms, artwork, or tags
- owns exactly one top-level subtree (`[engine].managed_root`), rebuilt idempotently while
  unrelated Engine playlists stay untouched
- requires schema 3.0.2 in rollback-journal (`DELETE`) mode; anything else fails before staging
- publishes a mode-preserving same-directory stage: the current target is refreshed into the
  adjacent `<database-name>.playlist-sync.bak` (one generation, retained on success), the stage
  replaces the target atomically, and a post-publication validation failure restores that backup.
  The published inode is owned by the worker identity and gets its group from the target directory

Inserted tracks stay unanalyzed until Engine opens. `engine-analysis` prints JSON mapping each
managed track ID to whether its analysis (`isAnalyzed` and a saved beat grid) is saved; it opens
the database read-only, so it is safe while Engine runs, and exits 75 if the database stays
locked. The flake's `engine-analysis-guest` package is the Windows-side half of an unattended
run: `engine-analysis.ps1 -Install -ControlDir <dir>` registers a logon task that, on a
`request` file in that directory, starts Engine and later closes it normally, answering the
quit confirmation and two known notices through UI Automation and failing with the text of any
other dialog. Booting the
guest, dismissing prompts, and triggering are the deployment's job.

Run order: close Engine DJ (or stop the VM) → `export --format engine --dry-run` → real export →
check matched tracks, playlists, memberships, and skips in the summary → open Engine DJ. Rollback is
the operator's own step against the retained backup, taken while Engine stays offline.

## DJ USB export and Sync Manager

These commands read `[usb]` and `[usb.device]`, not the playlist store.

```toml
[usb]
library = "/srv/music/Engine Library"
output_dir = "/var/lib/playlist-sync/usb" # contains engine/ and pioneer/
state_dir = "/var/lib/playlist-sync/usb-state" # per-stick records, database copies, lock
playlist_root = "Playlist Sync"           # optional; defaults to every playlist
formats = ["engine", "pioneer"]          # default; omit either to disable it

[usb.device]                 # SFTP server on the device the stick is plugged into
host = "192.168.0.203"
port = 2222
user = "me"
key_file = "~/.ssh/dj-usb"
known_hosts = "~/.ssh/dj-usb-known-hosts"     # pins the device's host key
```

- `usb build` builds every configured format from the closed Engine library. Repeat
  `--format engine` or `--format pioneer` to select formats for either build or push.
  Engine keeps its native analysis, a stable drive UUID and Engine-style `Music/` paths.
  Pioneer builds both Device Library and OneLibrary, with its own audio copy in `Contents/`.
  A failed build leaves the previous generation for that format current and does not stop
  the other formats; the command still exits 1. `--report-file build.json` records each
  format's new or kept generation, duration and error.
- `usb push --root <path>` delivers the selected formats to the **same stick**. It previews
  by default; `--apply` copies changed files, then installs each format's databases.
  The host plans every operation first; an executor next to the stick carries the plan out.
  Each invocation is a run under `[runs].dir`: the preview run writes the plan, and an
  `--apply` run records the preview run and plan hash it followed (`previews` in its report)
  alongside its own plan and per-operation results.
  `--local` treats `--root` as a stick mounted on this machine and uses the local executor;
  both transports keep their per-stick records under `[usb].state_dir`. Otherwise delivery
  runs over SFTP and
  requires `posix-rename` with overwrite plus SSH command access with `sha256sum`, `cp` and
  `mv` on the SFTP server. Engine push reuses existing paths by origin track ID. Push hashes
  uncached audio and Pioneer analysis on the device in one command without downloading it,
  and replaces changed audio in place. Audio another format already holds on the stick is
  copied there and hash-checked instead of being sent. Received files wait in
  `.music-manager-staging/` and are installed only after their hash is verified, databases
  last; an interrupted delivery keeps the previous library and a retry reuses staged or
  installed files. Preview saves the scan on the host for a matching apply; later pushes
  reuse the stick's verified audio hashes. Use `usb push --format engine --rescan` after
  changing audio outside the sync or to check for missing files. The preview counts files by
  top-level folder; add `--files` to list them. A database the tool did not install is
  backed up and blocks replacement; `--reviewed <sha256>` permits replacing that exact
  Engine database only. Back up and move any existing Pioneer library off the stick before
  adopting it.
- Pioneer analysis and database files cannot be switched as a group. If delivery is
  interrupted, retry before using the stick. An edited analysis file blocks an upload that
  would replace it; there is no Pioneer read-back yet.
- With Engine closed, `engine-start-cues --engine-database <m.db> --engine-managed-root <name>`
  previews a Hot Cue A backfill. Add `--apply` to seed empty slots at the first saved downbeat
  (or file start if unavailable), or repeat `--track-id <id>` to limit the run. Existing A slots
  are kept. Engine USB uses A as its deck cue; Pioneer USB and reference XML mirror A into a
  memory cue without exporting Engine's deck cue.
- `usb manage --root <path>` opens the Linux Sync Manager; `--local` uses a stick mounted on
  this machine. Build once with this version
  before opening it. The playlist tree starts from the stick's library. Space toggles a
  playlist, Tab switches formats, ← reviews Engine player edits, and → previews the selected
  export. Both directions ask for confirmation. Deselection removes the playlist from the
  exported database, not its audio files. After importing player edits, refresh the prepared
  exports before delivering again.
- `usb review --root <path>` previews the stick's key, grid, hot cue and saved loop changes
  as per-track diffs. `--diff` shows all eligible changes; the run report records the full
  typed diff, including ignored main cues. With Engine closed, `--approve <code>`
  applies the eligible changes only if both databases still match the review. The next push
  may then replace that stick database.

Delivery records follow the UUID in `.playlist-sync-stick`, created by `usb push --apply`.
Preview, review and approval also work on unmarked sticks without writing a marker. If an
unmarked stick already has an Engine database, pass `--reviewed <sha256>` on the first push
using the hash printed on approval. A marker alone does not authorize replacement. After a
push over SFTP, stop the SFTP server and eject the stick on the device before unplugging it.

### Native rekordbox reference export

With Engine closed, use the same USB config to make the XML:

```sh
music-manager usb rekordbox-xml --config ./usb.toml \
  --output-file ./rekordbox-reference.xml \
  --location-base 'file://localhost/M:/Engine%20Library'
```

Set `--location-base` to the URI of **Engine Library as seen by rekordbox**, not the
Linux path or the audio directory. For example, Engine's `../library/a.mp3` becomes
`file://localhost/M:/library/a.mp3` with the base above. This XML carries the saved
key, grid, main cue, hot cues and loops; it does not generate waveforms. Import the
same playlist into a scratch rekordbox collection and export to a separate USB
volume for comparison. Check that rekordbox retains the grid and cues before
exporting. The playlist-store `export --format rekordbox` is unchanged.

## Track identity

- primary identity is the casefolded POSIX library-relative path
- tracks with no resolvable path fall back to a casefolded, whitespace-collapsed `artist - title` key
- ambiguous fallback collisions are stored flagged as unresolved with their raw path, and are
  excluded from identity dedup and from targets that need a path

## Project layout

```
.
├── src/music_manager/   # Python package (CLI entry point)
├── tests/                  # pytest test suite
├── nix/
│   ├── packages/           # Nix package definitions (traktor-nml-utils)
│   └── modules/            # NixOS module definitions
├── openspec/               # change proposals, specs, archive
├── flake.nix               # Nix workspace (packages, apps, modules)
├── treefmt.nix             # formatting config (nixfmt, ruff)
├── pyproject.toml          # Python project metadata and tool config
├── justfile                # task runner recipes
├── lefthook.yml            # pre-commit hooks
└── docs...
```

## Architecture

Store-mediated layers, each a dedicated module under `src/music_manager/`:

1. **Config** — format-based TOML sections and per-command overrides
2. **Model** — frozen playlist/track dataclasses plus identity normalization
3. **Store** — SQLite snapshot of imported playlists (schema-versioned, rebuildable)
4. **Contracts** — importer/exporter protocols, path-mapping protocol, shared warning/result types
5. **Paths** — adapter-owned roots translating native path spaces to/from library-relative paths, plus a consumer `file:` URI mapping for iTunes and rekordbox
6. **Formats** — `nml` and `m3u` adapters (importer + exporter per format) plus the export-only
   `itunes`, `rekordbox` and `engine` adapters; `engine` writes into an existing database rather than a file
7. **Services** — `run_import` / `run_export` orchestration and the CLI surface

See [ARCHITECTURE.md](ARCHITECTURE.md) for full details and NML format notes.

## Roadmap

| Phase | Focus                                       | Status      |
| ----- | ------------------------------------------- | ----------- |
| 0     | Repo bootstrap, tooling, docs               | ✓ Done      |
| 1     | NML → M3U8 export                           | ✓ Done      |
| 2     | M3U8 → NML sandbox import                   | ✓ Done      |
| 3     | Config/reporting polish, deployment surfaces | In Progress |
| 4     | Smartlists, watch mode, Navidrome, etc.     | Deferred    |

See [PLAN.md](PLAN.md) for the full plan and tentative OpenSpec change trajectory.

## Canonical docs

| Doc                                             | Purpose                                             |
| ----------------------------------------------- | --------------------------------------------------- |
| [AGENTS.md](AGENTS.md)                           | Agent directives, source-of-truth rules, tool routing |
| [CODE_STYLE.md](CODE_STYLE.md)                   | Python coding style and implementation philosophy   |
| [CONVENTIONS.md](CONVENTIONS.md)                 | Repo conventions, toolchain defaults, workflow rules |
| [ARCHITECTURE.md](ARCHITECTURE.md)               | System direction, NML format reference, decisions   |
| [PLAN.md](PLAN.md)                               | Phased roadmap and OpenSpec change trajectory       |
| `openspec/specs/`                                  | Canonical capability specs                          |
| `openspec/changes/`                                | Active change proposals and task state              |
| `openspec/changes/archive/`                        | Completed changes                                   |

## License

This project is licensed under **GPL-3.0-or-later**.

## Dependencies

- [traktor-nml-utils](https://github.com/wolkenarchitekt/traktor-nml-utils) — NML parsing via xsdata dataclasses
- [typer](https://typer.tiangolo.com/) — CLI framework
- Python 3.14+, managed via [uv](https://github.com/astral-sh/uv)
