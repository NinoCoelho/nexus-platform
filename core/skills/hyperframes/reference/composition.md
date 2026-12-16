# Composition authoring

## Author the composition

Compositions are plain HTML with `data-` attributes. No React, no build step.

```html
<!doctype html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=1920, height=1080">
  <script src="https://cdn.jsdelivr.net/npm/gsap@3.14.2/dist/gsap.min.js"></script>
  <style>
    * { margin: 0; padding: 0; box-sizing: border-box; }
    html, body {
      width: 1920px; height: 1080px;
      overflow: hidden; background: #000;
    }
  </style>
</head>
<body>
  <div id="root"
       data-composition-id="demo"
       data-start="0"
       data-duration="5"
       data-width="1920"
       data-height="1080">

    <video id="clip-1" class="clip"
           data-start="0" data-duration="5" data-track-index="0"
           src="intro-dense.mp4" muted playsinline></video>

    <h1 id="title" class="clip"
        data-start="1" data-duration="4" data-track-index="1"
        style="position:absolute; top:400px; left:0; width:1920px;
               text-align:center; font-size:72px; color:white;">
      Welcome to Hyperframes
    </h1>

    <audio id="bg-music" class="clip"
           data-start="0" data-duration="5" data-track-index="2"
           data-volume="0.5" src="music.wav"></audio>
  </div>

  <script>
    window.__timelines = window.__timelines || {};
    var tl = gsap.timeline({ paused: true });

    tl.fromTo("#title",
      { opacity: 0, y: 50 },
      { opacity: 1, y: 0, duration: 1, ease: "power2.out" },
      1
    );

    window.__timelines["demo"] = tl;
  </script>
</body>
</html>
```

Key data attributes:
- `data-composition-id` — unique ID for the composition (used as `window.__timelines` key)
- `data-start` — start time in seconds (or a clip ID for relative timing: `"intro + 2"`)
- `data-duration` — duration in seconds. Required on images/divs. Video/audio defaults to source duration.
- `data-track-index` — layer ordering (higher = on top). Same-track clips cannot overlap.
- `data-volume` — audio volume (0-1)

## Timeline registration and duration

**Timeline registration is mandatory.** The Hyperframes engine reads `window.__timelines` to find animations. Without it, the composition renders as a static frame.

```js
// 1. Create a paused timeline
var tl = gsap.timeline({ paused: true });

// 2. Add tweens using the position parameter (3rd arg) for absolute timing
tl.fromTo("#el", { opacity: 0 }, { opacity: 1, duration: 0.5 }, 1.5);

// 3. Register using the EXACT data-composition-id value
window.__timelines = window.__timelines || {};
window.__timelines["demo"] = tl;
```

**Composition duration** equals the GSAP timeline duration. If your last animation ends at 8 seconds but a video plays for 60 seconds, the composition will only be 8 seconds long. Extend the timeline:

```js
// Extend timeline to 60 seconds without affecting any elements
tl.set({}, {}, 60);
```

Alternatively, set `data-duration` on the root composition div — it takes precedence over timeline duration.

## Minimal composition template

Copy-paste this as a starting point. It passes `npm run check` with zero errors.

```html
<!doctype html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=1920, height=1080">
  <script src="https://cdn.jsdelivr.net/npm/gsap@3.14.2/dist/gsap.min.js"></script>
  <style>
    * { margin: 0; padding: 0; box-sizing: border-box; }
    html, body { width: 1920px; height: 1080px; overflow: hidden; background: #000; }
    .scene {
      position: absolute; top: 0; left: 0;
      width: 1920px; height: 1080px; overflow: hidden;
    }
  </style>
</head>
<body>
  <div id="main"
       data-composition-id="main"
       data-start="0"
       data-duration="10"
       data-width="1920"
       data-height="1080">

    <div id="s1" class="scene clip" data-start="0" data-duration="5" data-track-index="0">
      <h1 id="s1-title" style="font-size:72px; color:#fff; text-align:center;
         padding-top:400px;">Scene 1</h1>
    </div>

    <div id="s2" class="scene clip" data-start="5" data-duration="5" data-track-index="0"
         style="opacity:0;">
      <h1 id="s2-title" style="font-size:72px; color:#fff; text-align:center;
         padding-top:400px;">Scene 2</h1>
    </div>
  </div>

  <script>
    window.__timelines = window.__timelines || {};
    var tl = gsap.timeline({ paused: true });

    // Scene 1 entrance
    tl.fromTo("#s1-title",
      { opacity: 0, y: 40 },
      { opacity: 1, y: 0, duration: 0.6, ease: "power3.out" },
      0.2
    );

    // Scene 1 → Scene 2 transition
    tl.to("#s1", { opacity: 0, duration: 0.5, ease: "power1.inOut" }, 4.5);
    tl.fromTo("#s2", { opacity: 0 }, { opacity: 1, duration: 0.5, ease: "power1.inOut" }, 4.5);

    // Scene 2 entrance
    tl.fromTo("#s2-title",
      { opacity: 0, y: 40 },
      { opacity: 1, y: 0, duration: 0.6, ease: "power3.out" },
      5.2
    );

    window.__timelines["main"] = tl;
  </script>
</body>
</html>
```

## Adapter runtimes supported

| Runtime | Use for |
|---------|---------|
| GSAP | Primary — timelines, easing, sequencing |
| Anime.js | Lightweight animations on `window.__hfAnime` |
| CSS keyframes | Simple animations (discoverable by engine) |
| Lottie | `lottie-web` / dotLottie on `window.__hfLottie` |
| Three.js | 3D scenes via `window.__hfThreeTime` |
| WAAPI | Web Animations API via `document.getAnimations()` |
