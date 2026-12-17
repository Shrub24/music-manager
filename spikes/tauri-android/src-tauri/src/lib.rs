use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::fs::{self, File, OpenOptions};
use std::io::{BufReader, BufWriter, Read, Write};
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

const MIB: u64 = 1024 * 1024;
const WRITE_TOTAL: u64 = 64 * MIB;

#[cfg(target_os = "android")]
struct AllFiles<R: tauri::Runtime>(tauri::plugin::PluginHandle<R>);

/// Registers the Kotlin helper plugin on Android. The commands below are app
/// commands (not plugin commands), so no plugin ACL entry is needed.
fn allfiles_plugin<R: tauri::Runtime>() -> tauri::plugin::TauriPlugin<R> {
    tauri::plugin::Builder::new("allfiles")
        .setup(|_app, _api| {
            #[cfg(target_os = "android")]
            {
                use tauri::Manager;
                let handle =
                    _api.register_android_plugin("com.musicmanager.spike", "AllFilesPlugin")?;
                _app.manage(AllFiles(handle));
            }
            Ok(())
        })
        .build()
}

#[tauri::command]
fn allfiles_status<R: tauri::Runtime>(app: tauri::AppHandle<R>) -> Result<Value, String> {
    #[cfg(target_os = "android")]
    {
        use tauri::Manager;
        let handle = app.state::<AllFiles<R>>();
        return handle
            .0
            .run_mobile_plugin("status", ())
            .map_err(|e| e.to_string());
    }
    #[cfg(not(target_os = "android"))]
    {
        let _ = app;
        Ok(json!({ "granted": false, "android": false }))
    }
}

#[tauri::command]
fn allfiles_request<R: tauri::Runtime>(app: tauri::AppHandle<R>) -> Result<(), String> {
    #[cfg(target_os = "android")]
    {
        use tauri::Manager;
        let handle = app.state::<AllFiles<R>>();
        handle
            .0
            .run_mobile_plugin::<Value>("request", ())
            .map(|_| ())
            .map_err(|e| e.to_string())
    }
    #[cfg(not(target_os = "android"))]
    {
        let _ = app;
        Ok(())
    }
}

#[tauri::command]
fn allfiles_start_transfer<R: tauri::Runtime>(
    app: tauri::AppHandle<R>,
    state_dir: String,
    title: String,
) -> Result<(), String> {
    #[cfg(target_os = "android")]
    {
        use tauri::Manager;
        let handle = app.state::<AllFiles<R>>();
        handle
            .0
            .run_mobile_plugin::<Value>(
                "startTransfer",
                json!({ "stateDir": state_dir, "title": title }),
            )
            .map(|_| ())
            .map_err(|e| e.to_string())
    }
    #[cfg(not(target_os = "android"))]
    {
        let _ = (app, state_dir, title);
        Ok(())
    }
}

#[tauri::command]
fn allfiles_stop_transfer<R: tauri::Runtime>(app: tauri::AppHandle<R>) -> Result<(), String> {
    #[cfg(target_os = "android")]
    {
        use tauri::Manager;
        let handle = app.state::<AllFiles<R>>();
        handle
            .0
            .run_mobile_plugin::<Value>("stopTransfer", ())
            .map(|_| ())
            .map_err(|e| e.to_string())
    }
    #[cfg(not(target_os = "android"))]
    {
        let _ = app;
        Ok(())
    }
}

#[tauri::command]
fn allfiles_share<R: tauri::Runtime>(app: tauri::AppHandle<R>, text: String) -> Result<(), String> {
    #[cfg(target_os = "android")]
    {
        use tauri::Manager;
        let handle = app.state::<AllFiles<R>>();
        handle
            .0
            .run_mobile_plugin::<Value>("share", json!({ "text": text }))
            .map(|_| ())
            .map_err(|e| e.to_string())
    }
    #[cfg(not(target_os = "android"))]
    {
        let _ = (app, text);
        Ok(())
    }
}

#[tauri::command]
fn state_dir(app: tauri::AppHandle) -> Result<String, String> {
    use tauri::Manager;
    let dir = app.path().app_data_dir().map_err(|e| e.to_string())?;
    fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
    Ok(dir.display().to_string())
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct CheckResult {
    pub id: String,
    pub title: String,
    /// pass | fail | error | skipped
    pub status: String,
    pub detail: String,
    #[serde(default)]
    pub data: Value,
}

impl CheckResult {
    fn new(id: &str, title: &str, status: &str, detail: impl Into<String>, data: Value) -> Self {
        Self {
            id: id.into(),
            title: title.into(),
            status: status.into(),
            detail: detail.into(),
            data,
        }
    }

    fn pass(id: &str, title: &str, detail: impl Into<String>, data: Value) -> Self {
        Self::new(id, title, "pass", detail, data)
    }

    fn fail(id: &str, title: &str, detail: impl Into<String>, data: Value) -> Self {
        Self::new(id, title, "fail", detail, data)
    }

    fn skipped(id: &str, title: &str, detail: impl Into<String>) -> Self {
        Self::new(id, title, "skipped", detail, Value::Null)
    }
}

#[derive(Clone, Debug, Serialize)]
pub struct DeviceInfo {
    pub os: String,
    pub arch: String,
    pub family: String,
    pub hostname: String,
    pub kernel: String,
    pub android: Option<AndroidInfo>,
}

#[derive(Clone, Debug, Serialize)]
pub struct AndroidInfo {
    pub model: String,
    pub manufacturer: String,
    pub release: String,
    pub sdk: String,
}

fn read_android_prop(key: &str) -> Option<String> {
    let mut files = vec![
        "/system/build.prop".to_string(),
        "/vendor/build.prop".to_string(),
        "/product/build.prop".to_string(),
    ];
    if let Ok(extra) = std::env::var("ANDROID_BUILD_PROP") {
        files.push(extra);
    }
    for file in files {
        let Ok(text) = fs::read_to_string(&file) else {
            continue;
        };
        for line in text.lines() {
            let line = line.trim();
            if let Some(rest) = line.strip_prefix(key) {
                if let Some(value) = rest.strip_prefix('=') {
                    return Some(value.trim().to_string());
                }
            }
        }
    }
    None
}

fn hostname() -> String {
    fs::read_to_string("/etc/hostname")
        .map(|s| s.trim().to_string())
        .ok()
        .filter(|s| !s.is_empty())
        .or_else(|| std::env::var("HOSTNAME").ok())
        .unwrap_or_else(|| "unknown".into())
}

fn kernel() -> String {
    fs::read_to_string("/proc/version")
        .map(|s| s.trim().to_string())
        .unwrap_or_else(|_| "unknown".into())
}

pub fn device_info_inner() -> DeviceInfo {
    let is_android = cfg!(target_os = "android");
    let android = is_android.then(|| AndroidInfo {
        model: read_android_prop("ro.product.model").unwrap_or_else(|| "unknown".into()),
        manufacturer: read_android_prop("ro.product.manufacturer")
            .unwrap_or_else(|| "unknown".into()),
        release: read_android_prop("ro.build.version.release").unwrap_or_else(|| "unknown".into()),
        sdk: read_android_prop("ro.build.version.sdk").unwrap_or_else(|| "unknown".into()),
    });
    DeviceInfo {
        os: std::env::consts::OS.into(),
        arch: std::env::consts::ARCH.into(),
        family: std::env::consts::FAMILY.into(),
        hostname: hostname(),
        kernel: kernel(),
        android,
    }
}

#[tauri::command]
fn device_info() -> DeviceInfo {
    device_info_inner()
}

#[cfg(unix)]
fn space(path: &Path) -> Option<(u64, u64, u64)> {
    use std::os::unix::ffi::OsStrExt;
    let c = std::ffi::CString::new(path.as_os_str().as_bytes()).ok()?;
    let mut s: libc::statvfs = unsafe { std::mem::zeroed() };
    if unsafe { libc::statvfs(c.as_ptr(), &mut s) } != 0 {
        return None;
    }
    let block = s.f_frsize as u64;
    Some((
        s.f_blocks as u64 * block,
        s.f_bfree as u64 * block,
        s.f_bavail as u64 * block,
    ))
}

#[cfg(not(unix))]
fn space(_path: &Path) -> Option<(u64, u64, u64)> {
    None
}

fn space_json(path: &Path) -> Value {
    match space(path) {
        Some((total, free, available)) => json!({
            "path": path.display().to_string(),
            "total_bytes": total,
            "free_bytes": free,
            "available_bytes": available,
        }),
        None => json!({ "path": path.display().to_string(), "error": "statvfs failed" }),
    }
}

#[derive(Clone, Debug, Serialize)]
struct MountEntry {
    source: String,
    mount_point: String,
    fs_type: String,
}

fn proc_mounts() -> Vec<MountEntry> {
    let Ok(text) = fs::read_to_string("/proc/mounts") else {
        return Vec::new();
    };
    text.lines()
        .filter_map(|line| {
            let mut parts = line.split_whitespace();
            let source = parts.next()?.to_string();
            let mount_point = parts.next()?.replace("\\040", " ");
            let fs_type = parts.next()?.to_string();
            Some(MountEntry {
                source,
                mount_point,
                fs_type,
            })
        })
        .collect()
}

fn storage_volumes() -> Vec<MountEntry> {
    proc_mounts()
        .into_iter()
        .filter(|m| {
            let p = m.mount_point.as_str();
            p.starts_with("/storage/")
                && !p.starts_with("/storage/emulated")
                && p != "/storage/self"
                && !p.starts_with("/storage/self/")
        })
        .collect()
}

#[tauri::command]
fn check_mounts(path: Option<String>) -> CheckResult {
    let volumes = storage_volumes();
    let volume_data: Vec<Value> = volumes
        .iter()
        .map(|m| {
            let mut v = space_json(Path::new(&m.mount_point));
            v["source"] = json!(m.source);
            v["fs_type"] = json!(m.fs_type);
            v
        })
        .collect();
    let path_data = path
        .as_deref()
        .filter(|p| !p.trim().is_empty())
        .map(|p| space_json(Path::new(p)));

    let android = cfg!(target_os = "android");
    let data = json!({
        "android": android,
        "volumes": volume_data,
        "path": path_data,
        "all_mounts_under_storage": proc_mounts()
            .into_iter()
            .filter(|m| m.mount_point.starts_with("/storage"))
            .map(|m| json!({"mount_point": m.mount_point, "fs_type": m.fs_type, "source": m.source}))
            .collect::<Vec<_>>(),
    });

    if android && volumes.is_empty() {
        return CheckResult::fail(
            "mounts",
            "Storage mounts",
            "No non-emulated volume under /storage; is the USB stick attached?",
            data,
        );
    }
    if !android && path_data.is_none() {
        return CheckResult::skipped(
            "mounts",
            "Storage mounts",
            "Desktop: enter a path to inspect its filesystem, or list /storage volumes (none on this host).",
        );
    }
    let summary = if volumes.is_empty() {
        format!("path {}", path.as_deref().unwrap_or("?"))
    } else {
        volumes
            .iter()
            .map(|m| m.mount_point.clone())
            .collect::<Vec<_>>()
            .join(", ")
    };
    CheckResult::pass(
        "mounts",
        "Storage mounts",
        format!("Volumes: {summary}"),
        data,
    )
}

fn write_pattern_block() -> Vec<u8> {
    let mut block = vec![0u8; MIB as usize];
    for (i, b) in block.iter_mut().enumerate() {
        *b = ((i * 31 + 7) % 251) as u8;
    }
    block
}

fn hash_file(path: &Path) -> std::io::Result<(String, u64)> {
    let mut reader = BufReader::with_capacity(MIB as usize, File::open(path)?);
    let mut hasher = Sha256::new();
    let mut buf = vec![0u8; MIB as usize];
    let mut total = 0u64;
    loop {
        let n = reader.read(&mut buf)?;
        if n == 0 {
            break;
        }
        hasher.update(&buf[..n]);
        total += n as u64;
    }
    Ok((hex(&hasher.finalize()), total))
}

fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|b| format!("{b:02x}")).collect()
}

fn engine_db_check(root: &Path) -> Value {
    let db = root.join("Engine Library").join("Database2").join("m.db");
    if !db.is_file() {
        return json!({ "present": false, "path": db.display().to_string() });
    }
    match rusqlite::Connection::open_with_flags(
        &db,
        rusqlite::OpenFlags::SQLITE_OPEN_READ_ONLY | rusqlite::OpenFlags::SQLITE_OPEN_NO_MUTEX,
    ) {
        Ok(conn) => {
            match conn.query_row("SELECT count(*) FROM Track", [], |row| row.get::<_, i64>(0)) {
                Ok(count) => {
                    json!({ "present": true, "path": db.display().to_string(), "track_count": count })
                }
                Err(err) => {
                    json!({ "present": true, "path": db.display().to_string(), "error": err.to_string() })
                }
            }
        }
        Err(err) => {
            json!({ "present": true, "path": db.display().to_string(), "error": err.to_string() })
        }
    }
}

#[tauri::command]
fn check_io(path: String) -> CheckResult {
    let root = PathBuf::from(&path);
    if !root.is_dir() {
        return CheckResult::fail(
            "io",
            "File and SQLite I/O",
            format!("Not a directory: {path}"),
            json!({ "path": path }),
        );
    }
    let dir = root.join("MusicManagerSpike");
    if let Err(err) = fs::create_dir_all(&dir) {
        return CheckResult::fail(
            "io",
            "File and SQLite I/O",
            format!("Cannot create {}: {err}", dir.display()),
            json!({ "path": path }),
        );
    }
    let part = dir.join("write-test.part");
    let target = dir.join("write-test.bin");
    let started = Instant::now();
    let block = write_pattern_block();
    let mut hasher = Sha256::new();
    let mut written = 0u64;
    let write_result = (|| -> std::io::Result<()> {
        let file = File::create(&part)?;
        let mut writer = BufWriter::with_capacity(MIB as usize, file);
        while written < WRITE_TOTAL {
            writer.write_all(&block)?;
            hasher.update(&block);
            written += block.len() as u64;
        }
        writer.flush()?;
        writer.get_ref().sync_all()?;
        Ok(())
    })();
    if let Err(err) = write_result {
        return CheckResult::fail(
            "io",
            "File and SQLite I/O",
            format!("Write failed after {written} bytes: {err}"),
            json!({ "path": path, "dir": dir.display().to_string(), "bytes_written": written }),
        );
    }
    let expected = hex(&hasher.finalize());

    let rename_result = (|| -> std::io::Result<()> {
        fs::write(&target, b"previous contents\n")?;
        File::open(&target)?.sync_all()?;
        fs::rename(&part, &target)?;
        Ok(())
    })();
    if let Err(err) = rename_result {
        return CheckResult::fail(
            "io",
            "File and SQLite I/O",
            format!("Rename over existing file failed: {err}"),
            json!({ "path": path, "dir": dir.display().to_string() }),
        );
    }

    let readback = hash_file(&target);
    let elapsed = started.elapsed();
    let db = engine_db_check(&root);
    let cleanup = fs::remove_file(&target);

    let (status, detail, actual, bytes_read) = match readback {
        Ok((hash, bytes)) if hash == expected => (
            "pass",
            format!(
                "64 MiB write+fsync, rename-over-existing, SHA-256 verified in {:.2}s ({:.1} MiB/s)",
                elapsed.as_secs_f64(),
                WRITE_TOTAL as f64 / MIB as f64 / elapsed.as_secs_f64().max(0.001)
            ),
            hash,
            bytes,
        ),
        Ok((hash, bytes)) => (
            "fail",
            format!("SHA-256 mismatch: expected {expected}, read {hash}"),
            hash,
            bytes,
        ),
        Err(err) => ("fail", format!("Read-back failed: {err}"), String::new(), 0),
    };
    CheckResult::new(
        "io",
        "File and SQLite I/O",
        status,
        detail,
        json!({
            "path": path,
            "dir": dir.display().to_string(),
            "bytes_written": written,
            "bytes_read": bytes_read,
            "expected_sha256": expected,
            "actual_sha256": actual,
            "elapsed_seconds": elapsed.as_secs_f64(),
            "free_space": space_json(&root),
            "engine_db": db,
            "cleanup_ok": cleanup.is_ok(),
        }),
    )
}

#[tauri::command]
fn recheck(path: String) -> Vec<CheckResult> {
    vec![check_mounts(Some(path.clone())), check_io(path)]
}

fn now_ms() -> u128 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_millis())
        .unwrap_or(0)
}

fn write_progress(state_dir: &Path, value: &Value) {
    if state_dir.as_os_str().is_empty() {
        return;
    }
    let _ = fs::create_dir_all(state_dir);
    let path = state_dir.join("transfer-progress.json");
    let _ = fs::write(path, serde_json::to_vec_pretty(value).unwrap_or_default());
}

fn read_json(path: &Path) -> Option<Value> {
    let text = fs::read_to_string(path).ok()?;
    serde_json::from_str(&text).ok()
}

fn download_name(url: &str) -> String {
    let path = url.split(['?', '#']).next().unwrap_or(url);
    let name = path.rsplit('/').next().unwrap_or("download.bin");
    let cleaned: String = name
        .chars()
        .map(|c| {
            if c.is_ascii_alphanumeric() || matches!(c, '.' | '-' | '_') {
                c
            } else {
                '_'
            }
        })
        .collect();
    if cleaned.is_empty() || cleaned == "." || cleaned == ".." {
        "download.bin".into()
    } else {
        cleaned
    }
}

fn download_blocking(
    url: String,
    dir: String,
    state_dir: String,
    abort_after: u64,
) -> Result<CheckResult, String> {
    let dest_dir = PathBuf::from(&dir);
    fs::create_dir_all(&dest_dir).map_err(|e| format!("cannot create {dir}: {e}"))?;
    let state = PathBuf::from(&state_dir);
    let file_path = dest_dir.join(download_name(&url));
    let partial_path = dest_dir.join(format!("{}.partial", download_name(&url)));

    // A previous run may have left a partial file; resume from it.
    let mut offset = fs::metadata(&partial_path).map(|m| m.len()).unwrap_or(0);
    let started_ms = now_ms();
    let started = Instant::now();
    let client = reqwest::blocking::Client::builder()
        .timeout(None)
        .build()
        .map_err(|e| e.to_string())?;

    let mut file = OpenOptions::new()
        .create(true)
        .append(true)
        .open(&partial_path)
        .map_err(|e| format!("cannot open {}: {e}", partial_path.display()))?;

    let mut first_phase_bytes = 0u64;
    if offset == 0 {
        // Forced abort: read abort_after bytes, then drop the response.
        let mut resp = client
            .get(&url)
            .send()
            .map_err(|e| format!("request failed: {e}"))?;
        if !resp.status().is_success() {
            return Ok(CheckResult::fail(
                "download",
                "Resumable download",
                format!("HTTP {} from {url}", resp.status()),
                json!({ "url": url, "status": resp.status().as_u16() }),
            ));
        }
        let mut buf = vec![0u8; 64 * 1024];
        while first_phase_bytes < abort_after {
            let n = resp
                .read(&mut buf)
                .map_err(|e| format!("read failed: {e}"))?;
            if n == 0 {
                break;
            }
            let want = ((abort_after - first_phase_bytes) as usize).min(n);
            file.write_all(&buf[..want])
                .map_err(|e| format!("write failed: {e}"))?;
            first_phase_bytes += want as u64;
        }
        file.sync_all().map_err(|e| format!("fsync failed: {e}"))?;
        offset = first_phase_bytes;
        write_progress(
            &state,
            &json!({
                "phase": "aborted",
                "url": url,
                "path": partial_path.display().to_string(),
                "bytes_on_disk": offset,
                "started_at_ms": started_ms,
                "updated_at_ms": now_ms(),
                "done": false,
                "message": "forced abort before resume",
            }),
        );
    }

    // Resume with a Range request.
    let mut resp = client
        .get(&url)
        .header(reqwest::header::RANGE, format!("bytes={offset}-"))
        .send()
        .map_err(|e| format!("resume request failed: {e}"))?;
    let status = resp.status();
    if status != reqwest::StatusCode::PARTIAL_CONTENT {
        return Ok(CheckResult::fail(
            "download",
            "Resumable download",
            format!("Server did not honour Range (HTTP {status}); cannot resume"),
            json!({ "url": url, "status": status.as_u16(), "resume_from": offset }),
        ));
    }
    let content_range = resp
        .headers()
        .get(reqwest::header::CONTENT_RANGE)
        .and_then(|v| v.to_str().ok())
        .unwrap_or("")
        .to_string();
    let total_size = content_range
        .rsplit('/')
        .next()
        .and_then(|s| s.parse::<u64>().ok());

    let mut resumed_bytes = 0u64;
    let mut buf = vec![0u8; 256 * 1024];
    let mut last_progress = Instant::now();
    loop {
        let n = resp
            .read(&mut buf)
            .map_err(|e| format!("read failed: {e}"))?;
        if n == 0 {
            break;
        }
        file.write_all(&buf[..n])
            .map_err(|e| format!("write failed: {e}"))?;
        resumed_bytes += n as u64;
        if last_progress.elapsed() >= Duration::from_millis(500) {
            last_progress = Instant::now();
            write_progress(
                &state,
                &json!({
                    "phase": "resume",
                    "url": url,
                    "path": partial_path.display().to_string(),
                    "bytes_on_disk": offset + resumed_bytes,
                    "total_size": total_size,
                    "started_at_ms": started_ms,
                    "updated_at_ms": now_ms(),
                    "done": false,
                }),
            );
        }
    }
    file.sync_all()
        .map_err(|e| format!("final fsync failed: {e}"))?;
    drop(file);
    fs::rename(&partial_path, &file_path).map_err(|e| format!("rename failed: {e}"))?;
    let elapsed = started.elapsed();
    let final_size = fs::metadata(&file_path).map(|m| m.len()).unwrap_or(0);
    write_progress(
        &state,
        &json!({
            "phase": "done",
            "url": url,
            "path": file_path.display().to_string(),
            "bytes_on_disk": final_size,
            "total_size": total_size,
            "started_at_ms": started_ms,
            "updated_at_ms": now_ms(),
            "done": true,
        }),
    );

    // Give the foreground service one poll interval to record its final state.
    std::thread::sleep(Duration::from_millis(2500));
    let service = read_json(&state.join("service-state.json"));
    let screen_off_observed = service
        .as_ref()
        .and_then(|s| s.get("samples"))
        .and_then(|s| s.as_array())
        .map(|samples| {
            samples
                .iter()
                .any(|s| s.get("interactive") == Some(&json!(false)))
        })
        .unwrap_or(false);
    let service_running = service
        .as_ref()
        .and_then(|s| s.get("service_running"))
        .and_then(|v| v.as_bool())
        .unwrap_or(false);
    let bytes = first_phase_bytes + resumed_bytes;
    let complete = total_size.map(|t| final_size == t).unwrap_or(true);
    let status = if complete && resumed_bytes > 0 {
        "pass"
    } else {
        "fail"
    };
    let detail = format!(
        "{} bytes total ({} before forced abort + {} resumed) in {:.1}s; Range honoured ({}); screen-off observed: {}",
        bytes,
        first_phase_bytes,
        resumed_bytes,
        elapsed.as_secs_f64(),
        content_range,
        screen_off_observed
    );
    Ok(CheckResult::new(
        "download",
        "Resumable download",
        status,
        detail,
        json!({
            "url": url,
            "path": file_path.display().to_string(),
            "bytes_before_abort": first_phase_bytes,
            "bytes_resumed": resumed_bytes,
            "bytes_total": bytes,
            "final_size": final_size,
            "expected_size": total_size,
            "content_range": content_range,
            "elapsed_seconds": elapsed.as_secs_f64(),
            "range_honoured": true,
            "screen_off_observed": screen_off_observed,
            "foreground_service_running_at_end": service_running,
            "foreground_service_state": service,
        }),
    ))
}

#[tauri::command]
async fn download(
    url: String,
    dir: String,
    state_dir: String,
    abort_after: Option<u64>,
) -> Result<CheckResult, String> {
    tauri::async_runtime::spawn_blocking(move || {
        download_blocking(url, dir, state_dir, abort_after.unwrap_or(8 * MIB))
    })
    .await
    .map_err(|e| e.to_string())?
}

#[derive(Serialize)]
struct SavedReport {
    path: String,
    json: String,
}

#[tauri::command]
fn save_report(
    app: tauri::AppHandle,
    checks: Vec<CheckResult>,
    all_files_access: Option<Value>,
    state_dir: Option<String>,
) -> Result<SavedReport, String> {
    use tauri::Manager;
    let dir = match state_dir.filter(|s| !s.trim().is_empty()) {
        Some(dir) => PathBuf::from(dir),
        None => app.path().app_data_dir().map_err(|e| e.to_string())?,
    };
    fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
    let report = json!({
        "schema": "android-spike-report/v1",
        "timestamp": chrono::Utc::now().to_rfc3339(),
        "device": device_info_inner(),
        "all_files_access": all_files_access,
        "checks": checks,
    });
    let json = serde_json::to_string_pretty(&report).map_err(|e| e.to_string())?;
    let path = dir.join("report.json");
    fs::write(&path, &json).map_err(|e| e.to_string())?;
    Ok(SavedReport {
        path: path.display().to_string(),
        json,
    })
}

pub fn cli_report(path: &str, url: Option<&str>, abort_after: u64, state_dir: &str) -> Value {
    let mut checks = vec![
        check_mounts(Some(path.to_string())),
        check_io(path.to_string()),
    ];
    if let Some(url) = url {
        checks.push(
            download_blocking(
                url.to_string(),
                path.to_string(),
                state_dir.to_string(),
                abort_after,
            )
            .unwrap_or_else(|err| {
                CheckResult::new("download", "Resumable download", "error", err, Value::Null)
            }),
        );
    }
    json!({
        "schema": "android-spike-report/v1",
        "timestamp": chrono::Utc::now().to_rfc3339(),
        "device": device_info_inner(),
        "all_files_access": Value::Null,
        "checks": checks,
    })
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .plugin(allfiles_plugin())
        .invoke_handler(tauri::generate_handler![
            device_info,
            check_mounts,
            check_io,
            recheck,
            download,
            save_report,
            state_dir,
            allfiles_status,
            allfiles_request,
            allfiles_start_transfer,
            allfiles_stop_transfer,
            allfiles_share
        ])
        .run(tauri::generate_context!())
        .expect("error while running tauri application");
}
