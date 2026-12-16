---
name: stock-media
description: Use this whenever you need stock photos or videos for articles, carousels, videos, or any creative project. Searches Pixabay and Pexels via their APIs (http_call) and downloads the chosen files into the vault.
type: procedure
role: media
platform: nexus
platform_version: "0.1"
nexus_status: stable
runs_on: any
nexus_authored_by: builtin
requires_keys:
  - PIXABAY_API_KEY
  - PEXELS_API_KEY
---

## When to use
- Any time you need stock photos or videos downloaded for an article, carousel, reel, or editorial.
- Prefer over manual web searches for stock imagery -- it is faster and licensed for free use.

## Steps

Use the `http_call` tool. `$PIXABAY_API_KEY` / `$PEXELS_API_KEY` placeholders are resolved from the user's secrets at the tool boundary -- never print or hardcode keys. If a key is missing, say so and use only the other source.

### 1. Search

**Pexels** (header auth; photos `/v1/search`, videos `/videos/search`):
```
http_call(method="GET",
  url="https://api.pexels.com/v1/search?query=mountain%20sunset&per_page=10&orientation=landscape",
  headers={"Authorization": "$PEXELS_API_KEY"})
```
Params: `query`, `per_page` (max 80), `orientation` (landscape|portrait|square), `color`. Photo results: `photos[].src.{original,large,medium}`; video results: `videos[].video_files[]` (pick by `quality`/`width`).

**Pixabay** (key in query; photos `/api/`, videos `/api/videos/`):
```
http_call(method="GET",
  url="https://pixabay.com/api/?key=$PIXABAY_API_KEY&q=office+desk&image_type=photo&per_page=10&orientation=horizontal")
```
Params: `q`, `per_page` (max 200), `orientation` (horizontal|vertical), `category`. Results: `hits[].largeImageURL` / `webformatURL`; videos: `hits[].videos.{large,medium,small}.url`.

### 2. Pick and download

Choose the best results by relevance, dimensions and orientation, then save each file to the vault (streamed server-side, up to 200 MB):
```
http_call(method="GET", url="<file url>", save_to="assets/<name>.jpg")
```
Do NOT send the Pexels `Authorization` header to the CDN download URL; it is not needed. Cite the vault paths to the user.

## Gotchas
- **Rate limits**: Pixabay ~5000 requests/hour, Pexels ~200/hour per key. Search once, then download; do not loop searches.
- **Pixabay hotlinking**: temporary URLs; download to the vault rather than linking.
- **Attribution**: not required by either license, but credit the photographer (`photographer` / `user` fields) when the piece allows it.
- **Terminal cannot see the vault**: if a later step needs the file in `/workspace` (sandboxed `terminal`), use `workspace_transfer` with `direction: "to_workspace"`.
