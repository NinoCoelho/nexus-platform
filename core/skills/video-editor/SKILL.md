---
name: video-editor
description: Use this whenever creating or editing videos with Remotion — React-based deterministic video rendering with beat-synced compositions. Skip when the job is silence cutting (`silence-cutter`), vocal isolation (`voice-isolate`) or a simple ffmpeg trim/concat. Prefer over manual Remotion code for any video production task.
type: procedure
role: media
platform: nexus
platform_version: "0.1"
nexus_status: stable
runs_on: any
nexus_authored_by: builtin
---

## When to use

- Creating complex video compositions with Remotion (React/TSX)
- Beat-synced audio visualization in video
- Multi-layer compositions with `<Sequence>`, `<Series>`, `<AbsoluteFill>`
- When Hyperframes (`hyperframes` skill) doesn't fit the need (complex React component trees, distributed rendering via Remotion Lambda)

## When NOT to use

- **Silence removal** → use `silence-cutter`
- **Vocal isolation / removing background music** → use `voice-isolate`
- **Simple FFmpeg operations** (concat, trim, overlay, zoom, loudness normalization) → use FFmpeg directly
- **Captions for posting** (text for the post) → use `video-caption-writer`; burned-in subtitles are done in the composition (`@remotion/captions`) or with ffmpeg

## Pipeline (Remotion rendering only)

```
Pre-processed assets (optional):
  - Cut video (silence-cutter)
  - Clean voice track (voice-isolate)
  - Music track + beat data (user-provided or stock-media)
                │
                ▼
       [Remotion render] → final video
```

## Prerequisites

Run this preflight first. If anything is missing, surface the install hint and stop.

```bash
command -v node >/dev/null || { echo "missing: node -- install with: brew install node (macOS) | https://nodejs.org (Linux)"; exit 1; }
command -v npx  >/dev/null || { echo "missing: npx (ships with node)"; exit 1; }
command -v ffmpeg >/dev/null || { echo "missing: ffmpeg -- install with: brew install ffmpeg (macOS) | apt-get install ffmpeg (Debian/Ubuntu)"; exit 1; }
```

## Steps

### 1. Project Setup

```bash
npx create-video@latest --yes --blank --no-tailwind my-video
cd my-video
```

Start preview:
```bash
npx remotion studio
```

Install required packages:
```bash
npx remotion add @remotion/media @remotion/media-utils @remotion/captions
npm i zod
```

### 2. Prepare assets

Copy pre-processed assets to the Remotion `public/` folder:

```bash
cp /workspace/cut-video.mp4 public/video.mp4
cp /path/to/beat-data.json public/beats.json
cp /path/to/selected-track.wav public/music.wav
```

### 3. Write the Remotion composition (TSX)

**Key Remotion rules:**
- **ALL animations must use `useCurrentFrame()` + `interpolate()`** — CSS animations/transitions are FORBIDDEN
- Use `Easing.bezier()` for timing curves
- Use `<Sequence>` for timing, `<Series>` for sequential playback
- Always premount `<Sequence>` components
- Use `<Audio>` from `@remotion/media` for music tracks
- Use `useWindowedAudioData()` + `visualizeAudio()` for beat-reactive visuals
- **Static files:** access via `staticFile()`, never raw paths

#### Example: Beat-synced video composition

```tsx
import { useCurrentFrame, useVideoConfig, interpolate, Sequence, staticFile, AbsoluteFill } from "remotion";
import { Audio } from "@remotion/media";
import { useWindowedAudioData, visualizeAudio } from "@remotion/media-utils";
import { z } from "zod";

export const BeatVideoSchema = z.object({
  videoSrc: z.string(),
  musicSrc: z.string(),
  captions: z.array(z.object({
    text: z.string(),
    startMs: z.number(),
    endMs: z.number(),
  })),
  musicVolume: z.number().min(0).max(1).default(0.3),
});

export const BeatVideo: React.FC<z.infer<typeof BeatVideoSchema>> = ({
  videoSrc, musicSrc, captions, musicVolume,
}) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();

  const { audioData, dataOffsetInSeconds } = useWindowedAudioData({
    src: staticFile(musicSrc), frame, fps, windowInSeconds: 30,
  });

  let bassIntensity = 0;
  if (audioData) {
    const frequencies = visualizeAudio({
      fps, frame, audioData, numberOfSamples: 128,
      optimizeFor: "speed", dataOffsetInSeconds,
    });
    const bass = frequencies.slice(0, 16);
    bassIntensity = bass.reduce((s, v) => s + v, 0) / bass.length;
  }

  const beatScale = interpolate(bassIntensity, [0, 0.5], [1, 1.08], {
    extrapolateRight: "clamp",
  });

  const currentTimeMs = (frame / fps) * 1000;
  const activeCaption = captions.find(
    c => currentTimeMs >= c.startMs && currentTimeMs <= c.endMs
  );

  return (
    <AbsoluteFill>
      <div style={{ transform: `scale(${beatScale})`, transformOrigin: "center" }}>
        <video src={staticFile(videoSrc)}
          style={{ width: "100%", height: "100%", objectFit: "cover" }} />
      </div>
      <Audio src={staticFile(musicSrc)} volume={musicVolume} />
      {activeCaption && (
        <div style={{
          position: "absolute", bottom: "15%", left: "50%",
          transform: "translateX(-50%)", color: "white", fontSize: 48,
          fontWeight: "bold", textAlign: "center", maxWidth: "90%",
          textShadow: "0 0 10px rgba(0,0,0,0.8), 0 2px 4px rgba(0,0,0,0.6)",
        }}>
          {activeCaption.text}
        </div>
      )}
    </AbsoluteFill>
  );
};
```

### 4. Render

```bash
# Full render
npx remotion render BeatVideo output/raw_video.mp4

# Quick test (single frame at low res)
npx remotion still BeatVideo --frame=30 --scale=0.25
```

### 5. Burned-in captions (optional)

Render captions inside the composition with `@remotion/captions` (already installed in step 1; word timings from a transcript), so no extra post-render tool is needed.

## Delivering the file
The `terminal` usually runs in the server sandbox, which cannot see the vault. Stage vault inputs into `/workspace` with `workspace_transfer` (`direction: "to_workspace"`) and build under `/workspace`. Deliver the render with `workspace_transfer` (`direction: "to_vault"`, `workspace_path: "/workspace/my-video/output/raw_video.mp4"`, `vault_path: "<folder>/<file>.mp4"`) and cite the returned `link` to the user. Check `executed_on` in the `terminal` result: if it shows the user's own computer (satellite), the file is already on their disk and no transfer is needed. Never build bridges with `http_call` or poll for files that no tool will create.

## Gotchas

- **CSS animations forbidden in Remotion** — use `interpolate()` + `useCurrentFrame()` only.
- **Frame inside Sequence** — `useCurrentFrame()` returns local frame, not composition frame.
- **Audio data offset** — always pass `dataOffsetInSeconds` to `visualizeAudio`.
- **Static files** — Remotion `public/` accessed via `staticFile()`. Never raw paths.
- **Build step required** — Remotion needs a bundler. No plain HTML authoring like Hyperframes.
- **Remotion license** — source-available, NOT open source. Requires paid license above small-team thresholds. Consider `hyperframes` (Apache 2.0) for open-source needs.
