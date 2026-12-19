# Dependency License Audit

> **Not legal advice.** This is an engineering inventory prepared from package metadata, lockfiles and local inspection, to support review by qualified IP/licensing counsel. Classifications are conservative heuristics, not legal conclusions. Items marked *registry knowledge* or *medium confidence* were not verifiable from local metadata.

- **Date:** 2026-12-18 · **Branch:** `public-release-ip`
- **Context:** Nexus is *source-available* software under a draft Nexus Community License (LICENSE, untracked draft marked "LEGAL REVIEW REQUIRED") with a separate commercial license. It is not open source. Original code © 2026 Idemir Dias Coelho.
- **Method (read-only):** Python — `importlib.metadata` over the repo `.venv` (Python 3.12; versions identical to `uv.lock`) plus registry data for 4 lock-only Windows packages; npm — `package-lock.json` + `node_modules/*/package.json` for `web`, `admin`, `satellite`; Rust — `cargo metadata --locked --offline` (all targets, 622 crates; `cargo-license` not installed); iOS — no Swift Package Manager / CocoaPods dependencies (`packageProductDependencies` empty in `project.pbxproj`; only vendored resources); skills — per-skill `requirements.txt` + SKILL.md references; models — docs and source. PyPI/npm/HF JSON APIs used only for packages not installed locally (skill requirements, model cards).
- **Class rules used:** **LOW** = permissive (MIT, BSD, Apache-2.0, ISC, 0BSD, Unlicense, CC0, PSF, Zlib, Unicode-3.0, MIT-CMU, BlueOak, OFL fonts), including dev-only tools with permissive licenses (flagged "dev"); dual-licensed packages where a permissive option can be elected are LOW (election noted). **REVIEW** = weak copyleft (LGPL/MPL/EPL), CC-BY/CC-BY-SA, attribution-heavy bundles, odd licenses (CDLA), models with terms, GPL tools used only as external processes. **HIGH RISK** = GPL/AGPL/BSL/source-available/bundled GPL code. **UNKNOWN** = metadata missing/unresolved.

## 1. Summary

| Ecosystem | Items | LOW | REVIEW | HIGH RISK | UNKNOWN |
|---|---:|---:|---:|---:|---:|
| Python (locked: core+server) | 165 | 153 | 9 | 3 | 0 |
| Python (skill requirements.txt, not locked) | 18 | 13 | 1 | 1 | 3 |
| npm (web) | 618 | 617 | 1 | 0 | 0 |
| npm (admin) | 119 | 118 | 1 | 0 | 0 |
| npm (satellite) | 69 | 69 | 0 | 0 | 0 |
| Rust (satellite) | 622 | 614 | 8 | 0 | 0 |
| Vendored / bundled / models / system | 19 | 11 | 8 | 0 | 0 |
| Skill-referenced external tools (not bundled) | 11 | 4 | 6 | 1 | 0 |
| **Total** | **1641** | **1599** | **34** | **5** | **3** |

Counts are per lockfile entry / listed item: the npm lockfiles overlap (admin and satellite share most packages with web), so unique packages are fewer than the npm sum; Rust counts every crate across all target platforms (many are Windows/Linux-only and not compiled on macOS). The two skill-requirement rows count only packages not already in the Python lock; UNKNOWN = three unresolved aggregates (see §3.2).

### 1.1 Items needing owner attention (HIGH RISK / UNKNOWN)

| # | Item | Why | Suggested direction |
|---|---|---|---|
| 1 | **piper-tts 1.9.1** (GPL-3.0-or-later; bundles espeak-ng GPL-3.0) | Imported in-process by `core/src/platform_core/tts/piper.py`; core hard dependency. A combined work distributed with it falls under GPL-3.0. | Run Piper as a separate process/service (arm's-length), swap TTS engine (e.g. Kokoro/Apache or MIT engines, ONNX voice runtime of your own), or make TTS an optional user-installed plug-in. **Mitigation (2026-12-19): now an optional extra (`uv sync --extra tts`), not a default dependency; a default install contains no GPL code.** Installing it still runs Piper in-process with Nexus, so distributing builds or images that include it remains a question for counsel. |
| 2 | **av (PyAV) 18.1.1** — wheel bundles FFmpeg with **libx264 + libx265 (GPL)**, libvpx, dav1d, SVT-AV1 | Package code is BSD-3 but the shipped binary is a GPL FFmpeg build. | Use LGPL-only FFmpeg build / avoid shipping wheel, or confirm needed (faster-whisper needs `av` for decoding). |
| 3 | **loom-framework 0.4.0b2** (BSL-1.1, owner's own repo) | Not permissive/OSI; Additional Use Grant bars competing hosted/multi-tenant service; unpinned `branch=main` in pyproject (lock pins a commit). | Confirm licensor = copyright owner; relicense to Nexus terms or document grant for Nexus users; ensure repo is public/readable by users. |
| 4 | **pymupdf** (AGPL-3.0 / Artifex commercial) in `core/skills/material-takeoff/requirements.txt` | AGPL network copyleft. | Replace (pypdf/pdfium) or buy Artifex licence; not installed in `.venv`. |
| 5 | **Remotion** referenced by `core/skills/video-editor` | Source-available, paid licence for companies >3 people. | Document customer responsibility or drop skill in favor of Hyperframes (Apache-2.0). |
| 6–8 | **UNKNOWN**: `markitdown[all]` extras, `scrapling[all]` extras, torch/diffusers/demucs transitives (on Linux torch pulls NVIDIA CUDA wheels under NVIDIA proprietary EULA) | Skill envs not installable here; not audited. | Build each skill venv in scratch and run `pip-licenses`. |
| — | No root-level licence/NOTICE for fonts in `ios/` and `brand/`; `web/storybook-static` tracked; iOS mermaid bundle has no acknowledgements; Piper en_GB voice is CC-BY-SA; spawn-router data provenance | see §5 | |

Also notable (REVIEW): LGPL — `fpdf2` (LGPL-3.0), `num2words` (LGPL), `ifcopenshell` (LGPL-3.0, skill), WebKitGTK/GTK on Linux (system, dynamic); MPL-2.0 — `certifi`, `orjson`, `py-vapid`, `pywebpush`, `tqdm`, `tld` (tri-license), and Rust `cssparser`, `cssparser-macros`, `selectors`, `dtoa-short`, `option-ext`; CC-BY-SA — `pt_core_news_sm`, Piper `en_GB-northern_english_male`.

No Ultralytics, YOLO, or other AGPL ML packages were found in any manifest. No FFmpeg binaries are vendored in the repo (only via `av` wheel and external CLI). No Package.swift/Podfile exists.

## 2. Python (uv workspace: `uv.lock`, 168 packages = 165 third-party + 3 first-party)

Root `pyproject.toml` declares no dependencies (workspace only). `worker/pyproject.toml` depends only on first-party `nexus`. First-party (excluded): `nexus` 0.17.0 (`core/src/nexus`, frozen legacy engine), `nexus-platform-server`, `nexus-platform-worker`, plus `platform_core`. Attribution is required for effectively all third-party code (BSD/MIT/Apache require copyright+licence text when redistributed). Python distributions are installed from PyPI by users/CI and not committed to the repo; obligations arise on redistribution of bundles/installers/containers.

### 2.1 Direct dependencies (core + server `pyproject.toml`)

| Name | Version | License | Source | Attribution? | Class / concern for source-available + commercial model |
|---|---|---|---|---|---|
| uvicorn | 0.56.0 | BSD-3-Clause | PyPI | Yes | **LOW** — Permissive; keep copyright/licence text with redistributions. |
| openai | 3.68.0 | Apache-2.0 | PyPI | Yes | **LOW** — Permissive; keep copyright/licence text with redistributions. |
| anthropic | 2.20.0 | Apache Software License | PyPI | Yes | **LOW** — Permissive; keep copyright/licence text with redistributions. |
| tomli_w | 1.2.0 | MIT License | PyPI | Yes | **LOW** — Permissive; keep copyright/licence text with redistributions. |
| psutil | 7.2.2 | BSD-3-Clause | PyPI | Yes | **LOW** — Permissive; keep copyright/licence text with redistributions. |
| python-multipart | 0.0.34 | Apache-2.0 | PyPI | Yes | **LOW** — Permissive; keep copyright/licence text with redistributions. |
| fastembed | 0.9.1 | Apache-2.0 | PyPI | Yes | **LOW** — Permissive; keep copyright/licence text with redistributions. |
| spacy | 3.8.21 | MIT License | PyPI | Yes | **LOW** — Permissive; keep copyright/licence text with redistributions. |
| langdetect | 1.0.9 | Apache Software License | PyPI | Yes | **LOW** — Permissive; keep copyright/licence text with redistributions. |
| en_core_web_sm | 3.8.0 | MIT | github.com/explosion/spacy-models | Yes | **LOW** — Permissive; keep copyright/licence text with redistributions. spaCy English model (MIT). |
| pt_core_news_sm | 3.8.0 | CC BY-SA 4.0 | github.com/explosion/spacy-models | Yes | **REVIEW** — CC BY-SA 4.0 (spaCy Portuguese model; training data UD Bosque etc.). Attribution + ShareAlike on the model/adaptations; downloaded from github.com/explosion/spacy-models, not modified. Confirm whether Nexus redistributes it. |
| faster-whisper | 1.2.1 | MIT License | PyPI | Yes | **LOW** — Permissive; keep copyright/licence text with redistributions. |
| av | 18.1.1 | BSD-3-Clause (PyAV code) + bundled FFmpeg 8.x dylibs incl. libx264 and libx265 | PyPI | Yes + copyleft source obligations | **HIGH RISK** — The macOS wheel in .venv bundles libavcodec/libavformat… plus libx264.165 and libx265.217 (GPL-2.0+ encoders) → the bundled FFmpeg is a GPL build, not LGPL-only. Also libvpx, libdav1d, libopus, libSvtAv1Enc, libvmaf, libwebp (BSD). Wheel does not ship FFmpeg/x264 source or licenses beyond LICENSE.txt. Redistribution implicates GPL/LGPL obligations (source offer, relinking). |
| loom-framework | 0.4.0b2 | BSL-1.1 (Business Source License; metadata says "Free For Educational Use") | git+github.com/NinoCoelho/loom | Yes + copyleft source obligations | **HIGH RISK** — Git dependency (github.com/NinoCoelho/loom, branch main, pinned by uv.lock to 458b7be). Licensor "Nino Coelho" — appears to be the repository owner; confirm same person/entity. Additional Use Grant forbids offering a competing managed/multi-tenant service; converts to Change License on 2040-05-04. Not OSI/permissive; owner can grant/relicense, but a third party receiving Nexus gets only the BSL terms unless a grant is added. |
| mcp | 1.30.0 | MIT License | PyPI | Yes | **LOW** — Permissive; keep copyright/licence text with redistributions. |
| huggingface_hub | 1.33.0 | Apache Software License | PyPI | Yes | **LOW** — Permissive; keep copyright/licence text with redistributions. |
| duckdb | 2.0.1 | MIT License | PyPI | Yes | **LOW** — Permissive; keep copyright/licence text with redistributions. |
| pytz | 2026.6 | MIT License | PyPI | Yes | **LOW** — Permissive; keep copyright/licence text with redistributions. |
| python-dateutil | 4.0.0 | BSD-3-Clause | PyPI | Yes | **LOW** — Permissive; keep copyright/licence text with redistributions. |
| pywebpush | 2.5.0 | MPL-2.0 | PyPI | Yes | **REVIEW** — MPL-2.0. File-level copyleft; used unmodified. |
| cryptography | 51.0.1 | Apache-2.0 OR BSD-3-Clause | PyPI | Yes | **LOW** — Permissive; keep copyright/licence text with redistributions. Dual Apache-2.0 OR BSD-3-Clause — elect either. |
| qrcode | 8.2 | BSD License; Other/Proprietary License | PyPI | Yes | **LOW** — Permissive; keep copyright/licence text with redistributions. Metadata also lists a stray "Other/Proprietary" classifier; LICENSE file is BSD (© Lincoln Loop). |
| rank-bm25 | 0.2.2 | Apache2.0 | PyPI | Yes | **LOW** — Permissive; keep copyright/licence text with redistributions. |
| pypdf | 7.3.1 | BSD-3-Clause | PyPI | Yes | **LOW** — Permissive; keep copyright/licence text with redistributions. |
| piper-tts | 1.9.1 | GPL-3.0-or-later | PyPI | Yes + copyleft source obligations | **HIGH RISK** — Imported in-process by core/src/platform_core/tts/piper.py (`from piper import PiperVoice`); wheel also bundles espeak-ng (GPL-3.0). Strong copyleft: distributing Nexus together with piper-tts, or linking it into a combined work, can force GPL-3.0 on the combination — incompatible with a proprietary/commercial license for that combined work. **Mitigation (2026-12-19): now an optional extra (`uv sync --extra tts`), not a default dependency; a default install contains no GPL code.** Installing it still runs Piper in-process with Nexus, so distributing builds or images that include it remains a question for counsel. |
| num2words | 0.5.14 | GNU Library or Lesser General Public License (LGPL) | PyPI | Yes | **REVIEW** — LGPL (v2.1+). Same LGPL considerations (import, replaceable, notice). |
| Markdown | 3.11.4 | BSD-3-Clause | PyPI | Yes | **LOW** — Permissive; keep copyright/licence text with redistributions. |
| fpdf2 | 2.9.0 | LGPL-3.0-only | PyPI | Yes | **REVIEW** — LGPL-3.0-only. Pure-Python, dynamically imported; LGPL permits use from proprietary code if users can replace the library and LGPL text/notice is shipped. Do not vendor/modify without publishing changes. (Also in skills carousel-pdf-builder, pdf-maker.) |
| watchdog | 7.1.1 | Apache-2.0 | PyPI | Yes | **LOW** — Permissive; keep copyright/licence text with redistributions. |
| websockets | 17.4 | BSD-3-Clause | PyPI | Yes | **LOW** — Permissive; keep copyright/licence text with redistributions. |
| fastapi | 0.168.0 | MIT | PyPI | Yes | **LOW** — Permissive; keep copyright/licence text with redistributions. |
| httpx | 0.29.0 | BSD-3-Clause | PyPI | Yes | **LOW** — Permissive; keep copyright/licence text with redistributions. |
| argon2-cffi | 25.1.0 | MIT | PyPI | Yes | **LOW** — Permissive; keep copyright/licence text with redistributions. |
| PyJWT | 2.15.1 | MIT | PyPI | Yes | **LOW** — Permissive; keep copyright/licence text with redistributions. |
| sentencepiece | 0.2.3 | Apache-2.0 | PyPI | Yes | **LOW** — Permissive; keep copyright/licence text with redistributions. |
| onnxruntime | 1.32.0 | MIT License | PyPI | Yes | **LOW** — Permissive; keep copyright/licence text with redistributions. |
| numpy | 2.5.5 | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 | PyPI | Yes | **LOW** — Permissive; keep copyright/licence text with redistributions. |

Declared in `core/pyproject.toml` / `server/pyproject.toml` (`httpx` also in core dev group). Dev-only group (`pytest`, `pytest-asyncio`, `pytest-timeout`, `httpx`) is permissive (MIT/Apache-2.0).

### 2.2 Transitive dependencies (aggregated)
128 transitive packages (resolved from `.venv`; 4 lock-only Windows packages from registry knowledge).

| License bucket | Count |
|---|---:|
| MIT | 65 |
| BSD | 29 |
| Apache-2.0 | 21 |
| non-permissive (listed below) | 5 |
| mixed/dual permissive (MIT/BSD/Apache/PSF/MIT-CMU/etc.) | 4 |
| PSF | 3 |
| ISC | 1 |

Every non-permissive or unusual transitive package:

| Name | Version | License | Note |
|---|---|---|---|
| certifi | 2026.11.20 | Mozilla Public License 2.0 (MPL 2.0) | MPL-2.0 (Mozilla CA bundle). File-level copyleft; used unmodified. |
| greenlet | 3.5.6 | MIT AND PSF-2.0 | MIT AND PSF-2.0. |
| orjson | 3.13.0 | MPL-2.0 AND (Apache-2.0 OR MIT) | MPL-2.0 AND (Apache-2.0 OR MIT). MPL-2.0 part is file-level; used unmodified (compiled wheel). |
| pillow | 13.0.0 | MIT-CMU | MIT-CMU (HPND-style, permissive). |
| py-vapid | 1.9.6 | MPL-2.0 | MPL-2.0. File-level copyleft; used unmodified. |
| py_rust_stemmers | 0.1.8 | MIT (from LICENSE file; metadata empty) | Metadata license field empty; LICENSE file = MIT © 2024 qdrant → treated LOW (metadata-missing). |
| pytest-timeout | 2.4.0 | DFSG approved; MIT License | dev-only; MIT. |
| regex | 2026.12.10 | Apache-2.0 AND CNRI-Python | Apache-2.0 AND CNRI-Python (permissive). |
| sniffio | 1.3.1 | MIT License; Apache Software License | Dual MIT/Apache-2.0. |
| tld | 0.13.2 | MPL-1.1 OR GPL-2.0-only OR LGPL-2.1-or-later | MPL-1.1 OR GPL-2.0-only OR LGPL-2.1-or-later (tri-license). Elect MPL-1.1 (or LGPL) — never GPL-only; transitive via trafilatura/courlan. |
| tqdm | 4.70.1 | MPL-2.0 AND MIT | MPL-2.0 AND MIT. File-level copyleft; used unmodified. |
| pywin32 | n/a* | PSF-2.0 (custom PSF-style) | Windows only, not in macOS venv; PSF-style licence (registry knowledge). |

Bundled native libraries inside wheels (not separate packages): `av` → FFmpeg + x264/x265 (GPL), libvpx, dav1d, opus, SVT-AV1, libvmaf, libwebp; `pillow` → libjpeg-turbo/libpng/libtiff/freetype/etc. (permissive); `ctranslate2` → OpenMP/oneDNN-type libs; `piper-tts` → espeak-ng (GPL-3.0) + g2pW (Apache-2.0); `onnxruntime`/`numpy` → permissive third-party blobs. A wheel-level SBOM scan (e.g. `syft`) is recommended before any binary redistribution.

### 2.3 Per-skill `requirements.txt` (not locked; installed at skill run time)

| Name | Skill(s) | License | Class | Concern |
|---|---|---|---|---|
| torch | image-generator | Apache-2.0 AND BSD-2/3 AND MIT AND Zlib AND BSL-1.0 AND ISC (PyPI metadata) | **LOW** | Permissive. |
| diffusers | image-generator | Apache-2.0 | **LOW** | Permissive. |
| openpyxl | doc-verify, material-takeoff, xlsx-design | MIT | **LOW** | Permissive. |
| python-docx | docx-design | MIT | **LOW** | Permissive. |
| markitdown[all] | markitdown (+[pptx] in rich-pptx-design) | MIT (markitdown 0.1.10) | **LOW** | Extras ([all]) pull many transitives (e.g. pdfminer, mammoth, pydub, speechrecognition, azure SDKs) — not audited, see UNKNOWN row. |
| ifcopenshell | material-takeoff | LGPL-3.0-or-later | **REVIEW** | LGPL; compiled C++ wheel. User-installed per skill; do not bundle without LGPL compliance. |
| ezdxf | material-takeoff | MIT | **LOW** | Permissive. |
| pymupdf | material-takeoff | AGPL-3.0 OR Artifex commercial | **HIGH RISK** | AGPL-3.0 (network copyleft). Not in any lockfile; only in core/skills/material-takeoff/requirements.txt, installed by the skill at runtime. Importing it in a script that is distributed/served by Nexus can pull AGPL obligations; use only with an Artifex commercial license or replace (pypdf/pdfium/pdfplumber). |
| rapidocr-onnxruntime | ocr | Apache-2.0 (bundled OCR models also Apache-2.0) | **LOW** | Permissive. |
| pdf2image | ocr | MIT (needs poppler binary — GPL, external) | **LOW** | Permissive. |
| pytesseract | ocr | Apache-2.0 (needs tesseract binary — Apache-2.0) | **LOW** | Permissive. |
| python-pptx | rich-pptx-design | MIT | **LOW** | Permissive. |
| webrtcvad | silence-cutter | MIT (bundles Google WebRTC VAD, BSD-3) | **LOW** | Permissive. |
| demucs | voice-isolate | MIT (pulls torch; model weights MIT) | **LOW** | Permissive. |
| scrapling[all] | web-scrape | BSD-3-Clause | **LOW** | Same package as core lock (scrapling 0.5.3); [all] extras may add more (unaudited). |
| *markitdown[all] extras* | markitdown | MIT/BSD/Apache expected; some extras (e.g. SpeechRecognition bundling FLAC) may carry GPL parts — unverified | **UNKNOWN** | Build venv and scan |
| *scrapling[all] extras* | web-scrape | unverified (patchright/playwright Apache-2.0 already in lock) | **UNKNOWN** | Build venv and scan |
| *torch/diffusers/demucs transitives* | image-generator, voice-isolate | Linux torch wheels pull `nvidia-*` CUDA libs (NVIDIA proprietary EULA) and triton | **UNKNOWN** | Platform-dependent |

Also already in the core lock and reused by skills: Pillow, fpdf2 (LGPL), numpy, faster-whisper.

## 3. npm (web, admin, satellite)

All three manifests are `private: true` with no `license` field. Direct deps are listed in full (web); transitive are aggregated.

### 3.1 Direct dependencies

| Name | Version | License | Source | Attribution? | Class / concern |
|---|---|---|---|---|---|
| @fontsource-variable/ibm-plex-sans [web] | 5.3.1 | OFL-1.1 | npmjs.com | Yes | **LOW** — OFL-1.1 font; reproduce copyright + OFL text; fonts bundled into web/satellite builds. |
| @fontsource-variable/inter [web] | 5.3.2 | OFL-1.1 | npmjs.com | Yes | **LOW** — OFL-1.1 font; reproduce copyright + OFL text; fonts bundled into web/satellite builds. |
| @fontsource-variable/newsreader [web] | 5.3.1 | OFL-1.1 | npmjs.com | Yes | **LOW** — OFL-1.1 font; reproduce copyright + OFL text; fonts bundled into web/satellite builds. |
| @fontsource/ibm-plex-mono [web] | 5.3.2 | OFL-1.1 | npmjs.com | Yes | **LOW** — OFL-1.1 font; reproduce copyright + OFL text; fonts bundled into web/satellite builds. |
| @storybook/addon-essentials (dev) [web] | 8.6.14 | MIT | npmjs.com | Yes | **LOW** |
| @storybook/react (dev) [web] | 8.6.19 | MIT | npmjs.com | Yes | **LOW** |
| @storybook/react-vite (dev) [web] | 8.6.19 | MIT | npmjs.com | Yes | **LOW** |
| @tiptap/core [web] | 3.35.2 | MIT | npmjs.com | Yes | **LOW** |
| @tiptap/extension-list [web] | 3.35.2 | MIT | npmjs.com | Yes | **LOW** |
| @tiptap/markdown [web] | 3.35.2 | MIT | npmjs.com | Yes | **LOW** |
| @tiptap/pm [web] | 3.35.2 | MIT | npmjs.com | Yes | **LOW** |
| @tiptap/react [web] | 3.35.2 | MIT | npmjs.com | Yes | **LOW** |
| @tiptap/starter-kit [web] | 3.35.2 | MIT | npmjs.com | Yes | **LOW** |
| @types/d3-force (dev) [web] | 3.0.10 | MIT | npmjs.com | Yes | **LOW** |
| @types/node (dev) [web] | 22.20.8 | MIT | npmjs.com | Yes | **LOW** — Apache-2.0 / MIT, dev-only. |
| @types/qrcode [web] | 1.5.6 | MIT | npmjs.com | Yes | **LOW** |
| @types/react (dev) [web] | 19.3.3 | MIT | npmjs.com | Yes | **LOW** |
| @types/react-dom (dev) [web] | 19.3.0 | MIT | npmjs.com | Yes | **LOW** |
| @types/three (dev) [web] | 0.187.0 | MIT | npmjs.com | Yes | **LOW** |
| @vitejs/plugin-react (dev) [web] | 4.7.0 | MIT | npmjs.com | Yes | **LOW** |
| @xyflow/react [web] | 13.1.0 | MIT | npmjs.com | Yes | **LOW** |
| 3d-force-graph [web] | 1.80.3 | MIT | npmjs.com | Yes | **LOW** |
| d3-force [web] | 3.0.1 | ISC | npmjs.com | Yes | **LOW** |
| lucide-react [web] | 1.91.0 | ISC | npmjs.com | Yes | **LOW** — ISC (+MIT for Feather-derived icons). |
| mermaid [web] | 11.17.2 | MIT | npmjs.com | Yes | **LOW** — MIT; pulls DOMPurify (Apache-2.0 OR MPL-2.0, elect Apache-2.0) and many d3/ISC/MIT libs. |
| playwright-core (dev) [web] | 1.66.0 | Apache-2.0 | npmjs.com | Yes | **LOW** — Apache-2.0 / MIT, dev-only. |
| qrcode [web] | 1.5.4 | MIT | npmjs.com | Yes | **LOW** |
| react [web] | 19.3.1 | MIT | npmjs.com | Yes | **LOW** |
| react-dom [web] | 19.3.1 | MIT | npmjs.com | Yes | **LOW** |
| react-grid-layout [web] | 3.1.0 | MIT | npmjs.com | Yes | **LOW** |
| react-markdown [web] | 10.1.0 | MIT | npmjs.com | Yes | **LOW** |
| recharts [web] | 3.11.3 | MIT | npmjs.com | Yes | **LOW** |
| remark-gfm [web] | 4.0.1 | MIT | npmjs.com | Yes | **LOW** |
| storybook (dev) [web] | 8.6.19 | MIT | npmjs.com | Yes | **LOW** |
| three [web] | 0.187.0 | MIT | npmjs.com | Yes | **LOW** |
| typescript (dev) [web] | 5.9.3 | Apache-2.0 | npmjs.com | Yes | **LOW** — Apache-2.0 / MIT, dev-only. |
| vite (dev) [web] | 6.4.6 | MIT | npmjs.com | Yes | **LOW** |
| @types/react (dev) [admin] | 19.3.3 | MIT | npmjs.com | Yes | **LOW** |
| @types/react-dom (dev) [admin] | 19.3.0 | MIT | npmjs.com | Yes | **LOW** |
| @vitejs/plugin-react (dev) [admin] | 4.7.0 | MIT | npmjs.com | Yes | **LOW** |
| react [admin] | 19.3.1 | MIT | npmjs.com | Yes | **LOW** |
| react-dom [admin] | 19.3.1 | MIT | npmjs.com | Yes | **LOW** |
| typescript (dev) [admin] | 5.9.3 | Apache-2.0 | npmjs.com | Yes | **LOW** — Apache-2.0 / MIT, dev-only. |
| vite (dev) [admin] | 6.4.6 | MIT | npmjs.com | Yes | **LOW** |
| @fontsource-variable/ibm-plex-sans [satellite] | 5.3.1 | OFL-1.1 | npmjs.com | Yes | **LOW** — OFL-1.1 font; reproduce copyright + OFL text; fonts bundled into web/satellite builds. |
| @fontsource-variable/newsreader [satellite] | 5.3.1 | OFL-1.1 | npmjs.com | Yes | **LOW** — OFL-1.1 font; reproduce copyright + OFL text; fonts bundled into web/satellite builds. |
| @fontsource/ibm-plex-mono [satellite] | 5.3.2 | OFL-1.1 | npmjs.com | Yes | **LOW** — OFL-1.1 font; reproduce copyright + OFL text; fonts bundled into web/satellite builds. |
| @tauri-apps/api [satellite] | 2.13.0 | Apache-2.0 OR MIT | npmjs.com | Yes | **LOW** — Apache-2.0 OR MIT (elect either). |
| typescript (dev) [satellite] | 5.9.3 | Apache-2.0 | npmjs.com | Yes | **LOW** — Apache-2.0 / MIT, dev-only. |
| vite (dev) [satellite] | 7.3.8 | MIT | npmjs.com | Yes | **LOW** |

### 3.2 Transitive dependencies (aggregated)

| Lockfile | Entries | License counts |
|---|---:|---|
| web | 618 | MIT: 526, ISC: 57, BSD-3-Clause: 12, Apache-2.0: 6, OFL-1.1: 4, BlueOak-1.0.0: 4, UNKNOWN: 2, BSD-2-Clause: 2, CC-BY-4.0: 1, (MPL-2.0 OR Apache-2.0): 1, Unlicense: 1, 0BSD: 1, MIT AND ISC AND BSD-3-Clause: 1 |
| admin | 119 | MIT: 110, ISC: 5, Apache-2.0: 2, CC-BY-4.0: 1, BSD-3-Clause: 1 |
| satellite | 69 | MIT: 62, OFL-1.1: 3, Apache-2.0 OR MIT: 1, ISC: 1, BSD-3-Clause: 1, Apache-2.0: 1 |

Non-permissive / unusual transitive items:

| Name | Version | License | Lockfile | Note |
|---|---|---|---|---|
| caniuse-lite | 1.0.30001833 | CC-BY-4.0 | web, admin (dev) | **REVIEW** — data from caniuse.com; build-time only (browserslist). Attribution if redistributed; not shipped in bundles. |
| dompurify | 3.5.1 | MPL-2.0 OR Apache-2.0 | web (prod, via mermaid) | LOW if Apache-2.0 elected; no NOTICE file in package. |
| khroma | 2.1.0 | *(no license field)* — LICENSE file: MIT © Fabio Spampinato, Andrew Maney | web (prod, via mermaid) | Metadata-missing, resolved from file → LOW. |
| browser-assert | 1.2.1 | *(no license field)* — LICENSE file: MIT © 2015 Social Ally | web (dev, via storybook) | Metadata-missing, resolved from file → LOW. |
| jackspeak, minipass, package-json-from-dist, path-scurry | various | BlueOak-1.0.0 | web (dev) | Permissive; attribution recommended. |
| victory-vendor | 38.2.0 | MIT AND ISC AND BSD-3-Clause | web (prod, via recharts) | Permissive, multiple notices (d3 forks). |
| @fontsource* | 5.x | OFL-1.1 | web, satellite | Fonts; see §5. |

No GPL/LGPL/AGPL/SSPL/Commons-Clause/Elastic npm packages found. Note `three` (MIT) and `3d-force-graph` (MIT) etc. are permissive. No `sharp`/libvips in lockfiles.

## 4. Rust — `satellite/src-tauri` (`Cargo.toml` + `Cargo.lock`, 622 crates, crate `nexus-satellite`, optional `tauri` feature set)

Direct dependencies (as resolved; several appear in two major versions):

| Name | Version | License | Source | Attribution? | Class |
|---|---|---|---|---|---|
| anyhow | 1.0.105 | MIT OR Apache-2.0 | crates.io | Yes | **LOW** |
| base64 | 0.21.7 | MIT OR Apache-2.0 | crates.io | Yes | **LOW** |
| base64 | 0.23.1 | MIT OR Apache-2.0 | crates.io | Yes | **LOW** |
| chrono | 0.4.46 | MIT OR Apache-2.0 | crates.io | Yes | **LOW** |
| enigo | 0.3.0 | MIT | crates.io | Yes | **LOW** |
| futures-util | 0.3.34 | MIT OR Apache-2.0 | crates.io | Yes | **LOW** |
| image | 0.25.10 | MIT OR Apache-2.0 | crates.io | Yes | **LOW** |
| keyring | 3.6.3 | MIT OR Apache-2.0 | crates.io | Yes | **LOW** |
| libc | 0.2.191 | MIT OR Apache-2.0 | crates.io | Yes | **LOW** |
| objc2 | 0.5.3 | MIT | crates.io | Yes | **LOW** |
| objc2 | 0.6.5 | MIT | crates.io | Yes | **LOW** |
| objc2-app-kit | 0.2.2 | MIT | crates.io | Yes | **LOW** |
| objc2-app-kit | 0.3.2 | Zlib OR Apache-2.0 OR MIT | crates.io | Yes | **LOW** |
| rand | 0.9.5 | MIT OR Apache-2.0 | crates.io | Yes | **LOW** |
| rand | 0.10.5 | MIT OR Apache-2.0 | crates.io | Yes | **LOW** |
| regex | 1.13.2 | MIT OR Apache-2.0 | crates.io | Yes | **LOW** |
| reqwest | 0.13.5 | MIT OR Apache-2.0 | crates.io | Yes | **LOW** |
| ring | 0.17.14 | Apache-2.0 AND ISC | crates.io | Yes | **LOW** |
| rustls | 0.23.49 | Apache-2.0 OR ISC OR MIT | crates.io | Yes | **LOW** |
| rustls-pemfile | 2.2.0 | Apache-2.0 OR ISC OR MIT | crates.io | Yes | **LOW** |
| serde | 1.0.230 | MIT OR Apache-2.0 | crates.io | Yes | **LOW** |
| serde_json | 1.0.157 | MIT OR Apache-2.0 | crates.io | Yes | **LOW** |
| sha2 | 0.11.3 | MIT OR Apache-2.0 | crates.io | Yes | **LOW** |
| sysinfo | 0.40.5 | MIT | crates.io | Yes | **LOW** |
| tauri | 2.13.1 | Apache-2.0 OR MIT | crates.io | Yes | **LOW** |
| tauri-build | 2.8.1 | Apache-2.0 OR MIT | crates.io | Yes | **LOW** |
| tauri-plugin-autostart | 2.7.0 | Apache-2.0 OR MIT | crates.io | Yes | **LOW** |
| tauri-plugin-deep-link | 2.6.3 | Apache-2.0 OR MIT | crates.io | Yes | **LOW** |
| tauri-plugin-dialog | 2.9.0 | Apache-2.0 OR MIT | crates.io | Yes | **LOW** |
| tauri-plugin-global-shortcut | 2.4.1 | Apache-2.0 OR MIT | crates.io | Yes | **LOW** |
| tauri-plugin-notification | 2.8.1 | Apache-2.0 OR MIT | crates.io | Yes | **LOW** |
| tauri-plugin-single-instance | 2.5.5 | Apache-2.0 OR MIT | crates.io | Yes | **LOW** |
| tempfile | 3.27.0 | MIT OR Apache-2.0 | crates.io | Yes | **LOW** |
| thiserror | 1.0.69 | MIT OR Apache-2.0 | crates.io | Yes | **LOW** |
| thiserror | 2.0.21 | MIT OR Apache-2.0 | crates.io | Yes | **LOW** |
| tokio | 1.54.2 | MIT | crates.io | Yes | **LOW** |
| tokio-rustls | 0.26.6 | MIT OR Apache-2.0 | crates.io | Yes | **LOW** |
| tokio-tungstenite | 0.29.0 | MIT | crates.io | Yes | **LOW** |
| url | 2.5.9 | MIT OR Apache-2.0 | crates.io | Yes | **LOW** |
| uuid | 1.29.3 | Apache-2.0 OR MIT | crates.io | Yes | **LOW** |
| windows-sys | 0.45.0 | MIT OR Apache-2.0 | crates.io | Yes | **LOW** |
| windows-sys | 0.52.0 | MIT OR Apache-2.0 | crates.io | Yes | **LOW** |
| windows-sys | 0.59.0 | MIT OR Apache-2.0 | crates.io | Yes | **LOW** |
| windows-sys | 0.61.2 | MIT OR Apache-2.0 | crates.io | Yes | **LOW** |
| windows-sys | 0.101.0 | MIT OR Apache-2.0 | crates.io | Yes | **LOW** |
| x509-parser | 0.18.1 | MIT OR Apache-2.0 | crates.io | Yes | **LOW** |
| xcap | 0.10.1 | Apache-2.0 | crates.io | Yes | **LOW** |

Transitive crates: 614 LOW (permissive: MIT/Apache-2.0/Zlib/ISC/BSD/Unicode-3.0/Unlicense/CC0 combinations; dual-licensed crates elect MIT/Apache-2.0) and 8 REVIEW:

| Name | Version | License | Note |
|---|---|---|---|
| cssparser | 0.38.0 | MPL-2.0 | MPL-2.0 file-level copyleft (via Tauri/kuchikiki CSS stack or dirs); unmodified, pulled in only with the `tauri` feature |
| cssparser-macros | 0.7.1 | MPL-2.0 | MPL-2.0 file-level copyleft (via Tauri/kuchikiki CSS stack or dirs); unmodified, pulled in only with the `tauri` feature |
| dtoa-short | 0.3.5 | MPL-2.0 | MPL-2.0 file-level copyleft (via Tauri/kuchikiki CSS stack or dirs); unmodified, pulled in only with the `tauri` feature |
| option-ext | 0.2.0 | MPL-2.0 | MPL-2.0 file-level copyleft (via Tauri/kuchikiki CSS stack or dirs); unmodified, pulled in only with the `tauri` feature |
| selectors | 0.41.0 | MPL-2.0 | MPL-2.0 file-level copyleft (via Tauri/kuchikiki CSS stack or dirs); unmodified, pulled in only with the `tauri` feature |
| webpki-root-certs | 1.0.12 | CDLA-Permissive-2.0 | Permissive data licence (Mozilla CA roots); attribution |
| webpki-roots | 0.26.11 | CDLA-Permissive-2.0 | Permissive data licence (Mozilla CA roots); attribution |
| webpki-roots | 1.0.12 | CDLA-Permissive-2.0 | Permissive data licence (Mozilla CA roots); attribution |

Also `r-efi` 5.3.0/7.2.0: `MIT OR Apache-2.0 OR LGPL-2.1-or-later` (elect MIT; UEFI-only, not used on macOS/Linux). `ring` is Apache-2.0 AND ISC (+ OpenSSL-derived/BoringSSL notices in its LICENSE — keep). Linux builds dynamically link system WebKitGTK/GTK3 (LGPL) — see §5. macOS DMG uses system WebKit.

## 5. Vendored / bundled third-party, models, fonts, tools

### 5.1 Vendored files, fonts, models, assets

| Name | Version | License | Source/location | Attribution? | Class | Concern |
|---|---|---|---|---|---|---|
| marked.min.js | 12.0.2 | MIT | chrome/vendor/marked.min.js | Yes (copyright + MIT text) | **LOW** | Header notice preserved in file; also inside tracked chrome/dist zips. |
| mermaid.min.js (iOS bundle) | 11.17.2 | MIT (mermaid) + embedded deps: DOMPurify 3.4.12 (Apache-2.0 OR MPL-2.0), d3/dagre/cytoscape/khroma etc. (ISC/MIT/BSD), Underscore (MIT), bezier-easing (MIT), others | ios/Nexus/Resources/Mermaid/mermaid.min.js (3.5 MB, esbuild bundle) | Yes — every bundled dep's copyright/licence text (only a few @license headers survive minification) | **REVIEW** | No iOS acknowledgements/licence screen or LICENSE copy shipped with the bundle was found. DOMPurify has no NOTICE file (LICENSE = Apache-2.0, LICENSE-MPL = MPL-2.0; elect Apache-2.0). Regenerate bundle with a license report or ship an acknowledgements file. |
| Newsreader (TTF ×4, woff2) | 2020 | OFL-1.1 | ios/Nexus/Resources/Fonts/*.ttf; chrome/fonts/newsreader-*.woff2; brand/fonts/newsreader-italic.woff2 | Yes — OFL text + copyright with any redistribution | **LOW** | OFL text present only in chrome/fonts/LICENSE-Newsreader.txt; add copies for ios/ and brand/. Font may not be sold standalone. |
| IBM Plex Sans (woff2 + npm fontsource) | 2019 | OFL-1.1 | chrome/fonts/ibm-plex-sans-latin-wght-normal.woff2; @fontsource-variable/ibm-plex-sans | Yes | **LOW** | OFL text present in chrome/fonts/LICENSE-IBMPlexSans.txt. |
| IBM Plex Mono (npm fontsource) | 2017 | OFL-1.1 | @fontsource/ibm-plex-mono (web, satellite) | Yes | **LOW** | — |
| Inter (woff2 in storybook-static + npm fontsource) | 2016 | OFL-1.1 | @fontsource-variable/inter (web); web/storybook-static/assets/inter-*.woff2 | Yes | **LOW** | — |
| Nunito Sans (woff2 in storybook-static) | — | OFL-1.1 | web/storybook-static/nunito-sans-*.woff2 (Storybook UI font) | Yes | **LOW** | Ships only because the Storybook build output is tracked. |
| web/storybook-static (tracked build output, 63 files, 5.1 MB) | Storybook 8.6.x | MIT (Storybook) + bundled React/Emotion/etc. (MIT) + OFL fonts | web/storybook-static/ | Yes — bundled JS lacks per-dependency licence files | **REVIEW** | Generated artifact committed to git: third-party code in minified form without notices. Recommend untracking (.gitignore) and regenerating, or adding a licence report, before public release. |
| chrome/dist/*.zip + unpacked | 1.0.0/1.0.1 | contains marked (MIT), Plex/Newsreader (OFL) | chrome/dist/ | Yes | **REVIEW** | Tracked build outputs duplicating vendored files; ensure licence files included inside the zips. |
| heygen-skills | — | MIT | core/skills/heygen-skills/ (has LICENSE) | Yes (LICENSE kept in tree) | **REVIEW** | Copied upstream skill (https://github.com/heygen-com/openclaw-plugin-heygen referenced). Includes HeyGen logo/PRISM_ORB assets: MIT covers copyright, not trademarks. Confirm HeyGen branding/terms of use for the HeyGen API itself (service ToS, not code licence). |
| rich-pptx-design — ideas from siril9/presentation-skill & EveryInc/hands-on-deck | — | MIT (upstreams) | core/skills/rich-pptx-design/THIRD_PARTY_NOTICES.md | Courtesy attribution (no code copied per notice) | **LOW** | Notice already in repo; owner should confirm no code was copied. |
| spawn-router (DeBERTa-v3-small, int8 ONNX) + tokenizer | revision pinned in model_fetch.py | Apache-2.0 (HF card); base microsoft/deberta-v3-small is MIT | downloaded at runtime from huggingface.co/afterbuild/spawn-router | Apache-2.0: ship LICENSE/NOTICE (downloaded with the weights) | **REVIEW** | Training-data provenance caveats in docs/naie-classifier.md (SWE-bench paraphrases, datasets with `license: other`/none). Model card says Apache-2.0 but upstream data terms unverified. |
| paraphrase-multilingual-MiniLM-L12-v2 (embeddings) | — | Apache-2.0 (HF card) | sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2 via fastembed, runtime download | Apache-2.0 notice | **LOW** | — |
| faster-whisper-base (CTranslate2 weights of OpenAI Whisper) | — | MIT (HF card Systran/faster-whisper-base; Whisper MIT) | runtime download via faster-whisper | MIT notice | **LOW** | Model size configurable (tiny…large-v3); same MIT licence family. |
| Piper voice en_GB-northern_english_male-medium | — | CC-BY-SA 4.0 (dataset OpenSLR 83) | rhasspy/piper-voices, runtime download (tts/voice_setup.py) | Yes — attribution + ShareAlike for adaptations | **REVIEW** | Default voice. Not redistributed in repo; attribution needed in product credits. |
| Piper voice pt_BR-faber-medium | — | CC0 (dataset) | rhasspy/piper-voices, runtime download | No | **LOW** | Fine-tuned from Hi-Fi TTS voice (CC-BY 4.0 base per upstream card — verify attribution). |
| Other Piper voices (user-selectable catalog) | — | varies per voice (some CC-BY-NC / non-commercial) | rhasspy/piper-voices voices.json | varies | **REVIEW** | Catalog is open-ended; a commercial product must filter or warn on non-commercial voices. |
| App icons / brand marks ("n." icon: web, admin, chrome, satellite, ios) | — | Nexus original per commit 5143f51 (owner to confirm) | web/public, chrome/icons, satellite/src-tauri/icons, ios assets | — | **LOW** | Provenance not machine-verifiable; confirm no stock/AI-generated third-party sources. lucide-react icons (ISC, with MIT for Feather-derived icons) are an npm dependency. |
| WebKitGTK + GTK3 (Linux satellite runtime) | system | LGPL-2.1+ (WebKitGTK: LGPL-2/BSD mix; GTK: LGPL-2.1+) | dynamically linked system libs (libwebkit2gtk-4.1, libgtk-3); satellite/README.md | LGPL notice if distributing them; not bundled | **REVIEW** | Satellite Linux binary links dynamically (user installs libs) — LGPL-compatible with proprietary app. Do not bundle/static-link them. |

iOS (`ios/project.yml`, Xcode project): no SPM/CocoaPods dependencies; only Apple SDKs plus the vendored mermaid bundle and Newsreader fonts above.

### 5.2 External tools referenced by bundled skills (invoked as separate processes / user-installed; not redistributed)

| Tool | License | Class | Concern |
|---|---|---|---|
| Remotion (video-editor skill) | source-available: free only for individuals/companies ≤3 people; paid Company License otherwise (also Remotion Lambda) | **HIGH RISK** | Only referenced in core/skills/video-editor/SKILL.md; installed by the skill at run time via npm, never in a manifest or lockfile. Nexus commercial customers would need their own Remotion licence. Hyperframes (Apache-2.0) is the alternative skill. |
| Hyperframes (npm `hyperframes` 0.10.x) | Apache-2.0 (HeyGen) | **LOW** | npx at runtime; not bundled. |
| ffmpeg / ffprobe | LGPL-2.1+ or GPL-2+/3 depending on build (x264/x265 ⇒ GPL) | **REVIEW** | External binary invoked by skills hyperframes, markitdown, video-caption-writer, silence-cutter, voice-isolate, video-editor, cron-jobs-checker (user-installed via brew/apt). Do not bundle. |
| poppler / pdftoppm | GPL-2.0-or-later / GPL-3.0 | **REVIEW** | External binary (doc-verify, ocr, pdf2image); subprocess only. |
| pandoc | GPL-2.0-or-later | **REVIEW** | External binary (docx-design); subprocess only. |
| LibreOffice (soffice) | MPL-2.0 / LGPL-3.0+ | **REVIEW** | External binary (docx-design, doc-verify); subprocess only. |
| QCAD (dwg2svg, optional) | GPL-3.0 (Community Edition; commercial Pro available) | **REVIEW** | Optional DWG fallback in material-takeoff; subprocess only. |
| Graphviz (dot) | EPL-1.0 / CPL | **REVIEW** | External binary (diagram-maker). |
| Tesseract OCR | Apache-2.0 | **LOW** | External binary (ocr, markitdown). |
| @mermaid-js/mermaid-cli (mmdc) | MIT (needs Chrome/Chromium) | **LOW** | Global npm install by skill diagram-maker. |
| PptxGenJS 4.x | MIT | **LOW** | System dependency of rich-pptx-design (npm). |

### 5.3 Skills copied from external projects

Only `core/skills/heygen-skills` is a copied upstream tree (MIT, LICENSE present). `core/skills/rich-pptx-design/THIRD_PARTY_NOTICES.md` credits MIT projects as *inspiration only*. No other `core/skills/*` directory contains a LICENSE/NOTICE or an upstream-copy marker; authors of skill text should confirm originality for any skill derived from external prompts.

## 6. Recommended actions before public / commercial release

1. Decide on **piper-tts** (GPL-3.0) and **PyAV's GPL FFmpeg build** — the two items that can contaminate a proprietary distribution; isolate in a subprocess or replace.
2. Resolve **loom-framework** BSL-1.1 grant vs. commercial model (owner-as-licensor; ensure users can fetch it, pin the revision).
3. Remove/replace **pymupdf** from `material-takeoff`, and caveat **Remotion** in `video-editor`.
4. Untrack or add notices for `web/storybook-static` and `chrome/dist`; add OFL texts next to `ios/Nexus/Resources/Fonts` and `brand/fonts`; add an acknowledgements screen/file for the iOS mermaid bundle and shipped Python/JS/Rust components.
5. Build and scan each skill venv (`markitdown[all]`, `scrapling[all]`, torch stack) and Piper voice catalog.
6. Add LGPL/MPL compliance notes (replaceability of fpdf2/num2words; unmodified MPL files) to release documentation; keep `THIRD_PARTY.md` in sync (suggest CI: `pip-licenses`, `license-checker`, `cargo-deny`).
7. Add a root `LICENSE`/`NOTICE` as final (currently draft, untracked); get counsel review.
