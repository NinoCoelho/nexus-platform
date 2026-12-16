---
name: contract-review
description: Review a contract or agreement (PDF, docx, vault note) and extract clauses, risks, deadlines and amounts into a checklist and a Word report. Use when the user says "revisar contrato", "analisar cláusulas", "quais os riscos deste contrato", "review this agreement". Skip when the user only wants a plain summary (use summarize-file) or needs legal advice.
type: procedure
role: legal
platform: nexus
platform_version: "0.1"
nexus_status: stable
runs_on: any
nexus_authored_by: builtin
---

# contract-review

Use when the user hands over a contract, NDA, SLA, lease, service or employment agreement and wants the key terms and risks surfaced. Skip when the user wants only a digest (`summarize-file`) or asks for a legal opinion — you do not give one.

## Procedure

1. Locate the document. Vault text/markdown: `vault_read`. PDF/docx/scanned files: use the `markitdown` skill (or `ocr` for scans) to get text. If the document is long, read it in segments and merge.
2. Identify the contract type, parties, governing law/jurisdiction and term. Ask the user which side they are on (contratante/contratada) if unclear — risk depends on it.
3. Extract, quoting the clause number and a short literal excerpt for each item:
   - **Clauses**: object/scope, payment, term and renewal, termination, penalties, liability and indemnity, IP, confidentiality, data protection (LGPD), exclusivity, non-compete, jurisdiction.
   - **Amounts**: prices, fines, interest, indexation (IPCA, IGP-M), caps. Keep the original currency and format.
   - **Deadlines**: start/end dates, notice periods, payment due dates, auto-renewal windows. Compute absolute dates only when the base date is explicit.
4. Rate each risk **High / Medium / Low** for the user's side with one line of reason (e.g. unlimited liability, auto-renewal with 90-day notice, unilateral change, one-sided termination, missing LGPD clause, vague scope).
5. Run the checklist: parties identified, signatures/witnesses, term defined, payment terms, termination exit, liability cap, confidentiality, data protection, dispute resolution, annexes referenced and present. Mark each as present / missing / unclear.
6. Write the report in Markdown and build the `.docx` with the `docx-design` skill (brand applied; follow its Prerequisites and verification). Sections: Disclaimer, Summary, Key terms table, Amounts and deadlines table, Risks (ranked), Checklist, Suggested questions/negotiation points.
7. Deliver (see below) and give the user a 5-line summary in chat with the top risks.

## Constraints

- ALWAYS include this notice at the top of the report and in the chat answer, in the user's language: "Esta análise é um apoio automatizado e não substitui parecer jurídico de advogado habilitado." (en: "This automated analysis does not replace legal advice from a qualified lawyer.")
- Quote, never paraphrase, when stating what a clause says; mark interpretation as interpretation.
- Do not invent clauses, dates or amounts; write "não localizado" when absent.
- Treat the contract as confidential: do not send its content to external services.

## Delivering the file
The `terminal` usually runs in the server sandbox, which cannot see the vault. Build the file under `/workspace`, then deliver it with `workspace_transfer` (`direction: "to_vault"`, `workspace_path: "/workspace/<file>"`, `vault_path: "<folder>/<file>"`) and cite the returned `link` to the user. Check `executed_on` in the `terminal` result: if it shows the user's own computer (satellite), the file is already on their disk and no transfer is needed. Never build bridges with `http_call` or poll for files that no tool will create.
