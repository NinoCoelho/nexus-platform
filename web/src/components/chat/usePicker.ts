// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useEffect, useMemo, useState } from "react";
import { api } from "../../api";
import type { BotItem } from "./bots";
import { skillsApi } from "../skills/api";

export type PickItem = { key: string; label: string; hint?: string; insert: string; color?: string };
type Command = { name: string; description: string; args_hint?: string };

let commandsCache: Command[] | null = null;

/** Comandos "/" do motor — estáticos por processo, buscados uma vez. */
function useCommands(): Command[] {
  const [cmds, setCmds] = useState<Command[]>(commandsCache ?? []);
  useEffect(() => {
    if (commandsCache) return;
    api<Command[]>("GET", "/api/commands")
      .then((r) => { commandsCache = Array.isArray(r) ? r : []; setCmds(commandsCache); })
      .catch(() => { /* sem picker de comandos */ });
  }, []);
  return cmds;
}

type Cred = { name: string; kind: string };
let credsCache: Cred[] | null = null;

/** Credenciais "$" do usuário — buscadas só quando o "$" é usado pela primeira vez. */
function useCredentials(enabled: boolean): Cred[] {
  const [creds, setCreds] = useState<Cred[]>(credsCache ?? []);
  useEffect(() => {
    if (!enabled) return;
    let alive = true;
    skillsApi.credentials()
      .then((r) => { credsCache = Array.isArray(r) ? r : []; if (alive) setCreds(credsCache); })
      .catch(() => { /* sem picker de credenciais */ });
    return () => { alive = false; };
  }, [enabled]);
  return creds;
}

type FileHit = { path: string; type: string };

/** Referência `#arquivo` (ou `#"caminho com espaço`) no fim do texto antes do cursor. */
export function parseHashTrigger(before: string): { query: string; start: number } | null {
  const m = /(^|\s)#("[^"\n]*|[^\s#"]*)$/.exec(before);
  if (!m) return null;
  return { query: m[2].replace(/^"/, ""), start: before.length - m[2].length - 1 };
}

/** Texto inserido para um arquivo: aspas quando o caminho tem espaço. */
export function hashInsert(path: string): string {
  return (/\s/.test(path) ? `#"${path}"` : `#${path}`) + " ";
}

/** Busca incremental de arquivos do vault (qualquer tipo) para o gatilho "#". */
function useVaultFiles(query: string | null): FileHit[] {
  const [hits, setHits] = useState<FileHit[]>([]);
  useEffect(() => {
    if (query === null) { setHits([]); return; }
    let alive = true;
    const t = setTimeout(() => {
      api<{ results: FileHit[] }>("GET", `/api/vault/mention?q=${encodeURIComponent(query)}&limit=24`)
        .then((d) => { if (alive) setHits((d.results ?? []).filter((h) => h.type === "file").slice(0, 8)); })
        .catch(() => { if (alive) setHits([]); });
    }, 120);
    return () => { alive = false; clearTimeout(t); };
  }, [query]);
  return hits;
}

/**
 * Autocomplete do composer: "@" menciona um bot, "$" uma credencial, "#" um arquivo do vault, "/" no
 * início lista os comandos. `choose` devolve o novo texto e a posição do cursor.
 */
export function usePicker(input: string, caret: number, bots: BotItem[]) {
  const commands = useCommands();
  const [wantCreds, setWantCreds] = useState(false);
  const creds = useCredentials(wantCreds);
  const [dismissed, setDismissed] = useState("");
  const [active, setActive] = useState(0);

  const trigger = useMemo(() => {
    const before = input.slice(0, caret);
    const slash = /^\/([\w-]*)$/.exec(before);
    if (slash) return { kind: "slash" as const, query: slash[1].toLowerCase(), start: 0 };
    const d = /(^|[\s(=:"'])\$([\w-]*)$/.exec(before);
    if (d) return { kind: "cred" as const, query: d[2].toLowerCase(), start: before.length - d[2].length - 1 };
    const h = parseHashTrigger(before);
    if (h) return { kind: "file" as const, query: h.query.toLowerCase(), start: h.start };
    const m = /(^|\s)@([\w-]*)$/.exec(before);
    if (m) return { kind: "mention" as const, query: m[2].toLowerCase(), start: before.length - m[2].length - 1 };
    return null;
  }, [input, caret]);

  useEffect(() => { if (trigger?.kind === "cred") setWantCreds(true); }, [trigger?.kind]);
  const fileHits = useVaultFiles(trigger?.kind === "file" ? trigger.query : null);

  const items = useMemo<PickItem[]>(() => {
    if (!trigger) return [];
    if (trigger.kind === "slash") {
      return commands
        .filter((c) => c.name.toLowerCase().startsWith(trigger.query))
        .map((c) => ({
          key: c.name, label: `/${c.name}`, insert: `/${c.name} `,
          hint: [c.args_hint, c.description].filter(Boolean).join(" · "),
        }));
    }
    if (trigger.kind === "cred") {
      return creds
        .filter((c) => c.name.toLowerCase().includes(trigger.query))
        .slice(0, 8)
        .map((c) => ({ key: c.name, label: `$${c.name}`, hint: c.kind, insert: `$${c.name} ` }));
    }
    if (trigger.kind === "file") {
      return fileHits.map((f) => {
        const i = f.path.lastIndexOf("/");
        return {
          key: f.path, label: f.path.slice(i + 1), hint: i >= 0 ? f.path.slice(0, i) : "",
          insert: hashInsert(f.path),
        };
      });
    }
    return bots
      .filter((b) => b.handle && (b.handle.toLowerCase().includes(trigger.query) || b.name.toLowerCase().includes(trigger.query)))
      .slice(0, 8)
      .map((b) => ({ key: b.id, label: `@${b.handle}`, hint: b.name, insert: `@${b.handle} `, color: b.color }));
  }, [trigger, commands, bots, creds, fileHits]);

  const triggerKey = trigger ? `${trigger.kind}:${trigger.start}` : "";
  useEffect(() => { setActive(0); }, [triggerKey, trigger?.query]);
  useEffect(() => { if (!trigger) setDismissed(""); }, [trigger]);

  const open = trigger !== null && items.length > 0 && dismissed !== triggerKey;

  function choose(item: PickItem): { text: string; caret: number } | null {
    if (!trigger) return null;
    const text = input.slice(0, trigger.start) + item.insert + input.slice(caret);
    return { text, caret: trigger.start + item.insert.length };
  }

  return {
    open, items, active, setActive,
    close: () => setDismissed(triggerKey),
    move: (d: number) => setActive((a) => (a + d + items.length) % items.length),
    choose,
  };
}
