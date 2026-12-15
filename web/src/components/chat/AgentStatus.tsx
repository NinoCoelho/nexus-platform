import type { Msg } from "./chatUtils";
import {
  digestingWords, hintText, thinkingWords, toolWords, writingWords, type RoutingHint,
} from "./liveWords";
import { useLang } from "../../i18n";
import { useRotatingWord } from "./useRotatingWord";

export type AgentStatusInfo = { words: string[]; suffix?: string; key: string };

/** Linha de status do agente enquanto o turno roda: lista de palavras (varia) + sufixo fixo. */
export function agentStatusInfo(messages: Msg[], busy: boolean, thinking: boolean): AgentStatusInfo | null {
  if (!busy) return null;
  const last = messages[messages.length - 1];
  const running = last?.role === "assistant" ? last.tools?.filter((s) => s.status === "running") : undefined;
  if (running?.length) {
    const name = running[running.length - 1].name;
    const more = running.length > 1 ? ` (+${running.length - 1})` : "";
    return { words: toolWords(name), suffix: more, key: `tool:${name}` };
  }
  if (thinking) return { words: thinkingWords(), key: "think" };
  if (last?.role === "assistant" && last.content) return { words: writingWords(), key: "write" };
  if (last?.role === "assistant" && last.tools?.length) return { words: digestingWords(), key: "digest" };
  return null;
}

export function AgentStatus({ info, hint }: { info: AgentStatusInfo | null; hint?: RoutingHint | null }) {
  useLang();
  const word = useRotatingWord(info?.words ?? [], !!info);
  if (!info) return null;
  const h = hintText(hint);
  return (
    <div className="agent-status" role="status" aria-live="polite">
      <span className="agent-status-dot" />
      <span className="agent-status-word" key={word}>{word}{info.suffix ?? ""}…</span>
      {h && <span className="agent-status-hint">· {h}</span>}
    </div>
  );
}
