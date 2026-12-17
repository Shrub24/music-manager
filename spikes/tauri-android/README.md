# Tauri 2 Android capability spike

Throwaway probe for the music-manager companion app. It answers one question:
**can Tauri 2 (Rust core + a small Kotlin plugin) do raw-path USB-OTG file I/O
and a screen-off resumable download on Android, and how much of it can be
shared with the Linux desktop build?**

The Rust check code is the same on both targets: plain `std::fs`, `rusqlite`
and `reqwest` (rustls). Android-only pieces are a small Kotlin Tauri plugin
(all-files-access settings intent + status, foreground service start/stop,
share) and a `dataSync` foreground service.

Scope is deliberately minimal: one screen, one button per check, a results log
and a JSON report. No styling, no abstractions.

## Layout

```
flake.nix / flake.lock        self-contained dev shell (nixpkgs + fenix + Android SDK/NDK)
justfile                     documented build/run commands
ui/                          plain HTML/JS frontend (no npm)
src-tauri/Cargo.toml          Rust crate (lib + desktop bin)
src-tauri/src/lib.rs         all checks, shared by desktop and Android
src-tauri/tauri.conf.json     Tauri config
src-tauri/icons/icon.png     app icon required by tauri::generate_context!
src-tauri/gen/android/       generated Gradle project (checked in), including the Kotlin
                             AllFilesPlugin, TransferService and manifest permissions
scripts/range_server.py      Range-capable test file server
```

## Build and run

Everything runs inside the spike's dev shell:

```sh
cd spikes/tauri-android
nix develop            # or: nix develop path:.   when the files are not committed yet
```

Toolchain provided by the flake: Rust 1.100.1 with the `aarch64-linux-android`
and `x86_64-linux-android` std targets (fenix), Tauri CLI 2.13.0, Android SDK
platforms 36/37 with build-tools 36.0.0/37.0.0, NDK 30.0.16248370, JDK 21 and
Gradle.

### Linux desktop

```sh
just desktop           # cargo run; the window opens
just desktop-build     # cargo build only
```

Headless equivalent used to capture a report without clicking the UI:

```sh
cd src-tauri
./target/debug/android-spike --cli --path /tmp/spike-target \
  --url http://127.0.0.1:8765/test-32m.bin --abort-mib 8 --state-dir /tmp/spike-state
```

It runs the same `check_mounts`, `check_io` and download functions as the
buttons and prints the same JSON report.

Enter any directory (a temp dir is fine) in the path field, then run checks
2, 3 and 4. Check 1 is Android-only and reports `skipped` on desktop.

### Android APK

```sh
just android-init      # once: cargo tauri android init --skip-targets-install
just apk               # cargo tauri android build --debug --apk --target aarch64
```

`--skip-targets-install` is required because the flake ships the Android Rust
targets and there is no rustup in the Nix toolchain.

The debug APK is signed with the generated debug keystore. Expected output:

```
src-tauri/gen/android/app/build/outputs/apk/universal/debug/app-universal-debug.apk
```

Install it (phone with USB debugging, or copy the APK over and open it):

```sh
adb install -r src-tauri/gen/android/app/build/outputs/apk/universal/debug/app-universal-debug.apk
```

The app is meant to be sideloaded; it is not Play-Store compliant
(`MANAGE_EXTERNAL_STORAGE` is restricted there).

First Gradle run downloads Android Gradle Plugin/Kotlin artifacts into
`$GRADLE_USER_HOME` (`~/.cache/gradle`), so it needs network. SDK, NDK, JDK,
Gradle, Rust (with Android targets) and the Tauri CLI all come from the flake.

### Serve a large test file for check 4

`python3 -m http.server` does not implement Range requests, so the resume would
fail by design. Use the bundled server (or Caddy, which supports Range):

```sh
head -c 256M /dev/zero > /tmp/test-256m.bin
python3 scripts/range_server.py 8000 /tmp
# URL: http://<home-forge-tailscale-ip>:8000/test-256m.bin

# alternative with caddy:
caddy file-server --root /tmp --listen :8000
```

The download check deliberately aborts after N MiB (default 8), then resumes
with `Range: bytes=N-`. It reports a failure if the server answers the resume
with `200` instead of `206`.

## Verified in this environment

On 2026-12-17, on x86_64 Linux:

- `nix develop path:.` realizes the shell: rustc 1.100.1, tauri-cli 2.13.0,
  Android SDK platform 36/37, build-tools 36.0.0/37.0.0, NDK 30.0.16248370.
- `cargo build` (desktop) succeeds.
- The headless desktop run against a temp directory passes all three checks:
  storage mounts/free space, 64 MiB write+fsync/rename/SHA-256 read-back
  (2.98 s, 21.5 MiB/s) with the Engine `Track` count (3), and the resumable
  download (8 MiB before the forced abort + 24 MiB resumed, HTTP 206
  `bytes 8388608-33554431/33554432`).
- `cargo tauri android build --debug --apk --target aarch64` produces a signed
  debug APK (167 MB universal debug build):

  ```
  src-tauri/gen/android/app/build/outputs/apk/universal/debug/app-universal-debug.apk
  ```

  It is signed with the Android debug certificate, package
  `com.musicmanager.spike`, targetSdk 37, contains
  `lib/arm64-v8a/libandroid_spike_lib.so`, and declares
  `MANAGE_EXTERNAL_STORAGE`, `FOREGROUND_SERVICE_DATA_SYNC`, `WAKE_LOCK` and
  `POST_NOTIFICATIONS`.

Not verifiable here: anything that needs the phone (all-files-access grant,
USB-OTG path writes, replug persistence, screen-off transfer).

## Checks

| # | What it proves |
|---|---|
| 1 | `MANAGE_EXTERNAL_STORAGE` can be requested with `ACTION_MANAGE_APP_ALL_FILES_ACCESS_PERMISSION` and read back with `Environment.isExternalStorageManager()`. |
| 2 | USB-OTG volumes are visible as real mounts under `/storage` (excluding emulated/self), with free space from `statvfs`. |
| 3 | Raw-path write/fsync/rename-over-existing/read-back-SHA-256/delete on that volume works, and an existing Engine `Database2/m.db` can be opened read-only with SQLite and counted. |
| 4 | A resumable HTTP download into the stick works, ranges are honoured, and it runs inside a `dataSync` foreground service while the screen is off. |
| 5 | After replug or app restart, checks 2+3 still pass **without** asking for permission again (the permission is only read, never requested). |

Check 4's foreground service:

- started/stopped from the Kotlin plugin while the Rust download task runs;
- shows an ongoing notification with downloaded bytes/percent;
- holds a partial wake lock;
- samples `PowerManager.isInteractive` into `service-state.json`, which the
  Rust check folds into its result (`screen_off_observed`).

If the screen stayed on, the report says so: leave the phone locked during the
download and it should record non-interactive samples.

## Report

Every result is appended to the on-screen log. **Save + show JSON report**
writes `report.json` and displays it; **Copy** puts it on the clipboard and
**Share** (Android) opens the system share sheet.

Location:

- Android: `/data/user/0/com.musicmanager.spike/files/report.json`
- Desktop: `$XDG_DATA_HOME/com.musicmanager.spike/report.json`
  (usually `~/.local/share/com.musicmanager.spike/report.json`)

Schema: `android-spike-report/v1` with `timestamp`, `device`,
`all_files_access` and `checks[]` (`id`, `title`, `status`
`pass|fail|error|skipped`, `detail`, `data`).

## Replug / restart test

1. Attach the stick, grant all-files access, run checks 2 and 3.
2. Unplug and replug the stick (or force-stop and reopen the app).
3. Press **5. Recheck** with the same path. It reruns 2+3 and reports the
   permission state without opening the settings screen.

## What this spike does not cover

- Actual delivery of a multi-GB stick library (this only moves one test file).
- Engine/Pioneer database writes; the Engine DB is opened read-only.
- Android 15's 6-hour `dataSync` foreground-service cap (the test is far shorter).
- Play Store policy, release signing, or any UI beyond the probe screen.
