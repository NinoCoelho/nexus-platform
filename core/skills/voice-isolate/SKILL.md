---
name: voice-isolate
description: Use this whenever you need to isolate vocals from a video or audio file, removing background music while keeping speech clean. Prefer over any manual EQ/filtering approach. Skip when the audio has no music/noise to remove, or only silences need cutting (`silence-cutter`).
type: procedure
role: media
platform: nexus
platform_version: "0.1"
nexus_status: stable
runs_on: any
nexus_authored_by: builtin
---

## When to use
- Video has music mixed in and you need voice-only audio
- Need to replace background music on a video that already has music
- Extracting clean dialogue/narration from any audio/video source

## Prerequisites

Run this preflight before the steps below. If anything is missing, surface the install hint and stop — do not attempt fallback hacks.

```bash
command -v ffmpeg  >/dev/null || { echo "missing: ffmpeg — install with: brew install ffmpeg (macOS) | apt-get install ffmpeg (Debian/Ubuntu)"; exit 1; }
```

This skill has an isolated Python environment managed by Nexus. After calling `skill_view(name="voice-isolate")`, use the `python.path` from the response to run demucs (it is what `"$SKILL_PYTHON"` stands for below). The first `ensure_venv` also downloads the htdemucs model (~80MB) into `~/.cache/torch/hub/checkpoints/`.

## Steps

### 1. Extract audio from video (if needed)

```bash
ffmpeg -y -i input.mp4 -vn -acodec pcm_s16le -ar 44100 -ac 2 /workspace/demucs-input.wav
```

### 2. Run demucs (htdemucs model, two-stem mode)

```bash
"$SKILL_PYTHON" -m demucs --two-stem=vocals -o /workspace/demucs-output /workspace/demucs-input.wav
```

Output lands at `/workspace/demucs-output/htdemucs/<basename>/`:
- `vocals.wav` — voice only
- `no_vocals.wav` — music/instrumental only

### 3. Use the isolated vocals

**Replace music on a video:**

```bash
ffmpeg -y \
  -i original.mp4 \
  -i /workspace/demucs-output/htdemucs/demucs-input/vocals.wav \
  -map 0:v -map 1:a \
  -c:v copy -c:a aac -b:a 192k \
  -shortest output-vocalsonly.mp4
```

**Mix in new background music:**

```bash
DUR=$(ffprobe -v error -show_entries format=duration -of csv=p=0 output-vocalsonly.mp4)
FADE_OUT=$(echo "$DUR - 3" | bc)

ffmpeg -y \
  -i output-vocalsonly.mp4 \
  -stream_loop -1 -i "new_music.mp3" \
  -filter_complex "[1:a]volume=0.30,afade=t=in:st=0:d=2,afade=t=out:st=${FADE_OUT}:d=3[bg];[0:a][bg]amix=inputs=2:duration=first:dropout_transition=3:normalize=0[aout]" \
  -map 0:v -map "[aout]" \
  -c:v libx264 -crf 18 -preset fast -c:a aac -b:a 192k \
  -shortest final.mp4
```

## Delivering the file
The `terminal` usually runs in the server sandbox, which cannot see the vault. If the source video or audio lives in the vault, stage it first with `workspace_transfer` (`direction: "to_workspace"`, `vault_path: "<folder>/<file>"`, `workspace_path: "/workspace/<file>"`) and work under `/workspace`. Deliver the result with `workspace_transfer` (`direction: "to_vault"`, `workspace_path: "/workspace/<file>"`, `vault_path: "<folder>/<file>"`) and cite the returned `link` to the user. Check `executed_on` in the `terminal` result: if it shows the user's own computer (satellite), the files are already on their disk and no transfer is needed. Never build bridges with `http_call` or poll for files that no tool will create.

## Gotchas
- **`--two-stem=vocals`** is faster — splits into just 2 stems (vocals + no_vocals) instead of 4. Use this mode unless you need drum/bass separation.
- **Processing time**: ~18s for a 70s track on Apple Silicon CPU. GPU (MPS) can be faster but CPU is reliable.
- **Use `/workspace/`** for intermediates — WAV files are large (~12MB per minute). Clean up after.
- **`-stream_loop -1`** loops the new music track if it's shorter than the video.
- **`normalize=0`** in amix prevents ffmpeg from lowering the voice volume when mixing.
