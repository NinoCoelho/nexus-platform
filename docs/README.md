# Contratos normativos

Estes documentos são a fonte da verdade. **Código não desvia deles sem atualizá-los primeiro** (regra do plano §12.2: contrato antes de código).

| doc | rege |
|---|---|
| [bridge-protocol.md](bridge-protocol.md) | protocolo worker↔satélite (frames, versionamento, ticket de credencial, cancel ponta a ponta) |
| [tools-classification.md](tools-classification.md) | quais tools existem no worker vs só no satélite — segurança por ausência física |
| [pending-ops.md](pending-ops.md) | ciclo de vida de `pending_local_op` (park, dequeue, confirmação mutável, roteamento por device, expiração) |
| [skills-lifecycle.md](skills-lifecycle.md) | estados e permissões de skills (private → org → permissionada) |
| [architecture.md](architecture.md) | gateway, workers, UDS, quota e os 12 invariantes |
| [chrome-extension.md](chrome-extension.md) | extensão Chrome remota: instalação, segurança, rotas `/ext/*`, page tool |
| [enterprise-identity-kb.md](enterprise-identity-kb.md) | login Entra ID (OIDC), KB global `/kb`, SharePoint como RAG com permission trimming |
| [satellite-servers.md](satellite-servers.md) | guia prático de instalação, configuração e operação do satélite em servidores |

Documentação para leitores (manual, arquitetura, segurança, infraestrutura, casos de uso, FAQ cético): repositório privado `nexus-landpage` (build interno `build:full`), escrito a partir deste código e destes contratos. Se um contrato mudar aqui, a página correspondente lá precisa ser atualizada.

Palavras-chave **DEVE / NÃO DEVE / PODE** seguem RFC 2119.

| [fase1-brief.md](fase1-brief.md) | brief de execução da fase 1 (auto-contido) |
| [fase2-brief.md](fase2-brief.md) | brief de execução da fase 2 (bridge + satélite, em slices 2a/2b/2c) |
