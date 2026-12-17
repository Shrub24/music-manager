const invoke = window.__TAURI__.core.invoke;

const $ = (id) => document.getElementById(id);
const logEl = $("log");
const reportEl = $("report");
const pathEl = $("path");
const urlEl = $("url");
const abortEl = $("abort");

let android = false;
let stateDir = "";
let results = [];
let lastReport = "";
let allFilesAccess = null;

function plugin(command, args = {}) {
  const commands = {
    status: "allfiles_status",
    request: "allfiles_request",
    startTransfer: "allfiles_start_transfer",
    stopTransfer: "allfiles_stop_transfer",
    share: "allfiles_share",
  };
  return invoke(commands[command], args);
}

function result(id, title, status, detail, data = null) {
  return { id, title, status, detail, data };
}

function append(entry) {
  results.push(entry);
  logEl.textContent = results.map((r) => JSON.stringify(r, null, 2)).join("\n\n");
}

function logOnly(text) {
  logEl.textContent += `\n${text}`;
}

async function run(fn) {
  try {
    await fn();
  } catch (err) {
    append(result("ui-error", "UI action", "error", String(err), null));
  }
}

async function init() {
  const device = await invoke("device_info");
  android = device.os === "android";
  $("device").textContent = `${device.os} ${device.arch} · ${device.hostname}${
    device.android ? ` · ${device.android.manufacturer} ${device.android.model} · Android ${device.android.release} (SDK ${device.android.sdk})` : ""
  }`;
  if (android) {
    stateDir = await invoke("state_dir");
    $("share").hidden = false;
    logOnly(`State directory: ${stateDir}`);
  } else {
    logOnly("Desktop build: Android-only plugin checks are reported as skipped.");
  }
  await refreshAccess(false);
}

async function accessStatus() {
  if (!android) {
    return result("access", "All-files access", "skipped", "Android only; desktop has plain filesystem access.", null);
  }
  const status = await plugin("status");
  return result(
    "access",
    "All-files access",
    status.granted ? "pass" : "fail",
    status.granted
      ? "MANAGE_EXTERNAL_STORAGE granted (Environment.isExternalStorageManager() == true)"
      : "Not granted; press “Request all-files access”, enable it in Settings, then press status again.",
    status
  );
}

async function refreshAccess(record = true) {
  const entry = await accessStatus();
  allFilesAccess = entry.data;
  if (record) append(entry);
  return entry;
}

$("access-status").onclick = () => run(refreshAccess);

$("access-request").onclick = () =>
  run(async () => {
    if (!android) {
      append(result("access-request", "Request all-files access", "skipped", "Android only.", null));
      return;
    }
    await plugin("request");
    append(
      result(
        "access-request",
        "Request all-files access",
        "pass",
        "Settings screen opened. Grant “All files access”, return to the app, then press “All-files access status”.",
        null
      )
    );
  });

$("mounts").onclick = () =>
  run(async () => {
    const path = pathEl.value.trim() || null;
    const entry = await invoke("check_mounts", { path });
    append(entry);
    const volumes = entry.data?.volumes ?? [];
    if (!pathEl.value.trim() && volumes.length > 0) {
      pathEl.value = volumes[0].path;
    }
  });

$("io").onclick = () =>
  run(async () => {
    const path = pathEl.value.trim();
    if (!path) {
      append(result("io", "File and SQLite I/O", "error", "Enter a volume or directory first.", null));
      return;
    }
    append(await invoke("check_io", { path }));
  });

$("download").onclick = () =>
  run(async () => {
    const url = urlEl.value.trim();
    const dir = pathEl.value.trim();
    if (!url || !dir) {
      append(result("download", "Resumable download", "error", "Enter both a URL and a volume/directory.", null));
      return;
    }
    const abortAfter = Math.max(1, Number(abortEl.value || 8)) * 1024 * 1024;
    if (android) {
      await plugin("startTransfer", { stateDir, title: "Resumable download test" });
    }
    try {
      append(await invoke("download", { url, dir, stateDir, abortAfter }));
    } finally {
      if (android) {
        try {
          await plugin("stopTransfer");
        } catch (err) {
          logOnly(`stopTransfer: ${err}`);
        }
      }
    }
  });

$("recheck").onclick = () =>
  run(async () => {
    const path = pathEl.value.trim();
    if (!path) {
      append(result("recheck", "Persistence recheck", "error", "Enter the same volume path as before.", null));
      return;
    }
    const access = await accessStatus();
    allFilesAccess = access.data;
    const checks = await invoke("recheck", { path });
    const ok = checks.every((c) => c.status === "pass");
    append(
      result(
        "persistence",
        "Persistence after replug / restart",
        ok ? "pass" : "fail",
        `${ok ? "Mounts and I/O still work" : "One or more rechecks failed"} without requesting permission again; all-files access now: ${
          access.data?.granted ?? "n/a"
        }`,
        { access: access.data, checks }
      )
    );
    checks.forEach(append);
  });

$("save").onclick = () =>
  run(async () => {
    if (results.length === 0) {
      logOnly("No results yet; run a check first.");
      return;
    }
    const saved = await invoke("save_report", {
      checks: results,
      allFilesAccess,
      stateDir,
    });
    lastReport = saved.json;
    reportEl.textContent = `${saved.path}\n\n${saved.json}`;
  });

$("copy").onclick = () =>
  run(async () => {
    const text = reportEl.textContent || lastReport;
    if (!text) {
      logOnly("Save the report first.");
      return;
    }
    await navigator.clipboard.writeText(text);
    logOnly("Report copied to clipboard.");
  });

$("share").onclick = () =>
  run(async () => {
    if (!lastReport) {
      logOnly("Save the report first.");
      return;
    }
    await plugin("share", { text: lastReport });
  });

init();
