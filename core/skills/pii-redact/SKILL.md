---
name: pii-redact
description: Detect and mask personal data (LGPD - CPF, CNPJ, RG, e-mail, phone, address) in text or documents before sharing, with a report of what was masked. Use when the user says "anonimizar", "mascarar dados pessoais", "remover CPF/telefone antes de enviar", "redact PII", "LGPD". Skip when the user wants to find or analyze people data rather than hide it.
type: procedure
role: compliance
platform: nexus
platform_version: "0.1"
nexus_status: stable
runs_on: any
nexus_authored_by: builtin
---

# pii-redact

Use before sharing a document, export or log outside its original audience. Output is a masked copy plus a report; the original is never modified. Skip when the goal is the opposite (locating personal data).

## Prerequisites (run first)

```bash
command -v python3 >/dev/null || { echo "missing: python3 -- install with: brew install python (macOS) | apt-get install python3"; exit 1; }
```
For pdf/docx input also need the `markitdown` skill; scanned files need `ocr` first.

## Procedure

1. Get the text: `vault_read` for vault notes, `markitdown`/`ocr` for other formats. For large text, write it to `/workspace/in.txt` and run the script over the file.
2. Run the deterministic pass (CPF/CNPJ with check-digit validation, e-mail, BR phone, RG, CEP):
   ```bash
   python3 -I ~/.nexus-platform/skills/pii-redact/scripts/pii_redact.py /workspace/in.txt -o /workspace/out.txt --report /workspace/report.json
   ```
   If the skill folder is not at that path, use `skill_view(name="pii-redact")` to find it. Output masks look like `[CPF]`, `[EMAIL]`, `[TELEFONE]`; `--partial` keeps the last 2 digits.
3. Review the remaining text yourself for what regex cannot catch: person names, street addresses, birth dates, bank/PIX data, health or biometric data, free-text identifiers. Mask them with `[NOME]`, `[ENDERECO]`, etc. Ask the user whether business names and public figures should stay.
4. Save the masked copy with `vault_write` as `<name>.redacted.<ext>` beside the source (never overwrite), and the report (counts per category, no original values) as `<name>.redaction-report.md`. Cite both `vault://` links.
5. Tell the user what was masked (counts), what was deliberately kept, and that residual risk remains.

## Constraints

- The report must contain categories, counts and positions only, never the masked values.
- Masking is not a guarantee of anonymization under LGPD: combinations of remaining fields can still identify a person. Say so, and recommend human review before external sharing.
- Do not send the original text to any external service.
- If you build a `.docx` copy, use the `docx-design` skill and its "Delivering the file" steps; for plain text outputs the vault tools above are enough.
