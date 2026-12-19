# AGENTS.md — regras da esteira para coding agents (opencode)

Este arquivo governa como agentes automatizados (opencode headless) trabalham
neste repo. Para arquitetura e caminhos de código, leia `CLAUDE.md`.

## Branches
- Nunca trabalhe direto em `main`. Crie `agent/swe-<slug>` a partir de `origin/main`.
- Um branch = uma tarefa. Curto, descartável, sem estado além do commit.

## Commits
- Conventional commits: `feat|fix|refactor|chore|docs|test|ci(escopo): resumo`.
- Quem comita é o operador humano/bot supervisor (SWE), NUNCA o opencode headless.
- Um commit por item lógico; sem commits vazios (exceto smoke test de credencial).

## Escopo mínimo por item (obrigatório)
- Leia APENAS os arquivos citados na tarefa. Não navegue no repo por curiosidade.
- Não rode servidores, suítes de teste longas ou builds completos — isso é verificação
  do supervisor (`pytest -x`, `tsc --noEmit` etc.), não do executor.
- Não explique nada além de um resumo ≤10 linhas. Se faltar informação, PARE e
  reporte em 1 linha em vez de adivinhar.
- Edite só o necessário; nunca reescreva arquivo inteiro.

## Limites absolutos
- NUNCA push, merge, tag ou deploy por conta própria. Push é do supervisor, via
  deploy key, somente depois de revisão de diff. Deploy é `sudo nexus-update`, só
  com aprovação explícita (gate) do Idemir.
- Não edite `AGENTS.md`, `CLAUDE.md` ou arquivos de CI (`workflows/`) a menos que a
  tarefa diga explicitamente isso.

## Verificação (supervisor, zero-token)
- Python: `uv run pytest -x` (core: `cd core && uv run pytest tests -q`)
- Web: `cd web && npm run build` ou `tsc --noEmit`
- `git diff --stat` + leitura do diff antes de qualquer commit/push.

## Economia de modelo (opencode)
- PLANO 1x com modelo de raciocínio (`-m zai-coding-plan/glm-5.3`), output ≤15 linhas.
- EXECUÇÃO com modelo grátis (default), um run por item, prompt pelo arquivo do plano.
- Escalar modelo pago apenas no item travado, nunca no plano inteiro.
