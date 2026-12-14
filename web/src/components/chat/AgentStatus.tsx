import type { Msg } from "./chatUtils";

/** Linha de status do agente enquanto o turno roda. */
export function agentStatusText(messages: Msg[], busy: boolean, thinking: boolean): string | null {
  if (!busy) return null;
  const last = messages[messages.length - 1];
  const running = last?.role === "assistant" ? last.tools?.filter((s) => s.status === "running") : undefined;
  if (running?.length) {
    const more = running.length > 1 ? ` (+${running.length - 1})` : "";
    return `Executando ${running[running.length - 1].name}${more}…`;
  }
  if (thinking) return "Pensando…";
  if (last?.role === "assistant" && last.content) return "Escrevendo…";
  if (last?.role === "assistant" && last.tools?.length) return "Analisando resultados…";
  return null;
}

export function AgentStatus({ text }: { text: string | null }) {
  if (!text) return null;
  return (
    <div className="agent-status" role="status" aria-live="polite">
      <span className="agent-status-dot" />
      {text}
    </div>
  );
}
