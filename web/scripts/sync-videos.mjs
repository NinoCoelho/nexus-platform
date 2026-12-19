// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Syncs the video series catalog: reads the canonical videos.json maintained by
// the video pipeline, validates it and writes src/content/videos.json (the file
// the Videos screen imports). No dependencies. Usage: node scripts/sync-videos.mjs
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname } from "node:path";

const SOURCE = process.env.NEXUS_VIDEOS_JSON ?? "/Volumes/Projetos/nexus-demo-video/videos.json";
const OUT = new URL("../src/content/videos.json", import.meta.url).pathname;

const fail = (msg) => {
  console.error(`sync-videos: ${msg}`);
  process.exit(1);
};

let raw;
try {
  raw = JSON.parse(readFileSync(SOURCE, "utf8"));
} catch (e) {
  fail(`cannot read/parse ${SOURCE}: ${String(e.message).split("\n")[0]}`);
}
if (!raw || !Array.isArray(raw.videos) || raw.videos.length === 0) fail(`"videos" must be a non-empty array in ${SOURCE}`);

const ids = new Set();
const videos = raw.videos.map((v, i) => {
  const at = `videos[${i}]${v && v.id ? ` (${v.id})` : ""}`;
  if (!v || typeof v !== "object") fail(`${at} is not an object`);
  for (const k of ["id", "title", "description", "category", "file"]) {
    if (typeof v[k] !== "string" || !v[k].trim()) fail(`${at}: "${k}" must be a non-empty string`);
  }
  if (!Number.isInteger(v.number) || v.number < 0) fail(`${at}: "number" must be an integer >= 0 (0 = overview)`);
  if (typeof v.duration_seconds !== "number" || !(v.duration_seconds >= 0)) fail(`${at}: "duration_seconds" must be a number >= 0`);
  if (!("youtube_id" in v) || !(v.youtube_id === null || (typeof v.youtube_id === "string" && v.youtube_id.trim()))) {
    fail(`${at}: "youtube_id" must be a non-empty string or null`);
  }
  if (ids.has(v.id)) fail(`duplicate id "${v.id}"`);
  ids.add(v.id);
  return {
    id: v.id,
    number: v.number,
    title: v.title,
    description: v.description,
    category: v.category,
    duration_seconds: v.duration_seconds,
    youtube_id: v.youtube_id,
    file: v.file,
  };
});

mkdirSync(dirname(OUT), { recursive: true });
writeFileSync(OUT, JSON.stringify({ videos }, null, 2) + "\n");
console.log(`sync-videos: ${videos.length} videos → ${OUT}`);
