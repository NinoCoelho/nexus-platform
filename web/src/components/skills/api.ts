// Cliente das skills — gateway (toggle/lista) + rotas do motor via proxy.

import { ApiError, api, getToken, sseStream } from "../../api";

export type KeyReq = { name: string; help?: string | null; url?: string | null };
export type DerivedFrom = {
  wizard_ask: string;
  wizard_built_at: string;
  sources: { slug: string; url: string; title: string }[];
};
export type Trust = "builtin" | "user" | "agent";

export type SkillItem = {
  name: string;
  enabled: boolean;
  /** false: skill do próprio usuário — o agente sempre a vê, sem toggle. */
  togglable?: boolean;
  description?: string;
  trust?: Trust;
  tags?: string[];
  requires_keys?: KeyReq[];
  derived_from?: DerivedFrom | null;
};

export type SkillDetail = {
  name: string;
  description: string;
  trust: Trust;
  body: string;
  raw: string;
  tags: string[];
  requires_keys: KeyReq[];
  derived_from?: DerivedFrom | null;
};

export type Credential = { id: string; name: string; kind: string; origin: string };

export type Candidate = {
  id: string;
  title: string;
  summary: string;
  capabilities: string[];
  complexity: number;
  cost_tier: "free" | "low" | "medium" | "high";
  requires_keys: { name: string; vendor: string; get_key_url: string; free_tier_available: boolean }[];
  risks: string[];
  confidence: number;
  score: number;
  source: { slug: string; url: string; verified: boolean };
};

const enc = encodeURIComponent;

/** Mensagem legível de um erro do proxy ({detail} do FastAPI ou texto). */
export function errText(e: unknown): string {
  if (e instanceof ApiError) {
    const b = e.body as { detail?: unknown } | string | null;
    if (b && typeof b === "object" && typeof b.detail === "string") return b.detail;
    if (typeof b === "string" && b) return b;
    return e.message;
  }
  return e instanceof Error ? e.message : String(e);
}

export const skillsApi = {
  list: () => api<{ skills: SkillItem[] }>("GET", "/api/skills").then((d) => d.skills ?? []),
  get: (name: string) => api<SkillDetail>("GET", `/api/skills/${enc(name)}`),
  setEnabled: (name: string, enabled: boolean) =>
    api("PUT", `/api/skills/${enc(name)}/enabled`, { enabled }),
  create: (name: string, content: string) => api<SkillDetail>("POST", "/api/skills", { name, content }),
  update: (name: string, content: string) =>
    api<SkillDetail>("PUT", `/api/skills/${enc(name)}`, { body: content }),
  remove: (name: string) => api("DELETE", `/api/skills/${enc(name)}`),
  credentials: () => api<Credential[]>("GET", "/api/credentials"),
  discover: (userAsk: string) =>
    api<{ candidates: Candidate[] }>("POST", "/api/skills/wizard/discover", { user_ask: userAsk, language: "pt" }).then(
      (d) => d.candidates ?? [],
    ),
  build: (candidateId: string, userAsk: string, relatedIds: string[] = []) =>
    api<{ session_id: string }>("POST", "/api/skills/wizard/build", {
      candidate_id: candidateId,
      user_ask: userAsk,
      related_ids: relatedIds,
      language: "pt",
    }),
};

async function authedFetch(path: string, init: RequestInit = {}): Promise<Response> {
  const token = getToken();
  const resp = await fetch(path, {
    ...init,
    headers: { ...(init.headers ?? {}), ...(token ? { Authorization: `Bearer ${token}` } : {}) },
  });
  if (!resp.ok) {
    const text = await resp.text().catch(() => "");
    let body: unknown = text;
    try { body = JSON.parse(text); } catch { /* texto cru */ }
    throw new ApiError(resp.status, body);
  }
  return resp;
}

function download(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/** Baixa o ZIP com todas as skills (o motor exporta o conjunto inteiro). */
export async function exportSkillsArchive(): Promise<void> {
  const resp = await authedFetch("/api/skills/export/archive");
  download(await resp.blob(), "nexus-skills.zip");
}

/** Baixa só esta skill como SKILL.md. */
export function exportSkillFile(name: string, raw: string): void {
  download(new Blob([raw], { type: "text/markdown" }), `${name}-SKILL.md`);
}

export type ImportResult = { imported: string[]; skipped: { name: string; reason: string }[] };

/** Importa um ZIP de skills (sobrescreve as de mesmo nome). */
export async function importSkillsArchive(file: File): Promise<ImportResult> {
  const form = new FormData();
  form.append("file", file);
  const resp = await authedFetch("/api/skills/import/archive", { method: "POST", body: form });
  return (await resp.json()) as ImportResult;
}

export type BuildOutcome = { kind: "success"; skillName: string } | { kind: "failure"; reason: string };

/** Acompanha a sessão de build do wizard até o desfecho (ou abort). */
export async function watchBuild(
  sessionId: string,
  onStage: (stage: string) => void,
  signal: AbortSignal,
): Promise<BuildOutcome> {
  let pending: string | null = null;
  let created: string | null = null;
  try {
    for await (const ev of sseStream("GET", `/api/chat/${enc(sessionId)}/events`, undefined, signal)) {
      let d: Record<string, unknown> = {};
      try { d = JSON.parse(ev.data) as Record<string, unknown>; } catch { continue; }
      const args = (d.args ?? {}) as Record<string, unknown>;
      if (ev.event === "tool_call") {
        if (d.name === "spawn_subagents") onStage("reviewing");
        else if (d.name === "skill_manage" && args.action === "create") {
          onStage("saving");
          if (typeof args.name === "string") pending = args.name;
        }
      } else if (ev.event === "tool_result" && d.name === "skill_manage" && pending) {
        const preview = String(d.preview ?? "");
        if (/"ok"\s*:\s*true/.test(preview) && /created/i.test(preview)) created = pending;
        pending = null;
      } else if (ev.event === "reply") {
        const text = String(d.text ?? d.reply ?? "");
        const built = text.match(/Built skill[:\s]+"?([a-z0-9-]+)"?/i);
        if (built) return { kind: "success", skillName: built[1] };
        const failed = text.match(/Failed:\s*(.+)/i);
        if (failed) return { kind: "failure", reason: failed[1].trim() };
        if (created) return { kind: "success", skillName: created };
        return { kind: "failure", reason: text.slice(0, 200) || "o agente não concluiu a skill" };
      }
    }
  } catch (e) {
    if (signal.aborted) return { kind: "failure", reason: "cancelado" };
    if (created) return { kind: "success", skillName: created };
    return { kind: "failure", reason: errText(e) };
  }
  return created
    ? { kind: "success", skillName: created }
    : { kind: "failure", reason: "conexão com a sessão de build encerrada" };
}
