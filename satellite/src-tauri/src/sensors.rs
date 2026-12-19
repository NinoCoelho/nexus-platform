// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! Sensores: o satélite observa a máquina e empurra eventos para os workflows do dono.
//!
//! Definições LOCAIS em `<dados>/sensors.json` (decisão do dono desta máquina, como `policy.json`;
//! o servidor nunca define sensor). Só leitura, sem LLM, sem rede além do `net`. Um sensor amostra
//! um número a cada `interval` s e uma máquina de estados o transforma em eventos:
//!
//! - `when` (+ `clear` opcional = histerese): quando disparar e quando rearmar;
//! - `for`: o valor precisa satisfazer `when` por N s seguidos (debounce);
//! - `mode`: `edge` (um evento ao entrar no estado) ou `level` (repete a cada `cooldown` s);
//! - `emit_clear`: também emite ao sair do estado.
//!
//! O evento é o hook `sensor-<nome>` no MESMO spool dos hooks (entrega at-least-once, idempotência,
//! limites no gateway). Nomes `sensor-*` são reservados: o receptor HTTP e `hook secret` os recusam,
//! então só um sensor local gera esse evento.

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
    /// file: caminho (dentro das pastas liberadas) · process: trecho do nome · net: host · sys disk: ponto de montagem.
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
        return Err(format!("sensor '{}': nome inválido (use [a-z][a-z0-9_-]{{0,56}})", d.name));
    }
    let ms = metrics_for(&d.kind);
    if ms.is_empty() {
        return Err(format!("sensor '{}': kind '{}' desconhecido (file, process, sys, net)", d.name, d.kind));
    }
    if !ms.contains(&d.metric.as_str()) {
        return Err(format!("sensor '{}': metric '{}' inválida para {} (use {})", d.name, d.metric, d.kind, ms.join(", ")));
    }
    if d.interval < MIN_INTERVAL {
        return Err(format!("sensor '{}': interval mínimo é {MIN_INTERVAL}s", d.name));
    }
    if d.when.is_none() {
        return Err(format!("sensor '{}': 'when' é obrigatório", d.name));
    }
    if d.mode == Mode::Level && d.cooldown < 30 {
        return Err(format!("sensor '{}': cooldown mínimo no modo level é 30s", d.name));
    }
    let need_target = matches!(d.kind.as_str(), "file" | "process" | "net") || d.metric == "disk_pct";
    if need_target && d.target.trim().is_empty() {
        return Err(format!("sensor '{}': 'target' é obrigatório", d.name));
    }
    if d.kind == "net" {
        if d.port == 0 {
            return Err(format!("sensor '{}': net exige 'port'", d.name));
        }
        if !d.target.chars().all(|c| c.is_ascii_alphanumeric() || matches!(c, '.' | '-' | ':')) {
            return Err(format!("sensor '{}': host inválido", d.name));
        }
    }
    Ok(())
}

/// Lê e valida o arquivo; cada erro vem com o nome do sensor. Ausente = lista vazia.
pub fn load(data_dir: &Path) -> Result<Vec<SensorDef>, Vec<String>> {
    let Ok(raw) = std::fs::read_to_string(config_path(data_dir)) else { return Ok(vec![]) };
    let file: SensorFile = serde_json::from_str(&raw).map_err(|e| vec![format!("sensors.json inválido: {e}")])?;
    let mut errs = vec![];
    if file.sensors.len() > MAX_SENSORS {
        errs.push(format!("no máximo {MAX_SENSORS} sensores"));
    }
    let mut seen = std::collections::HashSet::new();
    for d in &file.sensors {
        if !seen.insert(d.name.clone()) {
            errs.push(format!("sensor '{}' duplicado", d.name));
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

/// Lista anunciada ao servidor (hello / frame `sensors`): só nome, kind e metric — nunca
/// alvo/caminho/host. Só sensores ativos (os desligados não disparam, então não servem de gatilho).
pub fn announce_list(defs: &[SensorDef]) -> Value {
    Value::Array(
        defs.iter()
            .filter(|d| d.enabled)
            .map(|d| json!({"name": d.name, "kind": d.kind, "metric": d.metric}))
            .collect(),
    )
}

/// Para o `hello`: lista vazia se o arquivo não existe ou é inválido.
pub fn hello_list(data_dir: &Path) -> Value {
    announce_list(&load(data_dir).unwrap_or_default())
}

// --- máquina de estados ---------------------------------------------------------------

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
    /// `now` em segundos (relógio monotônico). Devolve o evento a emitir, se houver.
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
        // Histerese: com `clear` explícito, entre os dois limiares o estado se mantém.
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

// --- amostragem (bloqueante; roda em spawn_blocking) -----------------------------------

pub fn sample(d: &SensorDef, paths: &PathPolicy) -> Result<f64, String> {
    match d.kind.as_str() {
        "file" => sample_file(d, paths),
        "process" => sample_process(d),
        "sys" => sample_sys(d),
        "net" => sample_net(d),
        k => Err(format!("kind '{k}' desconhecido")),
    }
}

fn sample_file(d: &SensorDef, paths: &PathPolicy) -> Result<f64, String> {
    // O caminho precisa estar numa pasta liberada (e fora da pasta de dados do satélite) A CADA amostra.
    let p = match paths.resolve(&d.target, None) {
        Ok(p) => p,
        // um caminho liberado que ainda não existe não é erro: `exists` = 0
        Err(e) => return paths_missing(d, paths).map_err(|()| e.to_string()),
    };
    let meta = match std::fs::metadata(&p) {
        Ok(m) => m,
        Err(_) => return if d.metric == "exists" { Ok(0.0) } else { Err("não existe".into()) },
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

/// `exists` de um caminho dentro de uma raiz liberada, mas que ainda não existe.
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
    // só o NOME do processo é lido; nunca a linha de comando nem o ambiente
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
                return Err("memória total indisponível".into());
            }
            Ok((total - s.available_memory() as f64) / total * 100.0)
        }
        "disk_pct" => {
            let disks = Disks::new_with_refreshed_list().map_err(|e| e.to_string())?;
            let want = Path::new(&d.target);
            let disk = disks.iter().find(|k| k.mount_point() == want).ok_or_else(|| format!("ponto de montagem '{}' não encontrado", d.target))?;
            let total = disk.total_space() as f64;
            if total <= 0.0 {
                return Err("disco sem tamanho".into());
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

// --- emissão -------------------------------------------------------------------------------

/// Amostra, avança a máquina e, se houver evento, grava-o no spool. Devolve o payload emitido.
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

/// Laço dos sensores: recarrega `sensors.json` quando muda e amostra cada sensor no seu ritmo.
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
                    // Mudou a lista com o satélite conectado: avisa o servidor sem esperar reconectar
                    // (sem conexão, `send` é no-op e o próximo `hello` já leva a lista atual).
                    let list = announce_list(&defs);
                    if announced.as_ref() != Some(&list) {
                        if announced.is_some() {
                            core.send(crate::protocol::frame("sensors", json!({"sensors": list.clone()})));
                        }
                        announced = Some(list);
                    }
                    let mut next = HashMap::new();
                    for d in defs.into_iter().filter(|d| d.enabled) {
                        // sensor inalterado mantém o estado (não redispara por causa de um reload)
                        let slot = match slots.remove(&d.name) {
                            Some(s) if s.def == d => s,
                            _ => Slot { def: d.clone(), machine: Machine::default(), next_due: Instant::now(), last_err_log: None },
                        };
                        next.insert(d.name.clone(), slot);
                    }
                    slots = next;
                    if !slots.is_empty() {
                        crate::info!("sensores ativos: {}", slots.len());
                    }
                }
                Err(errs) => crate::warn!("sensors.json recusado (mantendo a configuração anterior): {}", errs.join("; ")),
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
                                let _ = core.audit.append(&json!({"event": "sensor_event", "sensor": def.name, "state": state, "value": v, "id": id}));
                            }
                            Err(e) => crate::warn!("sensor {}: evento perdido: {e}", def.name),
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

/// `sensor list` · `sensor check [nome]` (amostra uma vez e mostra valor/estado, sem emitir nada).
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
            let paths = PathPolicy::new(&settings.allowed_dirs).with_deny(std::slice::from_ref(&data_dir));
            let mut bad = false;
            for d in defs.iter().filter(|d| want.is_none_or(|w| *w == d.name)) {
                match sample(d, &paths) {
                    Ok(v) => println!("{}\tvalue={v}\twhen_holds={}", d.name, d.when.is_some_and(|c| c.holds(v))),
                    Err(e) => {
                        bad = true;
                        println!("{}\tERRO {e}", d.name);
                    }
                }
            }
            Some(i32::from(bad) * 3)
        }
        _ => {
            eprintln!("uso: nexus-satellite sensor list | sensor check [nome]   (definições em {})", config_path(&data_dir).display());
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
        assert_eq!(m.step(&d, 99.0, 2.0), None); // edge: não repete
        assert_eq!(m.step(&d, 99.0, 9999.0), None);
        assert_eq!(m.step(&d, 10.0, 10000.0), None); // sai sem emit_clear
        assert_eq!(m.step(&d, 95.0, 10001.0), Some(Emit::Fired)); // rearmou
    }

    #[test]
    fn debounce_requires_continuous_hold() {
        let d = SensorDef { for_s: 60, ..def(gt(90.0)) };
        let mut m = Machine::default();
        assert_eq!(m.step(&d, 95.0, 0.0), None);
        assert_eq!(m.step(&d, 95.0, 50.0), None);
        assert_eq!(m.step(&d, 10.0, 55.0), None); // quebrou: recomeça a contagem
        assert_eq!(m.step(&d, 95.0, 56.0), None);
        assert_eq!(m.step(&d, 95.0, 115.0), None);
        assert_eq!(m.step(&d, 95.0, 116.0), Some(Emit::Fired));
    }

    #[test]
    fn hysteresis_holds_between_thresholds() {
        let d = SensorDef { clear: Some(lt(70.0)), emit_clear: true, ..def(gt(90.0)) };
        let mut m = Machine::default();
        assert_eq!(m.step(&d, 95.0, 0.0), Some(Emit::Fired));
        // 80 já não satisfaz `when`, mas ainda não limpou: segue disparado, sem evento
        assert_eq!(m.step(&d, 80.0, 1.0), None);
        assert!(m.is_triggered());
        assert_eq!(m.step(&d, 95.0, 2.0), None); // oscilar em torno do limiar não gera tempestade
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
        assert!(validate(&net).is_err()); // host com espaço
        assert!(validate(&SensorDef { target: "example.com".into(), port: 0, ..net }).is_err());
    }

    #[test]
    fn load_reports_all_errors_and_duplicates() {
        let d = tempfile::tempdir().unwrap();
        assert_eq!(load(d.path()).unwrap().len(), 0); // sem arquivo = nada
        std::fs::write(
            config_path(d.path()),
            r#"{"sensors":[
              {"name":"a","kind":"process","metric":"running","target":"nginx","when":{"op":"<","value":1},"for":30,"mode":"edge"},
              {"name":"a","kind":"sys","metric":"cpu_pct","when":{"op":">","value":90}},
              {"name":"b","kind":"sys","metric":"nope","when":{"op":">","value":1}}]}"#,
        )
        .unwrap();
        let errs = load(d.path()).unwrap_err();
        assert!(errs.iter().any(|e| e.contains("duplicado")));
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
        // fora das pastas liberadas: erro, nunca valor
        assert!(sample(&mk(&outside.path().join("secret"), "size", gt(0.0)), &paths).is_err());
        // dentro: conta entradas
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
        // caminho liberado que ainda não existe: exists = 0, sem erro
        assert_eq!(sample(&mk(&root_s.join("later"), "exists", lt(1.0)), &paths).unwrap(), 0.0);
        // `..` não escapa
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
