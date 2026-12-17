#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::env;

/// Headless harness used to capture a desktop JSON report without clicking the
/// UI: `android-spike --cli --path DIR [--url URL] [--abort-mib N] [--state-dir DIR]`.
fn main() {
    let args: Vec<String> = env::args().collect();
    if args.iter().any(|a| a == "--cli") {
        let (mut path, mut url, mut abort, mut state) =
            (String::new(), None, 8 * 1024 * 1024, String::new());
        let mut i = 1;
        while i < args.len() {
            match args[i].as_str() {
                "--path" if i + 1 < args.len() => {
                    path = args[i + 1].clone();
                    i += 2;
                }
                "--url" if i + 1 < args.len() => {
                    url = Some(args[i + 1].clone());
                    i += 2;
                }
                "--abort-mib" if i + 1 < args.len() => {
                    abort = args[i + 1].parse::<u64>().unwrap_or(8) * 1024 * 1024;
                    i += 2;
                }
                "--state-dir" if i + 1 < args.len() => {
                    state = args[i + 1].clone();
                    i += 2;
                }
                _ => i += 1,
            }
        }
        let report = android_spike_lib::cli_report(&path, url.as_deref(), abort, &state);
        println!(
            "{}",
            serde_json::to_string_pretty(&report).unwrap_or_default()
        );
        return;
    }
    android_spike_lib::run()
}
