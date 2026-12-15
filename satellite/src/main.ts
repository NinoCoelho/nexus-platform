import "@fontsource-variable/newsreader";
import "@fontsource-variable/newsreader/wght-italic.css";
import "@fontsource-variable/ibm-plex-sans";
import "@fontsource/ibm-plex-mono/400.css";
import "./styles.css";
import { call, on, mockMode, type Activity, type AppInfo, type Confirm, type Settings, type Status } from "./api";

type View = "status" | "confirm" | "activity" | "settings";

const state = {
  view: "status" as View,
  status: null as Status | null,
  confirms: [] as Confirm[],
  activity: [] as Activity[],
  settings: null as Settings | null,
  info: null as AppInfo | null,
  link: null as string | null,
  form: { server: "", code: "", error: "", busy: false },
  confirmUnpair: false,
};

const esc = (s: unknown) =>
  String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]!);
const app = document.getElementById("app")!;
const q = new URLSearchParams(location.search);
if (q.get("theme")) document.documentElement.dataset.theme = q.get("theme")!;

// ---- textos -----------------------------------------------------------------------------------
const STATE_TEXT: Record<Status["state"], { title: string; lede: string; dot: string }> = {
  unpaired: { title: "Este computador ainda não está conectado.", lede: "", dot: "" },
  connecting: { title: "Conectando ao servidor…", lede: "Só um instante.", dot: "pause" },
  connected: { title: "Tudo certo por aqui.", lede: "O Nexus pode usar este computador dentro das pastas que você liberou. Nada entra por fora: é o satélite que liga para o servidor.", dot: "on" },
  disconnected: { title: "Sem conexão com o servidor.", lede: "Vou tentar de novo sozinho, com intervalos crescentes. Pedidos que chegarem enquanto isso ficam na fila do servidor.", dot: "warn" },
  paused: { title: "Em pausa.", lede: "Você está desconectado de propósito: o Nexus não alcança este computador até você retomar.", dot: "pause" },
  update_required: { title: "É preciso atualizar o app.", lede: "O servidor exige uma versão mais nova do satélite. Por segurança, nada é executado até a atualização.", dot: "warn" },
};
const TOOL_LABEL: Record<string, string> = {
  terminal: "Terminal", terminal_job: "Processo em segundo plano", filesystem: "Arquivos", browser: "Navegador",
  agent_delegate: "Agente de código", site_credentials: "Login em site", site_credential_fill: "Login em site",
};
const OUTCOME: Record<string, string> = { ok: "concluído", erro: "falhou", negado: "negado", cancelado: "cancelado", tempo_esgotado: "tempo esgotado" };
const toolLabel = (t: string) => TOOL_LABEL[t] ?? t;
const hhmm = (iso: string) => new Date(iso).toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" });
const hostOf = (u: string | null) => { try { return new URL(u ?? "").host; } catch { return u ?? "—"; } };
const dur = (ms: number) => (ms < 1000 ? `${ms} ms` : ms < 60000 ? `${(ms / 1000).toFixed(1)} s` : `${Math.round(ms / 60000)} min`);

// ---- telas -------------------------------------------------------------------------------------
function pairView(): string {
  const f = state.form;
  if (state.link) {
    return `<main><h1>Parear com ${esc(hostOf(state.link))}?</h1>
      <p class="lede">Um link pediu para conectar este computador a esse servidor. Quem parear poderá pedir para executar comandos aqui, sempre dentro das pastas que você liberar.</p>
      <div class="notice attn"><b>Só continue se foi você</b> quem clicou em “Conectar meu computador” no site do Nexus.</div>
      <div class="actions"><button class="btn primary" data-act="link-ok" ${f.busy ? "disabled" : ""}>Parear este computador</button>
      <button class="btn" data-act="link-no">Cancelar</button></div>
      ${f.error ? `<div class="error">${esc(f.error)}</div>` : ""}</main>`;
  }
  return `<main><h1>Conecte este computador<br>ao Nexus.</h1>
    <p class="lede">O satélite deixa o Nexus trabalhar nos seus arquivos e no seu terminal, com a sua licença: cada pasta é liberada por você e comandos que mudam algo pedem confirmação.</p>
    <ol class="steps"><li>No site do Nexus, abra <b>Conectar meu computador</b>.</li>
      <li>Clique em <b>Abrir no satélite</b> — ou copie o código que aparece lá.</li></ol>
    <form id="pair-form" autocomplete="off">
      <label class="field"><span>Endereço do servidor</span><input name="server" type="text" inputmode="url" placeholder="nexus.suaempresa.com.br" value="${esc(f.server)}" spellcheck="false" /></label>
      <label class="field"><span>Código de pareamento</span><input name="code" class="mono" type="password" placeholder="cole o código aqui" value="${esc(f.code)}" spellcheck="false" /></label>
      ${f.error ? `<div class="error" role="alert">${esc(f.error)}</div>` : ""}
      <div class="actions"><button class="btn primary" type="submit" ${f.busy ? "disabled" : ""}>${f.busy ? "Conectando…" : "Conectar"}</button></div>
    </form></main>`;
}

function statusView(s: Status): string {
  const t = STATE_TEXT[s.state];
  const n = s.awaiting_confirmation;
  const lat = s.latency_ms == null ? "—" : `${s.latency_ms} ms`;
  return `<main>
    ${n > 0 ? `<div class="notice attn"><b>${n === 1 ? "1 pedido aguarda" : `${n} pedidos aguardam`} a sua decisão.</b> <button class="link" data-view="confirm">Ver agora</button></div>` : ""}
    ${s.state === "update_required" && s.last_error ? `<div class="notice">${esc(s.last_error)}</div>` : ""}
    <h1>${esc(t.title)}</h1><p class="lede">${esc(t.lede)}</p>
    ${s.state === "disconnected" && s.last_error ? `<p class="small muted selectable">${esc(s.last_error)}</p>` : ""}
    <h2>Conexão</h2>
    <dl>
      <div class="row"><dt>Servidor</dt><dd class="selectable">${esc(hostOf(s.server))}</dd></div>
      <div class="row"><dt>Este computador</dt><dd>${esc(s.device_name || "—")} <span class="mono muted selectable">${esc(s.device_id ?? "")}</span></dd></div>
      <div class="row"><dt>Latência</dt><dd>${esc(lat)}</dd></div>
      <div class="row"><dt>Versão</dt><dd>${esc(s.app_version)} <span class="muted">· protocolo ${s.protocol_version}${s.min_app_version ? ` · mínima ${esc(s.min_app_version)}` : ""}</span></dd></div>
      <div class="row"><dt>Ferramentas</dt><dd>${s.catalog.length ? s.catalog.map((c) => esc(toolLabel(c))).join(", ") : '<span class="muted">aguardando o servidor</span>'}</dd></div>
    </dl>
    <div class="actions">
      <button class="btn" data-act="pause">${s.state === "paused" ? "Retomar" : "Pausar"}</button>
      ${state.confirmUnpair
        ? `<span class="muted small">Desparear apaga o token deste computador.</span> <button class="btn danger" data-act="unpair-yes">Desparear</button> <button class="link" data-act="unpair-no">Cancelar</button>`
        : `<button class="link danger" data-act="unpair">Desparear este computador…</button>`}
    </div></main>`;
}

function confirmView(): string {
  if (!state.confirms.length)
    return `<main><h1>Nada aguardando.</h1><div class="empty" style="padding-top:8px"><p>Quando o Nexus pedir algo que muda este computador, o pedido aparece aqui — e também como notificação.</p></div></main>`;
  const n = state.confirms.length;
  return `<main><h1>${n === 1 ? "Um pedido espera" : `${n} pedidos esperam`} por você.</h1>
    <p class="lede">Confira o comando exatamente como será executado.</p><div style="margin-top:22px">
    ${state.confirms.map((c) => `<section class="ask" data-id="${esc(c.id)}">
      <div class="tool">${esc(toolLabel(c.tool))}</div>
      <pre class="cmd selectable">${esc(c.command)}</pre>
      <div class="meta"><span>Destino</span><span>${esc(c.destination)}</span><span>Pasta</span><span class="mono selectable">${esc(c.cwd ?? "—")}</span></div>
      ${c.queued_offline ? `<div class="why">Chegou enquanto este computador estava desligado ou ocupado — por regra, sempre pergunta.</div>` : ""}
      <div class="actions"><button class="btn primary" data-dec="approve">Aprovar</button><button class="btn" data-dec="deny">Negar</button>
        <button class="link" data-dec="always" ${c.can_trust ? "" : "disabled"} title="${c.can_trust ? "Não perguntar de novo para comandos nesta pasta" : "Indisponível para pedidos enfileirados"}">Sempre nesta pasta</button></div>
    </section>`).join("")}</div></main>`;
}

function activityView(): string {
  if (!state.activity.length)
    return `<main><h1>Atividade recente</h1><div class="empty"><p>Ainda nada por aqui. O que o Nexus fizer neste computador fica registrado nesta lista.</p></div></main>`;
  return `<main><h1>Atividade recente</h1><p class="lede">Os últimos pedidos executados (ou recusados) neste computador. Segredos nunca aparecem.</p><div style="margin-top:22px">
    ${state.activity.map((a) => `<div class="act"><span class="t">${esc(hhmm(a.ts))}</span>
      <span class="s selectable" title="${esc(a.summary)}"><small>${esc(toolLabel(a.tool))}</small>${esc(a.summary)}</span>
      <span class="tag ${esc(a.outcome)}">${esc(OUTCOME[a.outcome] ?? a.outcome)} · ${esc(dur(a.duration_ms))}</span></div>`).join("")}</div></main>`;
}

function settingsView(st: Settings): string {
  const dirs = (list: string[], act: string, empty: string) =>
    list.length ? `<ul class="list">${list.map((d) => `<li><span class="mono selectable" title="${esc(d)}">${esc(d)}</span><button class="link danger" data-act="${act}" data-path="${esc(d)}">Remover</button></li>`).join("")}</ul>` : `<p class="hint">${empty}</p>`;
  const tog = (id: string, on: boolean, label: string, hint: string) => `<div class="row"><div class="v"><div>${label}</div><p class="hint">${hint}</p></div><button class="toggle end" role="switch" aria-checked="${on}" aria-label="${label}" data-toggle="${id}"></button></div>`;
  return `<main><h1>Configurações</h1>
    <h2>Pastas liberadas</h2>
    <p class="hint" style="margin-bottom:8px">O Nexus só lê, escreve e roda comandos a partir destas pastas (e subpastas). Sem nenhuma pasta, nada é executado.</p>
    ${dirs(st.allowed_dirs, "rm-dir", "Nenhuma pasta liberada ainda.")}
    <div class="actions" style="margin-top:14px"><button class="btn" data-act="add-dir">Adicionar pasta…</button></div>
    <h2>Segurança</h2>
    ${tog("confirm_live", st.confirm_live_mutable, "Confirmar comandos que alteram este computador", "Ligado, cada comando mutável pede a sua aprovação aqui. Pedidos que ficaram na fila com o computador desligado sempre pedem, independentemente desta opção.")}
    ${st.trusted_dirs.length ? `<p class="hint" style="margin-top:14px">Pastas em “Sempre nesta pasta”:</p>${dirs(st.trusted_dirs, "rm-trusted", "")}` : ""}
    <h2>Este computador</h2>
    <label class="field" style="margin-top:6px"><span>Nome</span><input name="device_name" type="text" value="${esc(st.device_name)}" maxlength="60" /></label>
    ${tog("autostart", st.autostart, "Iniciar com o sistema", "Abre na barra de status ao entrar no Mac, sem mostrar a janela.")}
    <div class="row"><div class="k">Idioma</div><div class="v">Português (Brasil)</div></div>
    <div class="row"><div class="k">Logs</div><div class="v"><button class="link" data-act="logs">Abrir pasta de logs</button></div></div>
    <div class="row"><div class="k">Versão</div><div class="v muted">${esc(state.info?.version ?? "")} <span class="mono selectable">${esc(state.info?.data_dir ?? "")}</span></div></div>
  </main>`;
}

// ---- render -------------------------------------------------------------------------------------
function render(): void {
  const s = state.status;
  if (!s || !state.settings) return;
  const focus = document.activeElement as HTMLInputElement | null;
  const focusName = focus?.name;
  const caret = focus?.selectionStart ?? null;
  const unpaired = s.state === "unpaired";
  const n = s.awaiting_confirmation;
  const dot = STATE_TEXT[s.state].dot;
  const nav = unpaired ? "" : `<nav>${(["status", "confirm", "activity", "settings"] as View[])
    .map((v) => `<button data-view="${v}" ${state.view === v ? 'aria-current="page"' : ""}>${{ status: "Estado", confirm: "Confirmações", activity: "Atividade", settings: "Configurações" }[v]}${v === "confirm" && n > 0 ? `<span class="badge">${n}</span>` : ""}</button>`).join("")}</nav>`;
  let body = "";
  if (unpaired) body = pairView();
  else if (state.view === "confirm") body = confirmView();
  else if (state.view === "activity") body = activityView();
  else if (state.view === "settings") body = settingsView(state.settings);
  else body = statusView(s);
  // evita reanimar a entrada a cada evento: só anima quando a tela muda
  const key = `${unpaired}-${state.view}-${state.link ? 1 : 0}`;
  const same = (app.dataset.key === key);
  app.dataset.key = key;
  app.innerHTML = `<div class="page"><header class="masthead"><span class="wordmark"><span class="dot ${dot}"></span>Nexus satélite</span>${nav}</header>${body}</div>`;
  if (same) app.querySelector("main")?.setAttribute("style", "animation:none");
  if (focusName) {
    const el = app.querySelector<HTMLInputElement>(`input[name="${focusName}"]`);
    if (el) { el.focus(); if (caret != null) el.setSelectionRange(caret, caret); }
  }
}

// ---- ações ---------------------------------------------------------------------------------------
async function refresh(): Promise<void> {
  [state.status, state.confirms, state.activity, state.settings, state.link] = await Promise.all([
    call<Status>("get_status"), call<Confirm[]>("get_confirms"), call<Activity[]>("get_activity"),
    call<Settings>("get_settings"), call<string | null>("pending_link"),
  ]);
  render();
}

async function act(name: string, el: HTMLElement): Promise<void> {
  const st = state.settings!;
  switch (name) {
    case "pause": await call("set_paused", { paused: state.status!.state !== "paused" }); break;
    case "unpair": state.confirmUnpair = true; render(); return;
    case "unpair-no": state.confirmUnpair = false; render(); return;
    case "unpair-yes": state.confirmUnpair = false; await call("unpair"); state.view = "status"; break;
    case "add-dir": try { await call("add_allowed_dir"); } catch (e) { alert(String(e)); } break;
    case "rm-dir": await call("remove_allowed_dir", { path: el.dataset.path }); break;
    case "rm-trusted": await call("remove_trusted_dir", { path: el.dataset.path }); break;
    case "logs": await call("open_logs_dir"); return;
    case "link-no": await call("dismiss_link"); state.link = null; break;
    case "link-ok":
      state.form.busy = true; state.form.error = ""; render();
      try { await call("confirm_link"); state.link = null; } catch (e) { state.form.error = String(e); }
      state.form.busy = false; break;
  }
  void st;
  await refresh();
}

app.addEventListener("click", (ev) => {
  const t = (ev.target as HTMLElement).closest<HTMLElement>("[data-view],[data-act],[data-dec],[data-toggle]");
  if (!t) return;
  if (t.dataset.view) { state.view = t.dataset.view as View; render(); return; }
  if (t.dataset.act) { void act(t.dataset.act, t); return; }
  if (t.dataset.dec) {
    const id = t.closest<HTMLElement>("[data-id]")?.dataset.id;
    if (id) void call("resolve_confirm", { id, decision: t.dataset.dec }).then(refresh);
    return;
  }
  if (t.dataset.toggle) {
    const on = t.getAttribute("aria-checked") !== "true";
    t.setAttribute("aria-checked", String(on));
    const p = t.dataset.toggle === "autostart"
      ? call("set_autostart", { enabled: on }).catch((e) => { alert(String(e)); })
      : call("set_confirm_live", { enabled: on });
    void p.then(refresh);
  }
});

app.addEventListener("input", (ev) => {
  const i = ev.target as HTMLInputElement;
  if (i.name === "server") state.form.server = i.value;
  if (i.name === "code") state.form.code = i.value;
});
app.addEventListener("change", (ev) => {
  const i = ev.target as HTMLInputElement;
  if (i.name === "device_name") void call("set_device_name", { name: i.value }).then(refresh);
});
app.addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const f = state.form;
  f.error = ""; f.busy = true; render();
  try { await call("pair_with_code", { server: f.server, code: f.code }); f.code = ""; state.view = "status"; }
  catch (e) { f.error = String(e); }
  f.busy = false;
  await refresh();
});

on<Status>("status", (s) => { state.status = s; render(); void call<Settings>("get_settings").then((x) => { state.settings = x; render(); }); });
on<Confirm[]>("confirms", (c) => { state.confirms = c; if (c.length) state.view = "confirm"; render(); });
on<Activity>("activity", (a) => { state.activity = [a, ...state.activity].slice(0, 100); if (state.view === "activity") render(); });
on<{ server: string }>("pair_link", (p) => { state.link = p.server; render(); });

void (async () => {
  state.info = await call<AppInfo>("app_info");
  await refresh();
  const v = q.get("view") as View | null;
  if (v) state.view = v;
  else if (state.confirms.length || mockMode === "pending") state.view = "confirm";
  render();
})();
