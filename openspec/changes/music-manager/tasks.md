## 1. Rename

- [x] 1.1 Rename package, CLI, flake outputs, NixOS module, units, docs and live OpenSpec specs to music-manager; keep archived changes unchanged.
- [x] 1.2 Update nix-homelab input, option and unit references; verify home-forge builds.
- [x] 1.3 Rename the GitHub repository (operator step) and point the homelab input at it.

## 2. Feasibility spike

- [x] 2.1 Build `spikes/tauri-android` (APK and Linux) with the storage, persistence and transfer checks.
- [x] 2.2 Run the checks on the phone with a stick attached; record the report and decide Tauri or Flutter. Tauri chosen: all-files access, stick listing from `/proc/mounts`, write/fsync/rename/SHA-256 and read-only `m.db` passed on the OnePlus (SDK 37, `/storage/4A21-0000`). Screen-off resumable download and replug persistence were not run; 5.3 covers them.

## 3. Delivery plans and runs

- [x] 3.1 Define the versioned delivery plan and per-operation result; make the planner emit it from the existing push logic.
- [x] 3.2 Add the executor contract tests and the local executor; move CLI and TUI delivery onto plan + executor.
- [ ] 3.3 Add run directories, event log and run reports; make refresh, build, review and delivery write them.

## 4. Control plane

- [ ] 4.1 Add the localhost ASGI service with Tailscale Serve identity, runs API, SSE events and Range blob downloads.
- [ ] 4.2 Add the NixOS service, polkit-limited unit starts and homelab wiring.

## 5. App

- [x] 5.1 Mock up the DJ screens with the user (one layout, Material dark, modern minimal).
- [ ] 5.2 Build the app shell, the Rust executor passing the contract tests, and the DJ screens.
- [ ] 5.3 Deliver to the live stick from the phone; confirm a repeat delivery transfers nothing.
- [ ] 5.4 Remove SSH/SFTP delivery.
