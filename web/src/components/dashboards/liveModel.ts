// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/** Lógica pura do push (SSE) do viewer: parser de frames e backoff de reconexão. */

export type LiveEvent =
  | { type: "hello"; version: unknown }
  | { type: "version"; version: unknown }
  | { type: "unpublished" };

/** Acumula chunks de texto e devolve os eventos completos (frames separados por linha em branco). */
export function createSseParser(): (chunk: string) => LiveEvent[] {
  let buf = "";
  return (chunk) => {
    buf += chunk.replace(/\r\n/g, "\n");
    const out: LiveEvent[] = [];
    let i: number;
    while ((i = buf.indexOf("\n\n")) >= 0) {
      const frame = buf.slice(0, i);
      buf = buf.slice(i + 2);
      let name = "message";
      let data = "";
      for (const line of frame.split("\n")) {
        if (line.startsWith(":")) continue; // heartbeat/comentário
        if (line.startsWith("event:")) name = line.slice(6).trim();
        else if (line.startsWith("data:")) data += line.slice(5).trim();
      }
      if (name === "unpublished") { out.push({ type: "unpublished" }); continue; }
      if (name !== "hello" && name !== "version") continue;
      try {
        const d = JSON.parse(data || "{}") as { version?: unknown };
        out.push({ type: name, version: d.version });
      } catch { /* frame malformado: ignora */ }
    }
    return out;
  };
}

/** Atraso de reconexão: 1s, 2s, 4s… até 30s. */
export function backoffMs(attempt: number): number {
  return Math.min(30_000, 1_000 * 2 ** Math.max(0, attempt));
}

/** Versão do evento é mais nova que a exibida? (numérico quando possível). */
export function isNewer(current: unknown, next: unknown): boolean {
  if (next == null) return false;
  if (current == null) return true;
  const a = Number(current), b = Number(next);
  if (Number.isFinite(a) && Number.isFinite(b)) return b > a;
  return String(current) !== String(next);
}
