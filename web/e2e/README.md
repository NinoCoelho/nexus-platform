# workflow editor e2e

Real Chrome (Playwright) against the core's **real router**, with no gateway and no login.

```bash
cd web && npm run test:e2e          # starts the test worker (18999) and vite (5199), runs, then tears down
E2E_CHROME=/path/to/chrome npm run test:e2e   # Chrome elsewhere (default: macOS Chrome)
```

- `wf_server.py`: the real workflows router + fake tools (`boom` fails) + mock pickers.
- `harness.*`: mounts only the Workflows screen.
- Screenshots and log in `$E2E_OUT` (default `/tmp/wf-e2e`).
- Ports are deliberately separate: **never** point at the real gateway (18900).
