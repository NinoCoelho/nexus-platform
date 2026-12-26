# KB do Nexus — revisão completa

- [x] Rascunhos por tema (antigos itens 1–8: plataforma, admin/ops, sandbox, satellite, desktop, agente, vault, tuning) — obsoletos: `kb-draft/` não existe mais; o conteúdo foi mesclado no item abaixo
- [x] Mesclar em `core/skills/nexus/knowledge.md` (88 seções `## `, ~1590 linhas)
- [ ] Revisão independente de fatos (2 reviewers) — sem evidência no repo; não verificável
- [x] `SKILL.md` do nexus (`core/skills/nexus/SKILL.md`)
- [x] `skills/registry.py` sincroniza `knowledge.md` + teste (`_MANAGED_FILES["nexus"]`)
- [x] `test_nexus_kb_coverage.py` + regra no `CLAUDE.md` (seção "Keep the agent's knowledge base in sync")
- [ ] Verificação final: pytest da KB passa (24 passed, 2026-12-20); faltam as queries PT/EN manuais contra `nexus_kb_search` — não verificadas

## Resultados

Revisão feita contra o estado do repo em 2026-12-20: 5 de 7 itens restantes comprovados
(arquivos, registry e teste existem; `pytest core/tests/test_nexus_kb_coverage.py` → 24 passed).
Pendentes: revisão independente de fatos e queries PT/EN manuais. Os 8 itens de rascunho
foram removidos por obsolescência (drafts mesclados e apagados).

## Backup / restore (DR) — branch feat/backup-restore
- [x] Engine, CLI, local/S3/SFTP destinations, signed metadata, retention, schedule
- [x] Admin > Backup, restore wizard (web and new installation), scripts/restore.sh, docs
- [x] Independent review: 8 findings fixed with regression tests
- [ ] Drill on a Linux host (garoupa dev) and cross-OS restore
- [ ] systemd service template in restore.sh (today it starts with scripts/nexus.sh)
- [ ] Periodic remote verification; one-time download URL for large archives

## Google connector (Gmail, Calendar, Drive, Sheets; several accounts) — branch feat/google-connector
- [x] 1. Connect accounts: OAuth, custody, admin and settings screens, `can_google`, docs
- [x] 2. Read tools (Gmail, Calendar, Drive, Sheets)
- [x] 3. Write tools with approval cards naming the account
- [ ] 4. Workflow triggers (`type: google`) and editor
- [ ] 5. Packs: tasks, people, chat
- [ ] Live check with a real Cloud project: one Gmail and one Workspace account
