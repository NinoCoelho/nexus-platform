# e2e do editor de workflows

Chrome real (Playwright) contra o **router real** do core, sem gateway nem login.

```bash
cd web && npm run test:e2e          # sobe o worker de teste (18999) e o vite (5199), roda e derruba
E2E_CHROME=/caminho/chrome npm run test:e2e   # Chrome em outro lugar (padrão: Chrome do macOS)
```

- `wf_server.py`: o router de workflows de verdade + tools falsas (`boom` falha) + pickers de mentira.
- `harness.*`: monta só a tela de Workflows.
- Screenshots e log em `$E2E_OUT` (padrão `/tmp/wf-e2e`).
- Portas próprias de propósito: **nunca** aponte para o gateway real (18900).
