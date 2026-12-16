# Prompting patterns

## Prompting patterns for Hyperframes

These patterns produce the best results when describing videos to an agent (or to yourself for later).

### Cold start — describe the video from scratch

Specify: **duration**, **aspect ratio**, **mood/style**, **key elements** (title, lower third, captions, background video, music).

```
Using /hyperframes, create a 10-second product intro (9:16) with a fade-in title
over a dark background, warm amber accents, and subtle background music.
```

```
Make a 45-second pastoral talking-head video (9:16) using /hyperframes, with:
- Base layer: polished headshot video
- Hook text at 1s: "LIDERANÇA SEM EGO" (bouncy entrance)
- Lower third at 3s: speaker name + series title (slide from left)
- Cinematic flash transition at 15s
- Second hook: key phrase from the script
- End card: CTA + social handle
- BGM at 25% volume with fade-in/fade-out
- Vignette overlay for cinematic depth
```

### Warm start — turn context into a video

Give the agent a URL, doc, CSV, transcript and ask it to synthesize into a video.

```
Summarize the attached PDF into a 45-second pitch video using /hyperframes.
```

```
Turn this CSV into an animated bar chart race using /hyperframes.
(Then install: npx hyperframes add data-chart)
```

```
Read this changelog and turn the top three changes into a 30-second
release announcement video using /hyperframes.
```

### Iteration patterns

Talk to the agent like a video editor — no need to re-describe everything:

```
Make the title 2x bigger, swap to dark mode, and add a fade-out at the end.
Add a lower third at 0:03 with my name and title.
Use the flash-through-white transition between scene 1 and scene 2.
Swap the music to something calmer.
```

### Vocabulary cheat sheet

| You say | Hyperframes understands |
|---------|----------------------|
| "fade in/out" | GSAP opacity tween on a black overlay |
| "slide in from left/right" | GSAP `x` tween on overlay element |
| "bounce in" | GSAP `back.out` easing |
| "flash transition" | `npx hyperframes add flash-through-white` |
| "lower third" | Positioned div at bottom 15-20% with semi-transparent background |
| "cinematic zoom" | `npx hyperframes add cinematic-zoom` |
| "grain overlay" | `npx hyperframes add grain-overlay` (component, not block) |
| "subscribe button" | `npx hyperframes add yt-lower-third` or `instagram-follow` |
| "bar chart race" | `npx hyperframes add data-chart` with animated data |
| "logo outro" | `npx hyperframes add logo-outro` |
| "iPhone mockup" | `npx hyperframes add vfx-iphone-device` |
