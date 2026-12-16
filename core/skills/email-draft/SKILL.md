---
name: email-draft
description: Triage pasted emails and draft replies in pt-BR with a configurable tone (formal, neutro, cordial, direto). Use when the user says "responde esse email", "rascunho de resposta", "triagem da caixa de entrada", "email para o cliente". Never sends anything. Skip when the user wants a social post or article (use social-media-caption or article-editor).
type: procedure
role: writing
platform: nexus
platform_version: "0.1"
nexus_status: stable
runs_on: server
nexus_authored_by: builtin
---

# email-draft

Use when the user gives you emails (pasted text, or a vault file) to triage or answer. This skill has no mail access: it only produces text for the user to send.

## Procedure

1. Collect input: pasted emails, or `vault_read` of a given path. If context about the sender or project would change the answer, check with `vault_search` once.
2. **Triage** (when there are several emails): table with Remetente | Assunto | Urgência (alta/média/baixa) | Ação (responder, delegar, arquivar) | Prazo. Order by urgency.
3. **Tone.** Use the tone the user named; otherwise ask once (formal, neutro, cordial, direto). Default to neutro in pt-BR; keep the user's language if the thread is in another one.
4. **Draft.** For each email to answer, write: Assunto (`Re:` keeps the thread), saudação, resposta objetiva no primeiro parágrafo, pontos pedidos, próximo passo claro, fechamento. Keep it under ~150 words unless the thread demands more.
5. List open items you could not answer from the thread (valores, datas, decisões) as `[PREENCHER: ...]` placeholders and ask the user for them.
6. Present drafts and ask: "Quer ajustar algo antes de enviar?". Save to the vault with `vault_write` (`emails/rascunhos/<YYYY-MM-DD>-<slug>.md`) only if the user asks.

## Constraints

- Never send, schedule, or claim to have sent an email. The user sends it.
- Do not commit the user to prices, deadlines, or decisions that are not in the thread or provided by them; use placeholders.
- Do not expose private details from other threads or vault notes in a reply to a third party.
- Keep signatures generic (`[Seu nome]`) unless the user provides one.
