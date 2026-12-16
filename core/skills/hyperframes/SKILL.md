---
name: hyperframes
description: Use this whenever you need to create HTML-based video compositions using Hyperframes — the HeyGen open-source framework that renders HTML + GSAP to MP4. Prefer over Remotion for agent-driven video authoring, or when you need a no-build-step rendering pipeline. Not for avatar/talking-head generation (use heygen-skills for that). Skip when the job is a simple concat/trim (use ffmpeg) or an avatar/talking-head (use `heygen-skills`).
type: procedure
role: media
platform: nexus
platform_version: "0.1"
nexus_status: stable
runs_on: any
nexus_authored_by: builtin
---

## When to use

- Creating motion graphics, animated explainers, social overlays, data visualizations
- Agent-driven video authoring — HTML is what LLMs write best
- Beat-synced compositions with GSAP timelines
- Adding shader transitions, lower thirds, social overlays to videos
- As an alternative renderer to Remotion (`video-editor`) — compare outputs
- Post-production compositing on top of HeyGen avatar videos

## What Hyperframes is NOT

- **Not an avatar generator.** Use `heygen-skills` for talking-head videos.
- **Not a replacement for FFmpeg post-processing.** Use `silence-cutter`, `voice-isolate` or ffmpeg for those steps.
- **Not for simple concat/trim.** Use FFmpeg directly for that.

## MANDATORY RULES (violation = broken render)

These rules are non-negotiable. Violating any one produces a silently broken render (blank frames, static output, missing content).

1. **Every timed element MUST have `class="clip"`.** Any element with `data-start`/`data-duration` — `<video>`, `<audio>`, `<img>`, `<div>` — gets `class="clip"`. Without it, the Hyperframes runtime cannot manage element visibility. Elements will be always-visible or always-hidden, producing blank frames.

2. **Register every timeline on `window.__timelines`.** After creating a GSAP timeline, you MUST register it:
   ```js
   window.__timelines = window.__timelines || {};
   var tl = gsap.timeline({ paused: true });
   // ... tweens ...
   window.__timelines["YOUR-COMPOSITION-ID"] = tl;
   ```
   The key MUST exactly match the `data-composition-id` attribute on the root element. Mismatched keys = no animation = static output.

3. **Always use `gsap.fromTo()`, never `gsap.from()` alone.** Hyperframes seeks to individual frames in any order. `gsap.from()` relies on the element's current CSS state during seek — which is unpredictable. `fromTo()` with explicit start AND end states is the only reliable method.

4. **`<video>` must be `muted playsinline` with audio on a separate `<audio>` element.** Never put audio on a `<video>` inside a Hyperframes composition.

5. **Never animate `<video>` dimensions directly.** GSAP animating `width`, `height`, `top`, `left` on a `<video>` element causes browsers to stop rendering frames. Wrap the video in a `<div>` and animate the wrapper instead.

6. **Never call `video.play()` / `audio.play()` / `audio.currentTime`.** The framework owns all media playback. It reads `data-start`, `data-media-start`, and `data-volume` to control when and how media plays.

7. **No network fetches, no nondeterministic logic.** No `@import url()` for fonts, no `Math.random()`, no `Date.now()`, no `performance.now()`, no `setInterval`/`setTimeout`. Same input must produce identical output every render.

8. **Run `npm run check` after every edit.** This runs lint + validate + inspect. It catches missing `class="clip"`, timeline registration errors, duplicate IDs, and timing conflicts. Never skip this step.


## Prerequisites

Run this preflight first. If anything is missing, surface the install hint and stop.

```bash
command -v node   >/dev/null || { echo "missing: node (>= 22) -- install with: brew install node (macOS) | https://nodejs.org (Linux)"; exit 1; }
[ "$(node -p 'process.versions.node.split(".")[0]')" -ge 22 ] || { echo "node >= 22 required, found $(node --version)"; exit 1; }
command -v ffmpeg >/dev/null || { echo "missing: ffmpeg -- install with: brew install ffmpeg (macOS) | apt-get install ffmpeg (Debian/Ubuntu)"; exit 1; }
```

## Steps

1. **Initialize** (work under `/workspace`): `npx hyperframes init my-video && cd my-video`.
2. **Catalog blocks (optional):** `npx hyperframes add <block>` for transitions, social overlays, charts. Block list: `reference/catalog.md`.
3. **Prepare video assets (keyframe fix).** BEFORE adding any `.mp4`, re-encode for dense keyframes (HeyGen output, screen recordings and downloads have sparse keyframes and freeze during render):
   ```bash
   ffmpeg -y -i assets/video.mp4 -c:v libx264 -r 30 -g 30 -keyint_min 30 -movflags +faststart -c:a copy assets/video-dense.mp4
   ```
   Skip only for sources already encoded at `-g 30` or less.
4. **Author the composition** as plain HTML with `data-` attributes (no React, no build step). Attribute reference, timeline registration, duration rules and a copy-paste template that passes `npm run check`: `reference/composition.md`. Prompting patterns for describing videos: `reference/prompting.md`.
5. **Lint after every edit:** `npm run check` (lint + validate + inspect). Fix all errors before rendering.
6. **Preview (only when `terminal` runs on the user's computer):** `npx hyperframes preview`. In the server sandbox skip it and verify via render.
7. **Render:** `npx hyperframes render --output output.mp4` (deterministic frame-by-frame capture via headless Chrome + FFmpeg).
8. **Deliver** (next section).

Other references:
- `reference/media-and-pipeline.md` -- built-in TTS / transcription / background removal; overlaying on HeyGen avatar videos.
- `reference/overlays-and-audio.md` -- burn/glitch/light-leak overlays, crossfades, post-render audio fade-out, 9:16 font sizes.

## Delivering the file
The `terminal` usually runs in the server sandbox, which cannot see the vault. Stage vault inputs into `/workspace` with `workspace_transfer` (`direction: "to_workspace"`), build and render there, then deliver the MP4 with `workspace_transfer` (`direction: "to_vault"`, `workspace_path: "/workspace/<project>/output.mp4"`, `vault_path: "<folder>/output.mp4"`) and cite the returned `link` to the user. Check `executed_on` in the `terminal` result: if it shows the user's own computer (satellite), the file is already on their disk and no transfer is needed. Never build bridges with `http_call` or poll for files that no tool will create.

## Gotchas

- **Music fade requires FFmpeg post-processing.** GSAP `attr: { "data-volume": 0 }` does NOT work; use `ffmpeg -af "afade=t=out:st=X:d=Y"` after render (see `reference/overlays-and-audio.md`).
- **Dense keyframes required for video sources** (step 3), otherwise frames freeze.
- **Non-blocking 404s during render are harmless** (`[non-blocking] Failed to load resource: 404`): the engine probes optional assets.
- **Not a replacement for HeyGen avatars.** This renders HTML; it does not generate talking heads.
- **Apache 2.0 license**, no per-render fees. Same input gives identical output (CI-friendly).
- **Docs:** https://hyperframes.heygen.com/introduction | LLM index: https://hyperframes.mintlify.app/llms.txt
