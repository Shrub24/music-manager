## 1. Rename

- [x] 1.1 Rename package, CLI, flake outputs, NixOS module, units, docs and live OpenSpec specs to music-manager; keep archived changes unchanged.
- [ ] 1.2 Update nix-homelab input, option and unit references; verify home-forge builds.
- [ ] 1.3 Rename the GitHub repository (operator step) and point the homelab input at it.

## 2. Feasibility spike

- [ ] 2.1 Build `spikes/tauri-android` (APK and Linux) with the storage, persistence and transfer checks.
- [ ] 2.2 Run the checks on the phone with a stick attached; record the report and decide Tauri or Flutter.

## 3. Delivery plans and runs

- [ ] 3.1 Define the versioned delivery plan and per-operation result; make the planner emit it from the existing push logic.
- [ ] 3.2 Add the executor contract tests and the local executor; move CLI and TUI delivery onto plan + executor.
- [ ] 3.3 Add run directories, event log and run reports; make refresh, build, review and delivery write them.

## 4. Control plane

- [ ] 4.1 Add the localhost ASGI service with Tailscale Serve identity, runs API, SSE events and Range blob downloads.
- [ ] 4.2 Add the NixOS service, polkit-limited unit starts and homelab wiring.

## 5. App

- [ ] 5.1 Mock up the DJ screens with the user.
- [ ] 5.2 Build the app shell, the Rust executor passing the contract tests, and the DJ screens.
- [ ] 5.3 Deliver to the live stick from the phone; confirm a repeat delivery transfers nothing.
- [ ] 5.4 Remove SSH/SFTP delivery.
