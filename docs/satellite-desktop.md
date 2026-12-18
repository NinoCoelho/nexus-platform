# Satélite: controle do desktop

Ferramentas `desktop_observe` (screenshot + janela ativa) e `desktop_act` (mouse e teclado) para
apps sem API, CLI ou rota de navegador. Só macOS e Windows; Linux responde `unsupported_platform`.
Implementação própria (inspirada na ideia do DeskDive, sem código copiado).

## Quem libera o quê
1. **Grupo**: `can_desktop` (default **desligado**, Admin → Grupos → Recursos), além de `can_satellite`.
   Sem a flag, o worker nem registra as tools e o gateway recusa com `403 desktop_not_enabled`.
2. **Quem está no computador**: a primeira chamada de uma sessão abre a confirmação local; vale por
   15 min (`SESSION_SECS`). Independe de `confirm_live_mutable`. Modo sem supervisão recusa
   (`desktop_requires_presence`). Fila offline (pendências) sempre pede confirmação.
3. **Catálogo do dispositivo**: `desktop_observe`/`desktop_act` precisam estar em `workers.bridge_tools`
   do servidor e na política local (`tools`) quando o dispositivo usa política de comandos.

## Só com modelo vision
O agente precisa VER a tela. `desktop_observe`/`desktop_act` só rodam se o modelo do turno tem a tag
`vision` (catálogo, `tags` do usuário ou probe); senão o worker responde `vision_model_required` sem
tocar o satélite (nada é capturado nem pedido ao usuário) e lista os modelos vision configurados.
No roteamento **auto**, com `can_desktop` o pedido de tela ("na minha tela", "click on…",
"screenshot") e as mensagens seguintes da mesma sessão viram turno `vision`. Em modo manual o
modelo escolhido pelo usuário é respeitado: o agente avisa para trocar. Código: `core/.../desktop_gate.py`,
`routing/auto.py` (`_DESKTOP_RE`), `worker/.../local_tools.py` (`_gate`).

## Segurança
- Barra vermelha (HUD) sempre visível durante a sessão, com botão Parar, **excluída das capturas**.
- Parar: botão do HUD, item da bandeja ou `Ctrl+Alt+Shift+Esc`. Trava toda ação e encerra a sessão.
  Retomar só pela bandeja (local) e **não** reaprova a sessão.
- O usuário pode mexer no mouse ou digitar durante a automação: ela **continua**. Se o ponteiro estava
  fora de onde foi deixado (>8 px), o resultado traz `user_moved` para o modelo reobservar a tela.
  Só o Stop explícito (botão do HUD ou Ctrl+Alt+Shift+Esc) pausa.
- Limites: 120 ações/min, `type` ≤ 2000 caracteres, `wait` ≤ 10 s.
- Texto digitado aparece na confirmação, mas é ocultado em logs/atividade; screenshots nunca vão a log.
- Todo clique/arrasto leva um `label` obrigatório ("botão Enviar"). Rótulos destrutivos (enviar,
  apagar, pagar, comprar, confirmar... em PT/EN/ES) pedem **confirmação local própria**, mesmo
  dentro da sessão aprovada. O rótulo vem do modelo: reduz o risco, não é garantia.
- `key` com **Enter** ou com Cmd/Ctrl/Alt + tecla (Cmd+Espaço, Alt+Tab, Cmd+Q...) também pede
  confirmação própria; só atalhos de edição (Cmd/Ctrl + A/C/V/X/Z/Y) e teclas de navegação passam.
- Takeover só detecta o **mouse**; teclado digitado pelo usuário durante uma ação não é detectado.
- O `terminal` pode fazer o mesmo por fora (osascript/System Events, `screencapture`, `cliclick`):
  o prompt proíbe, mas quem quer garantia deve negar esses comandos na `policy.json` do dispositivo.

## Vários bots e cursor visível
- Cada bot aparece com **cursor próprio** (cor + nome) em janelas transparentes, fora das capturas e
  sem receber cliques; o ponteiro real desliza por uma curva suave e o fantasma o acompanha.
- A identidade (`{id,name,color}`) vai no corpo do dispatch (worker → gateway, que a sanitiza e a grava
  em `args._bot`, coberta pela assinatura). O modelo não a define.
- Há um só mouse e um só teclado: ações de bots diferentes **entram uma por vez**; quem espera mais
  de 20 s recebe `desktop_busy`. Sessão aprovada (15 min) e limite de ações são **por bot**; Parar
  vale para todos. A barra vermelha lista os bots no controle.
- Dois bots na mesma janela/app não têm solução só com a fila: use um bot por monitor.

## Fluxo de dados
`desktop_observe` devolve JPEG (≤1280 px) em base64 ao worker, que o grava em
`vault/.desktop/<ns>.jpg` (últimos 5, e nada com mais de 30 min; a varredura apaga `.desktop` após 1 h) e entrega ao agente só o `vault_path` + metadados
(`scale`, `screen`, `active_window`, `windows`: janelas visíveis com o monitor de cada uma). `desktop_act` usa coordenadas da imagem; o satélite converte
para a tela (Retina/DPI) com `scale`.

## Permissões do SO
- macOS: Gravação de Tela (observe) e Acessibilidade (act). O app mostra o estado de cada uma em
  Configurações > Controle do computador, com botão que abre o painel certo. A permissão só vale
  depois de reabrir o Satélite.
- Windows: sem prompt; janelas elevadas (UIPI) não aceitam entrada.

## Código
`satellite/src-tauri/src/tools/desktop.rs`, `hud.rs`, `dispatch.rs` (sessão), `gui.rs` (bandeja/atalho);
`server/.../capabilities.py` (`can_desktop`), `relay.py` (enforcement); `worker/.../local_tools.py`
(`register_desktop_tools`); `core/.../agent/mode_policy.py` (mutável no modo plano).

## Modo ausente (aprovar pelo celular, de longe)

Para deixar o agente trabalhando enquanto você está fora. Liga-se **só no computador**
(Configurações do satélite → "Modo ausente": apps permitidos + duração de 1 a 8 h). Nunca pelo gateway:
uma sessão web roubada não consegue liberar o controle do computador. Fica em memória: reiniciar o
satélite, Stop (botão do HUD, Ctrl+Alt+Shift+Esc ou o Stop remoto) ou o fim do prazo desligam.

- **Aprovação remota.** Com o modo ligado, cada confirmação do desktop também vai ao gateway
  (`confirm_remote`) e aparece na web (banner "Pedido de controle do computador"). Aprovar exige a
  **senha da conta a cada vez**; negar não. Vale a primeira resposta (Mac ou web); sem resposta em 2 min
  o pedido é negado. O aprovador vê a **ação inteira** (nunca um prefixo; acima de 4200 caracteres só o
  Mac decide). Aprovar à distância libera, como no Mac, uma sessão de 15 min para ações comuns nos apps
  permitidos, mas **nunca** "Sempre nesta sessão"; Enter, atalhos Cmd/Ctrl/Alt, `type` com quebra de linha
  (equivale a Enter) e cliques de enviar/apagar/pagar continuam pedindo aprovação (com senha) a cada vez.
- **Só os apps da lista.** Antes de cada ação o satélite confere o app em foco (nome exato) e, para
  mouse, que o ponto cai **dentro da janela em foco**; senão recusa com `app_not_allowed` (também
  recusa se não conseguir identificar a janela). Barra de menus e Dock ficam fora: use atalhos.
  O `scroll` também passa pela trava (sem `x/y`, vale a posição atual do ponteiro). `desktop_observe`
  exige app permitido em foco e lista só janelas permitidas, mas a captura continua sendo a tela inteira
  (outras janelas visíveis aparecem na imagem).
- **Stop remoto.** Botão "Parar controle do computador" na web: encerra sessões e desliga o modo.
  Retomar só localmente.
- **Registro.** Cada decisão remota fica no log do gateway (`desktop_approvals`, 7 dias) e a lista
  "Aprovações recentes" mostra quem decidiu e quando.

Frames (satélite→gateway): `away_state`, `confirm_remote`, `confirm_remote_done`; (gateway→satélite):
`confirm_decision`, `desktop_halt`. Limites: sem push no celular enquanto o APNs não estiver
configurado (a web precisa estar aberta); a lista vale por app, não por janela ou site (liberar um
navegador libera tudo dentro dele).

## Modo segundo plano (`app`, só macOS)

`desktop_observe {app}` e `desktop_act {app, ...}` agem na janela de UM app **sem trazê-lo à frente e
sem mexer no mouse/teclado reais** (Acessibilidade + eventos por PID). As coordenadas são pixels da imagem
da janela devolvida pelo `observe`. Funcionam: clique/duplo/direito (AXPress, com evento de mouse como
reserva), `scroll`, `type`, `key` e `set_text` (substitui o campo em foco e confirma lendo de volta).

Limites: sem `drag`/`move`; atalhos com **Cmd** e itens de menu não funcionam em app inativo (recusados com
`unsupported`); `set_text` pede confirmação como o Enter; com o Stage Manager ligado, apps fora do palco só
têm miniatura e o observe responde `window_is_thumbnail`. No Modo ausente o app alvo precisa estar na
lista. Não há bloqueio de takeover (o usuário continua usando o computador).
