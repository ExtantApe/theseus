//! Theseus for Mac: a faceless helper that hosts the Theseus engine so everything it starts runs under ONE app's macOS permissions.
//!
//! There is no window, Dock icon or menu bar item. The app is the "responsible process" for what it launches: Claude Code's Remote
//! Control server, the cheap change checks, and the morning/nightly/sync runs. You grant Full Disk Access, Calendars, Reminders and
//! Notes to Theseus.app once, and all of them inherit it. The engine (rules, tools, workflows) lives in the workspace (~/Theseus or
//! $THESEUS_HOME).
//!
//! You talk to it with the `theseus` command: `theseus doctor` reads the status it writes, and `theseus helper ...` leaves it a
//! file in ~/Library/Application Support/Theseus/helper. That folder is outside the workspace on purpose, so an unattended Claude
//! run can't write to it.

use serde::Serialize;
use serde_json::Value;
use std::fs::{self, OpenOptions};
use std::io::{Read, Seek, SeekFrom, Write};
use std::path::{Path, PathBuf};
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};
use tauri::{AppHandle, RunEvent};

mod id_move;

const PY: &str = "/usr/bin/python3";
const DEFAULT_JOB_MINUTES: u64 = 45;

/// What the app is doing, for `theseus doctor` (engine/tools/helper.py reads these names).
#[derive(Clone, Serialize, Default)]
struct Status {
    updated: u64, // seconds since 1970, so a status left by a dead app is recognized
    pid: u32,
    version: String,
    workspace: String,
    engine_version: String, // what's installed in the workspace; empty if it's too old to say
    hosting: bool,
    paused: bool,
    remote: String,       // human-readable state of the Remote Control server
    remote_state: String, // off | starting | running | waiting | error
    last_check: String,   // last change-check result
    job_running: Option<String>,
    last_job: String,
    last_request: String, // the answer to the latest `theseus helper take-over` or `hand-back`
    permissions: Permissions,
}

/// What this app, not Terminal, is allowed to do. Each is ok | ask | denied | unknown.
#[derive(Clone, Serialize, Default)]
struct Permissions {
    developer_tools: String,
    full_disk_access: String,
    calendars: String,
    reminders: String,
    claude: String,
}

struct Remote {
    child: Child,
    _stdin: ChildStdin, // held open: the server quits on "end of input"
    started: Instant,
}

struct Shared {
    ws: PathBuf,
    control: PathBuf,
    claude: Option<PathBuf>,
    quitting: AtomicBool,
    remote: Mutex<Option<Remote>>,
    status: Mutex<Status>,
}

impl Shared {
    /// Set by `theseus helper pause`. A file, so it lasts until `resume`, restarts included.
    fn paused(&self) -> bool {
        self.control.join("paused").exists()
    }
}

type S = Arc<Shared>;

// ---------- helpers ----------

fn home() -> PathBuf {
    PathBuf::from(std::env::var("HOME").unwrap_or_else(|_| "/Users/Shared".into()))
}

/// Finder starts apps without your shell's settings, so the installer leaves the workspace's location here.
fn workspace() -> PathBuf {
    if let Ok(p) = std::env::var("THESEUS_HOME") {
        return PathBuf::from(p);
    }
    fs::read_to_string(home().join("Library/Application Support/Theseus/workspace"))
        .ok()
        .map(|t| PathBuf::from(t.trim()))
        .filter(|p| p.join("config.json").exists())
        .unwrap_or_else(|| home().join("Theseus"))
}

/// Whole or not at all: a crash leaves the old file or the new one.
fn write_atomic(path: &Path, text: &str) -> Result<(), String> {
    let name = path.file_name().map(|n| n.to_string_lossy().to_string()).unwrap_or_default();
    let tmp = path.with_file_name(format!(".{name}.{}.tmp", std::process::id()));
    fs::write(&tmp, text).map_err(|e| e.to_string())?;
    fs::rename(&tmp, path).map_err(|e| {
        let _ = fs::remove_file(&tmp);
        e.to_string()
    })
}

/// /usr/bin/python3 is a stub that pops up a dialog until Apple's developer tools are installed.
fn has_dev_tools() -> bool {
    Command::new("/usr/bin/xcode-select").arg("-p").output().map(|o| o.status.success()).unwrap_or(false)
}

fn engine_version(ws: &Path) -> String {
    fs::read_to_string(ws.join("engine/VERSION")).map(|t| t.trim().to_string()).unwrap_or_default()
}

fn find_claude() -> Option<PathBuf> {
    let h = home();
    [h.join(".local/bin/claude"), PathBuf::from("/opt/homebrew/bin/claude"), PathBuf::from("/usr/local/bin/claude")]
        .into_iter()
        .find(|p| p.exists())
}

/// Which Claude Code login Theseus runs on: config.json → claude_config_dir, if it's set. Otherwise Claude Code's default (~/.claude).
/// Passed as CLAUDE_CONFIG_DIR to every claude the app starts, so a Mac with two logins runs Theseus on the one you chose.
fn claude_login(ws: &Path) -> Vec<(&'static str, PathBuf)> {
    let dir = config(ws)["claude_config_dir"].as_str().map(str::trim).unwrap_or("").to_string();
    if dir.is_empty() {
        return vec![];
    }
    let path = match dir.strip_prefix("~/") {
        Some(rest) => home().join(rest),
        None if dir == "~" => home(),
        None => PathBuf::from(dir),
    };
    vec![("CLAUDE_CONFIG_DIR", path)]
}

fn config(ws: &Path) -> Value {
    fs::read_to_string(ws.join("config.json")).ok().and_then(|s| serde_json::from_str(&s).ok()).unwrap_or(Value::Null)
}

fn hosting(cfg: &Value) -> bool {
    cfg["remote_control"]["host"].as_str() == Some("app") || cfg["scheduler_host"].as_str() == Some("app")
}

fn local_now() -> (String, u32) {
    // (YYYY-MM-DD, minutes since midnight), using the system clock and time zone.
    let out = Command::new("/bin/date").arg("+%F %H %M").output().ok();
    let s = out.map(|o| String::from_utf8_lossy(&o.stdout).trim().to_string()).unwrap_or_default();
    let parts: Vec<&str> = s.split_whitespace().collect();
    if parts.len() == 3 {
        let m = parts[1].parse::<u32>().unwrap_or(0) * 60 + parts[2].parse::<u32>().unwrap_or(0);
        (parts[0].to_string(), m)
    } else {
        (String::new(), 0)
    }
}

fn log(ws: &Path, file: &str, msg: &str) {
    let _ = fs::create_dir_all(ws.join("logs"));
    if let Ok(mut f) = OpenOptions::new().create(true).append(true).open(ws.join("logs").join(file)) {
        use std::io::Write;
        let (d, m) = local_now();
        let _ = writeln!(f, "{} {:02}:{:02} {}", d, m / 60, m % 60, msg);
    }
}

fn path_env() -> String {
    format!("/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:{}/.local/bin", home().display())
}

/// The end of a file, without reading the rest of it.
fn read_end(p: &Path, bytes: u64) -> Vec<u8> {
    let Ok(mut f) = fs::File::open(p) else { return Vec::new() };
    let len = f.metadata().map(|m| m.len()).unwrap_or(0);
    let mut out = Vec::new();
    if f.seek(SeekFrom::Start(len.saturating_sub(bytes))).is_ok() {
        let _ = f.read_to_end(&mut out);
    }
    out
}

fn log_tail(p: &Path) -> String {
    let end = read_end(p, 8 * 1024);
    let t = String::from_utf8_lossy(&end);
    t.chars().rev().take(600).collect::<Vec<_>>().into_iter().rev().collect()
}

/// Remote Control logs every frame of its spinner, and it's always recent, so the age-based cleanup never reaches it. The server has this file
/// open for appending, so emptying it in place is safe, and it carries on at the new end.
fn cap_log(p: &Path, max: u64, keep: u64) {
    if fs::metadata(p).map_or(true, |m| m.len() <= max) {
        return;
    }
    let end = read_end(p, keep);
    if let Ok(mut f) = OpenOptions::new().write(true).append(true).open(p) {
        if f.set_len(0).is_ok() {
            let _ = f.write_all(&end);
        }
    }
}

fn set<F: FnOnce(&mut Status)>(s: &S, f: F) {
    if let Ok(mut st) = s.status.lock() {
        f(&mut st);
    }
}

// ---------- Remote Control ----------

fn stop_remote(s: &S) {
    if let Ok(mut r) = s.remote.lock() {
        if let Some(mut rem) = r.take() {
            stop_tree(&mut rem.child);
        }
    }
}

/// Every process below `root`, children first found, from one `ps` listing.
fn descendants(root: u32) -> Vec<i32> {
    let Ok(out) = Command::new("/bin/ps").args(["-A", "-o", "pid=,ppid="]).output() else { return Vec::new() };
    let pairs: Vec<(i32, i32)> = String::from_utf8_lossy(&out.stdout)
        .lines()
        .filter_map(|l| {
            let mut it = l.split_whitespace().map(|n| n.parse::<i32>());
            Some((it.next()?.ok()?, it.next()?.ok()?))
        })
        .collect();
    let mut found = vec![root as i32];
    let mut i = 0;
    while i < found.len() {
        let parent = found[i];
        found.extend(pairs.iter().filter(|(_, pp)| *pp == parent).map(|(p, _)| *p));
        i += 1;
    }
    found.remove(0);
    found
}

/// Stops a child and everything it started. `script` runs Remote Control in a session of its own, so killing
/// `script` alone left `claude remote-control` running after Quit (owner's report, 2026-11-15). Asks politely
/// first, then forces whatever is still there after three seconds.
fn stop_tree(child: &mut Child) {
    let alive = |pid: i32| unsafe { libc::kill(pid, 0) == 0 };
    let mut pids = descendants(child.id());
    pids.push(child.id() as i32);
    for &pid in &pids {
        unsafe { libc::kill(pid, libc::SIGTERM) };
    }
    let deadline = Instant::now() + Duration::from_secs(3);
    while Instant::now() < deadline {
        let _ = child.try_wait();
        if !pids.iter().any(|&p| alive(p)) {
            break;
        }
        thread::sleep(Duration::from_millis(100));
    }
    for &pid in &pids {
        if alive(pid) {
            unsafe { libc::kill(pid, libc::SIGKILL) };
        }
    }
    let _ = child.wait();
}

fn remote_loop(s: S) {
    let mut wait_until = Instant::now();
    loop {
        if s.quitting.load(Ordering::SeqCst) {
            stop_remote(&s);
            return;
        }
        let cfg = config(&s.ws);
        let wanted = cfg["remote_control"]["host"].as_str() == Some("app")
            && cfg["remote_control"]["enabled"].as_bool() != Some(false)
            && !s.paused();
        if !wanted {
            stop_remote(&s);
            let why = if s.paused() { "paused" } else { "not hosted by the app (theseus helper take-over)" };
            set(&s, |st| { st.remote = why.into(); st.remote_state = "off".into(); });
            thread::sleep(Duration::from_secs(10));
            continue;
        }
        let Some(claude) = s.claude.clone() else {
            set(&s, |st| st.remote = "Claude Code not found (install it, then run: theseus helper quit && theseus helper start)".into());
            thread::sleep(Duration::from_secs(30));
            continue;
        };
        let name = cfg["remote_control"]["name"].as_str().unwrap_or("Theseus").to_string();
        // Look at the current server without holding the lock across the decisions below.
        let current = {
            let mut g = s.remote.lock().unwrap();
            g.as_mut().map(|rem| (rem.child.try_wait().map(|o| o.map(|c| c.to_string())), rem.started.elapsed()))
        };
        match current {
            None if Instant::now() >= wait_until => {
                let logf = OpenOptions::new().create(true).append(true).open(s.ws.join("logs/remote-control.log"));
                let (out, err) = match logf.and_then(|f| f.try_clone().map(|g| (f, g))) {
                    Ok((f, g)) => (Stdio::from(f), Stdio::from(g)),
                    Err(_) => (Stdio::null(), Stdio::null()),
                };
                // `script` gives the server a terminal; the piped stdin stays open for as long as we hold it.
                let spawned = Command::new("/usr/bin/script")
                    .args(["-q", "/dev/null"])
                    .arg(&claude)
                    .args(["remote-control", "--name", &name])
                    .current_dir(&s.ws)
                    .env("PATH", path_env())
                    .envs(claude_login(&s.ws))
                    .stdin(Stdio::piped())
                    .stdout(out)
                    .stderr(err)
                    .spawn();
                match spawned {
                    Ok(mut c) => {
                        let stdin = c.stdin.take().expect("piped stdin");
                        log(&s.ws, "remote-control.log", &format!("Theseus.app started Remote Control \"{}\"", name));
                        *s.remote.lock().unwrap() = Some(Remote { child: c, _stdin: stdin, started: Instant::now() });
                        set(&s, |st| { st.remote = "Starting…".into(); st.remote_state = "starting".into(); });
                    }
                    Err(e) => {
                        set(&s, |st| { st.remote = format!("Couldn't start: {e}"); st.remote_state = "error".into(); });
                        wait_until = Instant::now() + Duration::from_secs(60);
                    }
                }
            }
            None => {}
            Some((Ok(Some(code)), up)) => {
                let quick = up < Duration::from_secs(20);
                *s.remote.lock().unwrap() = None;
                let backoff = if quick { 60 } else { 5 };
                log(&s.ws, "remote-control.log", &format!("Remote Control exited ({code}); retrying in {backoff}s"));
                let tail = log_tail(&s.ws.join("logs/remote-control.log"));
                set(&s, |st| {
                    if !quick {
                        st.remote = "Restarting…".into();
                        st.remote_state = "starting".into();
                    } else if tail.contains("served by a terminal") {
                        st.remote = "Waiting for the previous server to let go of this folder. This can take a few minutes, and it retries by itself.".into();
                        st.remote_state = "waiting".into();
                    } else if tail.contains("served by the Claude app") {
                        st.remote = "The Claude desktop app is serving this folder too, and only one can. Turn Remote Control off for this folder there, and this retries by itself.".into();
                        st.remote_state = "waiting".into();
                    } else {
                        st.remote = "Couldn't start. It retries by itself; the details are in logs/remote-control.log.".into();
                        st.remote_state = "error".into();
                    }
                });
                wait_until = Instant::now() + Duration::from_secs(backoff);
            }
            Some((Ok(None), up)) if up >= Duration::from_secs(20) => set(&s, |st| { st.remote = "Your Mac is reachable from the Claude app's Code tab.".into(); st.remote_state = "running".into(); }),
            Some((Ok(None), _)) => {}
            Some((Err(e), _)) => set(&s, |st| { st.remote = format!("Unknown: {e}"); st.remote_state = "error".into(); }),
        }
        cap_log(&s.ws.join("logs/remote-control.log"), 5 * 1024 * 1024, 1024 * 1024);
        thread::sleep(Duration::from_secs(5));
    }
}

// ---------- jobs (sync, morning, nightly) ----------

/// Nobody is watching these runs, and they read text anyone could have written, so they get no way to reach the web or change settings. Keep in step with run-job.sh.
const UNATTENDED_DENY: &str = "WebSearch,Edit(config.json)";

/// The same words launchd's jobs use (engine/scheduled/prompts.json), so a run doesn't depend on which host started it.
fn prompt_for(ws: &Path, kind: &str, reason: &str) -> String {
    let prompts: Value = fs::read_to_string(ws.join("engine/scheduled/prompts.json")).ok().and_then(|t| serde_json::from_str(&t).ok()).unwrap_or(Value::Null);
    let base = prompts[kind].as_str().map(str::to_string).unwrap_or_else(|| format!("Run exactly as defined in engine/workflows/{kind}.md."));
    let extra = if reason.is_empty() { String::new() } else { format!(" Reason for this run: {reason}.") };
    format!("{base}{extra} {}", prompts["unattended"].as_str().unwrap_or("This is an unattended run: never wait for input."))
}

/// One run at a time across the app, the schedule and the theseus command. engine/scheduled/run-job.sh honors the same file.
struct JobLock(PathBuf);

impl JobLock {
    fn take(ws: &Path) -> Option<JobLock> {
        let path = ws.join("data/.job.lock");
        for _ in 0..2 {
            match OpenOptions::new().write(true).create_new(true).open(&path) {
                Ok(mut f) => {
                    use std::io::Write;
                    let _ = write!(f, "{}", std::process::id());
                    return Some(JobLock(path));
                }
                Err(e) if e.kind() == std::io::ErrorKind::AlreadyExists => {
                    if !job_lock_is_stale(&path) {
                        return None;
                    }
                    let _ = fs::remove_file(&path);
                }
                Err(_) => return None,
            }
        }
        None
    }
}

impl Drop for JobLock {
    fn drop(&mut self) {
        let _ = fs::remove_file(&self.0);
    }
}

/// Its holder has gone. An empty file is someone mid-way through taking it, unless it's been empty for a while.
fn job_lock_is_stale(path: &Path) -> bool {
    let holder = fs::read_to_string(path).unwrap_or_default();
    let holder = holder.trim();
    if holder.is_empty() {
        return fs::metadata(path).and_then(|m| m.modified()).ok().and_then(|t| t.elapsed().ok()).is_some_and(|age| age > Duration::from_secs(60));
    }
    !Command::new("/bin/kill").args(["-0", holder]).stderr(Stdio::null()).status().map(|c| c.success()).unwrap_or(false)
}

fn run_job(s: &S, kind: &str, reason: &str) -> Result<(), String> {
    let claude = s.claude.clone().ok_or("Claude Code not found")?;
    {
        // Claiming the slot is one step, so two threads can't both start a run.
        let mut st = s.status.lock().unwrap();
        if let Some(j) = &st.job_running {
            return Err(format!("{j} is already running"));
        }
        st.job_running = Some(kind.to_string());
    }
    let Some(job_lock) = JobLock::take(&s.ws) else {
        set(s, |st| st.job_running = None);
        return Err("Theseus is already running a job from the command line. Try again when it's done.".into());
    };
    let (d, m) = local_now();
    let stamp = format!("{}_{:02}{:02}", d, m / 60, m % 60);
    let out_path = s.ws.join(format!("logs/app-{kind}-{stamp}.out"));
    let files = fs::File::create(&out_path).and_then(|o| o.try_clone().map(|e| (o, e)));
    let (out, err) = match files {
        Ok(f) => f,
        Err(e) => {
            set(s, |st| st.job_running = None);
            return Err(e.to_string());
        }
    };
    let s2 = s.clone();
    let kind = kind.to_string();
    let reason = reason.to_string();
    thread::spawn(move || {
        let _job_lock = job_lock; // released however this run ends
        let _ = Command::new("/bin/bash").arg("engine/scheduled/before-run.sh").current_dir(&s2.ws).env("THESEUS_HOME", &s2.ws).env("PATH", path_env()).output();
        let limit = config(&s2.ws)["job_time_limit_minutes"].as_u64().unwrap_or(DEFAULT_JOB_MINUTES).max(1);
        let spawned = Command::new(&claude)
            .args(["-p", &prompt_for(&s2.ws, &kind, &reason), "--disallowedTools", UNATTENDED_DENY, "--output-format", "text"])
            .current_dir(&s2.ws)
            .env("PATH", path_env())
            .env("THESEUS_HOME", &s2.ws)
            .envs(claude_login(&s2.ws))
            .stdin(Stdio::null())
            .stdout(out)
            .stderr(err)
            .spawn();
        let mut child = match spawned {
            Ok(c) => c,
            Err(e) => {
                // It never ran, so it mustn't count as having run.
                let _ = fs::remove_file(&out_path);
                log(&s2.ws, "app.log", &format!("couldn't start {kind}: {e}"));
                set(&s2, |st| { st.job_running = None; st.last_job = format!("{kind} couldn't start: {e}"); });
                return;
            }
        };
        let started = Instant::now();
        let outcome = loop {
            match child.try_wait() {
                Ok(Some(status)) => break (status.success(), status.to_string()),
                Ok(None) if s2.quitting.load(Ordering::SeqCst) => {
                    let _ = child.kill();
                    let _ = child.wait();
                    break (false, "stopped: Theseus is quitting".to_string());
                }
                Ok(None) if started.elapsed() > Duration::from_secs(limit * 60) => {
                    // One hung run must not hold up every later one.
                    let _ = child.kill();
                    let _ = child.wait();
                    log(&s2.ws, "app.log", &format!("stopped {kind} after {limit} minutes"));
                    break (false, format!("stopped after {limit} minutes"));
                }
                Ok(None) => thread::sleep(Duration::from_secs(2)),
                Err(e) => break (false, e.to_string()),
            }
        };
        // The changes this run was for count as handled only now that it has finished. If it failed, they wait for the next one.
        if outcome.0 && kind == "sync" {
            let _ = Command::new(PY).args(["engine/tools/changes.py", "--ack"]).current_dir(&s2.ws).env("THESEUS_HOME", &s2.ws).output();
        }
        let _ = Command::new("/bin/bash").arg("engine/scheduled/after-run.sh").current_dir(&s2.ws).env("THESEUS_HOME", &s2.ws).output();
        let (_, m) = local_now();
        set(&s2, |st| {
            st.job_running = None;
            st.last_job = format!("{kind} at {}:{:02} ({})", m / 60, m % 60, outcome.1);
        });
    });
    Ok(())
}

/// Enough to run unattended: without these, briefings would come out empty. Notes can't be checked without a dialog, so its first use asks.
fn can_host(s: &S) -> bool {
    if s.claude.is_none() || !has_dev_tools() || !s.ws.join("config.json").exists() || fs::File::open(home().join("Library/Messages/chat.db")).is_err() {
        return false;
    }
    let ek = Command::new(s.ws.join("bin/ek")).arg("status").current_dir(&s.ws).output().ok().and_then(|o| serde_json::from_slice::<Value>(&o.stdout).ok());
    ek.map(|v| v["calendars"].as_str() == Some("ok") && v["reminders"].as_str() == Some("ok")).unwrap_or(false)
}

fn schedule_loop(s: S) {
    let mut last_check = Instant::now() - Duration::from_secs(3600);
    let mut first = true;
    loop {
        if s.quitting.load(Ordering::SeqCst) {
            return;
        }
        if !first {
            thread::sleep(Duration::from_secs(30));
        }
        first = false;

        // Opening the app is all it takes: once it has its permissions, it moves everything in by itself, unless you've handed back.
        let cfg = config(&s.ws);
        let auto = cfg["auto_host"].as_bool() != Some(false);
        let hosted = hosting(&cfg);
        let able = hosted || can_host(&s);
        if !hosted && auto && able {
            match take_over_now(&s) {
                Ok(_) => log(&s.ws, "app.log", "moved everything into the app by itself"),
                Err(e) => log(&s.ws, "app.log", &format!("couldn't move everything into the app: {e}")),
            }
            continue;
        }
        let cfg = config(&s.ws);
        if cfg["scheduler_host"].as_str() != Some("app") || s.paused() || !has_dev_tools() {
            continue;
        }

        // Morning and nightly runs. The engine decides what's due, including a run missed while the Mac slept, and logs show what already ran.
        // If something else is running, it's still due next time round.
        let due = Command::new(PY).args(["engine/tools/schedule.py", "due"]).current_dir(&s.ws).env("THESEUS_HOME", &s.ws).output().ok()
            .and_then(|o| serde_json::from_slice::<Value>(&o.stdout).ok());
        if let Some(kind) = due.as_ref().and_then(|d| d["due"].as_str()) {
            if run_job(&s, kind, "scheduled").is_ok() {
                log(&s.ws, "app.log", &format!("started {kind} run"));
            }
        }

        // Cheap change checks: Claude only runs when something changed (changes.py decides, with its own cooldown and quiet hours).
        let every = cfg["checks"]["every_minutes"].as_u64().unwrap_or(5).max(1);
        let checks_on = cfg["checks"]["enabled"].as_bool().unwrap_or(false);
        let busy = s.status.lock().unwrap().job_running.is_some();
        if checks_on && !busy && last_check.elapsed() >= Duration::from_secs(every * 60) {
            last_check = Instant::now();
            if let Ok(o) = Command::new(PY).arg("engine/tools/changes.py").current_dir(&s.ws).env("THESEUS_HOME", &s.ws).output() {
                let reason = String::from_utf8_lossy(&o.stdout).trim().to_string();
                let (_, m) = local_now();
                set(&s, |st| st.last_check = format!("{}:{:02} {}", m / 60, m % 60, reason));
                log(&s.ws, "checks.log", &reason);
                if o.status.code() == Some(0) {
                    let _ = run_job(&s, "sync", &reason);
                }
            }
        }
    }
}

// ---------- permissions and the status file ----------

/// Where each permission stands. Nothing here shows a macOS dialog. Notes (Automation) and Contacts have no way to ask quietly.
fn permissions(s: &S) -> Permissions {
    let ok_or_denied = |ok: bool| if ok { "ok" } else { "denied" }.to_string();
    let ek = Command::new(s.ws.join("bin/ek")).arg("status").current_dir(&s.ws).output().ok()
        .and_then(|o| serde_json::from_slice::<Value>(&o.stdout).ok());
    let from_ek = |id: &str| ek.as_ref().and_then(|v| v[id].as_str()).unwrap_or("unknown").to_string();
    Permissions {
        developer_tools: ok_or_denied(has_dev_tools()),
        full_disk_access: ok_or_denied(fs::File::open(home().join("Library/Messages/chat.db")).is_ok()),
        calendars: from_ek("calendars"),
        reminders: from_ek("reminders"),
        claude: ok_or_denied(s.claude.is_some()),
    }
}

/// With no window to click Allow in, the app asks once when it starts, for what macOS has a dialog for and hasn't asked yet.
fn ask_for_new_permissions(s: &S) {
    let cfg = config(&s.ws);
    if !hosting(&cfg) && cfg["auto_host"].as_bool() == Some(false) {
        return; // handed back to Terminal: don't raise dialogs for an app that isn't in use
    }
    let p = permissions(s);
    if p.calendars == "ask" || p.reminders == "ask" {
        let _ = Command::new(s.ws.join("bin/ek")).arg("access").current_dir(&s.ws).env("PATH", path_env()).output();
    }
}

fn control_dir() -> PathBuf {
    home().join("Library/Application Support/Theseus/helper")
}

fn epoch_seconds() -> u64 {
    std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_secs()).unwrap_or(0)
}

fn write_status(s: &S, permissions: &Permissions) {
    let mut st = s.status.lock().unwrap().clone();
    st.updated = epoch_seconds();
    st.pid = std::process::id();
    st.version = env!("CARGO_PKG_VERSION").to_string();
    st.workspace = s.ws.display().to_string();
    st.engine_version = engine_version(&s.ws);
    st.hosting = hosting(&config(&s.ws));
    st.paused = s.paused();
    st.permissions = permissions.clone();
    if let Ok(text) = serde_json::to_string_pretty(&st) {
        let _ = write_atomic(&s.control.join("status.json"), &(text + "\n"));
    }
}

/// A request left by `theseus helper`, taken once.
fn take_request(control: &Path) -> Option<String> {
    let path = control.join("request");
    let text = fs::read_to_string(&path).ok()?;
    fs::remove_file(&path).ok()?;
    Some(text.trim().to_string())
}

/// Watches for what `theseus helper` asks, and keeps the status file fresh. A Quit is the marker appearing.
fn control_loop(app: AppHandle, s: S) {
    let mut seen = Permissions::default();
    let mut looked: Option<Instant> = None;
    loop {
        if s.quitting.load(Ordering::SeqCst) {
            return;
        }
        if quit_asked(&quit_flag()) {
            quit_theseus(&app, &s);
            return;
        }
        if let Some(request) = take_request(&s.control) {
            let result = match request.as_str() {
                "take-over" => take_over_now(&s),
                "hand-back" => hand_back_now(&s),
                other => Err(format!("unknown request: {other}")),
            };
            let line = match result {
                Ok(done) => done,
                Err(e) => format!("That didn't work: {e}"),
            };
            log(&s.ws, "app.log", &line);
            set(&s, |st| st.last_request = line);
            looked = None;
        }
        if looked.map_or(true, |t| t.elapsed() >= Duration::from_secs(30)) {
            seen = permissions(&s);
            looked = Some(Instant::now());
        }
        write_status(&s, &seen);
        thread::sleep(Duration::from_secs(2));
    }
}

// The jobs the app replaces. The iMessage channel isn't one of them: it keeps running under launchd.
const JOBS: [&str; 5] = ["remote", "morning", "nightly", "sync", "check"];
const WATCHDOG: &str = "com.theseus.watchdog";

fn quit_flag() -> PathBuf {
    // /tmp empties on restart, so quitting Theseus lasts until the next restart or until you open it again.
    // THESEUS_QUIT_MARKER is for trying a build beside an installed Theseus without stopping that one. cli's helper.py reads it too.
    std::env::var_os("THESEUS_QUIT_MARKER").map(PathBuf::from).unwrap_or_else(|| PathBuf::from(format!("/tmp/theseus-quit-{}", uid())))
}

/// /tmp is shared by everyone on the Mac, so only a marker this user made can quit a running app.
fn quit_asked(marker: &Path) -> bool {
    use std::os::unix::fs::MetadataExt;
    fs::symlink_metadata(marker).is_ok_and(|m| m.is_file() && m.uid() == unsafe { libc::getuid() })
}

fn app_bundle() -> Option<PathBuf> {
    let exe = std::env::current_exe().ok()?;
    exe.ancestors().find(|p| p.extension().map(|e| e == "app").unwrap_or(false)).map(Path::to_path_buf)
}

fn xml_escape(s: &str) -> String {
    s.replace('&', "&amp;").replace('<', "&lt;").replace('>', "&gt;")
}

/// Hosting means briefings stop if the app does, so a small launch agent opens it at login and reopens it if it crashes.
/// `theseus helper quit` is respected. Development builds have no bundle, so they don't get one.
fn install_watchdog(ws: &Path) {
    let Some(app) = app_bundle() else { return };
    let path = home().join("Library/LaunchAgents").join(format!("{WATCHDOG}.plist"));
    let script = format!("pgrep -xq theseus || [ -O {} ] || open -g -j {}", shell_quote(&quit_flag().display().to_string()), shell_quote(&app.display().to_string()));
    let plist = format!(
        r#"<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>Label</key><string>{WATCHDOG}</string>
<key>ProgramArguments</key><array><string>/bin/sh</string><string>-c</string><string>{}</string></array>
<key>RunAtLoad</key><true/>
<key>StartInterval</key><integer>300</integer>
</dict></plist>
"#,
        xml_escape(&script)
    );
    if fs::read_to_string(&path).map(|t| t == plist).unwrap_or(false) {
        return;
    }
    let _ = fs::create_dir_all(path.parent().unwrap());
    let domain = format!("gui/{}", uid());
    let _ = Command::new("/bin/launchctl").args(["bootout", &domain, path.to_str().unwrap_or("")]).output();
    if fs::write(&path, plist).is_ok() {
        let _ = Command::new("/bin/launchctl").args(["bootstrap", &domain, path.to_str().unwrap_or("")]).output();
        log(ws, "app.log", "installed the launch agent that keeps Theseus open");
    }
}

fn remove_watchdog() {
    let path = home().join("Library/LaunchAgents").join(format!("{WATCHDOG}.plist"));
    let _ = Command::new("/bin/launchctl").args(["bootout", &format!("gui/{}", uid()), path.to_str().unwrap_or("")]).output();
    let _ = fs::remove_file(path);
}

fn shell_quote(s: &str) -> String {
    format!("'{}'", s.replace('\'', "'\\''"))
}

/// Stop the Remote Control server serving this workspace, and only that one: other projects on this Mac have their own.
fn stop_old_servers(ws: &Path) {
    let _ = Command::new("/usr/bin/pkill").args(["-f", "Theseus Remote.command"]).output();
    let Ok(o) = Command::new("/usr/bin/pgrep").args(["-f", "remote-control --name"]).output() else { return };
    for pid in String::from_utf8_lossy(&o.stdout).split_whitespace() {
        let Ok(l) = Command::new("/usr/sbin/lsof").args(["-a", "-d", "cwd", "-p", pid, "-Fn"]).output() else { continue };
        let here = format!("n{}", ws.display());
        if String::from_utf8_lossy(&l.stdout).lines().any(|line| line == here) {
            let _ = Command::new("/bin/kill").arg(pid).output();
        }
    }
}

fn uid() -> String {
    Command::new("/usr/bin/id").arg("-u").output().map(|o| String::from_utf8_lossy(&o.stdout).trim().to_string()).unwrap_or_default()
}

fn set_hosts(ws: &Path, remote: &str, scheduler: &str, auto: bool) -> Result<(), String> {
    let mut cfg = config(ws);
    if !cfg.is_object() {
        return Err("config.json not found in the workspace".into());
    }
    cfg["remote_control"]["host"] = Value::from(remote);
    cfg["scheduler_host"] = Value::from(scheduler);
    cfg["auto_host"] = Value::from(auto);
    write_atomic(&ws.join("config.json"), &(serde_json::to_string_pretty(&cfg).map_err(|e| e.to_string())? + "\n"))
}

/// Move hosting from Terminal/launchd to the app. The config changes first: from then on the old jobs do nothing even if they run, so a
/// failure further down can't leave you with nothing running or with both running.
fn take_over_now(s: &S) -> Result<String, String> {
    let ws = &s.ws;
    set_hosts(ws, "app", "app", true)?;
    let uid = uid();
    let la = home().join("Library/LaunchAgents");
    let aside = ws.join("data/archive/launchagents");
    let _ = fs::create_dir_all(&aside);
    let mut moved = vec![];
    for job in JOBS {
        let p = la.join(format!("com.theseus.{job}.plist"));
        if p.exists() {
            let _ = Command::new("/bin/launchctl").args(["bootout", &format!("gui/{uid}"), p.to_str().unwrap_or("")]).output();
            if fs::rename(&p, aside.join(p.file_name().unwrap())).is_ok() {
                moved.push(job);
            }
        }
    }
    stop_old_servers(ws);
    install_watchdog(ws);
    set(s, |st| {
        st.remote = "Waiting for the previous server to let go of this folder. This can take a few minutes, and it retries by itself.".into();
        st.remote_state = "waiting".into();
    });
    log(ws, "app.log", &format!("took over hosting; launch agents set aside: {moved:?}"));
    Ok("Theseus now runs everything, and reopens itself at login or after a crash. Remote Control may take a few minutes to come back while the old server lets go.".into())
}

/// Give hosting back: the background jobs and the Terminal window return right away, so nothing is left unattended.
fn hand_back_now(s: &S) -> Result<String, String> {
    let ws = &s.ws;
    set_hosts(ws, "terminal", "launchd", false)?;
    stop_remote(s);
    remove_watchdog();
    let uid = uid();
    let la = home().join("Library/LaunchAgents");
    let aside = ws.join("data/archive/launchagents");
    let mut back = vec![];
    // "channel" too: an earlier version set it aside along with the rest.
    for job in JOBS.iter().copied().chain(["channel"]) {
        let name = format!("com.theseus.{job}.plist");
        let from = aside.join(&name);
        let to = la.join(&name);
        if from.exists() && !to.exists() && fs::rename(&from, &to).is_ok() {
            let _ = Command::new("/bin/launchctl").args(["bootstrap", &format!("gui/{uid}"), to.to_str().unwrap_or("")]).output();
            back.push(job);
        }
    }
    set(s, |st| { st.remote = "Running from Terminal.".into(); st.remote_state = "off".into(); });
    log(ws, "app.log", &format!("handed hosting back; launch agents restored: {back:?}"));
    Ok("Handed back. The background jobs and the Terminal window are running again.".into())
}

// ---------- app ----------

/// Set once a Quit has begun, so the exit it ends with isn't taken for a new Quit.
static QUIT_STARTED: AtomicBool = AtomicBool::new(false);

/// The first step of every Quit: leave the marker that tells the watchdog not to start Theseus again. Returns false
/// when a Quit is already under way.
fn begin_quit(marker: &Path) -> bool {
    if QUIT_STARTED.swap(true, Ordering::SeqCst) {
        return false;
    }
    // Never follow a link someone else left in /tmp.
    use std::os::unix::fs::OpenOptionsExt;
    let _ = OpenOptions::new().write(true).create(true).custom_flags(libc::O_NOFOLLOW).open(marker);
    true
}

/// Opening Theseus undoes a Quit: without the marker, the watchdog looks after it again.
fn clear_quit_marker(marker: &Path) {
    let _ = fs::remove_file(marker);
}

/// Every way out goes through here: `theseus helper quit`, logging out and shutting down. It stops Remote Control and
/// everything it started, leaves the marker, and exits.
fn quit_theseus(app: &AppHandle, s: &S) {
    if !begin_quit(&quit_flag()) {
        return;
    }
    // If anything below holds Quit up, Theseus still goes: a Quit that doesn't quit is worse than an unclean one.
    thread::spawn(|| {
        thread::sleep(Duration::from_secs(8));
        std::process::exit(0);
    });
    let (app, s) = (app.clone(), s.clone());
    thread::spawn(move || {
        s.quitting.store(true, Ordering::SeqCst);
        stop_remote(&s);
        app.exit(0);
    });
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let shared: S = Arc::new(Shared {
        ws: workspace(),
        control: control_dir(),
        claude: find_claude(),
        quitting: AtomicBool::new(false),
        remote: Mutex::new(None),
        status: Mutex::new(Status::default()),
    });
    let _ = fs::create_dir_all(shared.ws.join("logs"));
    let _ = fs::create_dir_all(&shared.control);
    let moved = id_move::migrate(&home(), id_move::OLD_ID, id_move::NEW_ID).summary();
    if !moved.is_empty() {
        log(&shared.ws, "app.log", &moved);
    }

    let on_exit = shared.clone();
    let on_setup = shared.clone();
    let mut app = tauri::Builder::default()
        .setup(move |app| {
            // Opening the app undoes "Quit": from here on, the watchdog looks after it again.
            clear_quit_marker(&quit_flag());
            if hosting(&config(&on_setup.ws)) {
                install_watchdog(&on_setup.ws);
            }
            let s_ask = on_setup.clone();
            thread::spawn(move || ask_for_new_permissions(&s_ask));
            let (handle, s_control) = (app.handle().clone(), on_setup.clone());
            thread::spawn(move || control_loop(handle, s_control));
            let s_remote = on_setup.clone();
            thread::spawn(move || remote_loop(s_remote));
            let s_sched = on_setup.clone();
            thread::spawn(move || schedule_loop(s_sched));
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("error while starting Theseus");
    // No Dock icon and no menu bar, matching LSUIElement in Info.plist.
    #[cfg(target_os = "macos")]
    app.set_activation_policy(tauri::ActivationPolicy::Accessory);
    app.run(move |handle, event| match event {
        // Logging out and shutting down ask to exit here. The first ask becomes a full Quit; the exit that Quit ends with goes through.
        RunEvent::ExitRequested { api, .. } if !QUIT_STARTED.load(Ordering::SeqCst) => {
            api.prevent_exit();
            quit_theseus(handle, &on_exit);
        }
        // Any way out: don't leave the server behind, and leave the marker that keeps the watchdog from reopening Theseus.
        RunEvent::Exit => {
            begin_quit(&quit_flag());
            on_exit.quitting.store(true, Ordering::SeqCst);
            stop_remote(&on_exit);
        }
        _ => {}
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    #[cfg(target_os = "macos")]
    #[test]
    fn stopping_remote_control_leaves_no_process_behind() {
        // Like Remote Control: `script` starts a child in its own session, and that child ignores hangups.
        let mut child = Command::new("/usr/bin/script")
            .args(["-q", "/dev/null", "/bin/bash", "-c", "trap '' HUP TERM; while true; do sleep 1; done"])
            .stdin(Stdio::piped())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .spawn()
            .unwrap();
        let mut below = Vec::new();
        for _ in 0..50 {
            below = descendants(child.id());
            if !below.is_empty() {
                break;
            }
            thread::sleep(Duration::from_millis(100));
        }
        assert!(!below.is_empty(), "script started its child");
        stop_tree(&mut child);
        thread::sleep(Duration::from_millis(200));
        for pid in below {
            assert!(unsafe { libc::kill(pid, 0) } != 0, "process {pid} outlived the stop");
        }
    }

    #[test]
    fn only_a_plain_file_of_your_own_asks_to_quit() {
        let dir = std::env::temp_dir().join(format!("theseus-marker-test-{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        let (file, link) = (dir.join("file"), dir.join("link"));
        assert!(!quit_asked(&file), "no marker");
        fs::write(&file, "").unwrap();
        std::os::unix::fs::symlink(&file, &link).unwrap();
        assert!(quit_asked(&file));
        assert!(!quit_asked(&link), "a link isn't a marker");
        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn quit_leaves_the_marker_once_and_opening_clears_it() {
        let marker = std::env::temp_dir().join(format!("theseus-quit-test-{}", std::process::id()));
        let _ = fs::remove_file(&marker);
        assert!(begin_quit(&marker), "the first Quit begins");
        assert!(marker.exists(), "Quit leaves the marker for the watchdog");
        assert!(!begin_quit(&marker), "a second Quit while one is under way does nothing");
        clear_quit_marker(&marker);
        assert!(!marker.exists(), "opening Theseus clears the marker, so the watchdog guards it again");
        QUIT_STARTED.store(false, Ordering::SeqCst);
    }

    #[test]
    fn theseus_has_no_window_dock_icon_or_menu_bar_item() {
        let plist: String = include_str!("../Info.plist").split_whitespace().collect();
        assert!(plist.contains("<key>LSUIElement</key><true/>"), "Info.plist must hide the Dock icon");
        let conf: Value = serde_json::from_str(include_str!("../tauri.conf.json")).unwrap();
        assert!(conf["app"]["windows"].as_array().map_or(true, |w| w.is_empty()), "no windows");
        assert_eq!(conf["identifier"], id_move::NEW_ID, "the identifier holds the macOS grants");
        let src = include_str!("lib.rs");
        for built in [["TrayIcon", "Builder::"].concat(), ["WebviewWindow", "Builder::"].concat(), ["Menu::", "with_items"].concat()] {
            assert!(!src.contains(&built), "the app must not build {built}");
        }
    }

    #[test]
    fn a_request_is_taken_once_and_pause_is_a_file() {
        let dir = std::env::temp_dir().join(format!("theseus-control-{}", std::process::id()));
        fs::create_dir_all(&dir).unwrap();
        assert_eq!(take_request(&dir), None);
        fs::write(dir.join("request"), "hand-back\n").unwrap();
        assert_eq!(take_request(&dir).as_deref(), Some("hand-back"));
        assert_eq!(take_request(&dir), None, "once");
        let s: S = Arc::new(Shared {
            ws: dir.clone(),
            control: dir.clone(),
            claude: None,
            quitting: AtomicBool::new(false),
            remote: Mutex::new(None),
            status: Mutex::new(Status::default()),
        });
        assert!(!s.paused());
        fs::write(dir.join("paused"), "").unwrap();
        assert!(s.paused());
        write_status(&s, &Permissions { calendars: "denied".into(), ..Default::default() });
        let st: Value = serde_json::from_str(&fs::read_to_string(dir.join("status.json")).unwrap()).unwrap();
        assert_eq!(st["paused"], true);
        assert_eq!(st["pid"], std::process::id());
        assert_eq!(st["permissions"]["calendars"], "denied");
        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn a_long_log_is_cut_to_its_end_while_the_writer_keeps_appending() {
        let p = std::env::temp_dir().join(format!("theseus-log-{}", std::process::id()));
        fs::write(&p, "a".repeat(100) + "the end").unwrap();
        let mut writer = OpenOptions::new().append(true).open(&p).unwrap();
        cap_log(&p, 1000, 7);
        assert_eq!(fs::read_to_string(&p).unwrap().len(), 107, "under the limit: left alone");
        cap_log(&p, 50, 7);
        assert_eq!(fs::read_to_string(&p).unwrap(), "the end");
        writer.write_all(b" more").unwrap();
        assert_eq!(fs::read_to_string(&p).unwrap(), "the end more");
        assert_eq!(log_tail(&p), "the end more");
        let _ = fs::remove_file(&p);
    }

    #[test]
    fn job_lock_is_one_at_a_time_and_ignores_the_dead() {
        let ws = std::env::temp_dir().join(format!("theseus-lock-{}", std::process::id()));
        fs::create_dir_all(ws.join("data")).unwrap();
        let lock = ws.join("data/.job.lock");

        let first = JobLock::take(&ws).expect("free");
        assert!(JobLock::take(&ws).is_none(), "held by a live process");
        drop(first);
        assert!(!lock.exists(), "released");

        let mut gone = Command::new("/usr/bin/true").spawn().unwrap();
        let pid = gone.id();
        gone.wait().unwrap();
        fs::write(&lock, pid.to_string()).unwrap();
        assert!(JobLock::take(&ws).is_some(), "its holder has gone");

        fs::write(&lock, "").unwrap();
        assert!(JobLock::take(&ws).is_none(), "someone is mid-way through taking it");
        let _ = fs::remove_dir_all(&ws);
    }
}
