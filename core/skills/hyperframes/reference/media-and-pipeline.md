# Media preprocessing and HeyGen post-production

## Media preprocessing (built-in)

Hyperframes CLI includes asset preprocessing — no external tools needed:

```bash
# TTS narration (Kokoro engine)
npx hyperframes tts --text "Hello world" --voice af_bella --output speech.wav

# Transcription (Whisper)
npx hyperframes transcribe --input video.mp4 --output transcript.json

# Background removal (u2net)
npx hyperframes remove-background --input image.png --output transparent.png
```

## Integration with HeyGen avatar videos

Use Hyperframes to add overlays/transitions on top of HeyGen avatar videos:

```
HeyGen avatar video (heygen-skills) -> [voice-isolate] vocals only (optional, if BGM)
  -> [silence-cutter] cut video -> ffmpeg keyframe re-encode (dense keyframes)
  -> Hyperframes composition (base video, lower third, shader transition, BGM)
  -> npx hyperframes render -> final video
```

Captions are not part of this pipeline; add them inside the composition (word-level timing from `npx hyperframes transcribe`) or with ffmpeg.

In the composition HTML, reference the HeyGen output as a `<video>` source:

```html
<video id="avatar" class="clip" data-start="0" data-duration="60"
       data-track-index="0" src="headshot-polished.mp4" muted playsinline></video>
<div id="lower-third" class="clip" data-start="3" data-duration="5" data-track-index="1"
     style="position: absolute; bottom: 20%; left: 5%; ...">
  Presenter Name, Role
</div>
```
