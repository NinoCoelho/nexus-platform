// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Pure helpers for the agent step: link to its hidden session and the bot picker options.

interface StageRun { output?: unknown; session_id?: string }

/** Session id of an agent stage in a run: set on completed stages (output) and on failed ones (status). */
export function stageSessionId(st: StageRun | undefined | null): string | undefined {
  if (!st) return undefined;
  if (typeof st.session_id === "string" && st.session_id) return st.session_id;
  const o = st.output;
  if (o && typeof o === "object" && !Array.isArray(o)) {
    const id = (o as Record<string, unknown>).session_id;
    if (typeof id === "string" && id) return id;
  }
  return undefined;
}

export interface BotLite { id: string; name: string; handle?: string; description?: string; persona?: string }

/** Bot dropdown options: the coordinator (`main`) is the default agent, so it is not listed twice. */
export function botOptions(bots: BotLite[], defaultLabel: string) {
  return [
    { value: "", label: defaultLabel },
    ...bots.filter((b) => b.id !== "main").map((b) => ({
      value: b.id,
      label: b.name,
      hint: [b.handle ? `@${b.handle}` : "", (b.description || b.persona || "").split("\n")[0].slice(0, 60)].filter(Boolean).join(" · ") || undefined,
    })),
  ];
}
