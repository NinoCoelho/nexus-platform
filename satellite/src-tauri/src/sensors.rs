// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! Sensors: the satellite observes the machine and pushes events to the owner's workflows.
//!
//! LOCAL definitions in `<data>/sensors.json` (a decision of this machine's owner, like `policy.json`;
//! the server never defines a sensor). Read-only, no LLM, no network beyond `net`. A sensor samples
//! a number every `interval` s and a state machine turns it into events:
//!
//! - `when` (+ optional `clear` = hysteresis): when to fire and when to re-arm;
//! - `for`: the value must satisfy `when` for N consecutive s (debounce);
//! - `mode`: `edge` (one event on entering the state) or `level` (repeats every `cooldown` s);
//! - `emit_clear`: also emits on leaving the state.
//!
//! The event is the hook `sensor-<name>` in the SAME spool as the hooks (at-least-once delivery, idempotency,
//! limits at the gateway). `sensor-*` names are reserved: the HTTP receiver and `hook secret` refuse them,
//! so only a local sensor generates that event.

use crate::core::Core;
use crate::policy::PathPolicy;
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::collections::HashMap;
use std::net::ToSocketAddrs;
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::time::{Duration, Instant, SystemTime};

pub const MAX_SENSORS: usize = 32;
const MIN_INTERVAL: u64 = 5;
const DEFAULT_INTERVAL: u64 = 30;
const DEFAULT_COOLDOWN: u64 = 300;
pub const HOOK_PREFIX: &str = "sensor-";

pub fn hook_name(sensor: &str) -> String {
    format!("{HOOK_PREFIX}{sensor}")
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum Op {
    #[serde(rename = ">")]
    Gt,
    #[serde(rename = ">=")]
    Ge,
    #[serde(rename = "<")]
    Lt,
    #[serde(rename = "<=")]
    Le,
    #[serde(rename = "==")]
    Eq,
    #[serde(rename = "!=")]
    Ne,
}

#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
pub struct Cond {
    pub op: Op,
    pub value: f64,
}

impl Cond {
    pub fn holds(&self, v: f64) -> bool {
        match self.op {
            Op::Gt => v > self.value,
            Op::Ge => v >= self.value,
            Op::Lt => v < self.value,
            Op::Le => v <= self.value,
            Op::Eq => (v - self.value).abs() < f64::EPSILON,
            Op::Ne => (v - self.value).abs() >= f64::EPSILON,
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize, Default)]
#[serde(rename_all = "snake_case")]
pub enum Mode {
    #[default]
    Edge,
    Level,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(default)]
pub struct SensorDef {
    pub name: String,
    /// `file` | `process` | `sys` | `net`
    pub kind: String,
    pub metric: String,
    pub interval: u64,
    /// file: path (inside the allowed folders) · process: name fragment · net: host · sys disk: mount point.
    pub target: String,
    /// net: porta TCP.
    pub port: u16,
    pub when: Option<Cond>,
    pub clear: Option<Cond>,
    #[serde(rename = "for")]
    pub for_s: u64,
    pub mode: Mode,
    pub cooldown: u64,
    pub emit_clear: bool,
    pub enabled: bool,
}

impl Default for SensorDef {
    fn default() -> Self {
        SensorDef {
            name: String::new(),
            kind: String::new(),
            metric: String::new(),
            interval: DEFAULT_INTERVAL,
            target: String::new(),
            port: 0,
            when: None,
            clear: None,
            for_s: 0,
            mode: Mode::Edge,
            cooldown: DEFAULT_COOLDOWN,
            emit_clear: false,
            enabled: true,
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
#[serde(default)]
pub struct SensorFile {
    pub sensors: Vec<SensorDef>,
}

pub fn config_path(data_dir: &Path) -> PathBuf {
    data_dir.join("sensors.json")
}

fn metrics_for(kind: &str) -> &'static [&'static str] {
    match kind {
        "file" => &["exists", "size", "count", "age_s"],
        "process" => &["running"],
        "sys" => &["cpu_pct", "mem_pct", "disk_pct"],
        "net" => &["reachable", "latency_ms"],
        _ => &[],
    }
}

pub fn validate(d: &SensorDef) -> Result<(), String> {
    if !crate::hooks::valid_hook_name(&hook_name(&d.name)) || !crate::hooks::valid_hook_name(&d.name) {
        return Err(format!("sensor '{}': invalid name (use [a-z][a-z0-9_-]{{0,56}})", d.name));
    }
    let ms = metrics_for(&d.kind);
    if ms.is_empty() {
        return Err(format!("sensor '{}': kind '{}' unknown (file, process, sys, net)", d.name, d.kind));
    }
    if !ms.contains(&d.metric.as_str()) {
        return Err(format!("sensor '{}': metric '{}' invalid for {} (use {})", d.name, d.metric, d.kind, ms.join(", ")));
    }
    if d.interval < MIN_INTERVAL {
        return Err(format!("sensor '{}': minimum interval is {MIN_INTERVAL}s", d.name));
    }
    if d.when.is_none() {
        return Err(format!("sensor '{}': 'when' is required", d.name));
    }
    if d.mode == Mode::Level && d.cooldown < 30 {
        return Err(format!("sensor '{}': minimum cooldown in level mode is 30s", d.name));
    }
    let need_target = matches!(d.kind.as_str(), "file" | "process" | "net") || d.metric == "disk_pct";
    if need_target && d.target.trim().is_empty() {
        return Err(format!("sensor '{}': 'target' is required", d.name));
    }
    if d.kind == "net" {
        if d.port == 0 {
            return Err(format!("sensor '{}': net exige 'port'", d.name));
        }
        if !d.target.chars().all(|c| c.is_ascii_alphanumeric() || matches!(c, '.' | '-' | ':')) {
            return Err(format!("sensor '{}': invalid host", d.name));
        }
    }
    Ok(())
}

/// Reads and validates the file; each error comes with the sensor name. Absent = empty list.
pub fn load(data_dir: &Path) -> Result<Vec<SensorDef>, Vec<String>> {
    let Ok(raw) = std::fs::read_to_string(config_path(data_dir)) else { return Ok(vec![]) };
    let file: SensorFile = serde_json::from_str(&raw).map_err(|e| vec![format!("invalid sensors.json: {e}")])?;
    let mut errs = vec![];
    if file.sensors.len() > MAX_SENSORS {
        errs.push(format!("at most {MAX_SENSORS} sensors"));
    }
    let mut seen = std::collections::HashSet::new();
    for d in &file.sensors {
        if !seen.insert(d.name.clone()) {
            errs.push(format!("sensor '{}' duplicate", d.name));
        }
        if let Err(e) = validate(d) {
            errs.push(e);
        }
    }
    if errs.is_empty() {
        Ok(file.sensors)
    } else {
        Err(errs)
    }
}

/// List advertised to the server (hello / `sensors` frame): only name, kind and metric — never
/// target/path/host. Only active sensors (disabled ones do not fire, so they are no use as a trigger).
pub fn announce_list(defs: &[SensorDef]) -> Value {
    Value::Array(
        defs.iter()
            .filter(|d| d.enabled)
            .map(|d| json!({"name": d.name, "kind": d.kind, "metric": d.metric}))
            .collect(),
    )
}

/// For the `hello`: empty list if the file does not exist or is invalid.
pub fn hello_list(data_dir: &Path) -> Value {
    announce_list(&load(data_dir).unwrap_or_default())
}

// --- state machine ---------------------------------------------------------------

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Emit {
    Fired,
    Cleared,
}

#[derive(Debug, Default)]
pub struct Machine {
    triggered: bool,
    true_since: Option<f64>,
    last_emit: f64,
}

impl Machine {
    /// `now` in seconds (monotonic clock). Returns the event to emit, if any.
    pub fn step(&mut self, d: &SensorDef, v: f64, now: f64) -> Option<Emit> {
        let when = d.when?;
        if !self.triggered {
            if when.holds(v) {
                let since = *self.true_since.get_or_insert(now);
                if now - since >= d.for_s as f64 {
                    self.triggered = true;
                    self.true_since = None;
                    self.last_emit = now;
                    return Some(Emit::Fired);
                }
            } else {
                self.true_since = None;
            }
            return None;
        }
        // Hysteresis: with an explicit `clear`, between the two thresholds the state holds.
        let cleared = d.clear.map_or(!when.holds(v), |c| c.holds(v));
        if cleared {
            self.triggered = false;
            self.true_since = None;
            return d.emit_clear.then_some(Emit::Cleared);
        }
        if d.mode == Mode::Level && now - self.last_emit >= d.cooldown as f64 {
            self.last_emit = now;
            return Some(Emit::Fired);
        }
        None
    }

    pub fn is_triggered(&self) -> bool {
        self.triggered
    }
}

// --- sampling (blocking; runs in spawn_blocking) -----------------------------------

pub fn sample(d: &SensorDef, paths: &PathPolicy) -> Result<f64, String> {
    match d.kind.as_str() {
        "file" => sample_file(d, paths),
        "process" => sample_process(d),
        "sys" => sample_sys(d),
        "net" => sample_net(d),
        k => Err(format!("kind '{k}' unknown")),
    }
}

fn sample_file(d: &SensorDef, paths: &PathPolicy) -> Result<f64, String> {
    // The path must be in an allowed folder (and outside the satellite's data folder) ON EVERY sample.
    let p = match paths.resolve(&d.target, None) {
        Ok(p) => p,
        // an allowed path that does not exist yet is not an error: `exists` = 0
        Err(e) => return paths_missing(d, paths).map_err(|()| e.to_string()),
    };
    let meta = match std::fs::metadata(&p) {
        Ok(m) => m,
        Err(_) => return if d.metric == "exists" { Ok(0.0) } else { Err("does not exist".into()) },
    };
    let age = |m: &std::fs::Metadata| {
        m.modified().ok().and_then(|t| SystemTime::now().duration_since(t).ok()).map_or(0.0, |x| x.as_secs_f64())
    };
    let entries = || -> Vec<std::fs::Metadata> {
        std::fs::read_dir(&p).map(|rd| rd.filter_map(Result::ok).filter_map(|e| e.metadata().ok()).collect()).unwrap_or_default()
    };
    Ok(match d.metric.as_str() {
        "exists" => 1.0,
        "size" if meta.is_dir() => entries().iter().filter(|m| m.is_file()).map(|m| m.len() as f64).sum(),
        "size" => meta.len() as f64,
        "count" if meta.is_dir() => entries().len() as f64,
        "count" => 1.0,
        "age_s" if meta.is_dir() => entries().iter().map(age).fold(f64::INFINITY, f64::min).min(age(&meta)),
        "age_s" => age(&meta),
        m => return Err(format!("metric '{m}'")),
    })
}

/// `exists` of a path inside an allowed root, but that does not exist yet.
fn paths_missing(d: &SensorDef, paths: &PathPolicy) -> Result<f64, ()> {
    if d.metric != "exists" {
        return Err(());
    }
    let t = Path::new(&d.target);
    let inside = t.is_absolute() && paths.roots().iter().any(|r| t.starts_with(r)) && !t.components().any(|c| c.as_os_str() == "..");
    if inside && !t.exists() {
        Ok(0.0)
    } else {
        Err(())
    }
}

fn sample_process(d: &SensorDef) -> Result<f64, String> {
    use sysinfo::{ProcessRefreshKind, ProcessesToUpdate, RefreshKind, System};
    let kind = ProcessRefreshKind::nothing();
    let mut s = System::new_with_specifics(RefreshKind::nothing().with_processes(kind)).map_err(|e| e.to_string())?;
    s.refresh_processes_specifics(ProcessesToUpdate::All, true, kind);
    let needle = d.target.to_lowercase();
    // only the process NAME is read; never the command line nor the environment
    Ok(s.processes().values().filter(|p| p.name().to_string_lossy().to_lowercase().contains(&needle)).count() as f64)
}

fn sample_sys(d: &SensorDef) -> Result<f64, String> {
    use sysinfo::{CpuRefreshKind, Disks, MemoryRefreshKind, RefreshKind, System};
    match d.metric.as_str() {
        "cpu_pct" => {
            let mut s = System::new_with_specifics(RefreshKind::nothing().with_cpu(CpuRefreshKind::nothing().with_usage()))
                .map_err(|e| e.to_string())?;
            s.refresh_cpu_usage();
            std::thread::sleep(sysinfo::MINIMUM_CPU_UPDATE_INTERVAL.max(Duration::from_millis(250)));
            s.refresh_cpu_usage();
            Ok(s.global_cpu_usage() as f64)
        }
        "mem_pct" => {
            let mut s = System::new_with_specifics(RefreshKind::nothing().with_memory(MemoryRefreshKind::everything()))
                .map_err(|e| e.to_string())?;
            s.refresh_memory();
            let total = s.total_memory() as f64;
            if total <= 0.0 {
                return Err("total memory unavailable".into());
            }
            Ok((total - s.available_memory() as f64) / total * 100.0)
        }
        "disk_pct" => {
            let disks = Disks::new_with_refreshed_list().map_err(|e| e.to_string())?;
            let want = Path::new(&d.target);
            let disk = disks.iter().find(|k| k.mount_point() == want).ok_or_else(|| format!("mount point '{}' not found", d.target))?;
            let total = disk.total_space() as f64;
            if total <= 0.0 {
                return Err("disk without size".into());
            }
            Ok((total - disk.available_space() as f64) / total * 100.0)
        }
        m => Err(format!("metric '{m}'")),
    }
}

fn sample_net(d: &SensorDef) -> Result<f64, String> {
    let started = Instant::now();
    let addr = (d.target.as_str(), d.port).to_socket_addrs().ok().and_then(|mut a| a.next());
    let ok = addr.is_some_and(|a| std::net::TcpStream::connect_timeout(&a, Duration::from_secs(3)).is_ok());
    Ok(match d.metric.as_str() {
        "reachable" => f64::from(u8::from(ok)),
        _ => if ok { started.elapsed().as_millis() as f64 } else { 3000.0 },
    })
}

// --- emission -------------------------------------------------------------------------------

/// Samples, advances the machine and, if there is an event, writes it to the spool. Returns the emitted payload.
pub fn tick_one(d: &SensorDef, m: &mut Machine, paths: &PathPolicy, now: f64, data_dir: &Path) -> Result<Option<Value>, String> {
    let v = sample(d, paths)?;
    let Some(emit) = m.step(d, v, now) else { return Ok(None) };
    let payload = json!({
        "sensor": d.name,
        "kind": d.kind,
        "metric": d.metric,
        "state": if emit == Emit::Fired { "fired" } else { "cleared" },
        "value": v,
        "at": chrono::Utc::now().to_rfc3339_opts(chrono::SecondsFormat::Millis, true),
    });
    crate::hooks::enqueue(data_dir, &hook_name(&d.name), payload.to_string().as_bytes())?;
    Ok(Some(payload))
}

struct Slot {
    def: SensorDef,
    machine: Machine,
    next_due: Instant,
    last_err_log: Option<Instant>,
}

/// Sensors loop: reloads `sensors.json` when it changes and samples each sensor at its own pace.
pub async fn run(core: Arc<Core>) {
    let data_dir = core.data_dir.clone();
    let mut slots: HashMap<String, Slot> = HashMap::new();
    let mut loaded_mtime: Option<SystemTime> = None;
    let mut first = true;
    let mut announced: Option<Value> = None;
    let started = Instant::now();
    loop {
        tokio::time::sleep(Duration::from_secs(1)).await;
        let mtime = std::fs::metadata(config_path(&data_dir)).and_then(|m| m.modified()).ok();
        if first || mtime != loaded_mtime {
            first = false;
            loaded_mtime = mtime;
            match load(&data_dir) {
                Ok(defs) => {
                    // The list changed while the satellite is connected: tell the server without waiting to reconnect
                    // (with no connection, `send` is a no-op and the next `hello` already carries the current list).
                    let list = announce_list(&defs);
                    if announced.as_ref() != Some(&list) {
                        if announced.is_some() {
                            core.send(crate::protocol::frame("sensors", json!({"sensors": list.clone()})));
                        }
                        announced = Some(list);
                    }
                    let mut next = HashMap::new();
                    for d in defs.into_iter().filter(|d| d.enabled) {
                        // unchanged sensor keeps its state (does not re-fire because of a reload)
                        let slot = match slots.remove(&d.name) {
                            Some(s) if s.def == d => s,
                            _ => Slot { def: d.clone(), machine: Machine::default(), next_due: Instant::now(), last_err_log: None },
                        };
                        next.insert(d.name.clone(), slot);
                    }
                    slots = next;
                    if !slots.is_empty() {
                        crate::info!("active sensors: {}", slots.len());
                    }
                }
                Err(errs) => crate::warn!("sensors.json rejected (keeping the previous configuration): {}", errs.join("; ")),
            }
        }
        let st = core.settings();
        if st.paused || st.server.is_none() {
            continue;
        }
        let now_i = Instant::now();
        let due: Vec<String> = slots.iter().filter(|(_, s)| s.next_due <= now_i).map(|(k, _)| k.clone()).collect();
        for name in due {
            let Some(slot) = slots.get_mut(&name) else { continue };
            slot.next_due = now_i + Duration::from_secs(slot.def.interval);
            let def = slot.def.clone();
            let paths = core.paths();
            let sampled = tokio::task::spawn_blocking(move || {
                let v = sample(&def, &paths);
                (def, v)
            })
            .await;
            let Ok((def, res)) = sampled else { continue };
            match res {
                Ok(v) => {
                    if let Some(emit) = slot.machine.step(&def, v, started.elapsed().as_secs_f64()) {
                        let state = if emit == Emit::Fired { "fired" } else { "cleared" };
                        let payload = json!({
                            "sensor": def.name, "kind": def.kind, "metric": def.metric, "state": state, "value": v,
                            "at": chrono::Utc::now().to_rfc3339_opts(chrono::SecondsFormat::Millis, true),
                        });
                        match crate::hooks::enqueue(&data_dir, &hook_name(&def.name), payload.to_string().as_bytes()) {
                            Ok(id) => {
                                if let Err(e) = core.audit.append(&json!({"event": "sensor_event", "sensor": def.name, "state": state, "value": v, "id": id})) {
                                    crate::warn!("sensor {}: audit append failed: {e}", def.name);
                                }
                            }
                            Err(e) => crate::warn!("sensor {}: event lost: {e}", def.name),
                        }
                    }
                }
                Err(e) => {
                    if slot.last_err_log.is_none_or(|t| t.elapsed() > Duration::from_secs(600)) {
                        slot.last_err_log = Some(Instant::now());
                        crate::warn!("sensor {}: {e}", def.name);
                    }
                }
            }
        }
    }
}

// --- CLI ------------------------------------------------------------------------------------

fn arg_value(args: &[String], name: &str) -> Option<String> {
    args.iter().position(|a| a == name).and_then(|i| args.get(i + 1)).cloned()
}

/// `sensor list` · `sensor check [name]` (samples once and shows value/state, without emitting anything).
pub fn cli(args: &[String]) -> Option<i32> {
    if args.first().map(String::as_str) != Some("sensor") {
        return None;
    }
    let data_dir = arg_value(args, "--data-dir").map(PathBuf::from).unwrap_or_else(crate::config::default_data_dir);
    let defs = match load(&data_dir) {
        Ok(d) => d,
        Err(errs) => {
            for e in errs {
                eprintln!("{e}");
            }
            return Some(2);
        }
    };
    match args.get(1).map(String::as_str) {
        Some("list") => {
            for d in &defs {
                println!("{}\t{}\t{}\t{}s\t{}", d.name, d.kind, d.metric, d.interval, if d.enabled { "on" } else { "off" });
            }
            Some(0)
        }
        Some("check") => {
            let want = args.get(2).filter(|a| !a.starts_with("--"));
            let settings = crate::config::Settings::load(&data_dir);
            let paths = PathPolicy::new(&settings.allowed_dirs).with_deny(&crate::config::protected_paths(&data_dir));
            let mut bad = false;
            for d in defs.iter().filter(|d| want.is_none_or(|w| *w == d.name)) {
                match sample(d, &paths) {
                    Ok(v) => println!("{}\tvalue={v}\twhen_holds={}", d.name, d.when.is_some_and(|c| c.holds(v))),
                    Err(e) => {
                        bad = true;
                        println!("{}\tERROR {e}", d.name);
                    }
                }
            }
            Some(i32::from(bad) * 3)
        }
        _ => {
            eprintln!("usage: nexus-satellite sensor list | sensor check [name]   (definitions in {})", config_path(&data_dir).display());
            Some(2)
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn def(when: Cond) -> SensorDef {
        SensorDef { name: "s".into(), kind: "sys".into(), metric: "cpu_pct".into(), when: Some(when), ..SensorDef::default() }
    }
    fn gt(v: f64) -> Cond {
        Cond { op: Op::Gt, value: v }
    }
    fn lt(v: f64) -> Cond {
        Cond { op: Op::Lt, value: v }
    }

    #[test]
    fn announce_lists_only_enabled_and_never_targets() {
        let a = SensorDef { name: "cpu".into(), kind: "sys".into(), metric: "cpu_pct".into(), target: "/segredo".into(), ..SensorDef::default() };
        let b = SensorDef { name: "off".into(), enabled: false, ..a.clone() };
        let v = announce_list(&[a, b]);
        assert_eq!(v, json!([{"name": "cpu", "kind": "sys", "metric": "cpu_pct"}]));
        assert!(!v.to_string().contains("segredo"));
    }

    #[test]
    fn hello_list_is_empty_without_or_with_invalid_file() {
        let dir = std::env::temp_dir().join(format!("nx-sens-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        assert_eq!(hello_list(&dir), json!([]));
        std::fs::write(config_path(&dir), "{nao e json").unwrap();
        assert_eq!(hello_list(&dir), json!([]));
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn edge_fires_once_then_waits_for_clear() {
        let d = def(gt(90.0));
        let mut m = Machine::default();
        assert_eq!(m.step(&d, 50.0, 0.0), None);
        assert_eq!(m.step(&d, 95.0, 1.0), Some(Emit::Fired));
        assert_eq!(m.step(&d, 99.0, 2.0), None); // edge: does not repeat
        assert_eq!(m.step(&d, 99.0, 9999.0), None);
        assert_eq!(m.step(&d, 10.0, 10000.0), None); // leaves without emit_clear
        assert_eq!(m.step(&d, 95.0, 10001.0), Some(Emit::Fired)); // rearmou
    }

    #[test]
    fn debounce_requires_continuous_hold() {
        let d = SensorDef { for_s: 60, ..def(gt(90.0)) };
        let mut m = Machine::default();
        assert_eq!(m.step(&d, 95.0, 0.0), None);
        assert_eq!(m.step(&d, 95.0, 50.0), None);
        assert_eq!(m.step(&d, 10.0, 55.0), None); // broke: restarts the count
        assert_eq!(m.step(&d, 95.0, 56.0), None);
        assert_eq!(m.step(&d, 95.0, 115.0), None);
        assert_eq!(m.step(&d, 95.0, 116.0), Some(Emit::Fired));
    }

    #[test]
    fn hysteresis_holds_between_thresholds() {
        let d = SensorDef { clear: Some(lt(70.0)), emit_clear: true, ..def(gt(90.0)) };
        let mut m = Machine::default();
        assert_eq!(m.step(&d, 95.0, 0.0), Some(Emit::Fired));
        // 80 no longer satisfies `when`, but has not cleared yet: stays fired, no event
        assert_eq!(m.step(&d, 80.0, 1.0), None);
        assert!(m.is_triggered());
        assert_eq!(m.step(&d, 95.0, 2.0), None); // oscillating around the threshold does not generate a storm
        assert_eq!(m.step(&d, 60.0, 3.0), Some(Emit::Cleared));
        assert!(!m.is_triggered());
    }

    #[test]
    fn level_repeats_only_after_cooldown() {
        let d = SensorDef { mode: Mode::Level, cooldown: 100, ..def(gt(90.0)) };
        let mut m = Machine::default();
        assert_eq!(m.step(&d, 95.0, 0.0), Some(Emit::Fired));
        assert_eq!(m.step(&d, 95.0, 50.0), None);
        assert_eq!(m.step(&d, 95.0, 100.0), Some(Emit::Fired));
        assert_eq!(m.step(&d, 95.0, 150.0), None);
    }

    #[test]
    fn validation_rejects_bad_definitions() {
        let ok = SensorDef { name: "disk-full".into(), kind: "file".into(), metric: "count".into(), target: "/x".into(), when: Some(gt(1.0)), ..SensorDef::default() };
        assert!(validate(&ok).is_ok());
        let bad = |f: &dyn Fn(&mut SensorDef)| {
            let mut d = ok.clone();
            f(&mut d);
            validate(&d).is_err()
        };
        assert!(bad(&|d| d.name = "Bad Name".into()));
        assert!(bad(&|d| d.kind = "usb".into()));
        assert!(bad(&|d| d.metric = "cpu_pct".into()));
        assert!(bad(&|d| d.interval = 1));
        assert!(bad(&|d| d.when = None));
        assert!(bad(&|d| d.target.clear()));
        assert!(bad(&|d| {
            d.mode = Mode::Level;
            d.cooldown = 5;
        }));
        let net = SensorDef { name: "n".into(), kind: "net".into(), metric: "reachable".into(), target: "a b".into(), port: 80, when: Some(lt(1.0)), ..SensorDef::default() };
        assert!(validate(&net).is_err()); // host with a space
        assert!(validate(&SensorDef { target: "example.com".into(), port: 0, ..net }).is_err());
    }

    #[test]
    fn load_reports_all_errors_and_duplicates() {
        let d = tempfile::tempdir().unwrap();
        assert_eq!(load(d.path()).unwrap().len(), 0); // no file = nothing
        std::fs::write(
            config_path(d.path()),
            r#"{"sensors":[
              {"name":"a","kind":"process","metric":"running","target":"nginx","when":{"op":"<","value":1},"for":30,"mode":"edge"},
              {"name":"a","kind":"sys","metric":"cpu_pct","when":{"op":">","value":90}},
              {"name":"b","kind":"sys","metric":"nope","when":{"op":">","value":1}}]}"#,
        )
        .unwrap();
        let errs = load(d.path()).unwrap_err();
        assert!(errs.iter().any(|e| e.contains("duplicate")));
        assert!(errs.iter().any(|e| e.contains("metric 'nope'")));
        std::fs::write(config_path(d.path()), "{ broken").unwrap();
        assert!(load(d.path()).is_err());
    }

    #[test]
    fn file_sensor_respects_allowed_roots_and_emits_into_the_spool() {
        let data = tempfile::tempdir().unwrap();
        let root = tempfile::tempdir().unwrap();
        let outside = tempfile::tempdir().unwrap();
        std::fs::write(outside.path().join("secret"), "x").unwrap();
        let root_s = root.path().canonicalize().unwrap();
        let paths = PathPolicy::new(&[root_s.to_string_lossy().as_ref()]).with_deny(&[data.path().to_path_buf()]);
        let mk = |target: &Path, metric: &str, when| SensorDef {
            name: "inbox".into(), kind: "file".into(), metric: metric.into(), target: target.to_string_lossy().into(), when: Some(when), ..SensorDef::default()
        };
        // outside the allowed folders: error, never a value
        assert!(sample(&mk(&outside.path().join("secret"), "size", gt(0.0)), &paths).is_err());
        // inside: counts entries
        let d = mk(&root_s, "count", Cond { op: Op::Ge, value: 2.0 });
        let mut m = Machine::default();
        std::fs::write(root_s.join("a"), "1").unwrap();
        assert_eq!(tick_one(&d, &mut m, &paths, 0.0, data.path()).unwrap(), None);
        std::fs::write(root_s.join("b"), "2").unwrap();
        let ev = tick_one(&d, &mut m, &paths, 1.0, data.path()).unwrap().expect("fired");
        assert_eq!(ev["state"], "fired");
        assert_eq!(ev["value"], 2.0);
        let spool = crate::hooks::pending(data.path());
        assert_eq!(spool.len(), 1);
        assert_eq!(spool[0].hook, "sensor-inbox");
        // an allowed path that does not exist yet: exists = 0, no error
        assert_eq!(sample(&mk(&root_s.join("later"), "exists", lt(1.0)), &paths).unwrap(), 0.0);
        // `..` does not escape
        assert!(sample(&mk(&root_s.join("../x"), "exists", lt(1.0)), &paths).is_err());
    }

    #[test]
    fn process_net_and_sys_samplers_work() {
        let exe = std::env::current_exe().unwrap();
        let name: String = exe.file_name().unwrap().to_string_lossy().chars().take(8).collect();
        let p = SensorDef { kind: "process".into(), metric: "running".into(), target: name, ..SensorDef::default() };
        assert!(sample_process(&p).unwrap() >= 1.0);
        let none = SensorDef { target: "zz-no-such-process-zz".into(), ..p };
        assert_eq!(sample_process(&none).unwrap(), 0.0);

        let l = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
        let port = l.local_addr().unwrap().port();
        let n = SensorDef { kind: "net".into(), metric: "reachable".into(), target: "127.0.0.1".into(), port, ..SensorDef::default() };
        assert_eq!(sample_net(&n).unwrap(), 1.0);
        drop(l);
        assert_eq!(sample_net(&n).unwrap(), 0.0);

        let mem = SensorDef { kind: "sys".into(), metric: "mem_pct".into(), ..SensorDef::default() };
        let v = sample_sys(&mem).unwrap();
        assert!((0.0..=100.0).contains(&v));
    }

    #[test]
    fn sensor_hooks_are_reserved_namespace() {
        assert_eq!(hook_name("disk"), "sensor-disk");
    }
}
