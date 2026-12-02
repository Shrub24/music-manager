# Grow the sync worker into music-manager

## Why

DJ sync now spans playlist refresh, Engine analysis, two USB formats, player-edit review and delivery to a stick on a phone. Operating it needs SSH, systemd commands and a terminal, delivery through sshd4a costs one network round trip per file, and there is no way to see a run, approve a change or deliver to a stick from the phone or desktop. The same gap exists for the rest of the music pipeline. The repository's name and scope (Traktor and M3U) no longer describe it.

## What changes

- **BREAKING** Rename the project to `music-manager`: Python package `music_manager`, CLI `music-manager`, flake outputs, NixOS module `services.music-manager` and unit names `music-manager-*`. No aliases. The `playlist-sync` service identity and configured state paths are unchanged.
- Separate deciding from doing in USB delivery: home-forge produces a versioned **delivery plan**; a **stick executor** next to the stick carries it out and reports per operation. Add a local executor for mounted sticks and tests.
- Record every operator action as a **run** with an ID, event log and versioned report, shared by the CLI, TUI and app.
- Add a **control plane** on home-forge: an HTTPS API served only on the tailnet with Tailscale identity, run tracking with streamed progress, decisions, and a content-addressed file store with resumable downloads.
- Add a **Tauri 2 app** for Linux desktop and Android that drives the control plane and runs the stick executor, after a feasibility spike on the target phone. Flutter is the fallback if Tauri cannot get raw-path stick access.
- Retire SSH/SFTP delivery once the app executor delivers.

## Scope

In scope: the rename, delivery plans, runs, the control plane for the DJ domain, the app shell, stick executor and DJ screens. Deferred to later changes: beets quarantine review, MusicGrabber, slskd/Navidrome/Syncthing adapters, audio deduplication across formats and Pioneer edit import. Existing tools (beets, slskd, Navidrome, Tagr) are complemented, not replaced. systemd remains the supervisor.

## Impact

- Code: every module path, the CLI name, the NixOS module and its tests.
- Deployment: nix-homelab must rename its input and option references and the unit names it starts; the GitHub repository rename is a separate operator step.
- Research: `docs/research/companion-app.md`.
