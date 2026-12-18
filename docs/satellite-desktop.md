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
- Pausa por takeover: ponteiro fora de onde a automação o deixou (>8 px) → `human_takeover` + trava.
- Limites: 120 ações/min, `type` ≤ 2000 caracteres, `wait` ≤ 10 s.
- Texto digitado aparece na confirmação, mas é ocultado em logs/atividade; screenshots nunca vão a log.
- Ainda **não** há detecção de botões destrutivos (enviar/apagar/pagar): a proteção é a sessão
  aprovada, o Parar e o takeover.

## Fluxo de dados
`desktop_observe` devolve JPEG (≤1280 px) em base64 ao worker, que o grava em
`vault/.desktop/<ns>.jpg` (últimos 20) e entrega ao agente só o `vault_path` + metadados
(`scale`, `screen`, `active_window`). `desktop_act` usa coordenadas da imagem; o satélite converte
para a tela (Retina/DPI) com `scale`.

## Permissões do SO
- macOS: Gravação de Tela (observe) e Acessibilidade (act).
- Windows: sem prompt; janelas elevadas (UIPI) não aceitam entrada.

## Código
`satellite/src-tauri/src/tools/desktop.rs`, `hud.rs`, `dispatch.rs` (sessão), `gui.rs` (bandeja/atalho);
`server/.../capabilities.py` (`can_desktop`), `relay.py` (enforcement); `worker/.../local_tools.py`
(`register_desktop_tools`); `core/.../agent/mode_policy.py` (mutável no modo plano).
