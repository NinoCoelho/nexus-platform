# Nexus for Mac (standalone, single user)

One app with the whole platform: gateway, worker, web interface and satellite. For one person, on one Mac.

## How it fits together

| Piece | Where |
|---|---|
| Menu bar icon, panel, tools | the satellite, built with the cargo feature `standalone` |
| Web interface | window `nexus`, opened by the panel's expand button |
| Gateway + worker | `Nexus.app/Contents/Resources/platform` (relocatable Python, locked dependencies, sources, `web/dist`) |
| Data | `~/.nexus-standalone` |
| Model cache | `~/Library/Caches/br.com.opex.nexus-platform.standalone` |
| App settings, `logs/server.log` | `~/Library/Application Support/br.com.opex.nexus-platform.standalone` |

Startup: the app generates a secret, starts `python -m nexus_platform_server.standalone --port 18930` and writes the
secret to its stdin. The gateway answers with one JSON line. The app then pairs the satellite
(`POST /auth/local/pair-code`) and, when the window opens, creates a web session (`POST /auth/local/session`).
When the app goes away, even by a crash, the gateway sees EOF on stdin and stops.

## Security model

- The gateway listens on `127.0.0.1` only and refuses any other `Host` (DNS rebinding).
- Sessions exist only for whoever knows the launch secret. It never appears in argv, environment, logs or pages.
- The web window has no native permissions; external links open in the browser.
- Tools go through the satellite and act directly on the Mac: there is no sandbox and no `/workspace`. On the first start
  the app allows the home folder and `/` (`Settings::apply_local_access`, once; removing `/` later is respected).
  Changes still ask first, unless the owner turns that off.
- The folder list limits the file tool and where commands start. An approved command has the user's full permissions.
  The file tool never reads the server's secrets (`config::protected_paths`) nor the app's own data.
- Data at rest is as protected as the user's own files. There is no app password.

## Local models (MLX)

```
agent (worker) -> gateway LLM proxy -> MLX process on 127.0.0.1 -> GPU
```

`server/src/nexus_platform_server/local_models/`: `catalog.json` (curated, every file pinned by revision and SHA-256),
`downloads.py`, `runtime.py` (one process, one model, started on demand), `serve_mlx.py` (the process), `service.py`.
Routes: `/admin/local-models` (`routes_local_models.py`).

- The address and secret of the process change at every start: `llm_proxy._upstream` asks for them at each attempt.
- `serve_mlx.py` replaces `mlx_lm.server`'s defaults (open CORS, no authentication, loads any repository named in a
  request): secret over stdin, one model, Hugging Face offline. It leaves on stdin EOF or after 15 minutes idle.
- A model of this provider never falls back to another provider (`_plan_ladder`).
- The engine is in `platform/mlx`: `site` (`satellite/mlx/requirements.txt`, apart from the locked environment because
  transformers needs another huggingface-hub) and `next`, a pinned `mlx-lm` commit with Qwen4 support
  (ml-explore/mlx-lm#2140) plus `satellite/mlx/quantized-ngram.patch`. When a release supports Qwen4: update the
  requirements, then remove `next`, the patch and `NEXT_TYPES`.
- MLX needs macOS 15; it is audited with that minimum, the rest of the app with 14.
- To change the list: test the model with the agent and its tools, edit `satellite/scripts/local_models_catalog.py`,
  run it, and commit `catalog.json`.

## Build

```sh
satellite/scripts/build_standalone.sh                  # runtime + app + DMG, signed with the Developer ID
SKIP_RUNTIME=1 satellite/scripts/build_standalone.sh   # only the app changed
```

Notarization needs `APPLE_API_KEY_PATH`, `APPLE_API_KEY_ID` and `APPLE_API_ISSUER_ID`. Output goes to
`~/Library/Caches/nexus-standalone-build`. Needs `uv`, `node`, `cmake`, Rust and an Apple Silicon Mac.

Development: `NEXUS_STANDALONE_RUNTIME` (runtime folder), `NEXUS_STANDALONE_HOME` (data) and
`NEXUS_STANDALONE_PORT` override the defaults.

## Limits

- Schedules, workflows and backups run only while the app is open and the Mac is awake.
- No import from an existing server; restore accepts single-user backups only.
- No Intel, iOS, Chrome extension or Docker terminal. Web notifications do not exist in this window.
- Local models: text only, one at a time, curated list.
- No automatic update yet.
