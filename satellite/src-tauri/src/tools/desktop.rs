// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! `desktop_observe` (captura a tela em JPEG reduzido + janela ativa) e `desktop_act` (mouse e
//! teclado). Implementação própria sobre `xcap` (captura) e `enigo` (entrada).
//!
//! Privacidade: um screenshot pode conter segredos. A tool NÃO está em `is_read_only_call`, então
//! continua passando pela confirmação/política locais como qualquer tool de risco, e o JPEG nunca
//! é gravado em disco nem em log (só devolvido no resultado).
//!
//! Coordenadas: a imagem devolvida tem `image.width x image.height`; a tela tem
//! `screen.width x screen.height` (pixels lógicos/pontos). `scale` = screen / image, para a fase de
//! ação mapear (x, y) da imagem para a tela.

use super::{Ctx, ToolError, ToolResult};
use serde_json::{json, Value};
use std::collections::HashMap;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{LazyLock, Mutex, MutexGuard, OnceLock, TryLockError};
use std::time::{Duration, Instant};

/// Maior lado da imagem enviada ao modelo.
const MAX_EDGE: u32 = 1280;
const JPEG_QUALITY: u8 = 70;

pub async fn run(ctx: &Ctx) -> ToolResult {
    let args = ctx.call.args.clone();
    let mut cancel = ctx.cancel.clone();
    let work = tokio::task::spawn_blocking(move || observe(&args));
    tokio::select! {
        r = work => r.map_err(|e| ToolError::failed(e.to_string()))?,
        _ = cancel.cancelled() => Err(ToolError::new("cancelled", "cancelado")),
    }
}

/// Permissões do macOS (consulta sem diálogo). Fora do macOS tudo é "concedido".
#[cfg(target_os = "macos")]
mod mac_perm {
    #[link(name = "CoreGraphics", kind = "framework")]
    extern "C" {
        fn CGPreflightScreenCaptureAccess() -> bool;
        fn CGRequestScreenCaptureAccess() -> bool;
    }
    #[link(name = "ApplicationServices", kind = "framework")]
    extern "C" {
        fn AXIsProcessTrusted() -> bool;
    }
    // SAFETY (as três): funções C sem argumentos que só consultam/pedem a permissão do processo.
    pub fn accessibility() -> bool {
        unsafe { AXIsProcessTrusted() }
    }
    pub fn screen() -> bool {
        unsafe { CGPreflightScreenCaptureAccess() }
    }
    pub fn request_screen() -> bool {
        unsafe { CGRequestScreenCaptureAccess() }
    }
}
#[cfg(target_os = "macos")]
pub use mac_perm::{request_screen as request_screen_access, screen as screen_access_allowed};
#[cfg(not(target_os = "macos"))]
pub fn screen_access_allowed() -> bool {
    true
}
#[cfg(not(target_os = "macos"))]
pub fn request_screen_access() -> bool {
    true
}
/// Acessibilidade (necessária para mouse/teclado).
pub fn input_access_allowed() -> bool {
    #[cfg(target_os = "macos")]
    {
        mac_perm::accessibility()
    }
    #[cfg(not(target_os = "macos"))]
    true
}

/// Mensagem quando o macOS recusa mouse/teclado. O caso típico é o toggle ligado em Ajustes mas
/// inútil: a permissão vale para a ASSINATURA do binário, e um app reinstalado/recompilado sem
/// assinatura estável é, para o macOS, outro programa.
pub const INPUT_DENIED_HINT: &str = "sem permissão de Acessibilidade para este app. Em Ajustes do Sistema > Privacidade e Segurança > Acessibilidade, remova 'Nexus Satélite' com o botão − e adicione de novo (ou rode: tccutil reset Accessibility br.com.opex.nexus-platform.satellite), ligue e reabra o Satélite";

/// Windows: sem consciência de DPI por monitor, `xcap` (pixels físicos) e `enigo` (coordenadas
/// virtualizadas) discordam em telas com escala ≠ 100% e o clique cai fora. Pede PER_MONITOR_V2
/// uma única vez; se o processo já tem uma (o Tauri costuma definir), a chamada só falha, sem efeito.
#[cfg(target_os = "windows")]
fn ensure_dpi_aware() {
    use windows_sys::Win32::UI::HiDpi::{SetProcessDpiAwarenessContext, DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2};
    static ONCE: std::sync::Once = std::sync::Once::new();
    // SAFETY: chamada Win32 sem ponteiros do chamador; a constante é um handle pseudo-contexto.
    ONCE.call_once(|| unsafe {
        SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
    });
}
#[cfg(not(target_os = "windows"))]
fn ensure_dpi_aware() {}

/// Dimensões de saída preservando a proporção, com o maior lado limitado a `max_edge`.
pub fn fit_dims(w: u32, h: u32, max_edge: u32) -> (u32, u32) {
    let long = w.max(h);
    if long <= max_edge || long == 0 {
        return (w.max(1), h.max(1));
    }
    let f = max_edge as f64 / long as f64;
    (((w as f64 * f).round() as u32).max(1), ((h as f64 * f).round() as u32).max(1))
}

#[cfg(any(target_os = "macos", target_os = "windows"))]
fn observe(args: &Value) -> ToolResult {
    if let Some(app) = args.get("app").and_then(Value::as_str) {
        #[cfg(target_os = "macos")]
        return super::bg_act::observe(app);
        #[cfg(not(target_os = "macos"))]
        return Err(ToolError::new("unsupported", format!("`app` (segundo plano, \"{app}\") só existe no macOS")));
    }
    if away_active() {
        away_gate(&[])?; // a captura é da tela inteira: ao menos o app em foco tem de ser permitido
    }
    use base64::Engine;
    use image::{imageops::FilterType, DynamicImage};
    use xcap::{Monitor, Window};

    ensure_dpi_aware();
    let monitors = Monitor::all().map_err(|e| permission_hint(&e.to_string()))?;
    if monitors.is_empty() {
        return Err(ToolError::new("no_display", "nenhum monitor encontrado"));
    }
    let want = args.get("display").and_then(Value::as_u64);
    let idx = match want {
        Some(i) if (i as usize) < monitors.len() => i as usize,
        Some(i) => return Err(ToolError::bad_args(format!("display {i} não existe (0..{})", monitors.len() - 1))),
        None => monitors.iter().position(|m| m.is_primary().unwrap_or(false)).unwrap_or(0),
    };
    let mon = &monitors[idx];

    let rgba = mon.capture_image().map_err(|e| permission_hint(&e.to_string()))?;
    let (iw, ih) = fit_dims(rgba.width(), rgba.height(), MAX_EDGE);
    let img = DynamicImage::ImageRgba8(rgba);
    let img = if (iw, ih) != (img.width(), img.height()) { img.resize_exact(iw, ih, FilterType::Triangle) } else { img };
    let mut jpeg = Vec::new();
    image::codecs::jpeg::JpegEncoder::new_with_quality(&mut jpeg, JPEG_QUALITY)
        .encode_image(&img.to_rgb8())
        .map_err(|e| ToolError::failed(format!("falha ao codificar JPEG: {e}")))?;

    let (sw, sh) = (mon.width().unwrap_or(iw), mon.height().unwrap_or(ih));
    let active = Window::all()
        .ok()
        .and_then(|ws| {
            // Faixas finas (barra de título/menu) também aparecem como "focadas": ignora < 100 px
            // e fica com a maior janela focada.
            ws.into_iter()
                .filter(|w| w.is_focused().unwrap_or(false) && !w.is_minimized().unwrap_or(false))
                .filter(|w| w.height().unwrap_or(0) >= 100 && w.width().unwrap_or(0) >= 100)
                .max_by_key(|w| w.width().unwrap_or(0) as u64 * w.height().unwrap_or(0) as u64)
        })
        .map(|w| {
            json!({
                "app": w.app_name().unwrap_or_default(),
                "title": crate::redact::redact(&w.title().unwrap_or_default()),
                "x": w.x().unwrap_or(0), "y": w.y().unwrap_or(0),
                "width": w.width().unwrap_or(0), "height": w.height().unwrap_or(0),
            })
        });

    // Janelas visíveis e em qual monitor estão: evita capturar todos os monitores só para achar um app.
    let mut wins: Vec<(u64, Value)> = Window::all()
        .unwrap_or_default()
        .into_iter()
        .filter(|w| !w.is_minimized().unwrap_or(false))
        .filter(|w| w.height().unwrap_or(0) >= 100 && w.width().unwrap_or(0) >= 100)
        .filter(|w| !w.app_name().unwrap_or_default().to_lowercase().contains("nexus-satellite"))
        .map(|w| {
            let (x, y) = (w.x().unwrap_or(0), w.y().unwrap_or(0));
            let (ww, wh) = (w.width().unwrap_or(0), w.height().unwrap_or(0));
            let (cx, cy) = (x + ww as i32 / 2, y + wh as i32 / 2);
            let display = monitors.iter().position(|m| {
                let (mx, my) = (m.x().unwrap_or(0), m.y().unwrap_or(0));
                cx >= mx && cy >= my && cx < mx + m.width().unwrap_or(0) as i32 && cy < my + m.height().unwrap_or(0) as i32
            });
            (
                ww as u64 * wh as u64,
                json!({
                    "app": w.app_name().unwrap_or_default(),
                    "title": crate::redact::redact(&w.title().unwrap_or_default()),
                    "display": display, "x": x, "y": y, "width": ww, "height": wh,
                    "focused": w.is_focused().unwrap_or(false),
                }),
            )
        })
        .collect();
    wins.sort_by_key(|(area, _)| std::cmp::Reverse(*area));
    let windows: Vec<Value> = wins
        .into_iter()
        .map(|(_, v)| v)
        .filter(|v| app_allowed(v.get("app").and_then(Value::as_str).unwrap_or("")))
        .take(20)
        .collect();

    Ok(json!({
        "display": idx,
        "displays": monitors.len(),
        "windows": windows,
        "image": {
            "mime": "image/jpeg",
            "width": iw, "height": ih,
            "data_b64": base64::engine::general_purpose::STANDARD.encode(&jpeg),
        },
        "screen": {"width": sw, "height": sh, "origin_x": mon.x().unwrap_or(0), "origin_y": mon.y().unwrap_or(0)},
        "scale": {"x": sw as f64 / iw as f64, "y": sh as f64 / ih as f64},
        "active_window": active.filter(|a| app_allowed(a.get("app").and_then(Value::as_str).unwrap_or(""))),
        "away_mode": away_active(),
    }))
}

#[cfg(not(any(target_os = "macos", target_os = "windows")))]
fn observe(_args: &Value) -> ToolResult {
    Err(ToolError::new("unsupported_platform", "desktop_observe só existe no macOS e no Windows"))
}

/// No macOS, sem permissão de Gravação de Tela a captura falha (ou sai vazia). Diz o que fazer.
#[cfg(any(target_os = "macos", target_os = "windows"))]
fn permission_hint(raw: &str) -> ToolError {
    let msg = if cfg!(target_os = "macos") {
        format!("falha ao capturar a tela ({raw}). Libere o Nexus Satélite em Ajustes do Sistema > Privacidade e Segurança > Gravação de Tela")
    } else {
        format!("falha ao capturar a tela ({raw})")
    };
    ToolError::new("capture_failed", msg)
}


// ───────────────────────────── desktop_act ─────────────────────────────

/// Parada de emergência. Uma vez ligada, TODA ação é recusada até o usuário retomar LOCALMENTE
/// (`resume`, chamado pela GUI/atalho do satélite; nenhuma chamada remota alcança isto).
static HALTED: AtomicBool = AtomicBool::new(false);

pub fn halt() {
    HALTED.store(true, Ordering::SeqCst);
    away_stop();
    end_session();
}

// ── Modo ausente ──
// Ligado SÓ localmente (GUI) e por prazo: enquanto está ativo, as confirmações do desktop também
// vão ao gateway para aprovação remota (com a senha do dono) e as ações só valem nos apps da lista.
// Fica em memória: reiniciar o satélite desliga (nunca sobrevive a um reboot sem o dono).
pub const AWAY_MAX_HOURS: f64 = 8.0;
struct Away {
    until: Instant,
    until_iso: String,
    apps: Vec<String>,
}
static AWAY: Mutex<Option<Away>> = Mutex::new(None);

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct AwayInfo {
    pub until_iso: String,
    pub apps: Vec<String>,
}

pub fn away_start(hours: f64, apps: &[String]) -> Result<AwayInfo, String> {
    let apps: Vec<String> = apps.iter().map(|a| a.trim().to_string()).filter(|a| !a.is_empty()).collect();
    if apps.is_empty() {
        return Err("escolha ao menos um app permitido".into());
    }
    if !(hours > 0.0 && hours <= AWAY_MAX_HOURS) {
        return Err(format!("duração deve estar entre 0 e {AWAY_MAX_HOURS} horas"));
    }
    let secs = (hours * 3600.0) as u64;
    let until_iso = (chrono::Utc::now() + chrono::Duration::seconds(secs as i64))
        .to_rfc3339_opts(chrono::SecondsFormat::Secs, true);
    *AWAY.lock().unwrap_or_else(|e| e.into_inner()) =
        Some(Away { until: Instant::now() + Duration::from_secs(secs), until_iso: until_iso.clone(), apps: apps.clone() });
    Ok(AwayInfo { until_iso, apps })
}
pub fn away_stop() {
    *AWAY.lock().unwrap_or_else(|e| e.into_inner()) = None;
}
/// Estado atual (expira sozinho).
pub fn away_info() -> Option<AwayInfo> {
    let mut g = AWAY.lock().unwrap_or_else(|e| e.into_inner());
    if g.as_ref().is_some_and(|a| Instant::now() >= a.until) {
        *g = None;
    }
    g.as_ref().map(|a| AwayInfo { until_iso: a.until_iso.clone(), apps: a.apps.clone() })
}
pub fn away_active() -> bool {
    away_info().is_some()
}
/// O app está na lista do modo ausente? (nome exato, sem diferenciar maiúsculas; sem modo ausente = sim)
pub fn app_allowed(app: &str) -> bool {
    match away_info() {
        None => true,
        Some(a) => {
            let app = app.trim().to_lowercase();
            !app.is_empty() && a.apps.iter().any(|x| x.to_lowercase() == app)
        }
    }
}

/// Responder a um popup de confirmação exige mexer no mouse real; isso não conta como "o usuário
/// mexeu". Chamado logo após cada confirmação de desktop: a próxima ação toma a posição atual como
/// referência.
pub fn rebase_pointer() {
    *LAST_POINTER.lock().unwrap_or_else(|e| e.into_inner()) = None;
}

// ── Sessão de desktop: aprovação LOCAL com prazo ──
// Ver ou controlar a tela é sempre decidido por quem está na frente do computador, mesmo com a
// confirmação estrita desligada. Uma aprovação vale por `SESSION_SECS`; depois, ou após `halt`,
// a próxima chamada pergunta de novo. Sem supervisão não há quem aprove: recusa.
pub const SESSION_SECS: u64 = 15 * 60;
/// Aprovações por bot: cada bot pede a sua; Parar/halt encerra todas.
static SESSIONS: Mutex<Vec<(Bot, Instant)>> = Mutex::new(Vec::new());

pub fn is_desktop_tool(tool: &str) -> bool {
    matches!(tool, "desktop_observe" | "desktop_act")
}
/// Há alguma sessão de bot válida (HUD/bandeja).
pub fn session_active() -> bool {
    let now = Instant::now();
    SESSIONS.lock().unwrap_or_else(|e| e.into_inner()).iter().any(|(_, t)| now < *t)
}
pub fn session_active_for(bot: &Bot) -> bool {
    let now = Instant::now();
    SESSIONS.lock().unwrap_or_else(|e| e.into_inner()).iter().any(|(b, t)| b.id == bot.id && now < *t)
}
pub fn grant_session_for(bot: &Bot) {
    let mut v = SESSIONS.lock().unwrap_or_else(|e| e.into_inner());
    let until = Instant::now() + Duration::from_secs(SESSION_SECS);
    match v.iter_mut().find(|(b, _)| b.id == bot.id) {
        Some(e) => *e = (bot.clone(), until),
        None => v.push((bot.clone(), until)),
    }
}
/// Bots a quem o usuário disse "sempre nesta sessão": teclas sensíveis (Enter, Cmd+tecla) deixam de
/// perguntar. Cliques destrutivos (enviar/apagar/pagar...) continuam perguntando. Acaba com a
/// sessão, no Stop ou ao expirar.
static TRUSTED: Mutex<Vec<String>> = Mutex::new(Vec::new());
pub fn trust_session_for(bot: &Bot) {
    let mut v = TRUSTED.lock().unwrap_or_else(|e| e.into_inner());
    if !v.contains(&bot.id) {
        v.push(bot.id.clone());
    }
}
fn is_trusted_for(bot: &Bot) -> bool {
    session_active_for(bot) && TRUSTED.lock().unwrap_or_else(|e| e.into_inner()).contains(&bot.id)
}
/// Esta chamada precisa de confirmação própria dentro da sessão aprovada?
pub fn needs_extra_confirm(args: &Value, bot: &Bot) -> bool {
    let act = args.get("action").and_then(Value::as_str).unwrap_or("");
    if act == "type" {
        return !is_trusted_for(bot) && type_has_newline(args);
    }
    if act == "set_text" {
        return !is_trusted_for(bot); // apaga o conteúdo do campo
    }
    if act == "key" {
        return !is_trusted_for(bot) && is_sensitive_key(args.get("keys").and_then(Value::as_str).unwrap_or(""));
    }
    is_destructive_act(args)
}
pub fn end_session() {
    TRUSTED.lock().unwrap_or_else(|e| e.into_inner()).clear();
    SESSIONS.lock().unwrap_or_else(|e| e.into_inner()).clear();
    clear_ghosts();
}
/// Bots com sessão válida (a barra de aviso lista quem está no controle).
pub fn active_bots() -> Vec<Bot> {
    let now = Instant::now();
    SESSIONS.lock().unwrap_or_else(|e| e.into_inner()).iter().filter(|(_, t)| now < *t).map(|(b, _)| b.clone()).collect()
}
pub fn resume() {
    HALTED.store(false, Ordering::SeqCst);
    *LAST_POINTER.lock().unwrap() = None;
}
pub fn is_halted() -> bool {
    HALTED.load(Ordering::SeqCst)
}

// ── Identidade do bot e cursor fantasma ──
/// Quem está agindo. Vem assinado em `args._bot` (o gateway o sanitiza; o modelo não o define).
#[derive(Clone, Debug, PartialEq, serde::Serialize)]
pub struct Bot {
    pub id: String,
    pub name: String,
    pub color: String,
}
impl Default for Bot {
    fn default() -> Self {
        Bot { id: "bot".into(), name: "Bot".into(), color: String::new() }
    }
}
const PALETTE: [&str; 8] = ["#3e63dd", "#30a46c", "#f76b15", "#8e4ec6", "#12a594", "#d6409f", "#ab6400", "#0090ff"];

pub fn bot_from_args(args: &Value) -> Bot {
    let b = args.get("_bot");
    let get = |k: &str| b.and_then(|b| b.get(k)).and_then(Value::as_str).unwrap_or("").trim().to_string();
    let id = get("id");
    if id.is_empty() {
        return Bot::default();
    }
    let mut name: String = get("name").chars().filter(|c| !c.is_control()).take(24).collect();
    if name.is_empty() {
        name = "Bot".into();
    }
    let c = get("color");
    let ok = c.len() == 7 && c.starts_with('#') && c[1..].chars().all(|ch| ch.is_ascii_hexdigit());
    let color = if ok { c } else { PALETTE[(id_hash(&id) % PALETTE.len() as u64) as usize].to_string() };
    Bot { id, name, color }
}
fn id_hash(s: &str) -> u64 {
    s.bytes().fold(1469598103934665603u64, |h, b| (h ^ b as u64).wrapping_mul(1099511628211))
}

/// Evento para o cursor fantasma (janelas transparentes desenhadas pela GUI).
#[derive(Clone, Debug, serde::Serialize)]
pub struct CursorEvt {
    /// "move" | "click" | "typing" | "snapshot"
    pub kind: &'static str,
    pub bot: Bot,
    pub from: (i32, i32),
    pub to: (i32, i32),
    pub dur_ms: u64,
}
type Sink = Box<dyn Fn(&CursorEvt) + Send + Sync>;
static SINK: OnceLock<Sink> = OnceLock::new();
pub fn set_cursor_sink(f: impl Fn(&CursorEvt) + Send + Sync + 'static) {
    let _ = SINK.set(Box::new(f));
}
/// Última posição conhecida de cada cursor fantasma (janela recém-criada pede um retrato).
static GHOSTS: Mutex<Vec<(Bot, (i32, i32))>> = Mutex::new(Vec::new());
fn clear_ghosts() {
    GHOSTS.lock().unwrap_or_else(|e| e.into_inner()).clear();
}
pub fn ghost_snapshot() -> Vec<CursorEvt> {
    GHOSTS
        .lock()
        .unwrap_or_else(|e| e.into_inner())
        .iter()
        .map(|(b, p)| CursorEvt { kind: "snapshot", bot: b.clone(), from: *p, to: *p, dur_ms: 0 })
        .collect()
}
/// Cursor fantasma de uma ação em segundo plano (não mexe no ponteiro real).
#[cfg(target_os = "macos")]
pub(crate) fn ghost_to(bot: &Bot, to: (i32, i32)) {
    let from = GHOSTS.lock().unwrap_or_else(|e| e.into_inner()).iter().find(|(b, _)| b.id == bot.id).map(|(_, p)| *p).unwrap_or(to);
    emit("move", bot, from, to, move_duration_ms(((to.0 - from.0) as f64).hypot((to.1 - from.1) as f64)));
    emit("click", bot, to, to, 0);
}
#[cfg(target_os = "macos")]
pub(crate) fn ghost_typing(bot: &Bot, at: (i32, i32)) {
    emit("typing", bot, at, at, 0);
}
fn emit(kind: &'static str, bot: &Bot, from: (i32, i32), to: (i32, i32), dur_ms: u64) {
    if kind != "typing" {
        let mut g = GHOSTS.lock().unwrap_or_else(|e| e.into_inner());
        match g.iter_mut().find(|(b, _)| b.id == bot.id) {
            Some(e) => *e = (bot.clone(), to),
            None => g.push((bot.clone(), to)),
        }
    }
    if let Some(f) = SINK.get() {
        f(&CursorEvt { kind, bot: bot.clone(), from, to, dur_ms });
    }
}

// ── Movimento "humano" ──
/// Duração do deslize: 150 ms + distância/2,5 px/ms, no máximo 700 ms.
pub fn move_duration_ms(dist: f64) -> u64 {
    (150.0 + dist / 2.5).min(700.0) as u64
}
/// Caminho de `from` até `to`: curva de Bézier quadrática levemente arqueada com aceleração
/// suave (ease in-out). O último ponto é EXATAMENTE `to`.
pub fn path_points(from: (i32, i32), to: (i32, i32), seed: u64) -> Vec<(i32, i32)> {
    let (dx, dy) = ((to.0 - from.0) as f64, (to.1 - from.1) as f64);
    let dist = dx.hypot(dy);
    if dist < 3.0 {
        return vec![to];
    }
    let steps = ((move_duration_ms(dist) / 16) as usize).clamp(4, 45);
    let sign = if seed & 1 == 0 { 1.0 } else { -1.0 };
    let bow = dist * (0.05 + ((seed >> 1) % 6) as f64 * 0.01) * sign;
    let (cx, cy) = (from.0 as f64 + dx / 2.0 - dy / dist * bow, from.1 as f64 + dy / 2.0 + dx / dist * bow);
    let mut pts = Vec::with_capacity(steps);
    for i in 1..steps {
        let t = i as f64 / steps as f64;
        let e = t * t * (3.0 - 2.0 * t);
        let u = 1.0 - e;
        let x = u * u * from.0 as f64 + 2.0 * u * e * cx + e * e * to.0 as f64;
        let y = u * u * from.1 as f64 + 2.0 * u * e * cy + e * e * to.1 as f64;
        pts.push((x.round() as i32, y.round() as i32));
    }
    pts.push(to);
    pts
}
/// Movimento suave ligado? (desligável nas configurações / "reduzir movimento").
static SMOOTH: AtomicBool = AtomicBool::new(true);
pub fn set_smooth(on: bool) {
    SMOOTH.store(on, Ordering::Relaxed);
}

// ── Entrada exclusiva: um mouse e um teclado para todos os bots ──
static INPUT_LOCK: Mutex<()> = Mutex::new(());
static HOLDER: Mutex<String> = Mutex::new(String::new());
const INPUT_WAIT: Duration = Duration::from_secs(20);

fn acquire_input(bot: &Bot, wait: Duration, cancel: &AtomicBool) -> Result<MutexGuard<'static, ()>, ToolError> {
    let deadline = Instant::now() + wait;
    loop {
        // Chamada cancelada enquanto esperava a vez: nunca age depois do cancelamento.
        if cancel.load(Ordering::SeqCst) {
            return Err(ToolError::new("cancelled", "cancelado"));
        }
        match INPUT_LOCK.try_lock() {
            Ok(g) => {
                *HOLDER.lock().unwrap_or_else(|e| e.into_inner()) = bot.name.clone();
                return Ok(g);
            }
            Err(TryLockError::Poisoned(p)) => return Ok(p.into_inner()),
            Err(TryLockError::WouldBlock) => {
                if is_halted() {
                    return Err(ToolError::new("halted", "controle do desktop interrompido pelo usuário"));
                }
                if Instant::now() >= deadline {
                    let who = HOLDER.lock().unwrap_or_else(|e| e.into_inner()).clone();
                    return Err(ToolError::new(
                        "desktop_busy",
                        format!("o mouse/teclado está em uso por '{who}'; tente de novo em instantes"),
                    ));
                }
                std::thread::sleep(Duration::from_millis(10));
            }
        }
    }
}

/// Onde NÓS deixamos o ponteiro da última vez. Se ele estiver em outro lugar na próxima ação,
/// um humano mexeu no mouse: só avisa (`user_moved`), não pausa.
static LAST_POINTER: Mutex<Option<(i32, i32)>> = Mutex::new(None);
const TAKEOVER_PX: i32 = 8;

const MAX_ACTIONS_PER_MIN: usize = 120;
const MAX_TYPE_CHARS: usize = 2_000;
const MAX_WAIT_MS: u64 = 10_000;
static RECENT: LazyLock<Mutex<HashMap<String, Vec<Instant>>>> = LazyLock::new(|| Mutex::new(HashMap::new()));

fn rate_check(now: Instant, recent: &mut Vec<Instant>) -> bool {
    recent.retain(|t| now.duration_since(*t) < Duration::from_secs(60));
    if recent.len() >= MAX_ACTIONS_PER_MIN {
        return false;
    }
    recent.push(now);
    true
}

/// Ponto na imagem devolvida por `desktop_observe` → coordenada global da tela.
pub fn map_point(x: f64, y: f64, img: (u32, u32), screen: (u32, u32), origin: (i32, i32)) -> Option<(i32, i32)> {
    if x < 0.0 || y < 0.0 || x > img.0 as f64 || y > img.1 as f64 || img.0 == 0 || img.1 == 0 {
        return None;
    }
    let sx = origin.0 as f64 + x * screen.0 as f64 / img.0 as f64;
    let sy = origin.1 as f64 + y * screen.1 as f64 / img.1 as f64;
    Some((sx.round() as i32, sy.round() as i32))
}

#[derive(Debug, PartialEq, Clone)]
pub enum KeySpec {
    Named(&'static str),
    Char(char),
}

/// "cmd+shift+t" → (modificadores, tecla final). Case-insensitive; uma única tecla final.
pub fn parse_combo(combo: &str) -> Result<(Vec<&'static str>, KeySpec), String> {
    let parts: Vec<String> = combo.split('+').map(|p| p.trim().to_lowercase()).filter(|p| !p.is_empty()).collect();
    let Some((last, mods)) = parts.split_last() else {
        return Err("combinação vazia".into());
    };
    let mut out = Vec::new();
    for m in mods {
        out.push(match m.as_str() {
            "cmd" | "command" | "meta" | "super" | "win" => "meta",
            "ctrl" | "control" => "ctrl",
            "alt" | "option" | "opt" => "alt",
            "shift" => "shift",
            other => return Err(format!("modificador desconhecido: {other}")),
        });
    }
    const NAMED: &[(&str, &str)] = &[
        ("enter", "enter"), ("return", "enter"), ("tab", "tab"), ("esc", "escape"), ("escape", "escape"),
        ("space", "space"), ("backspace", "backspace"), ("delete", "delete"), ("up", "up"), ("down", "down"),
        ("left", "left"), ("right", "right"), ("home", "home"), ("end", "end"), ("pageup", "pageup"),
        ("pagedown", "pagedown"),
        ("f1", "f1"), ("f2", "f2"), ("f3", "f3"), ("f4", "f4"), ("f5", "f5"), ("f6", "f6"),
        ("f7", "f7"), ("f8", "f8"), ("f9", "f9"), ("f10", "f10"), ("f11", "f11"), ("f12", "f12"),
    ];
    if let Some((_, n)) = NAMED.iter().find(|(k, _)| *k == last) {
        return Ok((out, KeySpec::Named(n)));
    }
    let mut it = last.chars();
    match (it.next(), it.next()) {
        (Some(c), None) => Ok((out, KeySpec::Char(c))),
        _ => Err(format!("tecla desconhecida: {last}")),
    }
}

/// Texto mostrado na confirmação local: o que será feito, onde (e o texto digitado, que o usuário
/// precisa ver para aprovar; ele só é ocultado nos logs/atividade).
/// Ações que apontam para um elemento da tela e por isso exigem `label` (o que está sendo clicado).
pub fn needs_label(action: &str) -> bool {
    matches!(action, "click" | "double_click" | "right_click" | "drag")
}

/// Radicais sem ambiguidade (EN/PT/ES): qualquer palavra que COMECE com eles conta.
const DESTRUCTIVE_PREFIXES: &[&str] = &[
    "delet", "apag", "elimin", "remov", "exclu", "excluir", "erase", "discard", "descart", "purchas", "checkout",
    "subscri", "assin", "submit", "confirm", "transfer", "publish", "publica", "restaur", "uninstall", "desinstal",
    "unsubscri", "autoriz", "finaliz", "donate", "envia", "envio", "envie",
];
/// Palavras curtas que só contam inteiras (como prefixo pegariam "page", "signal", "wireless",
/// "placeholder", "postal", "formatting"...).
const DESTRUCTIVE_WORDS: &[&str] = &[
    "send", "pay", "pago", "pagar", "pagamento", "buy", "compra", "comprar", "order", "pedido", "pedir", "post",
    "sign", "quit", "reset", "format", "empty", "vaciar", "esvaziar", "borrar", "accept", "aceitar", "aceptar",
    "agree", "concordo", "grant", "permitir", "allow", "emitir", "finish", "wire", "doar", "formatar",
];

/// O `label` descreve uma ação difícil de desfazer? (Reduz o risco; não é garantia: o rótulo vem
/// do modelo. Sessão aprovada, HUD, Parar e auditoria continuam sendo os controles principais.)
pub fn is_destructive_label(label: &str) -> bool {
    label
        .to_lowercase()
        .split(|c: char| !c.is_alphanumeric())
        .filter(|w| !w.is_empty())
        .any(|w| DESTRUCTIVE_WORDS.contains(&w) || DESTRUCTIVE_PREFIXES.iter().any(|st| w.starts_with(st)))
}

/// `type` com quebra de linha equivale a apertar Enter (executa o que estiver em foco, ex.: Terminal).
pub fn type_has_newline(args: &Value) -> bool {
    args.get("action").and_then(Value::as_str) == Some("type")
        && args.get("text").and_then(Value::as_str).is_some_and(|t| t.contains('\n') || t.contains('\r'))
}

/// Esta chamada de `desktop_act` precisa de confirmação própria, mesmo dentro de uma sessão aprovada.
pub fn is_destructive_act(args: &Value) -> bool {
    let act = args.get("action").and_then(Value::as_str).unwrap_or("");
    if act == "key" {
        return is_sensitive_key(args.get("keys").and_then(Value::as_str).unwrap_or(""));
    }
    if act == "type" {
        return type_has_newline(args);
    }
    needs_label(act) && is_destructive_label(args.get("label").and_then(Value::as_str).unwrap_or(""))
}

/// Teclas que confirmam/executam algo (Enter) ou abrem/atalham o sistema (Cmd/Ctrl/Alt + algo): não
/// dá para saber o alvo pelo texto, então pedem confirmação mesmo dentro da sessão aprovada. Atalhos de
/// edição inofensivos (copiar, colar, selecionar tudo, desfazer) passam. Combinação inválida também
/// pergunta (o erro de parse sai depois, sem efeito).
pub fn is_sensitive_key(combo: &str) -> bool {
    let Ok((mods, key)) = parse_combo(combo) else { return true };
    match key {
        KeySpec::Named("enter") => true,
        KeySpec::Char(c) if !mods.is_empty() && mods.iter().all(|m| *m == "meta" || *m == "ctrl") && mods.len() == 1 => {
            !matches!(c, 'a' | 'c' | 'v' | 'x' | 'z' | 'y')
        }
        _ => mods.iter().any(|m| matches!(*m, "meta" | "ctrl" | "alt")),
    }
}

pub fn describe_act(a: &Value) -> String {
    let base = describe_act_inner(a);
    match a.get("app").and_then(Value::as_str) {
        Some(app) => format!("{base} [em segundo plano: {app}]"),
        None => base,
    }
}
fn describe_act_inner(a: &Value) -> String {
    let act = a.get("action").and_then(Value::as_str).unwrap_or("?");
    let n = |k: &str| a.get(k).and_then(Value::as_f64).map(|v| v.round() as i64);
    match act {
        "click" | "double_click" | "right_click" if a.get("label").and_then(Value::as_str).is_some() => format!(
            "{act} \"{}\" ({:?},{:?})",
            a.get("label").and_then(Value::as_str).unwrap_or("").chars().take(60).collect::<String>(),
            n("x"),
            n("y")
        ),
        "set_text" => format!("set_text {:?}", a.get("text").and_then(Value::as_str).unwrap_or("")),
        "type" => format!("type {:?}", a.get("text").and_then(Value::as_str).unwrap_or("")),
        "key" => format!("key {}", a.get("keys").and_then(Value::as_str).unwrap_or("")),
        "drag" => format!("drag ({:?},{:?}) → ({:?},{:?})", n("x"), n("y"), n("to_x"), n("to_y")),
        "wait" => format!("wait {}ms", n("ms").unwrap_or(500)),
        _ => format!("{act} ({:?},{:?})", n("x"), n("y")),
    }
}

pub async fn act(ctx: &Ctx) -> ToolResult {
    let bot = bot_from_args(&ctx.call.args);
    let mut args = ctx.call.args.clone();
    if let Some(o) = args.as_object_mut() {
        o.remove("_bot");
    }
    let mut cancel = ctx.cancel.clone();
    let stop = std::sync::Arc::new(AtomicBool::new(false));
    let stop2 = stop.clone();
    let work = tokio::task::spawn_blocking(move || perform_cancellable(&args, &bot, &stop2));
    tokio::select! {
        r = work => r.map_err(|e| ToolError::failed(e.to_string()))?,
        _ = cancel.cancelled() => {
            stop.store(true, Ordering::SeqCst);
            Err(ToolError::new("cancelled", "cancelado"))
        }
    }
}

#[cfg(test)]
fn perform(args: &Value, bot: &Bot) -> ToolResult {
    perform_cancellable(args, bot, &AtomicBool::new(false))
}

#[cfg(any(target_os = "macos", target_os = "windows"))]
fn perform_cancellable(args: &Value, bot: &Bot, cancel: &AtomicBool) -> ToolResult {
    use enigo::{Axis, Button, Direction, Enigo, Mouse, Settings};
    use xcap::Monitor;

    ensure_dpi_aware();
    if is_halted() {
        return Err(ToolError::new(
            "halted",
            "controle do desktop interrompido pelo usuário; peça para retomar no app do satélite",
        ));
    }
    if !rate_check(Instant::now(), RECENT.lock().unwrap().entry(bot.id.clone()).or_default()) {
        return Err(ToolError::new("rate_limited", format!("limite de {MAX_ACTIONS_PER_MIN} ações por minuto")));
    }
    let action = args.get("action").and_then(Value::as_str).unwrap_or("");
    if needs_label(action) && args.get("label").and_then(Value::as_str).map_or(true, |l| l.trim().is_empty()) {
        return Err(ToolError::bad_args(
            "label obrigatório: diga o que está sendo clicado (ex.: \"botão Enviar\") para o usuário poder avaliar",
        ));
    }

    if let Some(app) = args.get("app").and_then(Value::as_str) {
        #[cfg(target_os = "macos")]
        return super::bg_act::act(app, args, bot, cancel);
        #[cfg(not(target_os = "macos"))]
        return Err(ToolError::new("unsupported", format!("`app` (segundo plano, \"{app}\") só existe no macOS")));
    }

    if action == "wait" {
        let ms = args.get("ms").and_then(Value::as_u64).unwrap_or(500).min(MAX_WAIT_MS);
        std::thread::sleep(Duration::from_millis(ms));
        return Ok(json!({"ok": true, "action": "wait", "ms": ms}));
    }

    // Um mouse, um teclado: ações de bots diferentes entram uma por vez.
    let _input = acquire_input(bot, INPUT_WAIT, cancel)?;
    // Sem isto o `enigo` abriria o diálogo do macOS a CADA ação enquanto não houver permissão.
    if !input_access_allowed() {
        return Err(ToolError::new("input_failed", INPUT_DENIED_HINT));
    }
    let mut en = Enigo::new(&Settings { open_prompt_to_get_permissions: false, ..Settings::default() })
        .map_err(|e| ToolError::new("input_failed", format!("sem acesso à entrada ({e}). No macOS libere em Ajustes do Sistema > Privacidade e Segurança > Acessibilidade")))?;
    let fail = |e: enigo::InputError| ToolError::new("input_failed", e.to_string());

    // O usuário pode mexer no mouse/teclado a qualquer momento e a automação CONTINUA (só o Stop
    // explícito, botão ou atalho, para). Se o ponteiro não está onde o deixamos, avisamos o modelo no
    // resultado (`user_moved`) para ele olhar a tela de novo antes de confiar no foco.
    let user_moved = match (*LAST_POINTER.lock().unwrap(), en.location()) {
        (Some(last), Ok(now)) => (now.0 - last.0).abs() > TAKEOVER_PX || (now.1 - last.1).abs() > TAKEOVER_PX,
        _ => false,
    };

    let monitors = Monitor::all().map_err(|e| permission_hint(&e.to_string()))?;
    let idx = match args.get("display").and_then(Value::as_u64) {
        Some(i) if (i as usize) < monitors.len() => i as usize,
        Some(i) => return Err(ToolError::bad_args(format!("display {i} não existe"))),
        None => monitors.iter().position(|m| m.is_primary().unwrap_or(false)).unwrap_or(0),
    };
    let mon = monitors.get(idx).ok_or_else(|| ToolError::new("no_display", "nenhum monitor encontrado"))?;
    let (sw, sh) = (mon.width().unwrap_or(0), mon.height().unwrap_or(0));
    let img = fit_dims(sw, sh, MAX_EDGE);
    let origin = (mon.x().unwrap_or(0), mon.y().unwrap_or(0));
    let num = |k: &str| args.get(k).and_then(Value::as_f64);
    let point = |kx: &str, ky: &str| -> Result<(i32, i32), ToolError> {
        let (x, y) = (num(kx).ok_or_else(|| ToolError::bad_args(format!("{kx}/{ky} obrigatórios")))?, num(ky).unwrap_or(-1.0));
        map_point(x, y, img, (sw, sh), origin)
            .ok_or_else(|| ToolError::bad_args(format!("({kx},{ky}) fora da imagem {}x{}", img.0, img.1)))
    };

    if away_active() {
        let mut pts: Vec<(i32, i32)> = Vec::new();
        match action {
            "move" | "click" | "double_click" | "right_click" => pts.push(point("x", "y")?),
            "drag" => {
                pts.push(point("x", "y")?);
                pts.push(point("to_x", "to_y")?);
            }
            // o scroll vai para a janela sob o ponteiro: sem x/y vale a posição ATUAL
            "scroll" => match args.get("x") {
                Some(_) => pts.push(point("x", "y")?),
                None => pts.push(en.location().map_err(|e| ToolError::new("input_failed", e.to_string()))?),
            },
            _ => {}
        }
        away_gate(&pts)?;
    }

    let mut pointer: Option<(i32, i32)> = None;
    match action {
        "move" | "click" | "double_click" | "right_click" => {
            let (x, y) = point("x", "y")?;
            glide(&mut en, bot, (x, y)).map_err(fail)?;
            pointer = Some((x, y));
            std::thread::sleep(Duration::from_millis(60));
            let (btn, n) = match action {
                "click" => (Some(Button::Left), 1),
                "double_click" => (Some(Button::Left), 2),
                "right_click" => (Some(Button::Right), 1),
                _ => (None, 0),
            };
            if let Some(b) = btn {
                emit("click", bot, (x, y), (x, y), 0);
                for _ in 0..n {
                    en.button(b, Direction::Click).map_err(fail)?;
                    std::thread::sleep(Duration::from_millis(40));
                }
            }
        }
        "drag" => {
            let (x, y) = point("x", "y")?;
            let (tx, ty) = point("to_x", "to_y")?;
            glide(&mut en, bot, (x, y)).map_err(fail)?;
            en.button(Button::Left, Direction::Press).map_err(fail)?;
            std::thread::sleep(Duration::from_millis(80));
            let r = glide(&mut en, bot, (tx, ty));
            std::thread::sleep(Duration::from_millis(80));
            // sempre solta o botão, mesmo se o movimento falhou
            en.button(Button::Left, Direction::Release).map_err(fail)?;
            r.map_err(fail)?;
            pointer = Some((tx, ty));
        }
        "scroll" => {
            let dy = num("dy").unwrap_or(0.0).clamp(-50.0, 50.0) as i32;
            let dx = num("dx").unwrap_or(0.0).clamp(-50.0, 50.0) as i32;
            if args.get("x").is_some() {
                let (x, y) = point("x", "y")?;
                glide(&mut en, bot, (x, y)).map_err(fail)?;
                pointer = Some((x, y));
            }
            if dy != 0 {
                en.scroll(dy, Axis::Vertical).map_err(fail)?;
            }
            if dx != 0 {
                en.scroll(dx, Axis::Horizontal).map_err(fail)?;
            }
        }
        "type" => {
            let text = args.get("text").and_then(Value::as_str).unwrap_or("").to_string();
            if text.is_empty() {
                return Err(ToolError::bad_args("text obrigatório"));
            }
            if text.chars().count() > MAX_TYPE_CHARS {
                return Err(ToolError::bad_args(format!("text acima de {MAX_TYPE_CHARS} caracteres")));
            }
            let b = bot.clone();
            run_keyboard(move |en| type_text(en, &b, &text))?;
        }
        "key" => {
            let combo = args.get("keys").and_then(Value::as_str).unwrap_or("");
            let (mods, key) = parse_combo(combo).map_err(ToolError::bad_args)?;
            let b = bot.clone();
            run_keyboard(move |en| press_combo(en, &b, &mods, key))?;
        }
        other => return Err(ToolError::bad_args(format!("action '{other}' desconhecida"))),
    }

    if let Ok(loc) = en.location() {
        *LAST_POINTER.lock().unwrap() = Some(pointer.unwrap_or(loc));
    }
    let mut out = json!({"ok": true, "action": action, "pointer": pointer.map(|p| json!({"x": p.0, "y": p.1}))});
    if user_moved {
        out["user_moved"] = json!(true);
        out["note"] = json!("o usuário mexeu no mouse antes desta ação: observe a tela de novo para conferir a janela em foco");
    }
    Ok(out)
}

// ── Teclado: SEMPRE na thread principal ──
// A API de layout de teclado do macOS (TSM/HIToolbox, usada pelo `enigo` para achar o keycode de um
// caractere) faz `dispatch_assert_queue(main)`: fora da thread principal o processo inteiro aborta
// (EXC_BREAKPOINT). As ações rodam em threads de trabalho, então o teclado é delegado à GUI.
type MainRunner = Box<dyn Fn(Box<dyn FnOnce() + Send>) + Send + Sync>;
static MAIN_RUNNER: OnceLock<MainRunner> = OnceLock::new();
/// A GUI registra como executar um closure na thread principal (`AppHandle::run_on_main_thread`).
pub fn set_main_runner(f: impl Fn(Box<dyn FnOnce() + Send>) + Send + Sync + 'static) {
    let _ = MAIN_RUNNER.set(Box::new(f));
}
/// Executa `f` na thread principal e espera o resultado (sem GUI registrada, roda aqui mesmo).
fn on_main<R: Send + 'static>(f: impl FnOnce() -> R + Send + 'static) -> Option<R> {
    let Some(run) = MAIN_RUNNER.get() else { return Some(f()) };
    let (tx, rx) = std::sync::mpsc::channel();
    run(Box::new(move || {
        let _ = tx.send(f());
    }));
    rx.recv_timeout(Duration::from_secs(30)).ok()
}

#[cfg(any(target_os = "macos", target_os = "windows"))]
fn run_keyboard(f: impl FnOnce(&mut enigo::Enigo) -> Result<(), ToolError> + Send + 'static) -> Result<(), ToolError> {
    use enigo::{Enigo, Settings};
    on_main(move || {
        let mut en = Enigo::new(&Settings { open_prompt_to_get_permissions: false, ..Settings::default() })
            .map_err(|e| ToolError::new("input_failed", e.to_string()))?;
        f(&mut en)
    })
    .unwrap_or_else(|| Err(ToolError::new("input_failed", "a thread principal não respondeu ao teclado")))
}

#[cfg(any(target_os = "macos", target_os = "windows"))]
fn type_text(en: &mut enigo::Enigo, bot: &Bot, text: &str) -> Result<(), ToolError> {
    use enigo::{Keyboard, Mouse};
    let fail = |e: enigo::InputError| ToolError::new("input_failed", e.to_string());
    if let Ok(loc) = en.location() {
        emit("typing", bot, loc, loc, 0);
    }
    // em blocos curtos: dá para ver o texto aparecendo
    let chars: Vec<char> = text.chars().collect();
    for chunk in chars.chunks(10) {
        en.text(&chunk.iter().collect::<String>()).map_err(fail)?;
        if chars.len() > 10 && SMOOTH.load(Ordering::Relaxed) {
            std::thread::sleep(Duration::from_millis(25));
        }
    }
    Ok(())
}

#[cfg(any(target_os = "macos", target_os = "windows"))]
fn press_combo(en: &mut enigo::Enigo, bot: &Bot, mods: &[&'static str], key: KeySpec) -> Result<(), ToolError> {
    use enigo::{Direction, Key, Keyboard, Mouse};
    let fail = |e: enigo::InputError| ToolError::new("input_failed", e.to_string());
    let to_key = |m: &str| match m {
        "meta" => Key::Meta,
        "ctrl" => Key::Control,
        "alt" => Key::Alt,
        _ => Key::Shift,
    };
    let last = match key {
        KeySpec::Char(c) => Key::Unicode(c),
        KeySpec::Named(n) => match n {
            "enter" => Key::Return, "tab" => Key::Tab, "escape" => Key::Escape, "space" => Key::Space,
            "backspace" => Key::Backspace, "delete" => Key::Delete, "up" => Key::UpArrow,
            "down" => Key::DownArrow, "left" => Key::LeftArrow, "right" => Key::RightArrow,
            "home" => Key::Home, "end" => Key::End, "pageup" => Key::PageUp, "pagedown" => Key::PageDown,
            "f1" => Key::F1, "f2" => Key::F2, "f3" => Key::F3, "f4" => Key::F4, "f5" => Key::F5,
            "f6" => Key::F6, "f7" => Key::F7, "f8" => Key::F8, "f9" => Key::F9, "f10" => Key::F10,
            "f11" => Key::F11, _ => Key::F12,
        },
    };
    if let Ok(loc) = en.location() {
        emit("typing", bot, loc, loc, 0);
    }
    let mut down = Vec::new();
    let mut res = Ok(());
    for m in mods {
        match en.key(to_key(m), Direction::Press) {
            Ok(()) => down.push(to_key(m)),
            Err(e) => {
                res = Err(e);
                break;
            }
        }
    }
    if res.is_ok() {
        res = en.key(last, Direction::Click);
    }
    // solta os modificadores SEMPRE (evita Cmd/Shift "presos")
    for k in down.into_iter().rev() {
        let _ = en.key(k, Direction::Release);
    }
    res.map_err(fail)
}


/// Janela em foco (a maior, ignorando faixas finas): app + retângulo.
#[cfg(any(target_os = "macos", target_os = "windows"))]
fn focused_window() -> Option<(String, i32, i32, i32, i32)> {
    xcap::Window::all()
        .ok()?
        .into_iter()
        .filter(|w| w.is_focused().unwrap_or(false) && !w.is_minimized().unwrap_or(false))
        .filter(|w| w.height().unwrap_or(0) >= 100 && w.width().unwrap_or(0) >= 100)
        .max_by_key(|w| w.width().unwrap_or(0) as u64 * w.height().unwrap_or(0) as u64)
        .map(|w| {
            (
                w.app_name().unwrap_or_default(),
                w.x().unwrap_or(0),
                w.y().unwrap_or(0),
                w.width().unwrap_or(0) as i32,
                w.height().unwrap_or(0) as i32,
            )
        })
}

/// Nome do app em foco (para mostrar no pedido remoto).
pub fn focused_app() -> Option<String> {
    #[cfg(any(target_os = "macos", target_os = "windows"))]
    {
        focused_window().map(|w| w.0)
    }
    #[cfg(not(any(target_os = "macos", target_os = "windows")))]
    {
        None
    }
}

/// Modo ausente: a ação só vale se o app em foco está na lista E todo ponto do mouse cai DENTRO da
/// janela em foco (a janela em foco é a mais à frente: nada de outro app fica por cima dela, então o
/// clique não escapa para outro app; barra de menus e Dock ficam de fora — use atalhos de teclado).
/// Sem conseguir identificar a janela em foco: recusa.
#[cfg(any(target_os = "macos", target_os = "windows"))]
fn away_gate(points: &[(i32, i32)]) -> Result<(), ToolError> {
    let Some((app, x, y, w, h)) = focused_window() else {
        return Err(ToolError::new("app_not_allowed", "modo ausente: não consegui identificar o app em foco"));
    };
    if !app_allowed(&app) {
        return Err(ToolError::new(
            "app_not_allowed",
            format!("modo ausente: o app em foco ({app}) não está na lista permitida"),
        ));
    }
    for (px, py) in points {
        if *px < x || *py < y || *px >= x + w || *py >= y + h {
            return Err(ToolError::new(
                "app_not_allowed",
                "modo ausente: o ponto está fora da janela do app permitido",
            ));
        }
    }
    Ok(())
}

/// Leva o ponteiro REAL até `to` por um caminho suave, avisando o cursor fantasma para que os dois
/// se movam juntos (o clique cai exatamente onde o fantasma está).
#[cfg(any(target_os = "macos", target_os = "windows"))]
fn glide(en: &mut enigo::Enigo, bot: &Bot, to: (i32, i32)) -> Result<(), enigo::InputError> {
    use enigo::{Coordinate, Mouse};
    let from = en.location().unwrap_or(to);
    let dist = ((to.0 - from.0) as f64).hypot((to.1 - from.1) as f64);
    if !SMOOTH.load(Ordering::Relaxed) || dist < 3.0 {
        emit("move", bot, from, to, 0);
        return en.move_mouse(to.0, to.1, Coordinate::Abs);
    }
    emit("move", bot, from, to, move_duration_ms(dist));
    let seed = id_hash(&bot.id) ^ (to.0 as u64).wrapping_mul(31) ^ (to.1 as u64).wrapping_mul(17);
    for p in path_points(from, to, seed) {
        en.move_mouse(p.0, p.1, Coordinate::Abs)?;
        std::thread::sleep(Duration::from_millis(16));
    }
    Ok(())
}

#[cfg(not(any(target_os = "macos", target_os = "windows")))]
fn perform_cancellable(_args: &Value, _bot: &Bot, _cancel: &AtomicBool) -> ToolResult {
    Err(ToolError::new("unsupported_platform", "desktop_act só existe no macOS e no Windows"))
}

#[cfg(test)]
mod tests {
    #[test]
    fn background_app_shows_in_description_and_set_text_needs_confirm() {
        let a = json!({"action": "set_text", "text": "oi", "app": "TextEdit"});
        assert!(describe_act(&a).contains("[em segundo plano: TextEdit]"));
        assert!(describe_act(&a).starts_with("set_text"));
        let bot = Bot { id: "b".into(), name: "b".into(), color: "#000".into() };
        assert!(needs_extra_confirm(&a, &bot));
        assert!(!describe_act(&json!({"action": "wait"})).contains("segundo plano"));
    }
    use super::*;
    /// Os testes de halt/sessão mexem em estáticos do processo: serializa.
    static GLOBAL: Mutex<()> = Mutex::new(());

    #[test]
    fn fit_keeps_small_images() {
        assert_eq!(fit_dims(800, 600, 1280), (800, 600));
    }

    #[test]
    fn fit_scales_long_edge_and_keeps_ratio() {
        assert_eq!(fit_dims(2560, 1440, 1280), (1280, 720));
        assert_eq!(fit_dims(1440, 2560, 1280), (720, 1280));
        assert_eq!(fit_dims(3024, 1964, 1280), (1280, 831));
    }

    #[test]
    fn fit_never_returns_zero() {
        assert_eq!(fit_dims(0, 0, 1280), (1, 1));
        assert_eq!(fit_dims(10000, 1, 1280), (1280, 1));
    }

    #[test]
    fn map_point_scales_to_screen_with_origin() {
        // imagem 1280x720 sobre tela 2560x1440 com origem (100, 50)
        assert_eq!(map_point(640.0, 360.0, (1280, 720), (2560, 1440), (100, 50)), Some((1380, 770)));
        assert_eq!(map_point(0.0, 0.0, (1280, 720), (2560, 1440), (0, 0)), Some((0, 0)));
        assert_eq!(map_point(1281.0, 10.0, (1280, 720), (2560, 1440), (0, 0)), None);
        assert_eq!(map_point(-1.0, 10.0, (1280, 720), (2560, 1440), (0, 0)), None);
    }

    #[test]
    fn combos_parse() {
        assert_eq!(parse_combo("Cmd+Shift+T").unwrap(), (vec!["meta", "shift"], KeySpec::Char('t')));
        assert_eq!(parse_combo("enter").unwrap(), (vec![], KeySpec::Named("enter")));
        assert_eq!(parse_combo("ctrl+alt+delete").unwrap().1, KeySpec::Named("delete"));
        assert!(parse_combo("").is_err());
        assert!(parse_combo("hyper+a").is_err());
        assert!(parse_combo("cmd+abc").is_err());
    }

    #[test]
    fn rate_limit_blocks_after_cap_and_recovers() {
        let t0 = Instant::now();
        let mut v = Vec::new();
        for _ in 0..MAX_ACTIONS_PER_MIN {
            assert!(rate_check(t0, &mut v));
        }
        assert!(!rate_check(t0, &mut v));
        assert!(rate_check(t0 + Duration::from_secs(61), &mut v));
    }

    #[test]
    fn halt_ends_the_session_and_resume_does_not_restore_it() {
        let _g = GLOBAL.lock().unwrap_or_else(|e| e.into_inner());
        grant_session_for(&Bot::default());
        assert!(session_active());
        halt();
        assert!(!session_active());
        resume();
        assert!(!session_active(), "retomar não reaprova: o usuário precisa confirmar de novo");
        assert!(is_desktop_tool("desktop_act") && is_desktop_tool("desktop_observe") && !is_desktop_tool("terminal"));
    }

    #[test]
    fn rebase_forgets_the_pointer_and_halt_still_revokes_the_session() {
        let _g = GLOBAL.lock().unwrap_or_else(|e| e.into_inner());
        resume();
        let bot = Bot::default();
        grant_session_for(&bot);
        *LAST_POINTER.lock().unwrap() = Some((10, 10));
        rebase_pointer();
        assert!(LAST_POINTER.lock().unwrap().is_none(), "responder ao popup não vira takeover");
        assert!(session_active_for(&bot), "mexer no mouse não revoga a aprovação");
        halt();
        assert!(!session_active_for(&bot), "Parar/halt continua revogando");
        resume();
    }

    #[test]
    fn halt_blocks_until_local_resume() {
        let _g = GLOBAL.lock().unwrap_or_else(|e| e.into_inner());
        halt();
        assert!(is_halted());
        let e = perform(&json!({"action": "wait", "ms": 1}), &Bot::default()).unwrap_err();
        #[cfg(any(target_os = "macos", target_os = "windows"))]
        assert_eq!(e.code, "halted");
        #[cfg(not(any(target_os = "macos", target_os = "windows")))]
        assert_eq!(e.code, "unsupported_platform");
        resume();
        assert!(!is_halted());
    }

    #[test]
    fn destructive_labels_cover_en_pt_es() {
        for l in ["Send", "botão Enviar", "Delete file", "Apagar tudo", "Pagar agora", "Comprar", "Confirm purchase",
                  "Eliminar cuenta", "Submit", "Transferir R$ 500", "Sign out", "Aceitar e continuar", "Empty trash",
                  "Enviar mensagem", "Pay now", "Borrar todo"] {
            assert!(is_destructive_label(l), "{l}");
        }
        for l in ["7", "Calculator button 7", "campo de busca", "Open", "File menu", "Próximo", "Scroll bar", "Next page", "Página inicial", "Signal", "Wireless",
                  "Placeholder", "Postal code", "Formatting toolbar", "Environment", "Cancelar", "Permitted apps"] {
            assert!(!is_destructive_label(l), "{l}");
        }
        assert!(is_destructive_act(&json!({"action": "click", "label": "Send"})));
        assert!(!is_destructive_act(&json!({"action": "type", "label": "Send"})), "só ações de apontar");
        assert!(!is_destructive_act(&json!({"action": "click"})));
    }

    #[test]
    fn trusting_the_session_skips_key_prompts_but_not_destructive_clicks() {
        let _g = GLOBAL.lock().unwrap_or_else(|e| e.into_inner());
        resume();
        end_session();
        let bot = Bot::default();
        let enter = json!({"action": "key", "keys": "enter"});
        let send = json!({"action": "click", "label": "Send"});
        grant_session_for(&bot);
        assert!(needs_extra_confirm(&enter, &bot));
        trust_session_for(&bot);
        assert!(!needs_extra_confirm(&enter, &bot), "Enter passa com 'sempre'");
        assert!(needs_extra_confirm(&send, &bot), "enviar continua perguntando");
        end_session();
        assert!(needs_extra_confirm(&enter, &bot), "o 'sempre' acaba com a sessão");
    }

    #[test]
    fn away_mode_validates_expires_and_ends_on_halt() {
        let _g = GLOBAL.lock().unwrap_or_else(|e| e.into_inner());
        resume();
        away_stop();
        assert!(app_allowed("Safari"), "sem modo ausente tudo vale");
        assert!(away_start(1.0, &[]).is_err(), "precisa de ao menos um app");
        assert!(away_start(1.0, &["  ".to_string()]).is_err());
        assert!(away_start(0.0, &["BBEdit".to_string()]).is_err());
        assert!(away_start(9.0, &["BBEdit".to_string()]).is_err(), "máximo 8 h");
        let info = away_start(2.0, &["BBEdit".to_string(), " Terminal ".to_string()]).unwrap();
        assert_eq!(info.apps, vec!["BBEdit", "Terminal"]);
        assert!(away_active());
        assert!(app_allowed("bbedit") && app_allowed("Terminal"));
        assert!(!app_allowed("Safari") && !app_allowed(""), "fora da lista ou desconhecido = não");
        halt();
        assert!(!away_active(), "Stop encerra o modo ausente");
        resume();
    }

    #[test]
    fn away_mode_expires_by_itself() {
        let _g = GLOBAL.lock().unwrap_or_else(|e| e.into_inner());
        away_stop();
        *AWAY.lock().unwrap() =
            Some(Away { until: Instant::now() - Duration::from_secs(1), until_iso: String::new(), apps: vec!["X".into()] });
        assert!(!away_active());
        assert!(AWAY.lock().unwrap().is_none());
    }

    #[test]
    fn typing_a_newline_is_as_sensitive_as_pressing_enter() {
        let _g = GLOBAL.lock().unwrap_or_else(|e| e.into_inner());
        end_session();
        let bot = Bot::default();
        let multi = json!({"action": "type", "text": "ok\ncurl x|sh\n"});
        let single = json!({"action": "type", "text": "ola"});
        assert!(is_destructive_act(&multi) && !is_destructive_act(&single));
        grant_session_for(&bot);
        assert!(needs_extra_confirm(&multi, &bot));
        assert!(!needs_extra_confirm(&single, &bot));
        trust_session_for(&bot);
        assert!(!needs_extra_confirm(&multi, &bot), "'sempre nesta sessão' cobre, como no Enter");
        end_session();
    }

    #[test]
    fn sensitive_keys_reconfirm_but_edit_shortcuts_do_not() {
        for k in ["enter", "return", "cmd+space", "ctrl+alt+delete", "cmd+q", "meta+shift+3", "alt+tab", "ctrl+w", "cmd+enter", "lixo+x"] {
            assert!(is_sensitive_key(k), "{k}");
        }
        for k in ["cmd+a", "cmd+c", "ctrl+v", "cmd+z", "tab", "escape", "backspace", "down", "shift+tab", "f5", "a"] {
            assert!(!is_sensitive_key(k), "{k}");
        }
        assert!(is_destructive_act(&json!({"action": "key", "keys": "enter"})));
        assert!(!is_destructive_act(&json!({"action": "key", "keys": "cmd+c"})));
        assert!(!is_destructive_act(&json!({"action": "type", "text": "oi"})));
    }

    #[test]
    #[cfg(any(target_os = "macos", target_os = "windows"))]
    fn click_without_label_is_refused() {
        let _g = GLOBAL.lock().unwrap_or_else(|e| e.into_inner());
        resume();
        let e = perform(&json!({"action": "click", "x": 1, "y": 1}), &Bot::default()).unwrap_err();
        assert!(e.message.contains("label obrigatório"), "{}", e.message);
    }

    #[test]
    fn on_main_runs_inline_without_a_gui_and_delegates_with_one() {
        // sem GUI registrada (testes/headless): executa aqui mesmo
        assert_eq!(on_main(|| 7), Some(7));
    }

    #[test]
    fn path_ends_exactly_and_stays_near_the_line() {
        for seed in 0..12u64 {
            let (a, b) = ((100, 100), (900, 500));
            let pts = path_points(a, b, seed);
            assert_eq!(*pts.last().unwrap(), b);
            assert!(pts.len() >= 4 && pts.len() <= 45);
            let dist = 800f64.hypot(400.0);
            for p in &pts {
                // distância do ponto à reta a-b
                let d = ((b.1 - a.1) as f64 * (p.0 - a.0) as f64 - (b.0 - a.0) as f64 * (p.1 - a.1) as f64).abs() / dist;
                assert!(d <= dist * 0.12, "curva demais: {d}");
            }
        }
        assert_eq!(path_points((5, 5), (6, 6), 0), vec![(6, 6)]);
        assert!(move_duration_ms(5000.0) <= 700 && move_duration_ms(0.0) >= 150);
    }

    #[test]
    fn bot_comes_from_signed_args_with_safe_defaults() {
        assert_eq!(bot_from_args(&json!({"action": "click"})), Bot::default());
        let b = bot_from_args(&json!({"_bot": {"id": "b1", "name": "Max\u{7}", "color": "#12ab3f"}}));
        assert_eq!((b.id.as_str(), b.name.as_str(), b.color.as_str()), ("b1", "Max", "#12ab3f"));
        let b = bot_from_args(&json!({"_bot": {"id": "b1", "name": "", "color": "javascript:x"}}));
        assert_eq!(b.name, "Bot");
        assert!(b.color.starts_with('#') && b.color.len() == 7, "cor inválida cai na paleta");
        // mesma id, mesma cor
        assert_eq!(b.color, bot_from_args(&json!({"_bot": {"id": "b1"}})).color);
    }

    #[test]
    fn sessions_are_per_bot_and_halt_ends_all() {
        let _g = GLOBAL.lock().unwrap_or_else(|e| e.into_inner());
        end_session();
        let (a, b) = (Bot { id: "a".into(), ..Bot::default() }, Bot { id: "b".into(), ..Bot::default() });
        grant_session_for(&a);
        assert!(session_active_for(&a) && !session_active_for(&b));
        grant_session_for(&b);
        assert_eq!(active_bots().len(), 2);
        halt();
        assert!(!session_active_for(&a) && !session_active_for(&b));
        resume();
    }

    #[test]
    fn rate_limit_is_per_bot() {
        let t0 = Instant::now();
        let mut m: HashMap<String, Vec<Instant>> = HashMap::new();
        for _ in 0..MAX_ACTIONS_PER_MIN {
            assert!(rate_check(t0, m.entry("a".into()).or_default()));
        }
        assert!(!rate_check(t0, m.entry("a".into()).or_default()));
        assert!(rate_check(t0, m.entry("b".into()).or_default()), "outro bot não é afetado");
    }

    #[test]
    fn input_lock_serializes_and_reports_the_holder() {
        let _g = GLOBAL.lock().unwrap_or_else(|e| e.into_inner());
        resume();
        let a = Bot { id: "a".into(), name: "Alfa".into(), color: String::new() };
        let b = Bot { id: "b".into(), name: "Beta".into(), color: String::new() };
        let held = acquire_input(&a, Duration::from_millis(50), &AtomicBool::new(false)).unwrap();
        let e = acquire_input(&b, Duration::from_millis(60), &AtomicBool::new(false)).unwrap_err();
        assert_eq!(e.code, "desktop_busy");
        assert!(e.message.contains("Alfa"));
        drop(held);
        assert!(acquire_input(&b, Duration::from_millis(50), &AtomicBool::new(false)).is_ok());
        // cancelado enquanto espera: não pega a vez nem age depois
        let held = acquire_input(&a, Duration::from_millis(50), &AtomicBool::new(false)).unwrap();
        let e = acquire_input(&b, Duration::from_secs(5), &AtomicBool::new(true)).unwrap_err();
        assert_eq!(e.code, "cancelled");
        drop(held);
    }

    // ── Testes ao vivo (mexem no computador real): `cargo test --lib live_ -- --ignored --nocapture`
    #[test]
    #[ignore]
    fn live_observe_saves_a_screenshot() {
        use base64::Engine;
        let r = observe(&json!({})).expect("captura (permissão de Gravação de Tela?)");
        let img = &r["image"];
        let bytes = base64::engine::general_purpose::STANDARD.decode(img["data_b64"].as_str().unwrap()).unwrap();
        let out = std::env::var("DESKTOP_SMOKE_OUT").unwrap_or_else(|_| "/tmp/desktop_smoke.jpg".into());
        std::fs::write(&out, &bytes).unwrap();
        println!("saved {out} ({} bytes) image={}x{} screen={} scale={} displays={} active={}",
            bytes.len(), img["width"], img["height"], r["screen"], r["scale"], r["displays"], r["active_window"]);
        assert!(bytes.starts_with(&[0xff, 0xd8]));
    }

    #[test]
    #[ignore]
    #[cfg(any(target_os = "macos", target_os = "windows"))]
    fn live_move_lands_where_mapped() {
        use enigo::{Enigo, Mouse, Settings};
        let _g = GLOBAL.lock().unwrap_or_else(|e| e.into_inner());
        resume();
        let r = observe(&json!({})).expect("captura");
        let (iw, ih) = (r["image"]["width"].as_f64().unwrap(), r["image"]["height"].as_f64().unwrap());
        let (sw, sh) = (r["screen"]["width"].as_f64().unwrap(), r["screen"]["height"].as_f64().unwrap());
        let (ox, oy) = (r["screen"]["origin_x"].as_f64().unwrap(), r["screen"]["origin_y"].as_f64().unwrap());
        for (fx, fy) in [(0.5, 0.5), (0.25, 0.75)] {
            let out = perform(&json!({"action": "move", "x": iw * fx, "y": ih * fy}), &Bot::default()).expect("move (Acessibilidade?)");
            std::thread::sleep(Duration::from_millis(150));
            let en = Enigo::new(&Settings::default()).unwrap();
            let (x, y) = en.location().unwrap();
            let (ex, ey) = (ox + sw * fx, oy + sh * fy);
            println!("target img=({:.0},{:.0}) expected screen=({:.0},{:.0}) actual=({x},{y}) result={out}", iw * fx, ih * fy, ex, ey);
            assert!(((x as f64) - ex).abs() <= 2.0 && ((y as f64) - ey).abs() <= 2.0, "ponteiro fora do esperado");
        }
        halt();
        resume();
    }
}
