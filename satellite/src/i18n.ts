// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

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
  "nav.chat": "Chat",
  "chat.empty": "Pergunte algo, ou use Apontar para mostrar uma janela ou elemento da tela. Respondo rápido, só lendo (busca na web, seu vault, OCR) — não posso agir na sua tela. Use @bot para levar a conversa a um bot, # para citar um arquivo do vault.",
  "chat.placeholder": "Mensagem… (@bot chama um bot, # cita um arquivo)",
  "chat.send": "Enviar",
  "chat.stop": "Parar",
  "chat.point": "Apontar",
  "chat.to": "para {bot}",
  "chat.quickTo": "chat rápido · somente leitura",
  "chat.sug": "Enviar ao @{bot}: {label}",
  "chat.new": "Nova conversa",
  "chat.nohit": "Nada encontrado",
  "chat.routedQuick": "⚡ resposta rápida",
  "chat.ctxKind.window": "janela",
  "chat.ctxKind.element": "elemento",
  "chat.ctxChars": "{n} caracteres de texto",
  "chat.ctxRemove": "Remover anexo",
  "chat.tool": "usando ferramenta: {name}",
  "chat.routed": "→ {bot}",
  "chat.err.unpaired": "Você não está conectado. Pareie este satélite em Configurações.",
  "chat.err.expired": "A sessão deste satélite expirou. Pareie de novo em Configurações.",
  "chat.err.novision": "Nenhum modelo com visão está disponível para o seu grupo. Peça ao admin para habilitar um.",
  "chat.err.other": "Erro: {detail}",
  "panel.pause": "Pausar",
  "panel.resume": "Retomar",
  "panel.desktop": "Parar / liberar desktop",
  "panel.logs": "Logs",
  "panel.quit": "Sair",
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
  "pair.link.warn": "**Só continue se foi você** quem clicou em “Conectar este computador” no site do Nexus.",
  "pair.link.ok": "Parear este computador",
  "pair.link.no": "Cancelar",
  "pair.title": "Conecte este computador\nao Nexus.",
  "pair.lede": "O satélite deixa o Nexus trabalhar nos seus arquivos e no seu terminal, com a sua licença: cada pasta é liberada por você e comandos que mudam algo pedem confirmação.",
  "pair.step1": "No site do Nexus, abra **Configurações → Dispositivos** e clique em **Conectar este computador**.",
  "pair.step2": "Confirme a senha e clique em **Abrir o app**. Se o link não abrir, digite abaixo o servidor e o código que aparecem lá.",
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
  "confirm.alwaysSession": "Sempre nesta sessão",
  "confirm.alwaysSessionHint": "Não perguntar mais por Enter e atalhos nesta sessão (envio/apagar/pagar ainda perguntam)",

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
  "settings.unattended": "Modo sem supervisão (servidores)",
  "settings.unattendedHint": "Para máquinas sem ninguém na frente: comandos que alteram algo rodam sem pedir aprovação, sempre dentro das pastas liberadas. Pedidos que ficaram na fila com o computador desligado são recusados, nunca executados. Exige ao menos uma pasta liberada.",
  "settings.readOnly": "Modo só leitura",
  "settings.readOnlyHint": "Só consultas: ler arquivos nas pastas liberadas, testes de rede (ping, porta, HTTP) e ver jobs. Recusa terminal, escrita e navegador. Bom para monitoramento.",
  "settings.alias": "Nome para o agente",
  "settings.aliasNone": "definido ao parear",
  "settings.aliasHint": "É o que o agente usa para escolher esta máquina. Edite em Configurações → Dispositivos, na web.",
  "settings.profile": "Perfil",
  "settings.profile.interactive": "Interativo: você aprova o que altera algo",
  "settings.profile.autonomous": "Autônomo: sem supervisão, dentro das pastas e da política",
  "settings.profile.observer": "Observador: só consultas",
  "settings.credential": "Credencial",
  "settings.credential.rotating": "Renovação automática (token curto)",
  "settings.credential.permanent": "Token permanente (formato antigo): pareie de novo para renovar sozinho",
  "settings.credential.none": "Sem credencial",
  "settings.signed": "Comandos assinados",
  "settings.signed.enforced": "Exigidos: só executa o que o gateway pareado assinou",
  "settings.signed.off": "Não exigidos (servidor sem chave fixada)",
  "settings.policy": "Política de comandos",
  "settings.policyNone": "Nenhuma: qualquer comando dentro das pastas liberadas roda sem pedir. Crie policy.json na pasta de dados para limitar.",
  "settings.policyLoaded": "{n} regras de comando ativas (policy.json). O que não casa é recusado e fica no audit.log.",
  "settings.policyBroken": "Inválida, então nada roda: {e}",
  "settings.policyOpen": "Abrir pasta de dados",
  "settings.scripts": "Scripts do agente",
  "settings.scriptsHelp": "O agente só roda um script criado por ele depois que você o aprova. A aprovação vale para o conteúdo exato (hash): se o arquivo mudar, volta a pedir. Revise o conteúdo antes de aprovar.",
  "settings.scriptsNone": "Nenhum script aguardando ou aprovado.",
  "settings.scriptPending": "Aguardando sua aprovação · {hash}…",
  "settings.scriptApproved": "Aprovado · {hash}…",
  "settings.scriptView": "Ver conteúdo",
  "settings.scriptApprove": "Aprovar este conteúdo",
  "settings.scriptDismiss": "Recusar",
  "settings.scriptRevoke": "Revogar",
  "settings.desktop": "Controle do computador (tela, mouse e teclado)",
  "settings.desktopHelp": "Para o Nexus ver a tela e usar mouse e teclado, o macOS precisa liberar este app em Ajustes do Sistema > Privacidade e Segurança.",
  "settings.away": "Modo ausente",
  "settings.awayHelp": "Vai sair? Liga aqui por algumas horas: o agente só mexe nos apps da lista e cada pedido vai para o seu celular/web, onde você aprova com a senha. Só dá para ligar neste computador.",
  "settings.awayApps": "Apps permitidos (separados por vírgula)",
  "settings.awayAppsPh": "BBEdit, Terminal",
  "settings.awayHours": "Duração",
  "settings.awayStart": "Ligar Modo ausente",
  "settings.awayStop": "Desligar",
  "settings.awayOn": "Ativo até {until}. Apps: {apps}. Pedidos vão para o seu celular/web.",
  "settings.permScreen": "Gravação de Tela",
  "settings.permInput": "Acessibilidade",
  "settings.permOk": "Permitido",
  "settings.permGrant": "Conceder…",
  "settings.permRestart": "Depois de liberar, feche e abra o Satélite de novo: o macOS só aplica a permissão num app reiniciado.",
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
  "wiz.of": "{n} de {total}",
  "wiz.back": "Voltar",
  "wiz.next": "Continuar",
  "wiz.skip": "Pular configuração",
  "wiz.finish": "Concluir",
  "wiz.welcome.title": "Vamos deixar este computador pronto.",
  "wiz.welcome.lede": "São três perguntas rápidas. Você pode mudar tudo depois, em Configurações.",
  "wiz.welcome.b1": "**Terminal e arquivos:** o Nexus roda comandos e lê ou grava arquivos aqui, quando você pede no chat.",
  "wiz.welcome.b2": "**Você no controle:** nada acontece fora das pastas que você liberar, e o que muda algo pede a sua confirmação.",
  "wiz.welcome.b3": "**Só conexão de saída:** este app liga para o servidor; ninguém acessa o seu computador de fora.",
  "wiz.dir.title": "Qual é a sua pasta de trabalho?",
  "wiz.dir.lede": "É a pasta onde o Nexus pode trabalhar. Comandos rodam nela por padrão e nada fora dela é tocado.",
  "wiz.dir.tip": "Escolha a pasta dos seus projetos ou documentos, não a pasta pessoal inteira. Você pode liberar mais de uma; a primeira da lista é a padrão.",
  "wiz.dir.empty": "Sem nenhuma pasta liberada, o Nexus não consegue executar nada neste computador.",
  "wiz.dir.default": "padrão",
  "wiz.dir.makeDefault": "tornar padrão",
  "wiz.confirm.title": "Quando o Nexus deve perguntar?",
  "wiz.confirm.lede": "Antes de rodar algo que muda o seu computador (instalar, apagar, gravar), o app mostra o comando e espera o seu OK.",
  "wiz.confirm.on": "Perguntar antes de cada mudança",
  "wiz.confirm.onHint": "Recomendado. Leituras e listagens passam direto; o resto pede confirmação.",
  "wiz.confirm.note": "Depois, em uma confirmação, você pode escolher “Sempre nesta pasta” para dispensar a pergunta só ali.",
  "wiz.device.title": "Como este computador aparece no Nexus?",
  "wiz.device.lede": "O nome ajuda a reconhecer o computador em Configurações → Dispositivos, no site.",
  "wiz.device.autostart": "Abrir ao ligar o computador",
  "wiz.device.autostartHint": "O app fica na barra de menu. Assim o Nexus encontra o seu computador disponível sem você abrir nada.",
  "wiz.done.title": "Tudo pronto.",
  "wiz.done.lede": "Este computador está conectado. Pode fechar esta janela: o app continua na barra de menu.",
  "wiz.done.dirs": "Pastas liberadas",
  "wiz.done.dirsNone": "nenhuma (nada será executado)",
  "wiz.done.confirm": "Confirmações",
  "wiz.done.confirmOn": "antes de cada mudança",
  "wiz.done.confirmOff": "desligadas",
  "wiz.done.name": "Nome",
  "wiz.done.autostart": "Abrir ao ligar",
  "wiz.done.yes": "sim",
  "wiz.done.no": "não",
  "settings.redo": "Rever o passo a passo inicial",
  "settings.redoBtn": "Abrir",
  "settings.default": "padrão",
  "settings.makeDefault": "tornar padrão",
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
  "nav.chat": "Chat",
  "chat.empty": "Ask something, or use Point to show a window or element on your screen. I answer fast and read-only (web search, your vault, OCR) — I can't act on your screen. Use @bot to take the conversation to a bot, # to cite a vault file.",
  "chat.placeholder": "Message… (@bot calls a bot, # cites a file)",
  "chat.send": "Send",
  "chat.stop": "Stop",
  "chat.point": "Point",
  "chat.to": "to {bot}",
  "chat.quickTo": "quick chat · read-only",
  "chat.sug": "Send to @{bot}: {label}",
  "chat.new": "New conversation",
  "chat.nohit": "Nothing found",
  "chat.routedQuick": "⚡ quick answer",
  "chat.ctxKind.window": "window",
  "chat.ctxKind.element": "element",
  "chat.ctxChars": "{n} chars of text",
  "chat.ctxRemove": "Remove attachment",
  "chat.tool": "using tool: {name}",
  "chat.routed": "→ {bot}",
  "chat.err.unpaired": "You are not signed in. Pair this satellite in Settings.",
  "chat.err.expired": "This satellite's session expired. Pair it again in Settings.",
  "chat.err.novision": "No vision-capable model is available for your group. Ask your admin to enable one.",
  "chat.err.other": "Error: {detail}",
  "panel.pause": "Pause",
  "panel.resume": "Resume",
  "panel.desktop": "Stop / allow desktop",
  "panel.logs": "Logs",
  "panel.quit": "Quit",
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
  "pair.link.warn": "**Only continue if it was you** who clicked “Connect this computer” on the Nexus site.",
  "pair.link.ok": "Pair this computer",
  "pair.link.no": "Cancel",
  "pair.title": "Connect this computer\nto Nexus.",
  "pair.lede": "The satellite lets Nexus work on your files and in your terminal, with your permission: you allow each folder, and commands that change something ask for confirmation.",
  "pair.step1": "On the Nexus site, open **Settings → Devices** and click **Connect this computer**.",
  "pair.step2": "Confirm your password and click **Open the app**. If the link doesn't open, type the server and the code shown there below.",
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
  "confirm.alwaysSession": "Always in this session",
  "confirm.alwaysSessionHint": "Stop asking about Enter and shortcuts this session (send/delete/pay still ask)",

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
  "settings.unattended": "Unattended mode (servers)",
  "settings.unattendedHint": "For machines nobody sits at: commands that change something run without asking, always inside the allowed folders. Requests queued while the computer was off are refused, never run. Requires at least one allowed folder.",
  "settings.readOnly": "Read-only mode",
  "settings.readOnlyHint": "Queries only: read files in the allowed folders, network checks (ping, port, HTTP) and view jobs. Refuses terminal, writes and browser. Good for monitoring.",
  "settings.alias": "Name for the agent",
  "settings.aliasNone": "set when pairing",
  "settings.aliasHint": "What the agent uses to pick this machine. Edit it in Settings → Devices on the web.",
  "settings.profile": "Profile",
  "settings.profile.interactive": "Interactive: you approve anything that changes something",
  "settings.profile.autonomous": "Autonomous: unattended, inside the folders and policy",
  "settings.profile.observer": "Observer: queries only",
  "settings.credential": "Credential",
  "settings.credential.rotating": "Automatic renewal (short-lived token)",
  "settings.credential.permanent": "Permanent token (old format): pair again to renew automatically",
  "settings.credential.none": "No credential",
  "settings.signed": "Signed commands",
  "settings.signed.enforced": "Required: only runs what the paired gateway signed",
  "settings.signed.off": "Not required (no gateway key pinned)",
  "settings.policy": "Command policy",
  "settings.policyNone": "None: any command inside the allowed folders runs without asking. Create policy.json in the data folder to limit it.",
  "settings.policyLoaded": "{n} command rules active (policy.json). Anything that does not match is refused and recorded in audit.log.",
  "settings.policyBroken": "Invalid, so nothing runs: {e}",
  "settings.policyOpen": "Open data folder",
  "settings.scripts": "Agent scripts",
  "settings.scriptsHelp": "The agent can only run a script it created after you approve it. Approval covers the exact content (hash): if the file changes, it asks again. Review the content before approving.",
  "settings.scriptsNone": "No scripts waiting or approved.",
  "settings.scriptPending": "Waiting for your approval · {hash}…",
  "settings.scriptApproved": "Approved · {hash}…",
  "settings.scriptView": "View content",
  "settings.scriptApprove": "Approve this content",
  "settings.scriptDismiss": "Dismiss",
  "settings.scriptRevoke": "Revoke",
  "settings.desktop": "Computer control (screen, mouse and keyboard)",
  "settings.desktopHelp": "For Nexus to see the screen and use the mouse and keyboard, macOS must allow this app in System Settings > Privacy & Security.",
  "settings.away": "Away mode",
  "settings.awayHelp": "Leaving? Turn this on for a few hours: the agent only touches the listed apps and every request goes to your phone/web, where you approve with your password. It can only be turned on from this computer.",
  "settings.awayApps": "Allowed apps (comma separated)",
  "settings.awayAppsPh": "BBEdit, Terminal",
  "settings.awayHours": "Duration",
  "settings.awayStart": "Turn on Away mode",
  "settings.awayStop": "Turn off",
  "settings.awayOn": "On until {until}. Apps: {apps}. Requests go to your phone/web.",
  "settings.permScreen": "Screen Recording",
  "settings.permInput": "Accessibility",
  "settings.permOk": "Allowed",
  "settings.permGrant": "Grant…",
  "settings.permRestart": "After allowing it, quit and reopen Satellite: macOS only applies the permission to a restarted app.",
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
  "wiz.of": "{n} of {total}",
  "wiz.back": "Back",
  "wiz.next": "Continue",
  "wiz.skip": "Skip setup",
  "wiz.finish": "Finish",
  "wiz.welcome.title": "Let's get this computer ready.",
  "wiz.welcome.lede": "Three quick questions. You can change everything later in Settings.",
  "wiz.welcome.b1": "**Terminal and files:** Nexus runs commands and reads or writes files here when you ask in the chat.",
  "wiz.welcome.b2": "**You're in control:** nothing happens outside the folders you allow, and anything that changes something asks you first.",
  "wiz.welcome.b3": "**Outbound connection only:** this app calls the server; nobody can reach your computer from outside.",
  "wiz.dir.title": "What's your working folder?",
  "wiz.dir.lede": "It's the folder where Nexus may work. Commands run in it by default and nothing outside it is touched.",
  "wiz.dir.tip": "Pick the folder with your projects or documents, not your whole home folder. You can allow more than one; the first in the list is the default.",
  "wiz.dir.empty": "With no folder allowed, Nexus can't run anything on this computer.",
  "wiz.dir.default": "default",
  "wiz.dir.makeDefault": "make default",
  "wiz.confirm.title": "When should Nexus ask?",
  "wiz.confirm.lede": "Before running something that changes your computer (install, delete, write), the app shows the command and waits for your OK.",
  "wiz.confirm.on": "Ask before every change",
  "wiz.confirm.onHint": "Recommended. Reads and listings go through; everything else asks for confirmation.",
  "wiz.confirm.note": "Later, on a confirmation, you can choose “Always in this folder” to skip the question just there.",
  "wiz.device.title": "How does this computer appear in Nexus?",
  "wiz.device.lede": "The name helps you recognize the computer in Settings → Devices, on the site.",
  "wiz.device.autostart": "Open when the computer starts",
  "wiz.device.autostartHint": "The app stays in the menu bar. That way Nexus finds your computer available without you opening anything.",
  "wiz.done.title": "All set.",
  "wiz.done.lede": "This computer is connected. You can close this window: the app keeps running in the menu bar.",
  "wiz.done.dirs": "Allowed folders",
  "wiz.done.dirsNone": "none (nothing will run)",
  "wiz.done.confirm": "Confirmations",
  "wiz.done.confirmOn": "before every change",
  "wiz.done.confirmOff": "off",
  "wiz.done.name": "Name",
  "wiz.done.autostart": "Open at startup",
  "wiz.done.yes": "yes",
  "wiz.done.no": "no",
  "settings.redo": "Review the initial setup",
  "settings.redoBtn": "Open",
  "settings.default": "default",
  "settings.makeDefault": "make default",
};

const es: Dict = {
  "brand": "Nexus Satellite",
  "boot.loading": "Cargando…",
  "nav.status": "Estado",
  "nav.chat": "Chat",
  "chat.empty": "Pregunta algo, o usa Señalar para mostrar una ventana o elemento de la pantalla. Respondo rápido y solo leyendo (búsqueda web, tu vault, OCR): no puedo actuar en tu pantalla. Usa @bot para llevar la conversación a un bot, # para citar un archivo del vault.",
  "chat.placeholder": "Mensaje… (@bot llama a un bot, # cita un archivo)",
  "chat.send": "Enviar",
  "chat.stop": "Detener",
  "chat.point": "Señalar",
  "chat.to": "para {bot}",
  "chat.quickTo": "chat rápido · solo lectura",
  "chat.sug": "Enviar a @{bot}: {label}",
  "chat.new": "Nueva conversación",
  "chat.nohit": "Nada encontrado",
  "chat.routedQuick": "⚡ respuesta rápida",
  "chat.ctxKind.window": "ventana",
  "chat.ctxKind.element": "elemento",
  "chat.ctxChars": "{n} caracteres de texto",
  "chat.ctxRemove": "Quitar adjunto",
  "chat.tool": "usando herramienta: {name}",
  "chat.routed": "→ {bot}",
  "chat.err.unpaired": "No has iniciado sesión. Vincula este satélite en Configuración.",
  "chat.err.expired": "La sesión de este satélite expiró. Vincúlalo de nuevo en Configuración.",
  "chat.err.novision": "No hay ningún modelo con visión disponible para tu grupo. Pide al admin que habilite uno.",
  "chat.err.other": "Error: {detail}",
  "panel.pause": "Pausar",
  "panel.resume": "Reanudar",
  "panel.desktop": "Detener / permitir escritorio",
  "panel.logs": "Logs",
  "panel.quit": "Salir",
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
  "pair.link.warn": "**Continúa solo si fuiste tú** quien hizo clic en “Conectar este equipo” en el sitio de Nexus.",
  "pair.link.ok": "Vincular esta computadora",
  "pair.link.no": "Cancelar",
  "pair.title": "Conecta esta computadora\na Nexus.",
  "pair.lede": "El satélite deja que Nexus trabaje en tus archivos y en tu terminal, con tu permiso: tú habilitas cada carpeta y los comandos que cambian algo piden confirmación.",
  "pair.step1": "En el sitio de Nexus, abre **Configuración → Dispositivos** y haz clic en **Conectar este equipo**.",
  "pair.step2": "Confirma tu contraseña y haz clic en **Abrir la app**. Si el enlace no abre, escribe abajo el servidor y el código que aparecen allí.",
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
  "confirm.alwaysSession": "Siempre en esta sesión",
  "confirm.alwaysSessionHint": "No volver a preguntar por Enter y atajos en esta sesión (enviar/borrar/pagar aún preguntan)",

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
  "settings.unattended": "Modo sin supervisión (servidores)",
  "settings.unattendedHint": "Para máquinas sin nadie delante: los comandos que cambian algo se ejecutan sin pedir aprobación, siempre dentro de las carpetas permitidas. Las solicitudes en cola con la computadora apagada se rechazan, nunca se ejecutan. Requiere al menos una carpeta permitida.",
  "settings.readOnly": "Modo solo lectura",
  "settings.readOnlyHint": "Solo consultas: leer archivos en las carpetas permitidas, pruebas de red (ping, puerto, HTTP) y ver jobs. Rechaza terminal, escritura y navegador. Útil para monitoreo.",
  "settings.alias": "Nombre para el agente",
  "settings.aliasNone": "se define al emparejar",
  "settings.aliasHint": "Lo que usa el agente para elegir esta máquina. Edítalo en Configuración → Dispositivos, en la web.",
  "settings.profile": "Perfil",
  "settings.profile.interactive": "Interactivo: tú apruebas lo que cambia algo",
  "settings.profile.autonomous": "Autónomo: sin supervisión, dentro de las carpetas y la política",
  "settings.profile.observer": "Observador: solo consultas",
  "settings.credential": "Credencial",
  "settings.credential.rotating": "Renovación automática (token corto)",
  "settings.credential.permanent": "Token permanente (formato antiguo): empareja de nuevo para renovar solo",
  "settings.credential.none": "Sin credencial",
  "settings.signed": "Comandos firmados",
  "settings.signed.enforced": "Exigidos: solo ejecuta lo que firmó el gateway emparejado",
  "settings.signed.off": "No exigidos (sin clave del gateway fijada)",
  "settings.policy": "Política de comandos",
  "settings.policyNone": "Ninguna: cualquier comando dentro de las carpetas permitidas se ejecuta sin pedir. Crea policy.json en la carpeta de datos para limitarlo.",
  "settings.policyLoaded": "{n} reglas de comando activas (policy.json). Lo que no coincide se rechaza y queda en audit.log.",
  "settings.policyBroken": "Inválida, por lo tanto nada se ejecuta: {e}",
  "settings.policyOpen": "Abrir carpeta de datos",
  "settings.scripts": "Scripts del agente",
  "settings.scriptsHelp": "El agente solo ejecuta un script que creó después de que lo apruebes. La aprobación vale para el contenido exacto (hash): si el archivo cambia, vuelve a pedir. Revisa el contenido antes de aprobar.",
  "settings.scriptsNone": "Ningún script en espera ni aprobado.",
  "settings.scriptPending": "Esperando tu aprobación · {hash}…",
  "settings.scriptApproved": "Aprobado · {hash}…",
  "settings.scriptView": "Ver contenido",
  "settings.scriptApprove": "Aprobar este contenido",
  "settings.scriptDismiss": "Rechazar",
  "settings.scriptRevoke": "Revocar",
  "settings.desktop": "Control del equipo (pantalla, mouse y teclado)",
  "settings.desktopHelp": "Para que Nexus vea la pantalla y use el mouse y el teclado, macOS debe permitir esta app en Ajustes del Sistema > Privacidad y seguridad.",
  "settings.away": "Modo ausente",
  "settings.awayHelp": "¿Te vas? Actívalo unas horas: el agente solo toca las apps de la lista y cada solicitud va a tu móvil/web, donde apruebas con tu contraseña. Solo se activa desde este equipo.",
  "settings.awayApps": "Apps permitidas (separadas por coma)",
  "settings.awayAppsPh": "BBEdit, Terminal",
  "settings.awayHours": "Duración",
  "settings.awayStart": "Activar Modo ausente",
  "settings.awayStop": "Desactivar",
  "settings.awayOn": "Activo hasta {until}. Apps: {apps}. Las solicitudes van a tu móvil/web.",
  "settings.permScreen": "Grabación de pantalla",
  "settings.permInput": "Accesibilidad",
  "settings.permOk": "Permitido",
  "settings.permGrant": "Conceder…",
  "settings.permRestart": "Tras permitirlo, cierra y vuelve a abrir Satélite: macOS solo aplica el permiso a una app reiniciada.",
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
  "wiz.of": "{n} de {total}",
  "wiz.back": "Atrás",
  "wiz.next": "Continuar",
  "wiz.skip": "Omitir configuración",
  "wiz.finish": "Terminar",
  "wiz.welcome.title": "Vamos a dejar este equipo listo.",
  "wiz.welcome.lede": "Son tres preguntas rápidas. Puedes cambiar todo después, en Configuración.",
  "wiz.welcome.b1": "**Terminal y archivos:** Nexus ejecuta comandos y lee o escribe archivos aquí cuando lo pides en el chat.",
  "wiz.welcome.b2": "**Tú tienes el control:** nada ocurre fuera de las carpetas que habilites, y lo que cambia algo te pide confirmación.",
  "wiz.welcome.b3": "**Solo conexión saliente:** esta app llama al servidor; nadie puede acceder a tu equipo desde afuera.",
  "wiz.dir.title": "¿Cuál es tu carpeta de trabajo?",
  "wiz.dir.lede": "Es la carpeta donde Nexus puede trabajar. Los comandos se ejecutan en ella por defecto y no se toca nada fuera de ella.",
  "wiz.dir.tip": "Elige la carpeta de tus proyectos o documentos, no toda tu carpeta personal. Puedes habilitar más de una; la primera de la lista es la predeterminada.",
  "wiz.dir.empty": "Sin ninguna carpeta habilitada, Nexus no puede ejecutar nada en este equipo.",
  "wiz.dir.default": "predeterminada",
  "wiz.dir.makeDefault": "hacer predeterminada",
  "wiz.confirm.title": "¿Cuándo debe preguntar Nexus?",
  "wiz.confirm.lede": "Antes de ejecutar algo que cambia tu equipo (instalar, borrar, escribir), la app muestra el comando y espera tu OK.",
  "wiz.confirm.on": "Preguntar antes de cada cambio",
  "wiz.confirm.onHint": "Recomendado. Las lecturas y listados pasan directo; lo demás pide confirmación.",
  "wiz.confirm.note": "Después, en una confirmación, puedes elegir “Siempre en esta carpeta” para omitir la pregunta solo allí.",
  "wiz.device.title": "¿Cómo aparece este equipo en Nexus?",
  "wiz.device.lede": "El nombre te ayuda a reconocer el equipo en Configuración → Dispositivos, en el sitio.",
  "wiz.device.autostart": "Abrir al encender el equipo",
  "wiz.device.autostartHint": "La app queda en la barra de menú. Así Nexus encuentra tu equipo disponible sin que abras nada.",
  "wiz.done.title": "Todo listo.",
  "wiz.done.lede": "Este equipo está conectado. Puedes cerrar esta ventana: la app sigue en la barra de menú.",
  "wiz.done.dirs": "Carpetas habilitadas",
  "wiz.done.dirsNone": "ninguna (no se ejecutará nada)",
  "wiz.done.confirm": "Confirmaciones",
  "wiz.done.confirmOn": "antes de cada cambio",
  "wiz.done.confirmOff": "desactivadas",
  "wiz.done.name": "Nombre",
  "wiz.done.autostart": "Abrir al encender",
  "wiz.done.yes": "sí",
  "wiz.done.no": "no",
  "settings.redo": "Revisar la configuración inicial",
  "settings.redoBtn": "Abrir",
  "settings.default": "predeterminada",
  "settings.makeDefault": "hacer predeterminada",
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
