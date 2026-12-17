# Design: music-manager

## Context

Research: `docs/research/companion-app.md`. Decisive constraints:

- A browser cannot write a USB stick on Android; a native app needs `MANAGE_EXTERNAL_STORAGE` for raw paths on the OTG drive (sideloaded app, so Play policy does not apply).
- Multi-GB transfers on Android need a `dataSync` foreground service, capped at 6 h per 24 h on Android 15.
- Tauri 2 has no built-in request for all-files access and no foreground-service support; both need a small Kotlin plugin. Whether Tauri's fs layer reaches `/storage/XXXX-XXXX` is unverified.

## Decisions

1. **Name and break.** `music-manager` replaces `traktor-m3u-sync` everywhere except archived OpenSpec history. No compatibility aliases. The `playlist-sync` identity stays because it names the Unix user and its data, not the product; configured state paths stay so persisted stick state (device UUID, hashes) survives.
2. **Decide on home-forge, act next to the stick.** Planning keeps today's guards: exact stick `m.db` SHA-256 replacement guard, refusal on player-edited Pioneer analysis, databases installed last, per-stick state. The plan is a versioned JSON document naming the stick and database hashes it was made against, operations (copy on stick by hash, fetch blob, install), expected hashes, and install order. Executors report a result per operation; the planner records the outcome.
3. **Executor contract.** Operations: list sticks, read, hash, copy-on-stick, receive (into `.music-manager-staging/` on the stick), install (verify staged hashes, rename into place, databases last), remove staging. Implementations: local (Python; mounted sticks, desktop, tests), Tauri app (Rust), and the existing SSH path until retired. All pass the same contract tests.
4. **Runs.** A run is a directory on home-forge holding the request, plan, append-only event log and final report. Runs are executed by systemd units (so they survive client disconnects) and never block on a decision: preview and apply are separate runs tied by recorded hashes, as review and approve already are. `refresh.json` and build reports become run reports.
5. **Control plane.** A Python ASGI service in the same package, bound to localhost and published with `tailscale serve`, trusting only Serve's identity headers. Endpoints: start/list/get runs, stream run events (SSE), decisions, stick plans, and blob downloads with HTTP Range. Units are started through polkit rules limited to named units, as refresh does.
6. **App.** Tauri 2, one Rust core for Linux desktop and Android. The Rust stick executor implements the contract; a Kotlin plugin requests all-files access and hosts the foreground service. The app pulls plans and blobs over HTTPS, so the phone needs no inbound SSH. Screens follow the Sync Manager: home/status, stick picker, playlist tree with `+ - ^` markers, review diff, preview, progress to "safe to eject", run history. Screens were agreed from layout mock-ups: one responsive layout for phone and desktop (split only if needed), Material dark, modern and minimal.
7. **Spike gates the framework (decided: Tauri).** On the OnePlus (Android SDK 37) the spike got all-files access, listed the stick from `/proc/mounts`, wrote, fsynced, renamed, verified and deleted 64 MiB on `/storage/4A21-0000` at 6.5–8.1 MiB/s through Android's FUSE layer, and opened the stick `m.db` read-only. The screen-off download and replug/restart checks were not run and are verified during live delivery. The spike's original gate: `spikes/tauri-android` checks on the real phone and stick: grant all-files access; list sticks from `/proc/mounts`; write, fsync, rename, verify and delete on the stick; open `m.db` read-only; survive replug and app restart; finish a multi-GB resumable download with the screen off. Failing the storage checks moves the app to Flutter with the same contract; failing only the transfer check means more Kotlin service work.

## Risks

- Android may revoke or change removable-storage access after replug; the spike measures it.
- A first full copy can exceed the foreground-service window; the executor must resume across service restarts.
- Pioneer's three databases are still replaced one by one; a retry completes an interrupted switch.

## Deferred

Beets quarantine review (follow beets-flask's preview-and-decide model through beets' own importer), MusicGrabber (shared folder plus Apprise events), slskd/Navidrome/Syncthing adapters, cross-format audio deduplication on the stick, Pioneer edit import.
