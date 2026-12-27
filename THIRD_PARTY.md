# THIRD_PARTY.md

**Not legal advice.** Maintained alongside `docs/legal/DEPENDENCY-LICENSE-AUDIT.md`, which contains the full inventory, versions, license classes and risk notes. Last updated 2026-12-18.

## 1. Nexus original code

Nexus (the platform core `core/src/platform_core/`, the frozen legacy engine `core/src/nexus/`, gateway `server/`, worker `worker/`, web UI `web/`, admin `admin/`, Chrome extension `chrome/` first-party files, iOS app `ios/` first-party files, satellite `satellite/` first-party files, bundled first-party skills in `core/skills/`, documentation, and brand assets) is:

> Copyright © 2026 Idemir Dias Coelho. All rights reserved.

It is source-available software provided under the Nexus Community License — see [`LICENSE`](LICENSE) (currently a draft pending legal review), [`NOTICE`](NOTICE) and [`COMMERCIAL.md`](COMMERCIAL.md). Nexus is **not** open source software. Nothing in this file grants any right in Nexus itself.

## 2. Third-party components

The components below are **not** owned by the Nexus author. They remain the property of their respective authors and are licensed to you under their own license terms, which are **not** replaced or modified by the Nexus license. Where Nexus redistributes or bundles third-party code, the copyright notices and license texts required by those licenses are reproduced or referenced here. Components that Nexus merely downloads or installs at run time (Python/npm/Rust packages from public registries, AI model weights, voice files, external CLI tools) are listed for transparency; their license files travel with the packages themselves (`dist-info/licenses`, `node_modules/*/LICENSE`, crates' LICENSE files) and must be preserved in any redistribution.

Licence families used: MIT, BSD-2/3-Clause, Apache-2.0, ISC, PSF-2.0, MPL-2.0, LGPL, GPL-3.0, CC-BY-SA 4.0, SIL OFL-1.1, BSL-1.1. Full texts: MIT/BSD/ISC — in each package's license file; Apache-2.0 — https://www.apache.org/licenses/LICENSE-2.0; MPL-2.0 — https://www.mozilla.org/MPL/2.0/; LGPL-3.0 / GPL-3.0 — https://www.gnu.org/licenses/; OFL-1.1 — https://openfontlicense.org (also `chrome/fonts/LICENSE-*.txt`); CC-BY-SA 4.0 — https://creativecommons.org/licenses/by-sa/4.0/.

### 2.1 Bundled / vendored in this repository

#### marked 12.0.2 — `chrome/vendor/marked.min.js` (also inside `chrome/dist/`)
MIT License. Copyright (c) 2011-2024, Christopher Jeffrey. Source: https://github.com/markedjs/marked

#### Mermaid 11.17.2 and embedded dependencies — `ios/Nexus/Resources/Mermaid/mermaid.min.js`
Mermaid: MIT License, Copyright (c) 2014 - 2022 Knut Sveidqvist. Source: https://github.com/mermaid-js/mermaid
The minified bundle embeds further third-party code, including:
- **DOMPurify 3.4.12** — "(c) Cure53 and other contributors", released under the Apache License 2.0 (dual-licensed Apache-2.0 / MPL-2.0; Nexus elects Apache-2.0). The DOMPurify distribution contains no separate NOTICE file; its `LICENSE` (Apache-2.0 text) and `LICENSE-MPL` apply. Source: https://github.com/cure53/DOMPurify
- Underscore/Backbone-derived code — Copyright Jeremy Ashkenas, DocumentCloud and Investigative Reporters & Editors (MIT); code under "Copyright OpenJS Foundation and other contributors" (MIT); bezier-easing — Copyright Gaëtan Renaudeau (MIT); Copyright (c) 2013-2014 Ralf S. Engelschall (MIT); and d3 / dagre / cytoscape / khroma / other Mermaid dependencies under ISC / MIT / BSD terms.
*Note for maintainers:* individual licence texts of all bundled modules should be shipped in the iOS app's acknowledgements (see audit §5.1).

#### Fonts (SIL Open Font License 1.1)
- **Newsreader** — Copyright 2020 The Newsreader Project Authors (http://github.com/productiontype/Newsreader). Files: `ios/Nexus/Resources/Fonts/*.ttf`, `chrome/fonts/newsreader-*.woff2`, `brand/fonts/newsreader-italic.woff2`, npm `@fontsource-variable/newsreader`.
- **IBM Plex Sans** — Copyright 2019 IBM Corp. All rights reserved. Files: `chrome/fonts/ibm-plex-sans-latin-wght-normal.woff2`, npm `@fontsource-variable/ibm-plex-sans`.
- **IBM Plex Mono** — Copyright 2017 IBM Corp. All rights reserved. npm `@fontsource/ibm-plex-mono`.
- **Inter** — Copyright 2016 The Inter Project Authors (https://github.com/rsms/inter). npm `@fontsource-variable/inter`; woff2 files in `web/storybook-static/assets/`.
- **Nunito Sans** — Copyright The Nunito Sans Project Authors (https://github.com/googlefonts/nunito). Files in `web/storybook-static/` (Storybook UI font).

These fonts are licensed under the SIL Open Font License, Version 1.1 (http://scripts.sil.org/OFL). The Font Software may be used, studied, modified and redistributed freely as long as it is not sold by itself, the copyright notice and licence are preserved, and modified versions do not use any Reserved Font Name. The full OFL text is in `chrome/fonts/LICENSE-Newsreader.txt` and `chrome/fonts/LICENSE-IBMPlexSans.txt`; font files in other directories are covered by the same terms.

#### Storybook build output — `web/storybook-static/`
Generated by Storybook 8.6.x (MIT, Copyright (c) Storybook contributors, https://github.com/storybookjs/storybook), bundling React, Emotion and other MIT/ISC/BSD/Apache-2.0 packages plus the Inter and Nunito Sans fonts above. Third-party licences are those of the respective npm packages (see lockfile `web/package-lock.json`).

#### HeyGen skills — `core/skills/heygen-skills/`
MIT License, Copyright (c) 2026 HeyGen. The upstream `LICENSE` is kept in that directory. HeyGen names, logos and brand assets in that directory are trademarks of HeyGen and are not licensed by the MIT licence.

#### Courtesy attributions — `core/skills/rich-pptx-design/`
Ideas studied and reimplemented (no code copied, per `THIRD_PARTY_NOTICES.md`) from siril9/presentation-skill (MIT, © Siril Sengolraj) and EveryInc/hands-on-deck (MIT, © Every Consulting). Generation engine PptxGenJS (MIT) is a system dependency, not bundled.

### 2.2 AI models and data downloaded at run time (not stored in the repository)
| Component | License | Holder / source |
|---|---|---|
| spawn-router (DeBERTa-v3-small, int8 ONNX; used by `server/src/nexus_platform_server/classifier.py`) | Apache-2.0 (LICENSE/NOTICE downloaded with the weights and must be kept); base model microsoft/deberta-v3-small is MIT | huggingface.co/afterbuild/spawn-router; base © Microsoft. Training-data provenance caveats: `docs/naie-classifier.md`. |
| paraphrase-multilingual-MiniLM-L12-v2 | Apache-2.0 | sentence-transformers / UKP Lab — huggingface.co/sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2 |
| faster-whisper models (default `base`) | MIT | OpenAI Whisper; CTranslate2 conversion by SYSTRAN — huggingface.co/Systran |
| Piper voice `en_GB-northern_english_male-medium` | CC-BY-SA 4.0 (dataset OpenSLR 83) — attribution and ShareAlike apply | huggingface.co/rhasspy/piper-voices |
| Piper voice `pt_BR-faber-medium` | CC0 (dataset); fine-tuned from a Hi-Fi TTS voice | huggingface.co/rhasspy/piper-voices |
| spaCy `en_core_web_sm` 3.8.0 / `pt_core_news_sm` 3.8.0 | MIT / CC BY-SA 4.0 | Explosion — github.com/explosion/spacy-models |
| Qwen3.5 4B / 9B, Qwen4 35B-A3B (MLX conversions; standalone Mac app, downloaded on request) | Apache-2.0 | Alibaba Cloud (Qwen); conversions by mlx-community — huggingface.co/mlx-community |
| Gemma 4 26B-A4B (MLX conversion; standalone Mac app, downloaded on request) | Apache-2.0 | Google; conversion by mlx-community — huggingface.co/mlx-community |
| LFM2.5 8B-A1B (MLX; standalone Mac app, downloaded on request) | LFM Open License v1.0 — commercial use not covered for entities with annual revenue of US$ 10 million or more | Liquid AI — huggingface.co/LiquidAI |

Other Piper voices selectable by users carry their own licences (some non-commercial).

### 2.3 Components with copyleft or special terms (notice required)
| Component | License | Notes |
|---|---|---|
| piper-tts 1.9.1 | GPL-3.0-or-later (© The Home Assistant Authors; bundles espeak-ng GPL-3.0 and g2pW Apache-2.0) | https://github.com/OHF-voice/piper1-gpl — see audit; source available from upstream. **Optional extra (`tts`), not installed by default.** |
| PyAV `av` 18.1.1 wheels | BSD-3-Clause; bundle FFmpeg (LGPL-2.1+/GPL-2+ with x264/x265), libvpx, dav1d, opus, SVT-AV1, libvmaf, libwebp | https://github.com/PyAV-Org/PyAV · https://ffmpeg.org — source for bundled FFmpeg/x264/x265 available from the respective projects. |
| fpdf2 | LGPL-3.0-only | https://github.com/py-pdf/fpdf2 |
| num2words | LGPL-2.1-or-later | https://github.com/savoirfairelinux/num2words |
| certifi, orjson, py-vapid, pywebpush, tqdm, tld | MPL-2.0 (tld: MPL-1.1 OR GPL-2.0 OR LGPL-2.1+, MPL elected) | Used unmodified; MPL source is available from upstream. |
| loom-framework 0.4.0b2 | Business Source License 1.1 (Licensor: Nino Coelho; Change Date 2040-05-04) | https://github.com/NinoCoelho/loom |
| Rust: cssparser, cssparser-macros, selectors, dtoa-short, option-ext | MPL-2.0 | Unmodified, via Tauri / dirs. |
| Rust: webpki-roots, webpki-root-certs | CDLA-Permissive-2.0 | Mozilla CA data. |
| WebKitGTK, GTK3 (Linux satellite runtime) | LGPL-2.1+ | Dynamically linked system libraries, not distributed by Nexus. |

### 2.4 Direct dependencies — Python (`uv.lock`, workspace `core` + `server`)
Versions per `uv.lock`. Licenses are the package-declared ones; all copyright notices belong to the listed holders. Where no holder is shown, "© the package's authors" applies (see the package license file).

| Package | Version | License | Copyright holder | Source |
|---|---|---|---|---|
| uvicorn | 0.56.0 | BSD-3-Clause | Encode OSS Ltd. | https://pypi.org/project/uvicorn/ |
| openai | 3.68.0 | Apache-2.0 | OpenAI | https://pypi.org/project/openai/ |
| anthropic | 2.20.0 | Apache Software License | Anthropic, PBC | https://pypi.org/project/anthropic/ |
| tomli_w | 1.2.0 | MIT License | Taneli Hukkinen | https://pypi.org/project/tomli_w/ |
| psutil | 7.2.2 | BSD-3-Clause | Jay Loden, Dave Daeschler, Giampaolo Rodola | https://pypi.org/project/psutil/ |
| python-multipart | 0.0.34 | Apache-2.0 | package authors | https://pypi.org/project/python-multipart/ |
| fastembed | 0.9.1 | Apache-2.0 | Qdrant Solutions GmbH | https://pypi.org/project/fastembed/ |
| spacy | 3.8.21 | MIT License | ExplosionAI GmbH, spaCy GmbH, Matthew Honnibal | https://pypi.org/project/spacy/ |
| langdetect | 1.0.9 | Apache Software License | Michal "Mimino" Danilak | https://pypi.org/project/langdetect/ |
| en_core_web_sm | 3.8.0 | MIT | ExplosionAI GmbH | https://github.com/explosion/spacy-models |
| pt_core_news_sm | 3.8.0 | CC BY-SA 4.0 | Explosion (data: UD Portuguese Bosque et al.) | https://github.com/explosion/spacy-models |
| faster-whisper | 1.2.1 | MIT License | SYSTRAN | https://pypi.org/project/faster-whisper/ |
| av | 18.1.1 | BSD-3-Clause | PyAV contributors (Mike Boers et al.) | https://pypi.org/project/av/ |
| loom-framework | 0.4.0b2 | BSL-1.1 | Nino Coelho / Loom Contributors | https://github.com/NinoCoelho/loom |
| mcp | 1.30.0 | MIT License | Anthropic, PBC | https://pypi.org/project/mcp/ |
| huggingface_hub | 1.33.0 | Apache Software License | package authors | https://pypi.org/project/huggingface_hub/ |
| duckdb | 2.0.1 | MIT License | Stichting DuckDB Foundation | https://pypi.org/project/duckdb/ |
| pytz | 2026.6 | MIT License | Stuart Bishop | https://pypi.org/project/pytz/ |
| python-dateutil | 4.0.0 | BSD-3-Clause | Paul Ganssle and dateutil contributors | https://pypi.org/project/python-dateutil/ |
| pywebpush | 2.5.0 | MPL-2.0 | package authors | https://pypi.org/project/pywebpush/ |
| cryptography | 51.0.1 | Apache-2.0 OR BSD-3-Clause | package authors | https://pypi.org/project/cryptography/ |
| qrcode | 8.2 | BSD License; Other/Proprietary License | Lincoln Loop | https://pypi.org/project/qrcode/ |
| rank-bm25 | 0.2.2 | Apache2.0 | package authors | https://pypi.org/project/rank-bm25/ |
| pypdf | 7.3.1 | BSD-3-Clause | Mathieu Fenniak and pypdf contributors | https://pypi.org/project/pypdf/ |
| piper-tts | 1.9.1 | GPL-3.0-or-later | The Home Assistant Authors (OHF-Voice/piper1-gpl) | https://pypi.org/project/piper-tts/ (optional extra) |
| num2words | 0.5.14 | GNU Library or Lesser General Public License (LGPL) | num2words contributors (Taro Ogawa, Savoir-faire Linux, others) | https://pypi.org/project/num2words/ |
| Markdown | 3.11.4 | BSD-3-Clause | The Python Markdown Project | https://pypi.org/project/Markdown/ |
| fpdf2 | 2.9.0 | LGPL-3.0-only | fpdf2 contributors (Olivier Plathey, Mariano Reingart, others) | https://pypi.org/project/fpdf2/ |
| watchdog | 7.1.1 | Apache-2.0 | Mickaël Schoentgen & contributors | https://pypi.org/project/watchdog/ |
| websockets | 17.4 | BSD-3-Clause | package authors | https://pypi.org/project/websockets/ |
| fastapi | 0.168.0 | MIT | Sebastián Ramírez | https://pypi.org/project/fastapi/ |
| httpx | 0.29.0 | BSD-3-Clause | Encode OSS Ltd. | https://pypi.org/project/httpx/ |
| argon2-cffi | 25.1.0 | MIT | Hynek Schlawack and contributors | https://pypi.org/project/argon2-cffi/ |
| PyJWT | 2.15.1 | MIT | José Padilla | https://pypi.org/project/PyJWT/ |
| sentencepiece | 0.2.3 | Apache-2.0 | package authors | https://pypi.org/project/sentencepiece/ |
| onnxruntime | 1.32.0 | MIT License | package authors | https://pypi.org/project/onnxruntime/ |
| numpy | 2.5.5 | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 | NumPy Developers | https://pypi.org/project/numpy/ |

Per-skill optional Python packages (not installed by default; see audit §2.3): torch, diffusers, Pillow, openpyxl, python-docx, markitdown, ifcopenshell (LGPL-3.0), ezdxf, **pymupdf (AGPL-3.0 — not bundled)**, rapidocr-onnxruntime, pdf2image, pytesseract, python-pptx, webrtcvad, demucs, scrapling.

Transitive Python packages (~127): 100% listed in `uv.lock`; their licenses (MIT, BSD, Apache-2.0, PSF, ISC and the MPL/LGPL items above) are in each package's `dist-info/licenses`.

#### MLX engine of the standalone Mac app (`satellite/mlx/requirements.txt`, not in `uv.lock`)
| Package | Version | License | Copyright holder | Source |
|---|---|---|---|---|
| mlx, mlx-metal | 0.33.0 | MIT | Apple Inc. | https://pypi.org/project/mlx/ |
| mlx-lm | 0.32.2, plus commit c5e2f287 with `satellite/mlx/quantized-ngram.patch` | MIT | Apple Inc. | https://github.com/ml-explore/mlx-lm |
| transformers | 5.27.1 | Apache-2.0 | The Hugging Face team | https://pypi.org/project/transformers/ |

Their dependencies are under MIT, BSD, Apache-2.0, ISC, PSF-2.0, CNRI-Python and MPL-2.0 (tqdm, unmodified). The license
files travel with each package in `Resources/platform/mlx`.

### 2.5 Direct dependencies — npm (`web`, `admin`, `satellite`)
| Package | Version | License | Copyright holder | Source |
|---|---|---|---|---|
| @fontsource-variable/ibm-plex-sans | 5.3.1 | OFL-1.1 | Fontsource; font authors as above | https://www.npmjs.com/package/@fontsource-variable/ibm-plex-sans |
| @fontsource-variable/inter | 5.3.2 | OFL-1.1 | Fontsource; font authors as above | https://www.npmjs.com/package/@fontsource-variable/inter |
| @fontsource-variable/newsreader | 5.3.1 | OFL-1.1 | Fontsource; font authors as above | https://www.npmjs.com/package/@fontsource-variable/newsreader |
| @fontsource/ibm-plex-mono | 5.3.2 | OFL-1.1 | Fontsource; font authors as above | https://www.npmjs.com/package/@fontsource/ibm-plex-mono |
| @storybook/addon-essentials | 8.6.14 | MIT | Storybook contributors | https://www.npmjs.com/package/@storybook/addon-essentials |
| @storybook/react | 8.6.19 | MIT | Storybook contributors | https://www.npmjs.com/package/@storybook/react |
| @storybook/react-vite | 8.6.19 | MIT | Storybook contributors | https://www.npmjs.com/package/@storybook/react-vite |
| @tiptap/core | 3.35.2 | MIT | Tiptap GmbH | https://www.npmjs.com/package/@tiptap/core |
| @tiptap/extension-list | 3.35.2 | MIT | Tiptap GmbH | https://www.npmjs.com/package/@tiptap/extension-list |
| @tiptap/markdown | 3.35.2 | MIT | Tiptap GmbH | https://www.npmjs.com/package/@tiptap/markdown |
| @tiptap/pm | 3.35.2 | MIT | Tiptap GmbH | https://www.npmjs.com/package/@tiptap/pm |
| @tiptap/react | 3.35.2 | MIT | Tiptap GmbH | https://www.npmjs.com/package/@tiptap/react |
| @tiptap/starter-kit | 3.35.2 | MIT | Tiptap GmbH | https://www.npmjs.com/package/@tiptap/starter-kit |
| @types/d3-force | 3.0.10 | MIT | DefinitelyTyped contributors | https://www.npmjs.com/package/@types/d3-force |
| @types/node | 22.20.8 | MIT | DefinitelyTyped contributors | https://www.npmjs.com/package/@types/node |
| @types/qrcode | 1.5.6 | MIT | DefinitelyTyped contributors | https://www.npmjs.com/package/@types/qrcode |
| @types/react | 19.3.3 | MIT | DefinitelyTyped contributors | https://www.npmjs.com/package/@types/react |
| @types/react-dom | 19.3.0 | MIT | DefinitelyTyped contributors | https://www.npmjs.com/package/@types/react-dom |
| @types/three | 0.187.0 | MIT | DefinitelyTyped contributors | https://www.npmjs.com/package/@types/three |
| @vitejs/plugin-react | 4.7.0 | MIT | Yuxi (Evan) You and Vite contributors | https://www.npmjs.com/package/@vitejs/plugin-react |
| @xyflow/react | 13.1.0 | MIT | webkid GmbH | https://www.npmjs.com/package/@xyflow/react |
| 3d-force-graph | 1.80.3 | MIT | Vasco Asturiano | https://www.npmjs.com/package/3d-force-graph |
| d3-force | 3.0.1 | ISC | Mike Bostock | https://www.npmjs.com/package/d3-force |
| lucide-react | 1.91.0 | ISC | Lucide Icons and Contributors | https://www.npmjs.com/package/lucide-react |
| mermaid | 11.17.2 | MIT | Knut Sveidqvist | https://www.npmjs.com/package/mermaid |
| playwright-core | 1.66.0 | Apache-2.0 | Microsoft Corporation / Google Inc. | https://www.npmjs.com/package/playwright-core |
| qrcode | 1.5.4 | MIT | Ryan Day | https://www.npmjs.com/package/qrcode |
| react | 19.3.1 | MIT | Meta Platforms, Inc. and affiliates | https://www.npmjs.com/package/react |
| react-dom | 19.3.1 | MIT | Meta Platforms, Inc. and affiliates | https://www.npmjs.com/package/react-dom |
| react-grid-layout | 3.1.0 | MIT | Meta Platforms, Inc. and affiliates | https://www.npmjs.com/package/react-grid-layout |
| react-markdown | 10.1.0 | MIT | Meta Platforms, Inc. and affiliates | https://www.npmjs.com/package/react-markdown |
| recharts | 3.11.3 | MIT | recharts group | https://www.npmjs.com/package/recharts |
| remark-gfm | 4.0.1 | MIT | Titus Wormer | https://www.npmjs.com/package/remark-gfm |
| storybook | 8.6.19 | MIT | Storybook contributors | https://www.npmjs.com/package/storybook |
| three | 0.187.0 | MIT | three.js authors | https://www.npmjs.com/package/three |
| typescript | 5.9.3 | Apache-2.0 | Microsoft Corporation | https://www.npmjs.com/package/typescript |
| vite | 6.4.6 | MIT | VoidZero Inc. and Vite contributors | https://www.npmjs.com/package/vite |
| @tauri-apps/api | 2.13.0 | Apache-2.0 OR MIT | Tauri Apps Contributors | https://www.npmjs.com/package/@tauri-apps/api |

Transitive npm packages (~700 across lockfiles): MIT, ISC, BSD-2/3-Clause, Apache-2.0, 0BSD, Unlicense, BlueOak-1.0.0, CC-BY-4.0 (caniuse-lite, dev only), plus dual-licensed DOMPurify (Apache-2.0 elected). Each carries its own `LICENSE`; see `*/package-lock.json`. khroma (MIT, © Fabio Spampinato, Andrew Maney) and browser-assert (MIT, © 2015 Social Ally) lack a `license` field in package.json but ship MIT LICENSE files.

### 2.6 Direct dependencies — Rust (`satellite/src-tauri/Cargo.lock`)
base64, chrono, enigo, futures-util, image, keyring, libc, rand, regex, reqwest, ring, rustls, rustls-pemfile, serde, serde_json, sha2, sysinfo, tauri (+ plugins autostart, deep-link, dialog, global-shortcut, notification, single-instance), tempfile, thiserror, tokio, tokio-rustls, tokio-tungstenite, url, uuid, x509-parser, xcap, objc2 family, windows-sys — all MIT, Apache-2.0, Zlib, ISC or dual combinations thereof (`ring`: Apache-2.0 AND ISC with OpenSSL/BoringSSL-derived notices — see its LICENSE). Copyright belongs to the respective crate authors (e.g. Tauri Apps Contributors; Tokio Contributors; Serde developers; Brian Smith for ring). Sources: https://crates.io/crates/<name>. Full list of 622 crates with licences: `Cargo.lock` + audit §4.

### 2.7 External tools referenced by skills (not bundled; user-installed)
ffmpeg (LGPL/GPL), poppler (GPL), pandoc (GPL), LibreOffice (MPL-2.0/LGPL), QCAD CE (GPL-3.0), Graphviz (EPL-1.0), Tesseract (Apache-2.0), mermaid-cli (MIT), PptxGenJS (MIT), Hyperframes (Apache-2.0, © HeyGen), Remotion (source-available, separate paid licence for companies — not included or licensed by Nexus). These run as separate programs; their licences apply to them alone.

## 3. MIT License notice (applies to MIT-licensed components above)
Permission is hereby granted, free of charge, to any person obtaining a copy of the software and associated documentation files (the "Software"), to deal in the Software without restriction, including without limitation the rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to permit persons to whom the Software is furnished to do so, subject to the following conditions: the above copyright notice and this permission notice shall be included in all copies or substantial portions of the Software. THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.

The copyright line for each MIT component is the one listed in the tables above and in the component's own LICENSE file.

## 4. Apache-2.0 notice
Components licensed under the Apache License, Version 2.0 (e.g. DOMPurify, anthropic SDK, openai SDK, fastembed, TypeScript, Tauri, the spawn-router model) are used under that licence: https://www.apache.org/licenses/LICENSE-2.0. Their NOTICE files, where present (spawn-router downloads `NOTICE` with its weights; Rust crates such as `ring`/`rustls` include them in their package), must be retained in redistributions.
