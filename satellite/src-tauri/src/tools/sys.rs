// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! `sys_check`: sensores de monitoramento SOMENTE LEITURA deste computador (uptime, CPU, memória,
//! disco, processos). Usa o crate `sysinfo` (nenhum shell/processo externo), então a saída tem o
//! mesmo formato no macOS e no Linux.
//!
//! Privacidade: `top` devolve só nome e pid do processo. Linha de comando e variáveis de ambiente
//! NUNCA são lidas (podem conter segredos): o `ProcessRefreshKind` abaixo nem as pede ao SO.

use super::{str_arg, Ctx, ToolError, ToolResult};
use serde_json::{json, Value};
use std::time::Duration;
use sysinfo::{
    CpuRefreshKind, Disks, MemoryRefreshKind, ProcessRefreshKind, ProcessesToUpdate, RefreshKind, System,
};

const MAX_TOP: usize = 20;
const MAX_DISKS: usize = 32;
/// Intervalo entre as duas amostras que dão o uso de CPU.
const SAMPLE: Duration = Duration::from_millis(1_000);

pub async fn run(ctx: &Ctx) -> ToolResult {
    let a = ctx.call.args.clone();
    let mut cancel = ctx.cancel.clone();
    let work = tokio::task::spawn_blocking(move || collect(&a));
    tokio::select! {
        r = work => r.map_err(|e| ToolError::failed(e.to_string()))?,
        _ = cancel.cancelled() => Err(ToolError::new("cancelled", "cancelado")),
    }
}

/// Síncrono (dorme ~1 s para amostrar CPU): roda em `spawn_blocking`.
pub fn collect(a: &Value) -> ToolResult {
    let mut out = match str_arg(a, "action").unwrap_or("") {
        "uptime" => uptime(),
        "cpu" => cpu()?,
        "memory" => memory()?,
        "disk" => disk(a)?,
        "top" => top(a)?,
        "all" => all()?,
        other => {
            return Err(ToolError::bad_args(format!(
                "action '{other}' (use uptime, cpu, memory, disk, top ou all)"
            )))
        }
    };
    let text = summary(&out);
    out["summary"] = json!(text);
    Ok(out)
}

fn r1(x: f64) -> f64 {
    (x * 10.0).round() / 10.0
}

fn pct(used: u64, total: u64) -> f64 {
    if total == 0 { 0.0 } else { r1(used as f64 * 100.0 / total as f64) }
}

fn init_err(e: impl std::fmt::Display) -> ToolError {
    ToolError::failed(format!("não foi possível ler o sistema: {e}"))
}

fn uptime() -> Value {
    let (l1, l5, l15) = match System::load_average() {
        Ok(l) => (Some(r2(l.one)), Some(r2(l.five)), Some(r2(l.fifteen))),
        Err(_) => (None, None, None), // Windows não tem load average
    };
    json!({
        "action": "uptime",
        "uptime_secs": System::uptime().ok(),
        "boot_time": System::boot_time().ok().and_then(|t| chrono::DateTime::from_timestamp(t as i64, 0)).map(|d| d.to_rfc3339()),
        "load_avg": {"1m": l1, "5m": l5, "15m": l15},
        "hostname": System::host_name().ok(),
        "os": System::long_os_version().or_else(|_| System::name()).ok(),
        "kernel": System::kernel_version().ok(),
    })
}

fn r2(x: f64) -> f64 {
    (x * 100.0).round() / 100.0
}

fn cpu() -> Result<Value, ToolError> {
    let mut s = System::new_with_specifics(RefreshKind::nothing().with_cpu(CpuRefreshKind::nothing().with_usage()))
        .map_err(init_err)?;
    s.refresh_cpu_usage();
    std::thread::sleep(SAMPLE.max(sysinfo::MINIMUM_CPU_UPDATE_INTERVAL));
    s.refresh_cpu_usage();
    let per_core: Vec<f64> = s.cpus().iter().map(|c| r1(c.usage() as f64)).collect();
    Ok(json!({
        "action": "cpu",
        "cores": per_core.len(),
        "usage_percent": r1(s.global_cpu_usage() as f64),
        "per_core": per_core,
        "sample_ms": SAMPLE.as_millis() as u64,
    }))
}

fn memory() -> Result<Value, ToolError> {
    let mut s = System::new_with_specifics(RefreshKind::nothing().with_memory(MemoryRefreshKind::everything()))
        .map_err(init_err)?;
    s.refresh_memory();
    let (total, avail) = (s.total_memory(), s.available_memory());
    // "usado" = total - disponível (inclui cache reclamável de forma consistente nos dois SOs)
    let used = total.saturating_sub(avail);
    let (swap_total, swap_used) = (s.total_swap(), s.used_swap());
    Ok(json!({
        "action": "memory",
        "total_bytes": total,
        "used_bytes": used,
        "available_bytes": avail,
        "used_percent": pct(used, total),
        "swap_total_bytes": swap_total,
        "swap_used_bytes": swap_used,
        "swap_used_percent": pct(swap_used, swap_total),
    }))
}

/// Sistemas de arquivos virtuais / pontos de montagem que não interessam a um monitor de espaço.
fn is_pseudo(fs: &str, mount: &str) -> bool {
    const FS: &[&str] = &[
        "tmpfs", "devtmpfs", "devfs", "proc", "sysfs", "cgroup", "cgroup2", "overlay", "squashfs", "autofs",
        "efivarfs", "securityfs", "debugfs", "tracefs", "pstore", "bpf", "configfs", "fusectl", "mqueue",
        "hugetlbfs", "binfmt_misc", "nsfs", "ramfs", "rpc_pipefs", "devpts", "fdescfs", "map",
    ];
    const MOUNTS: &[&str] = &[
        "/proc", "/sys", "/dev", "/run", "/snap", "/System/Volumes/VM", "/System/Volumes/Preboot",
        "/System/Volumes/Update", "/System/Volumes/xarts", "/System/Volumes/iSCPreboot",
        "/System/Volumes/Hardware", "/private/var/vm", "/boot/efi",
    ];
    let fs = fs.to_ascii_lowercase();
    FS.contains(&fs.as_str())
        || MOUNTS.iter().any(|m| mount == *m || mount.strip_prefix(m).is_some_and(|r| r.starts_with('/')))
}

fn disk_json(d: &sysinfo::Disk) -> Value {
    let (total, avail) = (d.total_space(), d.available_space());
    let used = total.saturating_sub(avail);
    json!({
        "mount": d.mount_point().to_string_lossy(),
        "fs": d.file_system().to_string_lossy(),
        "total_bytes": total,
        "used_bytes": used,
        "available_bytes": avail,
        "used_percent": pct(used, total),
    })
}

fn disks_list(path: Option<&str>) -> Result<Vec<Value>, ToolError> {
    let disks = Disks::new_with_refreshed_list().map_err(init_err)?;
    if let Some(p) = path {
        let p = std::fs::canonicalize(p).map_err(|e| ToolError::bad_args(format!("path inválido: {e}")))?;
        // o ponto de montagem mais específico que contém o caminho
        let best = disks.iter().filter(|d| p.starts_with(d.mount_point())).max_by_key(|d| d.mount_point().as_os_str().len());
        return Ok(best.map(disk_json).into_iter().collect());
    }
    let mut v: Vec<Value> = disks
        .iter()
        .filter(|d| d.total_space() > 0 && !is_pseudo(&d.file_system().to_string_lossy(), &d.mount_point().to_string_lossy()))
        .map(disk_json)
        .collect();
    v.dedup_by(|a, b| a["mount"] == b["mount"]);
    v.truncate(MAX_DISKS);
    Ok(v)
}

fn disk(a: &Value) -> Result<Value, ToolError> {
    let path = str_arg(a, "path").filter(|p| !p.is_empty());
    let disks = disks_list(path)?;
    if path.is_some() && disks.is_empty() {
        return Err(ToolError::bad_args("nenhum disco contém esse path"));
    }
    Ok(json!({"action": "disk", "disks": disks}))
}

fn top(a: &Value) -> Result<Value, ToolError> {
    let by = str_arg(a, "by").unwrap_or("cpu");
    if !matches!(by, "cpu" | "memory") {
        return Err(ToolError::bad_args("by deve ser cpu ou memory"));
    }
    let limit = a.get("limit").and_then(Value::as_u64).unwrap_or(10).clamp(1, MAX_TOP as u64) as usize;
    // só CPU e memória: sem cmd/environ/exe/cwd (segredos)
    let kind = ProcessRefreshKind::nothing().with_cpu().with_memory();
    let mut s = System::new_with_specifics(
        RefreshKind::nothing().with_cpu(CpuRefreshKind::nothing().with_usage()).with_processes(kind),
    )
    .map_err(init_err)?;
    s.refresh_processes_specifics(ProcessesToUpdate::All, true, kind);
    std::thread::sleep(SAMPLE.max(sysinfo::MINIMUM_CPU_UPDATE_INTERVAL));
    s.refresh_processes_specifics(ProcessesToUpdate::All, true, kind);
    let cores = s.cpus().len().max(1);
    let mut procs: Vec<_> = s.processes().values().collect();
    if by == "cpu" {
        procs.sort_by(|x, y| y.cpu_usage().total_cmp(&x.cpu_usage()));
    } else {
        procs.sort_by_key(|p| std::cmp::Reverse(p.memory()));
    }
    let list: Vec<Value> = procs
        .iter()
        .take(limit)
        .map(|p| {
            json!({
                "name": p.name().to_string_lossy().chars().take(64).collect::<String>(),
                "pid": p.pid().as_u32(),
                "cpu_percent": r1(p.cpu_usage() as f64),
                "memory_bytes": p.memory(),
            })
        })
        .collect();
    Ok(json!({
        "action": "top", "by": by, "limit": limit, "cores": cores,
        "process_count": s.processes().len(),
        "cpu_percent_note": "100 = um núcleo inteiro (pode passar de 100 em processos multi-thread)",
        "processes": list,
    }))
}

fn all() -> Result<Value, ToolError> {
    let up = uptime();
    let c = cpu()?;
    let m = memory()?;
    let d = disks_list(None)?;
    Ok(json!({
        "action": "all",
        "uptime": up, "cpu": c, "memory": m,
        "disk": {"disks": d},
    }))
}

fn gib(b: &Value) -> String {
    format!("{:.1} GiB", b.as_u64().unwrap_or(0) as f64 / 1_073_741_824.0)
}

fn dur(secs: u64) -> String {
    format!("{}d {}h {}m", secs / 86_400, secs % 86_400 / 3_600, secs % 3_600 / 60)
}

/// Linha(s) curtas para o agente/usuário; os números exatos ficam no JSON.
fn summary(v: &Value) -> String {
    match v["action"].as_str().unwrap_or("") {
        "uptime" => format!(
            "{} up {}; load {}/{}/{}",
            v["hostname"].as_str().unwrap_or("?"),
            dur(v["uptime_secs"].as_u64().unwrap_or(0)),
            v["load_avg"]["1m"], v["load_avg"]["5m"], v["load_avg"]["15m"],
        ),
        "cpu" => format!("CPU {}% em {} núcleos", v["usage_percent"], v["cores"]),
        "memory" => format!(
            "RAM {}% ({} de {}); swap {}%",
            v["used_percent"], gib(&v["used_bytes"]), gib(&v["total_bytes"]), v["swap_used_percent"]
        ),
        "disk" => v["disks"]
            .as_array()
            .map(|d| d.iter().map(|x| format!("{} {}%", x["mount"].as_str().unwrap_or("?"), x["used_percent"])).collect::<Vec<_>>().join("; "))
            .unwrap_or_default(),
        "top" => v["processes"]
            .as_array()
            .map(|p| {
                let key = if v["by"] == "cpu" { "cpu_percent" } else { "memory_bytes" };
                format!(
                    "top por {}: {}",
                    v["by"].as_str().unwrap_or(""),
                    p.iter().take(5).map(|x| format!("{} ({}) {}", x["name"].as_str().unwrap_or("?"), x["pid"], x[key])).collect::<Vec<_>>().join(", ")
                )
            })
            .unwrap_or_default(),
        "all" => ["uptime", "cpu", "memory", "disk"].iter().map(|k| summary(&{
            let mut s = v[*k].clone();
            s["action"] = json!(k);
            s
        })).collect::<Vec<_>>().join(" | "),
        _ => String::new(),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn pseudo_filesystems_are_skipped() {
        assert!(is_pseudo("tmpfs", "/tmp/x"));
        assert!(is_pseudo("ext4", "/sys/kernel"));
        assert!(is_pseudo("apfs", "/System/Volumes/VM"));
        assert!(!is_pseudo("ext4", "/"));
        assert!(!is_pseudo("apfs", "/System/Volumes/Data"));
        assert!(!is_pseudo("ext4", "/data/devices"));
    }

    #[test]
    fn unknown_action_and_bad_top_args_are_rejected() {
        assert!(collect(&json!({"action": "reboot"})).is_err());
        assert!(collect(&json!({})).is_err());
        assert!(collect(&json!({"action": "top", "by": "name"})).is_err());
    }

    #[test]
    fn uptime_and_memory_have_the_documented_shape() {
        let u = collect(&json!({"action": "uptime"})).unwrap();
        assert!(u["uptime_secs"].as_u64().unwrap() > 0);
        assert!(u["load_avg"].get("1m").is_some() && u["hostname"].is_string());
        assert!(u["summary"].as_str().unwrap().contains("up "));
        let m = collect(&json!({"action": "memory"})).unwrap();
        assert!(m["total_bytes"].as_u64().unwrap() > 0);
        let p = m["used_percent"].as_f64().unwrap();
        assert!((0.0..=100.0).contains(&p));
        assert!(m["used_bytes"].as_u64().unwrap() + m["available_bytes"].as_u64().unwrap() == m["total_bytes"].as_u64().unwrap());
    }

    #[test]
    fn disk_lists_real_mounts_and_path_picks_one() {
        let d = collect(&json!({"action": "disk"})).unwrap();
        assert!(!d["disks"].as_array().unwrap().is_empty());
        for x in d["disks"].as_array().unwrap() {
            assert!(x["total_bytes"].as_u64().unwrap() > 0 && x["used_percent"].as_f64().unwrap() <= 100.0);
        }
        // no Windows o temp costuma vir em formato curto 8.3 (RUNNER~1), que não casa com o ponto de montagem
        #[cfg(not(windows))]
        {
            let tmp = std::env::temp_dir();
            let one = collect(&json!({"action": "disk", "path": tmp.to_string_lossy()})).unwrap();
            assert_eq!(one["disks"].as_array().unwrap().len(), 1);
        }
        assert!(collect(&json!({"action": "disk", "path": "/nao/existe/xyz"})).is_err());
    }

    #[test]
    fn cpu_and_top_are_bounded_and_never_leak_cmdline_or_env() {
        let c = collect(&json!({"action": "cpu"})).unwrap();
        assert_eq!(c["per_core"].as_array().unwrap().len() as u64, c["cores"].as_u64().unwrap());
        assert!(c["cores"].as_u64().unwrap() >= 1);
        let t = collect(&json!({"action": "top", "by": "memory", "limit": 500})).unwrap();
        let procs = t["processes"].as_array().unwrap();
        assert!(!procs.is_empty() && procs.len() <= MAX_TOP);
        for p in procs {
            let keys: Vec<&String> = p.as_object().unwrap().keys().collect();
            assert_eq!(keys.len(), 4, "{keys:?}");
            for k in ["name", "pid", "cpu_percent", "memory_bytes"] {
                assert!(p.get(k).is_some(), "{k}");
            }
        }
        let mem: Vec<u64> = procs.iter().map(|p| p["memory_bytes"].as_u64().unwrap()).collect();
        assert!(mem.windows(2).all(|w| w[0] >= w[1]));
    }

    #[test]
    fn all_bundles_the_four_sections() {
        let a = collect(&json!({"action": "all"})).unwrap();
        for k in ["uptime", "cpu", "memory", "disk"] {
            assert!(a.get(k).is_some(), "{k}");
        }
        assert!(a["summary"].as_str().unwrap().contains("RAM"));
    }
}
