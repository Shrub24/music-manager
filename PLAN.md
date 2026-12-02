# Plan

## Current focus

**Phases 0–2 are complete.** The repo has a working Nix-first Python 3.14 environment and store-mediated NML/M3U adapters.

Engine export is implemented and live-validated against Engine DJ 5.0: direct stdlib `sqlite3` writes one existing M: media-drive `m.db` (schema 3.0.2), matches existing Engine tracks and, when `check_base_path` sees the file, inserts unknown ones as unanalyzed rows carrying their tags, embedded album art and artwork thumbnails (`engine-track-insertion`). It owns one managed `Playlist Sync` subtree and publishes only while Engine DJ is closed via stage, backup, validation, and atomic replacement. L: mirroring, Engine import, and metadata enrichment remain deferred.

Next up: **music-manager** (`openspec/changes/music-manager`): the project grows from a sync worker into a companion app — delivery plans executed next to the stick, runs with shared reports, a tailnet-only control plane on home-forge and a Tauri app for Linux desktop and Android, gated by an Android feasibility spike.

## Phase plan

### Phase 0 — Repo bootstrap ✓

- establish root docs and agent directives
- create the Nix-first workspace (`flake.nix`, `treefmt-nix`, direnv)
- wire the Python package, CLI entry point, and tests
- standardize format, lint, type, and test workflows
- keep automation lightweight (`just`, `lefthook`)

**Status:** Complete (`openspec/changes/repo-bootstrap`)

### Phase 1 — NML export foundation ✓

**Intent:** Read a Traktor `collection.nml` and export playlists to standard UTF-8 `.m3u8` files on disk, preserving the Traktor folder hierarchy.

**OpenSpec change:** `nml-export`

Sub-areas:
1. **NML loading** — use `traktor-nml-utils` to parse `collection.nml` into typed models
2. **Playlist tree traversal** — walk `PLAYLISTS` nodes, extract playlist entries, skip `SMARTLIST` nodes
3. **Track metadata extraction** — read `LOCATION`/`DIR`/`FILE`, `ENTRY` title/artist, `INFO` duration
4. **Path translation (export direction)** — convert Traktor `VOLUME`/`DIR`/`FILE` with `/:` separators into clean Unix paths using configurable path mappings
5. **M3U8 generation** — write `#EXTM3U` + `#EXTINF` per track, one `.m3u8` per playlist
6. **Directory hierarchy** — mirror Traktor playlist folder structure as subdirectories on disk
7. **CLI wiring** — `music-manager export --collection <nml> --output-dir <dir>`
8. **Config** — TOML config for path mappings and export settings

### Phase 2 — Sandbox import foundation ✓

**Intent:** Read incoming `.m3u8` playlists and rebuild a designated sandbox folder node inside Traktor `collection.nml`, using a strict overwrite model.

**OpenSpec change:** `nml-import`

Sub-areas:
1. **M3U8 reading** — parse `.m3u8` files, extract track paths and `#EXTINF` metadata
2. **Track matching** — match M3U tracks to NML collection entries by filename + relative path
3. **Path translation (import direction)** — reverse-mapping from Unix paths back to Traktor Windows `VOLUME`/`DIR`/`FILE` format
4. **Sandbox node rebuild** — locate or create the designated sandbox `NODE TYPE="FOLDER"` in the playlist tree, clear its children, rebuild from M3U state
5. **Unmatched track handling** — skip and log unmatched tracks; produce an import report file
6. **Safe NML write-back** — use `traktor-nml-utils` save with backup-before-write, validate output round-trips
7. **CLI wiring** — `music-manager import --m3u-dir <dir> --collection <nml>`
8. **Import report** — structured summary: matched, skipped, warnings

### Phase 3 — Refinement and operational polish

**Intent:** Harden configuration, improve reporting, and add operational niceties for automated/scheduled use.

**Active OpenSpec change (apply in progress):**
- `sync-reporting` — JSON run reports (including on failure), store provenance, empty-import warning, `onFailure` fan-out, Engine `check_base_path`
- `engine-analysis-lifecycle` — `engine-analysis` status command and `engine-analysis-guest` Windows task for unattended Engine analysis; awaiting a live headless check
- `engine-track-insertion` — insert unknown tracks into Engine with tags, embedded art and artwork thumbnails; awaiting a live end-to-end check
- `rekordbox-xml-export` — store-to-rekordbox XML exporter sharing iTunes' collection step and config shape
- `dj-performance-sync` — neutral performance model with a lossless Engine codec (done), Engine USB build and SFTP delivery with module units (done; homelab wiring pending), then Pioneer USB from Engine analysis, Engine/Pioneer player-edit read-back and approved write-back, and operator UX

**Completed OpenSpec changes:**
- `nix-job-orchestration` — named state domains and independently triggerable import/export jobs with validated success fan-out and shared systemd templates
- `deployment-packaging` — Nix runtime package, app output, and NixOS module with declarative config
- `playlist-store` — hub-and-spoke pivot: internal model, SQLite store, adapter contract, format-based config, store-mediated CLI (see ARCHITECTURE.md)
- `itunes-export` — store-to-iTunes XML exporter, including NixOS export service support
- `format-path-mappings` — **breaking config migration**: `[library]` removed in favor of `[nml].library_root` / `[m3u].library_root`; `[itunes].base_path` replaced by consumer-facing `location_base` (full `file:` URI, e.g. `file://localhost/M:/Music`) plus optional worker-side `check_base_path` for missing-file warnings
- `sync-operations` — atomic publish, export dry-run, and `--fail-on-warning` operational contract
- `service-identity` — run NixOS oneshots under a neutral dedicated system user with configurable shared-group access
- `engine-export` — M-only Engine DJ 5.0 playlist publication through a validated existing-track SQLite writer, retained backup, and atomic replacement; live-validated with twelve playlists and 1,085 ordered memberships

**Planned OpenSpec changes:** `sync-config` — `homelab-automation` (timers, path hooks) stays downstream policy

Sub-areas:
- config ergonomics: format-owned path mappings, CLI overrides, selected-format validation
- reporting improvements: JSON/text report formats, log verbosity
- operational polish: exit codes, dry-run mode, verbosity flags
- selective CI additions when the project is stable enough to benefit

### Phase 4 — Future expansion (deferred)

These are explicitly out of scope until Phases 1–3 prove the core loop:

- Smartlist export (read-only; writing smartlists is poorly tested)
- Bidirectional sync beyond sandbox overwrite (fine-grained merge/conflict)
- Navidrome-specific automation
- Traktor history file handling
- Cue point / analysis metadata in custom M3U tags
- Watch mode (inotify / systemd path units)
- Cross-platform import targets (macOS)
- Engine DJ expansion beyond `engine-export` v1: L: main-library mirroring and metadata mutation (performance data write-back is in `dj-performance-sync`)

## Working assumptions

- Traktor import target is Windows-first for now.
- Linux/NixOS is the expected operating environment for the sync worker itself.
- Path mappings are configurable in design, even if the first real deployment uses a fixed mapping.
- Smartlists are out of scope for import; export of smartlists deferred until Phase 4+.
- `traktor-nml-utils` (v4.0.0+) is the primary NML parsing library. If xsdata write round-tripping proves fragile, fall back to direct `lxml` writes using the same models as reference.
- TOML is the config format.
- The SQLite store is a rebuildable cache, never a source of truth; any format can repopulate it.
- Package: `music_manager`, CLI: `music-manager`.

## Change discipline

- Keep changes narrow and sequential.
- Make architectural decisions explicit in docs when they become durable.
- Avoid bundling bootstrap, export, and import work into a single implementation change.
- Each phase maps to one primary OpenSpec change; split further if scope warrants it.
