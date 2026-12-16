# Overlay transitions, audio fade, 9:16 sizing

## Video overlay transitions (burn, glitch, light leak footage)

Black-background footage (fire burns, glitch effects, light leaks) can be composited as scene transitions using CSS `mix-blend-mode: screen` — black pixels become transparent, only the bright effects show on top.

### Prepare 16:9 footage for 9:16 (crop + scale)

Source footage is typically 1920×1080. Must scale to fill 1920 height, then center-crop to 1080 width:

```bash
ffmpeg -y -i footage.mov \
  -vf "scale=-1:1920,crop=1080:1920" \
  -c:v libx264 -r 30 -g 30 -keyint_min 30 -an \
  -movflags +faststart assets/vtrans-burn.mp4
```

### HTML overlay with screen blend

```html
<div id="vt1" class="clip" style="position:absolute;inset:0;z-index:45;opacity:0;
     mix-blend-mode:screen;pointer-events:none"
     data-start="3.3" data-duration="0.83" data-track-index="40">
  <video src="assets/vtrans-burn.mp4" muted playsinline
         style="width:1080px;height:1920px;object-fit:cover"></video>
</div>
```

### Crossfade pattern (proper transitions)

Good transitions crossfade scene A out while scene B fades in, with the video overlay bridging both. NOT a hard cut + flash.

```javascript
function crossfade(outScene, inScene, overlay, t, crossDur) {
  crossDur = crossDur || 0.8;
  tl.to(outScene, { opacity: 0, duration: crossDur, ease: "power1.inOut" }, t);
  tl.fromTo(overlay, { opacity: 0 }, { opacity: 1, duration: crossDur * 0.4, ease: "power2.out" }, t);
  tl.to(overlay, { opacity: 0, duration: crossDur * 0.6, ease: "power2.in" }, t + crossDur * 0.4);
  tl.fromTo(inScene, { opacity: 0 }, { opacity: 1, duration: crossDur * 0.7, ease: "power1.inOut" }, t + crossDur * 0.3);
}
```

### Video footage × SFX pairing table

**Rule: always match the SFX category to the video overlay category.** Burn fire gets whoosh/swoosh. Glitch footage gets glitch SFX. Mismatches feel wrong.

| Video footage type | Source folder | Visual | Paired SFX | SFX source folder |
|---|---|---|---|---|
| Burn (default) | `!Burn and Leaks Transitions/Burn_01–28.mov` | Orange/yellow fire flash | `Whoosh SFX/Whoosh Animation *.WAV`, `Swoosh *.WAV` | `!SFX/Whoosh SFX/` |
| Burn Red | `!Burn and Leaks Transitions/007_Transitions_Burn_Red.mov` | Red fire flash | `Whoosh SFX/Whoosh Animation *.WAV` | `!SFX/Whoosh SFX/` |
| Burn Blue | `!Burn and Leaks Transitions/006_Transitions_Burn_Blue.mov` | Blue flame flash | `Whoosh SFX/Sci-Fi Epic Whoosh 01.WAV` | `!SFX/Whoosh SFX/` |
| Burn Purple | `!Burn and Leaks Transitions/004_Transitions Purple.mov` | Purple burn | `Whoosh SFX/Bass Drop Whoosh *.WAV` | `!SFX/Whoosh SFX/` |
| Glitch Digital | `!Glitch Transitions Footage/Glitch Transitions 01–04.mov` | Digital glitch artifacts | `Glitch SFX/Glitch 02.WAV`, `Glitch 05.WAV`, `Digital Glitch 04.WAV` | `!SFX/Glitch SFX/` |
| Glitch Heavy | `!Glitch Transitions Footage/Glitch Transitions 07–13.mov` | Heavy glitch, screen tear | `Glitch SFX/Hard Glitch 03.WAV`, `Data Glitch 02.WAV`, `Cyber Glitch 10.WAV` | `!SFX/Glitch SFX/` |
| Glitch VHS | `!Glitch Transitions Footage/VHS/` | VHS tracking lines | `Glitch SFX/VHS.WAV`, `VHS 02.WAV` | `!SFX/Glitch SFX/` |
| Light Leak | (from catalog block `light-leak` if needed) | Warm light sweep | `Swoosh 01–05.WAV` (soft) | `!SFX/Whoosh SFX/` |

**SFX duration should roughly match overlay duration** (0.5–1s whoosh for 0.6–0.8s burn, 1–2s glitch for 1s glitch footage). Trim SFX with ffmpeg if needed: `ffmpeg -i sfx.wav -t 1.0 sfx-trimmed.wav`.

### Alpha channel vs black-background footage

- **Black background** (most stock transitions): use `mix-blend-mode: screen` — black becomes transparent, only bright effects show.
- **Alpha channel** (ProRes 4444, WebM VP9 with alpha): do NOT use screen blend — use normal compositing. The alpha handles transparency. Set `opacity` on the overlay div to fade in/out.

Check which you have: `ffprobe -v error -select_streams v:0 -show_entries stream=codec_name,pix_fmt -of csv=p=0 footage.mov`. If `pix_fmt` contains `alpha` or `a` (e.g. `yuva444p`), it has an alpha channel.

### "Two transitions in one" — simultaneous scene crossfade + overlay

The crossfade function above runs **two transitions simultaneously**:
1. **Scene crossfade**: Scene A opacity → 0, Scene B opacity → 1 (overlapping dissolve)
2. **Video overlay bridge**: overlay fades in at the midpoint, peaks, then fades out — visually connecting the two scenes

The overlay acts as a "visual bridge" between scenes A and B. The timing is:
- Scene A starts fading at `t`
- Overlay fades in at `t`, peaks at `t + 0.4×dur`
- Scene B starts fading in at `t + 0.3×dur`
- Overlay fades out from `t + 0.4×dur` to end

This creates a seamless transition where you never see a hard cut — always a dissolve with a fire/glitch layer on top.

### Transition duration guidelines

| Footage type | Recommended overlay duration | Reason |
|---|---|---|
| Burn (fast flash) | 0.6–0.8s | Fire is quick, extending looks fake |
| Glitch (digital) | 0.8–1.2s | Glitch needs a beat to register |
| Burn (slow burn) | 1.0–1.5s | Longer fire trail can work for dramatic moments |

## Audio fade-out at the end (post-render)

Hyperframes does NOT interpolate GSAP `attr` changes on `<audio>` elements. `gsap.to("#bgm", { attr: { "data-volume": 0 } })` will NOT fade the music. Apply the fade post-render:

```bash
ffmpeg -y -i output.mp4 -af "afade=t=out:st=49:d=6" -c:v copy -c:a aac output-final.mp4
```

Combine with a GSAP fade-to-black (tween a black overlay div) so video and audio fade together.

## Font sizes for 9:16 at 1080×1920

The viewport is large — browser-equivalent sizes look tiny in rendered output. Minimums:
- Section headers: **28px**
- Card titles / role names: **38px**
- Company/location lines: **24px**
- Body text / descriptions: **28px**
- Big hero numbers: **120–280px**
- CTA headings: **72px**
- Links / URLs: **28px**

Reading time: career/experience cards with a paragraph need **4–5 seconds** hold. People can't read faster on mobile.
