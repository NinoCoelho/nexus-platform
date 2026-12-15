// i18n do satélite: dicionários pt/en/es sem dependências. Mesmas regras do web (web/src/i18n):
// conta › dispositivo (idiomas do webview/SO) › inglês. pt é a fonte; en e es seguem o glossário
// (web/src/i18n/glossary.md): tom neutro e direto; EN americano; ES latino-americano, tuteo.
// Não se traduz: nome do produto, nomes de dispositivo, caminhos, comandos, saída de ferramentas, logs, URLs.

export const LANGS = ["pt", "en", "es"] as const;
export type Lang = (typeof LANGS)[number];
export const FALLBACK_LANG: Lang = "en";
export const LOCALES: Record<Lang, string> = { pt: "pt-BR", en: "en-US", es: "es" };
export const LANG_LABELS: Record<Lang, string> = { pt: "Português", en: "English", es: "Español" };

/** "pt-BR" → "pt"; "es-MX" → "es"; desconhecido → null. */
export function matchLang(tag: string | null | undefined): Lang | null {
  if (!tag) return null;
  const primary = tag.trim().toLowerCase().split(/[-_]/)[0];
  return (LANGS as readonly string[]).includes(primary) ? (primary as Lang) : null;
}

/** Primeiro idioma suportado da lista de preferências do dispositivo; senão inglês. */
export function detectDeviceLang(languages: readonly string[]): Lang {
  for (const tag of languages) {
    const m = matchLang(tag);
    if (m) return m;
  }
  return FALLBACK_LANG;
}

export type ResolveInput = {
  /** Idioma da conta (`pt`|`en`|`es`); null/ausente = seguir o dispositivo. */
  account?: string | null;
  /** navigator.languages (ou equivalente). */
  device: readonly string[];
};

/** conta › dispositivo › inglês. */
export function resolveLang(i: ResolveInput): Lang {
  return matchLang(i.account) ?? detectDeviceLang(i.device);
}

// ---- dicionários -------------------------------------------------------------------------------
// Marcação: **negrito** e \n (quebra) só valem em `rich()`. Plural: chave_one / chave_other com {n}.
const pt = {
  "brand": "Nexus satélite",
  "boot.loading": "Carregando…",
  "nav.status": "Estado",
  "nav.confirm": "Confirmações",
  "nav.activity": "Atividade",
  "nav.settings": "Configurações",

  "state.unpaired.title": "Este computador ainda não está conectado.",
  "state.connecting.title": "Conectando ao servidor…",
  "state.connecting.lede": "Só um instante.",
  "state.connected.title": "Tudo certo por aqui.",
  "state.connected.lede": "O Nexus pode usar este computador dentro das pastas que você liberou. Nada entra por fora: é o satélite que liga para o servidor.",
  "state.disconnected.title": "Sem conexão com o servidor.",
  "state.disconnected.lede": "Vou tentar de novo sozinho, com intervalos crescentes. Pedidos que chegarem enquanto isso ficam na fila do servidor.",
  "state.paused.title": "Em pausa.",
  "state.paused.lede": "Você está desconectado de propósito: o Nexus não alcança este computador até você retomar.",
  "state.update_required.title": "É preciso atualizar o app.",
  "state.update_required.lede": "O servidor exige uma versão mais nova do satélite. Por segurança, nada é executado até a atualização.",

  "tool.terminal": "Terminal",
  "tool.terminal_job": "Processo em segundo plano",
  "tool.filesystem": "Arquivos",
  "tool.browser": "Navegador",
  "tool.agent_delegate": "Agente de código",
  "tool.site_credentials": "Login em site",
  "tool.site_credential_fill": "Login em site",
  "outcome.ok": "concluído",
  "outcome.erro": "falhou",
  "outcome.negado": "negado",
  "outcome.cancelado": "cancelado",
  "outcome.tempo_esgotado": "tempo esgotado",

  "pair.link.title": "Parear com {host}?",
  "pair.link.lede": "Um link pediu para conectar este computador a esse servidor. Quem parear poderá pedir para executar comandos aqui, sempre dentro das pastas que você liberar.",
  "pair.link.warn": "**Só continue se foi você** quem clicou em “Conectar meu computador” no site do Nexus.",
  "pair.link.ok": "Parear este computador",
  "pair.link.no": "Cancelar",
  "pair.title": "Conecte este computador\nao Nexus.",
  "pair.lede": "O satélite deixa o Nexus trabalhar nos seus arquivos e no seu terminal, com a sua licença: cada pasta é liberada por você e comandos que mudam algo pedem confirmação.",
  "pair.step1": "No site do Nexus, abra **Conectar meu computador**.",
  "pair.step2": "Clique em **Abrir Nexus Satellite** — ou copie o código que aparece lá.",
  "pair.server": "Endereço do servidor",
  "pair.serverPlaceholder": "nexus.suaempresa.com.br",
  "pair.code": "Código de pareamento",
  "pair.codePlaceholder": "cole o código aqui",
  "pair.submit": "Conectar",
  "pair.busy": "Conectando…",

  "status.pending_one": "**1 pedido aguarda** a sua decisão.",
  "status.pending_other": "**{n} pedidos aguardam** a sua decisão.",
  "status.pendingView": "Ver agora",
  "status.connection": "Conexão",
  "status.server": "Servidor",
  "status.device": "Este computador",
  "status.latency": "Latência",
  "status.version": "Versão",
  "status.protocol": "protocolo {v}",
  "status.minVersion": "mínima {v}",
  "status.tools": "Ferramentas",
  "status.toolsWaiting": "aguardando o servidor",
  "status.pause": "Pausar",
  "status.resume": "Retomar",
  "status.unpairHint": "Desparear apaga o token deste computador.",
  "status.unpairYes": "Desparear",
  "status.unpairNo": "Cancelar",
  "status.unpair": "Desparear este computador…",

  "confirm.none": "Nada aguardando.",
  "confirm.noneBody": "Quando o Nexus pedir algo que muda este computador, o pedido aparece aqui — e também como notificação.",
  "confirm.title_one": "Um pedido espera por você.",
  "confirm.title_other": "{n} pedidos esperam por você.",
  "confirm.lede": "Confira o comando exatamente como será executado.",
  "confirm.destination": "Destino",
  "confirm.folder": "Pasta",
  "confirm.queued": "Chegou enquanto este computador estava desligado ou ocupado — por regra, sempre pergunta.",
  "confirm.approve": "Aprovar",
  "confirm.deny": "Negar",
  "confirm.always": "Sempre nesta pasta",
  "confirm.alwaysHint": "Não perguntar de novo para comandos nesta pasta",
  "confirm.alwaysOff": "Indisponível para pedidos enfileirados",

  "activity.title": "Atividade recente",
  "activity.empty": "Ainda nada por aqui. O que o Nexus fizer neste computador fica registrado nesta lista.",
  "activity.lede": "Os últimos pedidos executados (ou recusados) neste computador. Segredos nunca aparecem.",

  "settings.title": "Configurações",
  "settings.dirs": "Pastas liberadas",
  "settings.dirsHelp": "O Nexus só lê, escreve e roda comandos a partir destas pastas (e subpastas). Sem nenhuma pasta, nada é executado.",
  "settings.dirsEmpty": "Nenhuma pasta liberada ainda.",
  "settings.addDir": "Adicionar pasta…",
  "settings.remove": "Remover",
  "settings.security": "Segurança",
  "settings.confirmLive": "Confirmar comandos que alteram este computador",
  "settings.confirmLiveHint": "Ligado, cada comando mutável pede a sua aprovação aqui. Pedidos que ficaram na fila com o computador desligado sempre pedem, independentemente desta opção.",
  "settings.trusted": "Pastas em “Sempre nesta pasta”:",
  "settings.device": "Este computador",
  "settings.name": "Nome",
  "settings.autostart": "Iniciar com o sistema",
  "settings.autostartHint": "Abre na barra de status ao entrar no Mac, sem mostrar a janela.",
  "settings.language": "Idioma",
  "settings.languageValue": "{lang} (automático)",
  "settings.logs": "Logs",
  "settings.openLogs": "Abrir pasta de logs",
  "settings.versionLabel": "Versão",
} as const;

type DictKey = keyof typeof pt;
type PluralBase<K> = K extends `${infer B}_${"one" | "other"}` ? B : never;
/** Chave pública de `t()`: as do dicionário + a base das formas de plural (`x_one`/`x_other` → `x`). */
export type Key = DictKey | PluralBase<DictKey>;
type Dict = Record<DictKey, string>;

const en: Dict = {
  "brand": "Nexus Satellite",
  "boot.loading": "Loading…",
  "nav.status": "Status",
  "nav.confirm": "Confirmations",
  "nav.activity": "Activity",
  "nav.settings": "Settings",

  "state.unpaired.title": "This computer isn’t connected yet.",
  "state.connecting.title": "Connecting to the server…",
  "state.connecting.lede": "Just a moment.",
  "state.connected.title": "All good here.",
  "state.connected.lede": "Nexus can use this computer within the folders you allowed. Nothing comes in from outside: the satellite calls the server.",
  "state.disconnected.title": "No connection to the server.",
  "state.disconnected.lede": "I’ll keep trying on my own, with growing intervals. Requests that arrive in the meantime wait in the server queue.",
  "state.paused.title": "Paused.",
  "state.paused.lede": "You disconnected on purpose: Nexus can’t reach this computer until you resume.",
  "state.update_required.title": "The app needs an update.",
  "state.update_required.lede": "The server requires a newer version of the satellite. For safety, nothing runs until you update.",

  "tool.terminal": "Terminal",
  "tool.terminal_job": "Background process",
  "tool.filesystem": "Files",
  "tool.browser": "Browser",
  "tool.agent_delegate": "Coding agent",
  "tool.site_credentials": "Site sign-in",
  "tool.site_credential_fill": "Site sign-in",
  "outcome.ok": "done",
  "outcome.erro": "failed",
  "outcome.negado": "denied",
  "outcome.cancelado": "canceled",
  "outcome.tempo_esgotado": "timed out",

  "pair.link.title": "Pair with {host}?",
  "pair.link.lede": "A link asked to connect this computer to that server. Whoever pairs will be able to ask to run commands here, always within the folders you allow.",
  "pair.link.warn": "**Only continue if it was you** who clicked “Connect my computer” on the Nexus site.",
  "pair.link.ok": "Pair this computer",
  "pair.link.no": "Cancel",
  "pair.title": "Connect this computer\nto Nexus.",
  "pair.lede": "The satellite lets Nexus work on your files and in your terminal, with your permission: you allow each folder, and commands that change something ask for confirmation.",
  "pair.step1": "On the Nexus site, open **Connect my computer**.",
  "pair.step2": "Click **Open Nexus Satellite** — or copy the code shown there.",
  "pair.server": "Server address",
  "pair.serverPlaceholder": "nexus.yourcompany.com",
  "pair.code": "Pairing code",
  "pair.codePlaceholder": "paste the code here",
  "pair.submit": "Connect",
  "pair.busy": "Connecting…",

  "status.pending_one": "**1 request is waiting** for your decision.",
  "status.pending_other": "**{n} requests are waiting** for your decision.",
  "status.pendingView": "View now",
  "status.connection": "Connection",
  "status.server": "Server",
  "status.device": "This computer",
  "status.latency": "Latency",
  "status.version": "Version",
  "status.protocol": "protocol {v}",
  "status.minVersion": "minimum {v}",
  "status.tools": "Tools",
  "status.toolsWaiting": "waiting for the server",
  "status.pause": "Pause",
  "status.resume": "Resume",
  "status.unpairHint": "Unpairing deletes this computer’s token.",
  "status.unpairYes": "Unpair",
  "status.unpairNo": "Cancel",
  "status.unpair": "Unpair this computer…",

  "confirm.none": "Nothing waiting.",
  "confirm.noneBody": "When Nexus asks for something that changes this computer, the request shows up here — and as a notification too.",
  "confirm.title_one": "One request is waiting for you.",
  "confirm.title_other": "{n} requests are waiting for you.",
  "confirm.lede": "Check the command exactly as it will run.",
  "confirm.destination": "Destination",
  "confirm.folder": "Folder",
  "confirm.queued": "It arrived while this computer was off or busy — by rule, it always asks.",
  "confirm.approve": "Approve",
  "confirm.deny": "Deny",
  "confirm.always": "Always in this folder",
  "confirm.alwaysHint": "Don’t ask again for commands in this folder",
  "confirm.alwaysOff": "Not available for queued requests",

  "activity.title": "Recent activity",
  "activity.empty": "Nothing here yet. Whatever Nexus does on this computer is logged in this list.",
  "activity.lede": "The latest requests run (or declined) on this computer. Secrets never show up.",

  "settings.title": "Settings",
  "settings.dirs": "Allowed folders",
  "settings.dirsHelp": "Nexus only reads, writes, and runs commands from these folders (and subfolders). With no folder, nothing runs.",
  "settings.dirsEmpty": "No folder allowed yet.",
  "settings.addDir": "Add folder…",
  "settings.remove": "Remove",
  "settings.security": "Security",
  "settings.confirmLive": "Confirm commands that change this computer",
  "settings.confirmLiveHint": "When on, each command that changes something asks for your approval here. Requests queued while the computer was off always ask, regardless of this option.",
  "settings.trusted": "Folders under “Always in this folder”:",
  "settings.device": "This computer",
  "settings.name": "Name",
  "settings.autostart": "Start with the system",
  "settings.autostartHint": "Opens in the status bar when you log in to the Mac, without showing the window.",
  "settings.language": "Language",
  "settings.languageValue": "{lang} (automatic)",
  "settings.logs": "Logs",
  "settings.openLogs": "Open logs folder",
  "settings.versionLabel": "Version",
};

const es: Dict = {
  "brand": "Nexus Satellite",
  "boot.loading": "Cargando…",
  "nav.status": "Estado",
  "nav.confirm": "Confirmaciones",
  "nav.activity": "Actividad",
  "nav.settings": "Configuración",

  "state.unpaired.title": "Esta computadora aún no está conectada.",
  "state.connecting.title": "Conectando con el servidor…",
  "state.connecting.lede": "Solo un momento.",
  "state.connected.title": "Todo en orden por aquí.",
  "state.connected.lede": "Nexus puede usar esta computadora dentro de las carpetas que habilitaste. Nada entra desde afuera: el satélite es quien llama al servidor.",
  "state.disconnected.title": "Sin conexión con el servidor.",
  "state.disconnected.lede": "Voy a reintentar por mi cuenta, con intervalos crecientes. Las solicitudes que lleguen mientras tanto quedan en la cola del servidor.",
  "state.paused.title": "En pausa.",
  "state.paused.lede": "Te desconectaste a propósito: Nexus no puede llegar a esta computadora hasta que reanudes.",
  "state.update_required.title": "Hay que actualizar la app.",
  "state.update_required.lede": "El servidor exige una versión más nueva del satélite. Por seguridad, no se ejecuta nada hasta que actualices.",

  "tool.terminal": "Terminal",
  "tool.terminal_job": "Proceso en segundo plano",
  "tool.filesystem": "Archivos",
  "tool.browser": "Navegador",
  "tool.agent_delegate": "Agente de código",
  "tool.site_credentials": "Inicio de sesión en sitio",
  "tool.site_credential_fill": "Inicio de sesión en sitio",
  "outcome.ok": "completado",
  "outcome.erro": "falló",
  "outcome.negado": "denegado",
  "outcome.cancelado": "cancelado",
  "outcome.tempo_esgotado": "tiempo agotado",

  "pair.link.title": "¿Vincular con {host}?",
  "pair.link.lede": "Un enlace pidió conectar esta computadora a ese servidor. Quien la vincule podrá pedir que se ejecuten comandos aquí, siempre dentro de las carpetas que habilites.",
  "pair.link.warn": "**Continúa solo si fuiste tú** quien hizo clic en “Conectar mi computadora” en el sitio de Nexus.",
  "pair.link.ok": "Vincular esta computadora",
  "pair.link.no": "Cancelar",
  "pair.title": "Conecta esta computadora\na Nexus.",
  "pair.lede": "El satélite deja que Nexus trabaje en tus archivos y en tu terminal, con tu permiso: tú habilitas cada carpeta y los comandos que cambian algo piden confirmación.",
  "pair.step1": "En el sitio de Nexus, abre **Conectar mi computadora**.",
  "pair.step2": "Haz clic en **Abrir Nexus Satellite** — o copia el código que aparece allí.",
  "pair.server": "Dirección del servidor",
  "pair.serverPlaceholder": "nexus.tuempresa.com",
  "pair.code": "Código de vinculación",
  "pair.codePlaceholder": "pega el código aquí",
  "pair.submit": "Conectar",
  "pair.busy": "Conectando…",

  "status.pending_one": "**1 solicitud espera** tu decisión.",
  "status.pending_other": "**{n} solicitudes esperan** tu decisión.",
  "status.pendingView": "Ver ahora",
  "status.connection": "Conexión",
  "status.server": "Servidor",
  "status.device": "Esta computadora",
  "status.latency": "Latencia",
  "status.version": "Versión",
  "status.protocol": "protocolo {v}",
  "status.minVersion": "mínima {v}",
  "status.tools": "Herramientas",
  "status.toolsWaiting": "esperando al servidor",
  "status.pause": "Pausar",
  "status.resume": "Reanudar",
  "status.unpairHint": "Desvincular borra el token de esta computadora.",
  "status.unpairYes": "Desvincular",
  "status.unpairNo": "Cancelar",
  "status.unpair": "Desvincular esta computadora…",

  "confirm.none": "Nada en espera.",
  "confirm.noneBody": "Cuando Nexus pida algo que cambie esta computadora, la solicitud aparece aquí — y también como notificación.",
  "confirm.title_one": "Una solicitud te espera.",
  "confirm.title_other": "{n} solicitudes te esperan.",
  "confirm.lede": "Revisa el comando exactamente como se va a ejecutar.",
  "confirm.destination": "Destino",
  "confirm.folder": "Carpeta",
  "confirm.queued": "Llegó mientras esta computadora estaba apagada u ocupada — por regla, siempre pregunta.",
  "confirm.approve": "Aprobar",
  "confirm.deny": "Denegar",
  "confirm.always": "Siempre en esta carpeta",
  "confirm.alwaysHint": "No volver a preguntar por comandos en esta carpeta",
  "confirm.alwaysOff": "No disponible para solicitudes en cola",

  "activity.title": "Actividad reciente",
  "activity.empty": "Aún no hay nada. Lo que Nexus haga en esta computadora queda registrado en esta lista.",
  "activity.lede": "Las últimas solicitudes ejecutadas (o rechazadas) en esta computadora. Los secretos nunca aparecen.",

  "settings.title": "Configuración",
  "settings.dirs": "Carpetas habilitadas",
  "settings.dirsHelp": "Nexus solo lee, escribe y ejecuta comandos desde estas carpetas (y subcarpetas). Sin ninguna carpeta, no se ejecuta nada.",
  "settings.dirsEmpty": "Aún no hay carpetas habilitadas.",
  "settings.addDir": "Agregar carpeta…",
  "settings.remove": "Quitar",
  "settings.security": "Seguridad",
  "settings.confirmLive": "Confirmar comandos que modifican esta computadora",
  "settings.confirmLiveHint": "Activado, cada comando que cambia algo pide tu aprobación aquí. Las solicitudes que quedaron en cola con la computadora apagada siempre piden, sin importar esta opción.",
  "settings.trusted": "Carpetas en “Siempre en esta carpeta”:",
  "settings.device": "Esta computadora",
  "settings.name": "Nombre",
  "settings.autostart": "Iniciar con el sistema",
  "settings.autostartHint": "Se abre en la barra de estado al iniciar sesión en el Mac, sin mostrar la ventana.",
  "settings.language": "Idioma",
  "settings.languageValue": "{lang} (automático)",
  "settings.logs": "Logs",
  "settings.openLogs": "Abrir carpeta de logs",
  "settings.versionLabel": "Versión",
};

export const DICTS: Record<Lang, Dict> = { pt, en, es };

// ---- estado + tradução -------------------------------------------------------------------------
let current: Lang = FALLBACK_LANG;
const listeners = new Set<(l: Lang) => void>();

export const getLang = (): Lang => current;
export const onLangChange = (fn: (l: Lang) => void): void => { listeners.add(fn); };

export function deviceLanguages(): readonly string[] {
  if (typeof navigator === "undefined") return [];
  return navigator.languages?.length ? navigator.languages : [navigator.language];
}

/** Aplica o idioma (conta › dispositivo › en). Devolve true se mudou. */
export function setLanguage(account: string | null | undefined): boolean {
  const next = resolveLang({ account, device: deviceLanguages() });
  if (typeof document !== "undefined") {
    document.documentElement.lang = LOCALES[next];
    applyDom(next);
  }
  if (next === current) return false;
  current = next;
  listeners.forEach((l) => l(next));
  return true;
}

export type Vars = Record<string, string | number>;

const rules = new Map<Lang, Intl.PluralRules>();
function plural(lang: Lang, n: number): string {
  let r = rules.get(lang);
  if (!r) { r = new Intl.PluralRules(LOCALES[lang]); rules.set(lang, r); }
  return r.select(n);
}

function raw(key: Key, lang: Lang, vars?: Vars): string {
  const n = typeof vars?.n === "number" ? vars.n : undefined;
  for (const l of [lang, FALLBACK_LANG, "pt"] as Lang[]) {
    const d = DICTS[l] as Record<string, string>;
    if (n !== undefined) {
      const p = d[`${key}_${plural(l, n)}`] ?? d[`${key}_other`];
      if (p !== undefined) return p;
    }
    if (d[key] !== undefined) return d[key];
  }
  return key;
}

export function fill(s: string, vars?: Vars): string {
  if (!vars) return s;
  return s.replace(/\{(\w+)\}/g, (m, name: string) => (name in vars ? String(vars[name]) : m));
}

/** Texto traduzido; chave ausente devolve a própria chave. */
export function t(key: Key, vars?: Vars, lang: Lang = current): string {
  return fill(raw(key, lang, vars), vars);
}

const escHtml = (s: string) =>
  s.replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]!);

/** HTML seguro: escapa tudo e só então aplica **negrito** e \n → <br>. */
export function rich(key: Key, vars?: Vars): string {
  const tpl = escHtml(raw(key, current, vars)).replace(/\*\*(.+?)\*\*/g, "<b>$1</b>").replace(/\n/g, "<br>");
  return tpl.replace(/\{(\w+)\}/g, (m, name: string) => (vars && name in vars ? escHtml(String(vars[name])) : m));
}

/** Preenche os elementos estáticos do HTML: data-i18n (texto) e data-i18n-attr="attr:chave,…". */
export function applyDom(lang: Lang = current): void {
  document.querySelectorAll<HTMLElement>("[data-i18n]").forEach((el) => {
    el.textContent = t(el.dataset.i18n as Key, undefined, lang);
  });
  document.querySelectorAll<HTMLElement>("[data-i18n-attr]").forEach((el) => {
    for (const pair of (el.dataset.i18nAttr ?? "").split(",")) {
      const [attr, key] = pair.split(":");
      if (attr && key) el.setAttribute(attr.trim(), t(key.trim() as Key, undefined, lang));
    }
  });
}
