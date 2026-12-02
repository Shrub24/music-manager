# Research: companion app ("DJ manager") for the self-hosted music stack

Status: research brief, no code changes. Labels: **[V]** verified from primary source, **[D]** documented by a secondary or vendor source, **[U]** unverified, **[I]** researcher inference.

## Summary

A single Linux + Android companion is feasible, but **the Android USB-OTG file access and background-transfer requirements decide the framework, not the UI**. On Android, raw-path read/write of `USB OTG` storage is only available through `MANAGE_EXTERNAL_STORAGE` (or SAF tree access, which cannot give a file path to an embedded SQLite/Engine database) [V], and a long transfer needs a `dataSync` foreground service, which Android 15 caps at **6 hours per 24 h** [V]. A PWA cannot do the stick I/O at all: the File System Access API is not supported in Chrome for Android [V].

Recommended split (see [Proposed service map](#proposed-service-map)):

- **home-forge control plane**: one Python web service that owns job state, review queues, previews, triggers and history, and aggregates the existing tools.
- **Android app**: native shell owning USB-OTG I/O and screen-off transfer, plus review/preview UI.
- **Desktop**: a client of the same control plane (web UI in a shell), since all heavy work already runs on home-forge.

Recommended framework ranking: **Flutter > Kotlin Multiplatform (Compose) > Tauri 2 > PWA**. If Kotlin-native Android control is preferred over one shared UI, KMP is the top pick; PWA is only viable as the control-plane UI.

## MusicGrabber

The project the user most likely means is **[dbv111m/musicgrabber](https://github.com/dbv111m/musicgrabber)** [I: several GitHub projects share the name; this is the feature-complete "self-hosted music acquisition service" matching the description].

- **What it does [V]**: self-hosted acquisition service (v4.3.1, 2026-10-08) that searches YouTube, SoundCloud, zvu4no, FreeMp3Cloud, JioSaavn, Monochrome and optional Soulseek in parallel, downloads the best available quality into a music library, converts or stores as-is. It adds watched playlists/artists, album mode, track upgrades, provenance auditing and multi-user support. It explicitly is *not* Lidarr, a streaming server, or a DJ tool (README).
- **Deployment [V]**: Docker Compose (`docker-compose.yml`, `docker-compose.override.yml`), with a Telegram-bot variant (`Dockerfile.telegram`, `docker-compose.telegram.yml`). Python/Flask app (`app.py`, `static/`), configured through the web Settings tab and `.env.example`.
- **Integration surface [V/D]**: no public REST API is documented in the README [V: absence of docs; U: whether an internal API exists]. It integrates outward instead: Apprise notifications (Gotify, ntfy, Discord, Pushover, Slack, Telegram webhook, SMTP), Navidrome/Lidarr duplicate awareness, and Soulseek through slskd (`slskd.py`) [V].
- **Handoff to the beets inbox [I]**: because it writes files into a library directory, the clean join is a **shared directory**, not an API: mount its output/download path at the beets Dropbox inbox (manual admission, keeps the existing gate) or directly at the ingest queue (automatic admission). Given the existing admission/transfer separation in `modules/music/ingest.nix`, pointing it at the Dropbox inbox is the conservative choice. It also uses slskd, so if it downloads into the same slskd downloads path, the existing completion hook would auto-submit its releases too.
- **Verdict** [I]: **integrate by shared directory + monitor/link out in the app**; borrow its search/queue UI ideas. Do not fork it. Licence: Unlicense (public domain) [V], 80 stars, active (last push 2026-12-14) [V].

## Interactive beets quarantine fallback

### What exists today

`modules/music/beets.nix` exposes `beets-interactive`, a `systemd-run --pipe --wait` wrapper around `beets-runner-quarantine-interactive`, which runs a real TTY `beet -c <quarantine config> import <target>` as the `beets` user, then demotes leftovers back to `untagged/` [V: local source, `_beets/runners.nix`]. That is an operator-in-a-terminal workflow, not something a web app can proxy cleanly.

### What beets itself offers [V: official CLI docs]

- The interactive importer (candidate prompts, "more candidates", manual search, as-is/skip).
- `--search-id SEARCH_ID` (repeatable) to restrict matching to known backend IDs.
- `--pretend` to preview which files would be imported.
- `--from-logfile LOGFILE` to re-import albums previously skipped/logged.
- Interrupted-import resume prompting (`-p` yes / `-P` no), and `-q` quiet mode with configurable `quiet_fallback`.
- Plugin **event hooks**: `import_task_choice` (called after a decision; a plugin may start further interaction), plus album/item imported events [V: docs.beets.io/en/stable/dev/plugins/events.html].

### Prior art for web/interactive beets

| Project | Covers | Licence / activity | Use |
| --- | --- | --- | --- |
| [beets-flask](https://github.com/pSpitzner/beets-flask) | Generates a preview per inbox folder of what beets would do, web decisions, runs the import [V: README/docs] | MIT, 477★, active [V] | **Borrow the model** (preview + decision queue); may be usable directly but is an opinionated Docker container |
| [beets-webimport](https://github.com/e13h/beets-webimport) | Mobile-friendly beets plugin UI for parallel candidate review, serial apply [V: repo description] | [U] licence/activity | Borrow |
| [beets-web-import](https://github.com/MrNuggelz/beets-web-import) / [delete-yourself-today/beets-web-import](https://github.com/delete-yourself-today/beets-web-import) | Web frontends for beets imports (drag-drop, URLs) [V: descriptions] | [U] | Borrow |
| [beets-web-manager](https://github.com/Iranman/beets-web-manager) | Web manager; its PR #295 routes imports through beets' own importer ("not recreating Beets, just creating a plugin") [V: PR description] | [U] | Borrow the plugin-first approach |

### What Tagr covers

[suitux/Tagr](https://github.com/suitux/Tagr) is a self-hosted Next.js/React metadata editor (AGPL-3.0, 277★, active) [V]. In this homelab it is mounted read-write over both the library and the quarantine directory, and writes tag changes directly back to audio files [V: `modules/music/tagr.nix`, README]. It **does not** run beets matching, move releases into the library, or update the beets database [I: inferred from its feature set]. So Tagr is the right place for "fix the tags", not for "choose the beets candidate".

### Minimal reliable way for an app to present candidates and apply a choice [I]

1. **Preferred**: a small beets plugin (or app-owned wrapper) that runs beets' importer in a non-interactive/preview mode per release, captures candidate metadata + scores, and applies the chosen candidate with `beet import --search-id <id>` (or the plugin's own `import_task_choice` handler). This uses beets' matching engine, not a reimplementation.
2. Acceptable: `beet import --pretend` + `--search-id` for the preview/apply loop, accepting that "as-is" and manual edits need separate handling.
3. **Not recommended**: proxying the interactive TTY over a web terminal and parsing prompts; brittle against beets prompt changes [I].

The app should hand off tag edits to Tagr (link out), and hand off the beets DB/import to the existing beets runners.

## Integration surfaces for monitoring and triggering

| Component | API / integration surface | Can report | Can trigger |
| --- | --- | --- | --- |
| slskd | REST API (token auth, Swagger UI, API keys) + **outbound webhooks** for application events [V: official docs/config; slskd-python-api client exists] | Transfer/search state, completion events (`DownloadDirectoryComplete` is already consumed by `slskdDownloadCompleteHook` [V: local]) | Searches/downloads through its API; the webhook triggers the ingest submit |
| beets | CLI + plugin event system; no daemon or HTTP API [V] | Import decisions, per-release warnings, logs, library DB (SQLite) | Import/update/move by running a unit or the CLI |
| Navidrome | Subsonic/OpenSubsonic API (official docs) + a native REST API [V: navidrome.org docs; native API documented mainly by DeepWiki [D]] | Playlists, library browsing, smart lists | Playlist create/update |
| AudioMuse-AI | Flask HTTP API with Swagger at `/apidocs/`, JWT auth, PostgreSQL backing [V: README] | Analysis/clustering state, playlist generation | Start analysis, generate/export playlists |
| Syncthing | REST API + long-polling event API (`/rest/events?since=`) [V: official docs] | Folder/sync state, file events | Rescan, pause/resume folders |
| Tagr | Web UI only; Next.js + Prisma/SQLite; no documented API [V: README, local config; U: undocumented endpoints] | Edited metadata | Edits files directly |
| music-manager | CLI, systemd unit/template instances, `OnSuccess` chains, polkit-gated `refresh`, SQLite store, SFTP USB push via sshd4a [V: repo docs/memory] | Job results, warnings, stick manifests, player-edit review | Imports/exports, USB build/push/review, refresh |
| Engine DJ | closed `m.db` (schema 3.0.2), `engine-analysis` status reader, Windows VM guest task [V: ARCHITECTURE.md] | Analysis status, library contents | Playlist rebuild inside the managed subtree |

**Gap** [I]: none of the existing tools joins ingest → beets review → DJ export → USB delivery into one view; that is the app's actual reason to exist, rather than another metadata editor.

## Prior art: DJ library managers and sync

| Project | What it covers | Licence / status | Verdict |
| --- | --- | --- | --- |
| [Lexicon DJ](https://www.lexicondj.com/) | Commercial library manager; lossless sync between Traktor, rekordbox, Serato, Engine DJ, VirtualDJ, djay; mobile app; local REST API on paid plans [V: site/manual; API plan gating U from prior research [#8685]] | Proprietary, commercial | **Link out / borrow UX** (playlist tree, sync preview, conflict resolution) |
| [MIXO](https://www.mixo.dj/) | Cloud DJ library, sync/convert across apps and devices, mobile companion [V: site] | Proprietary, commercial | **Borrow** the mobile-companion and cloud-library ideas |
| Rekord Buddy | Two-way library converter | Discontinued in 2020 [D: Lexicon/Vibes comparison pages; no primary source found] | **Ignore** |
| rekordcloud | Earlier DJ library cloud service; now associated with Lexicon [U] | [U] | **Ignore** unless the user names it |
| DJCU (ATGR) | macOS DJ conversion utility [D] | Proprietary | **Ignore** (wrong platform) |
| Engine DJ Sync Manager / rekordbox sync manager | Vendor device sync to USB/CDJ [D] | Proprietary, built in | **Borrow** device selection/preview UX; not integrable |
| [pyrekordbox](https://github.com/dylanljones/pyrekordbox) | Python access to rekordbox `master.db`, XML, ANLZ, My-Setting, Device library plus [V]; new features moving to `rbox` [V] | MIT, 528★, active [V] | **Borrow / optional component** for rekordbox-side work |
| [libdjinterop](https://github.com/xsco/libdjinterop) | C++ Engine Prime/OneLibrary library access, SQLCipher for OneLibrary, no album art/history [V] | LGPL-3.0, 84★, active [V] | **Reference only** (the project deliberately avoids it at runtime [V: ARCHITECTURE.md]) |
| rbxport crates | Pioneer USB writer already used by `pioneer-usb` [V: ARCHITECTURE.md] | [U: licence not checked here] | **Already integrated** |
| Mixxx | Open-source DJ application and library schema | GPL-2.0 [D] | **Borrow** library model ideas; not a manager |
| endjine | Engine library parser | Repo not found at the guessed URL [U] | **Ignore** until located |

Worth borrowing [I]: playlist-tree multi-select, a sync **preview before apply**, conflict/exception review, per-device manifests, and a mobile companion for "review while away".

## Prior art: self-hosted music control planes

| Project | Covers | Overlap / gap | Verdict |
| --- | --- | --- | --- |
| Lidarr | Music acquisition automation, queue/wanted UI [D] | Acquisition only; no ingest review, DJ export or USB | **Borrow** queue/status UI |
| [Soularr](https://github.com/EricH9958/Soularr-Dashboard) | Bridges Lidarr "wanted" to slskd downloads [V: repo description] | Overlaps the slskd→library step | **Borrow** the bridge pattern |
| OliveTin | Button → shell script, web UI [D: self-hosted dashboard comparisons] | Excellent trigger surface, no state or review | **Borrow / possibly reuse** for triggers |
| Homepage / Homarr / Glance | Service dashboards and widgets [D] | Status only | **Borrow** widget ideas; do not build another dashboard |
| beets-flask | Beets inbox preview + web decisions [V] | Closest to the quarantine need | **Reuse or borrow** |
| Harmony | Identity not confirmed in this research [U] | [U] | **Ignore** until identified |

**Gap** [I]: there is no tool that unifies the pipeline's *decision points* (quarantine release, DJ playlist selection, stick delivery approval) with the existing daemons' status. The companion should be a thin decision/orchestration layer over them.

## App framework: Linux desktop + Android

### Requirements

1. Android: read/write a USB OTG stick at `/storage/XXXX-XXXX` by path (Engine `m.db`, Pioneer databases, audio).
2. Android: multi-GB resumable HTTPS downloads and file writes that survive screen-off.
3. Both: talk to home-forge over Tailscale HTTPS.
4. Linux desktop: same UI/feature set.

### Platform facts that constrain the choice

- **USB OTG path access** [V, Android docs]: `MANAGE_EXTERNAL_STORAGE` grants "access to the root directory of both the USB on-the-go (OTG) drive and the SD card", including direct file paths. It must be declared in the manifest and granted through `ACTION_MANAGE_ALL_FILES_ACCESS_PERMISSION` / `Environment.isExternalStorageManager()`. Google Play restricts the permission and evaluates its use [V], which is fine for a personal sideloaded app but would need justification if published.
- **SAF alternative** [V]: `ACTION_OPEN_DOCUMENT_TREE` gives a persistent tree URI without broad permission, but returns `content://` URIs, not file paths; SQLite/Engine tooling needs a real path, so a SAF-only design would have to copy the stick tree into app storage and back [I].
- **Background transfer** [V, Android docs]: a long transfer needs a foreground service with `foregroundServiceType="dataSync"`. Android 15 caps `dataSync` at **6 hours in any 24-hour period** (user interaction resets the allowance). WorkManager alone is not suited to multi-GB transfers [I].
- **PWA** [V, caniuse]: the File System Access API is **not supported in Chrome for Android** (as of Chrome 159). A web app can open files through the SAF picker (`<input type=file>`), but cannot obtain a writable directory handle for the USB root. WebUSB cannot mount a mass-storage stick as a filesystem [I]. So a PWA cannot satisfy requirement 1.
- **Tauri 2** [V]: v2 (stable 2024-10-02) supports Android. The fs plugin docs state that using external storage directories requires Android storage access, and it provides no built-in request for external-storage permission [D/V: docs + community write-up]. A Tauri Android discussion shows scoped fs access still limited to app-created files in shared storage without all-files access [D: discussion #11090].
- **Flutter** [V/D]: Android plugins exist for foreground services ([flutter_foreground_task](https://pub.dev/packages/flutter_foreground_task)) and permissions; Linux desktop is a supported target [D: Flutter docs].
- **Kotlin Multiplatform / Compose Multiplatform** [V]: Compose Multiplatform supports Android and Linux desktop from one UI codebase; Android native APIs are directly available in Kotlin.

### Per-option blockers

| Requirement | Tauri 2 | Flutter | KMP + Compose | PWA |
| --- | --- | --- | --- | --- |
| USB OTG by path | Needs manifest permission + a Kotlin plugin/activity to launch the all-files settings intent; fs plugin has no built-in request [V/D]. Whether the fs scope then permits `/storage/XXXX-XXXX` is **unverified** | `dart:io File` works once all-files access is granted; permission via `permission_handler` [V/D] | Direct `java.io.File` + native permission APIs, no plugin layer [V] | **Blocked**: no writable directory handle on Chrome Android [V] |
| Screen-off multi-GB transfer | Must author a Kotlin foreground-service plugin [I] | `flutter_foreground_task` / downloader plugins exist [V/D] | Native `Service` + `dataSync` type directly [V] | **Blocked**: background limits, no stick writes |
| Resumable HTTPS | Rust `reqwest` in the service; solid | Dart `http`/`dio` + plugin; solid | OkHttp on Android; solid | Possible in theory, but no stick target |
| Tailscale/server talk | Any HTTP stack; excellent | Excellent | Excellent | Excellent |
| Linux desktop | Native, small, Nix-friendly (Rust + WebKitGTK) | Supported desktop target [D] | Compose Desktop on JVM [V] | Trivial |
| Plugin/glue effort | **High** (Kotlin plugin for permission + FGS) | **Low–medium** (off-the-shelf plugins) | **Lowest** on Android | n/a |

### Ranking [I]

1. **Flutter** — best overall: one UI for Android + Linux, off-the-shelf Android plugins for exactly the two hard requirements, and a well-populated ecosystem. Cost: Dart, and NixOS packaging of the Flutter SDK/Android toolchain is more awkward than Rust.
2. **Kotlin Multiplatform + Compose** — best *Android* choice: native file access, foreground service and permissions with no plugin risk, shared Compose UI for Android and Linux desktop. Cost: JVM desktop packaging, Kotlin, smaller desktop ecosystem.
3. **Tauri 2** — best desktop/Nix fit and lets the Rust core reuse existing crates (and call the Python CLI as a sidecar), but the Android side needs custom Kotlin for storage permission and the foreground service, and fs behaviour outside app dirs is not officially documented.
4. **PWA** — not viable for the Android stick writer; keep it as an option for the home-forge control-plane UI only.

If the user prefers a **split architecture** rather than one codebase, the lowest-risk shape is: control plane web UI (works on desktop and as a PWA), plus a thin native Android transfer app (Kotlin) that only handles stick I/O and resumable transfer [I].

## Control-plane backend on home-forge

- **HTTP**: FastAPI + uvicorn (well maintained) [D]. **Progress streaming**: Server-Sent Events (`sse-starlette`) for job logs/progress; WebSocket only if bidirectional interaction is needed [I].
- **Starting/monitoring systemd units**: the simplest and most consistent option with the existing design is `systemctl start/stop/status` via subprocess plus a narrowly scoped **polkit rule** (this is exactly the `refresh` sequencer pattern in ARCHITECTURE.md [V]). If structured signals are needed, use a D-Bus library: `dbus-fast` (async, maintained) or `pystemd` (systemd-owned, Cython over sd-bus) [D]. `jeepney` is a pure-Python alternative [D].
- **Auth via Tailscale** [V: Tailscale docs]: `Tailscale Serve` injects `Tailscale-User-Login`, `Tailscale-User-Name` and `Tailscale-User-Profile-Pic` for tailnet traffic (not Funnel), strips spoofed incoming copies, and does not populate them for tagged devices. Tailscale's own best practice is to bind the backend to localhost only, since anyone who can reach the port directly can forge headers. `tailscale whois <addr>` is the audit lookup [D: CLI docs].
- **Client libraries** [D]: `httpx` for slskd/Syncthing/Navidrome/AudioMuse, `pydantic-settings` for config, `dbus-fast` if D-Bus is needed.

## Proposed service map

| Component | Owns | Does not own |
| --- | --- | --- |
| home-forge control plane (new, FastAPI) | job state/history, trigger API, review queues (beets quarantine, stick player edits), preview aggregation, SSE progress, Tailscale-header auth, one UI for desktop/PWA | actual export/build/transfer work |
| music-manager (existing Python CLI + systemd) | NML/M3U import, store, iTunes/rekordbox/Engine exports, USB build/push/review, refresh sequencing | UI, auth, long-term state |
| Android app | USB-OTG path I/O, foreground transfer, on-device stick review/preview, talks to control plane over Tailscale | server-side exports/analysis |
| Linux desktop client | same control-plane UI (web shell) | stick I/O unless a stick is attached locally |
| beets / Tagr | matching, library DB, tag editing (Tagr also over quarantine) | DJ exports |
| slxd / Syncthing / Navidrome / AudioMuse | their existing daemons and APIs | orchestration |
| Engine DJ VM | analysis and Engine library | USB delivery |
| USB stick (via sshd4a/SFTP or phone) | target state | source of truth |

## Open questions for the user

1. Is the Android app required to do the stick transfer itself, or may it stay a review/monitor client while home-forge pushes over SFTP (the existing path)?
2. Would the app be sideloaded (allowing `MANAGE_EXTERNAL_STORAGE`) or distributed via Play (which restricts it)?
3. Framework preference: is Kotlin acceptable? Dart? Or should this stay close to Python/Rust (favoring Tauri with a Python sidecar)?
4. Does the quarantine fallback need full interactive beets (candidate search, manual edits, as-is), or is candidate selection + apply enough?
5. Should MusicGrabber be adopted as part of this work, or only surfaced/monitored if the user adds it later?
6. Should the app edit tags itself, or always link out to Tagr?
7. Auth model: Tailscale identity only, or app-level accounts for non-tailnet access?
8. Which stick is normally attached to which host (phone vs home-forge) at delivery time?
9. Is the desktop experience expected to work fully offline, or is home-forge always reachable?

## Contradictions

- **Android USB access**: the official docs say `MANAGE_EXTERNAL_STORAGE` gives root access to the USB OTG drive [V], while project memory [#8801] records that Android may treat removable storage as non-POSIX and revoke grants, and Play policy discourages the permission [V]. Both are recorded; the practical behaviour needs a device test.
- **Tauri fs on Android**: the docs describe external-storage directories as usable with permission [V], while the community discussion reports access limited to app-created files in shared storage [D]. No official statement covers absolute `/storage/XXXX-XXXX` paths with `MANAGE_EXTERNAL_STORAGE`.

## Missing evidence

- Device test of `MANAGE_EXTERNAL_STORAGE` + raw path writes to a USB OTG stick after replug (for any framework).
- Tauri fs scope behaviour with all-files access; Tauri foreground-service support.
- slskd's exact API version/endpoint list: `docs.slskd.org` did not resolve from this environment, and the repo `docs/api.md` does not exist [V: fetch attempts]; the API's existence is supported only by the official config docs and the third-party client.
- Lexicon's API/mobile plan gating (carried from prior research, still unverified).
- Identity of "Harmony" and "endjine" in the user's reference list.
- Release dates for Lexicon, MIXO, Rekord Buddy beyond the "discontinued 2020" secondary report.

## Sources

Kept:
- MusicGrabber: https://github.com/dbv111m/musicgrabber (README, structure, licence, activity)
- Beets CLI: https://docs.beets.io/en/latest/reference/cli.html ; beets events: https://docs.beets.io/en/stable/dev/plugins/events.html
- beets-flask: https://github.com/pSpitzner/beets-flask and https://beets-flask.readthedocs.io/latest/
- Android all-files access: https://developer.android.com/training/data-storage/manage-all-files
- Android SAF: https://developer.android.com/training/data-storage/shared/documents-files
- Android foreground-service timeouts: https://developer.android.com/develop/background-work/services/fgs/timeout
- Tauri fs plugin: https://v2.tauri.app/plugin/file-system/ ; Tauri 2 release: https://v2.tauri.app/blog/tauri-20/ ; discussion: https://github.com/tauri-apps/tauri/discussions/11090
- Can I use File System Access API: https://caniuse.com/native-filesystem-api
- Tailscale Serve identity headers: https://tailscale.com/docs/features/tailscale-serve
- Syncthing events: https://docs.syncthing.net/dev/events.html
- Navidrome Subsonic API: https://www.navidrome.org/docs/developers/subsonic-api/
- AudioMuse-AI: https://github.com/NeptuneHub/AudioMuse-AI
- Compose Multiplatform: https://kotlinlang.org/compose-multiplatform/
- slskd: https://github.com/slskd/slskd (config docs) and https://slskd-api.readthedocs.io/
- pyrekordbox: https://github.com/dylanljones/pyrekordbox ; libdjinterop: https://github.com/xsco/libdjinterop
- Lexicon: https://www.lexicondj.com/manual/sync ; MIXO: https://www.mixo.dj/

Rejected:
- SEO listicles and Reddit threads about USB OTG (used only for leads, not evidence).
- Vendor marketing pages for DJ managers beyond feature/price surface claims.
- Medium posts on Android behaviour changes (replaced by the official Android docs).
