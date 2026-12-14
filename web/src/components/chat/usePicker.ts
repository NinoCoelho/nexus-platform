import { useEffect, useMemo, useState } from "react";
import { api } from "../../api";
import type { BotItem } from "./bots";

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

/**
 * Autocomplete do composer: "@" menciona um bot, "/" no início lista os
 * comandos. `choose` devolve o novo texto e a posição do cursor.
 */
export function usePicker(input: string, caret: number, bots: BotItem[]) {
  const commands = useCommands();
  const [dismissed, setDismissed] = useState("");
  const [active, setActive] = useState(0);

  const trigger = useMemo(() => {
    const before = input.slice(0, caret);
    const slash = /^\/([\w-]*)$/.exec(before);
    if (slash) return { kind: "slash" as const, query: slash[1].toLowerCase(), start: 0 };
    const m = /(^|\s)@([\w-]*)$/.exec(before);
    if (m) return { kind: "mention" as const, query: m[2].toLowerCase(), start: before.length - m[2].length - 1 };
    return null;
  }, [input, caret]);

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
    return bots
      .filter((b) => b.handle && (b.handle.toLowerCase().includes(trigger.query) || b.name.toLowerCase().includes(trigger.query)))
      .slice(0, 8)
      .map((b) => ({ key: b.id, label: `@${b.handle}`, hint: b.name, insert: `@${b.handle} `, color: b.color }));
  }, [trigger, commands, bots]);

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
