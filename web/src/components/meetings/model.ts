// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

export function durationLabel(seconds: number): string {
  const m = Math.floor(seconds / 60);
  return m >= 60 ? `${Math.floor(m / 60)}h${String(m % 60).padStart(2, "0")}` : `${m} min`;
}

export const parseTags = (text: string): string[] => text.split(",").map((t) => t.trim()).filter(Boolean);

/** File id of a new profile: what the worker accepts (`^[a-z0-9][a-z0-9_-]{0,59}$`). */
export function profileId(name: string): string {
  return name
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase()
    .replace(/[^a-z0-9_]+/g, "-")
    .replace(/^[-_]+|-+$/g, "")
    .slice(0, 60);
}

/** One line of ``transcript.md``: ``[00:03:12] **Who:** text`` or ``[00:03:12] > **Tag** text`` (added by hand). */
export interface Line { at: string; who: string; text: string; note: boolean }

const LINE_RE = /^\[(\d\d:\d\d:\d\d)\]\s+(>\s+)?\*\*(.+?)\*\*\s*(.*)$/;

/** ``null`` when the text is not in the recorder's format (a hand-written or foreign file): show it as markdown. */
export function parseTranscript(text: string): Line[] | null {
  const out: Line[] = [];
  let matched = 0;
  for (const raw of text.split("\n")) {
    if (!raw.trim()) continue;
    const m = LINE_RE.exec(raw.trim());
    if (m) {
      matched++;
      out.push({ at: m[1], note: !!m[2], who: m[3].replace(/:$/, ""), text: m[4] });
    } else if (out.length) {
      out[out.length - 1].text += `\n${raw}`;
    } else {
      return null;
    }
  }
  return matched ? out : null;
}

const FRONT_RE = /^---\n([\s\S]*?)\n---\n?/;

export function readProfile(content: string, fallback: string): { name: string; persona: string } {
  const m = FRONT_RE.exec(content);
  let name = m?.[1].split("\n").find((l) => l.startsWith("name:"))?.slice(5).trim() ?? "";
  if (name.startsWith('"')) {
    try { name = JSON.parse(name) as string; } catch { /* hand-written quotes: keep as they are */ }
  } else if (name.startsWith("'") && name.endsWith("'")) name = name.slice(1, -1);
  return { name: name || fallback, persona: (m ? content.slice(m[0].length) : content).trim() };
}

/** Rewrites name and persona, keeping every other front matter key (``refs``, ``report_template``). */
export function writeProfile(content: string, name: string, persona: string): string {
  const m = FRONT_RE.exec(content);
  const lines = m ? m[1].split("\n") : [];
  const line = `name: ${JSON.stringify(name.trim())}`;
  const i = lines.findIndex((l) => l.startsWith("name:"));
  if (i < 0) lines.unshift(line);
  else lines[i] = line;
  return `---\n${lines.join("\n")}\n---\n\n${persona.trim()}\n`;
}

/** Consecutive meetings of the same local day (the list is already newest first). */
export function groupByDay<T extends { started: string }>(items: T[]): { day: string; items: T[] }[] {
  const out: { day: string; items: T[] }[] = [];
  for (const item of items) {
    const d = new Date(item.started);
    const day = Number.isNaN(d.getTime()) ? "" : `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
    const last = out[out.length - 1];
    if (last && last.day === day) last.items.push(item);
    else out.push({ day, items: [item] });
  }
  return out;
}
