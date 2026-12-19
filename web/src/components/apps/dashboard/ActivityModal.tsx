// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/**
 * Janela somente leitura para uma execução de ação em segundo plano (ou já
 * concluída): linha do tempo de textos e chamadas de ferramenta, ao vivo
 * enquanto roda.
 */
import { useEffect, useRef, useState } from "react";
import { useT } from "../../../i18n";
import { Button } from "../../Button";
import { Dialog } from "../../ui";
import Md from "./Md";
import { HIDDEN_SEED_MARKER, getSession, subscribeSession } from "./session";
import type { OpRunStatus } from "./operations/OperationChips";

interface Props {
  sessionId: string;
  title: string;
  status?: OpRunStatus;
  onClose: () => void;
}

type Step =
  | { id: string; type: "text"; text: string }
  | { id: string; type: "tool"; tool: string; args?: unknown; result?: string; status: "pending" | "done" };

interface Live {
  steps: Step[];
  reply: string;
}

function short(v: unknown, max = 600): string {
  if (v == null) return "";
  const s = typeof v === "string" ? v : JSON.stringify(v, null, 2);
  return s.length > max ? `${s.slice(0, max)}…` : s;
}

export default function ActivityModal({ sessionId, title, status, onClose }: Props) {
  const { t } = useT();
  const statusLabel: Record<OpRunStatus, string> = { running: t("apps.run.running"), done: t("apps.run.done"), failed: t("apps.run.failed") };
  const [live, setLive] = useState<Live>({ steps: [], reply: "" });
  const [loading, setLoading] = useState(true);
  const counter = useRef(0);
  const streaming = status === "running";
  const nextId = (p: string) => `${p}-${counter.current++}`;

  // Histórico persistido.
  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const detail = await getSession(sessionId);
        if (cancelled) return;
        const steps: Step[] = [];
        let lastReply = "";
        const raw = detail.messages;
        for (let i = 0; i < raw.length; i++) {
          const m = raw[i];
          if (m.role !== "assistant") continue;
          const toolCalls = Array.isArray(m.tool_calls)
            ? (m.tool_calls as Array<{ id?: string; name?: string; arguments?: unknown }>)
            : [];
          const byId = new Map<string, string>();
          const byPos: string[] = [];
          let j = i + 1;
          while (j < raw.length && raw[j].role === "tool") {
            const c = raw[j].content ?? "";
            if (raw[j].tool_call_id) byId.set(raw[j].tool_call_id!, c);
            byPos.push(c);
            j++;
          }
          if (m.content) {
            steps.push({ id: nextId("h-t"), type: "text", text: m.content });
            lastReply = m.content;
          }
          toolCalls.forEach((tc, idx) => {
            if (!tc.name) return;
            steps.push({
              id: nextId("h-c"),
              type: "tool",
              tool: tc.name,
              args: tc.arguments,
              result: byId.get(tc.id ?? "") ?? byPos[idx],
              status: "done",
            });
          });
          i = j - 1;
        }
        setLive({ steps, reply: lastReply });
      } catch {
        /* sessão ainda sem histórico */
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => { cancelled = true; };
  }, [sessionId]);

  // Eventos ao vivo (só enquanto roda).
  useEffect(() => {
    if (!streaming) return;
    return subscribeSession(sessionId, (kind, data) => {
      if (kind === "tool_call") {
        const step: Step = { id: nextId("l-c"), type: "tool", tool: String(data.name ?? ""), args: data.args, status: "pending" };
        setLive((p) => ({ ...p, steps: [...p.steps, step] }));
      } else if (kind === "tool_result") {
        const name = String(data.name ?? "");
        const full = (data.result ?? data.result_preview ?? data.preview) as string | undefined;
        setLive((p) => {
          const steps = [...p.steps];
          for (let i = steps.length - 1; i >= 0; i--) {
            const s = steps[i];
            if (s.type === "tool" && s.tool === name && s.status === "pending") {
              steps[i] = { ...s, status: "done", result: typeof full === "string" ? full : short(full) };
              break;
            }
          }
          return { ...p, steps };
        });
      } else if (kind === "delta") {
        const chunk = String(data.text ?? "");
        if (!chunk) return;
        setLive((p) => {
          const accum = p.reply + chunk;
          const tail = p.steps[p.steps.length - 1];
          if (tail && tail.type === "text" && tail.id.startsWith("l-t-")) {
            return { reply: accum, steps: [...p.steps.slice(0, -1), { ...tail, text: accum }] };
          }
          return { reply: accum, steps: [...p.steps, { id: nextId("l-t"), type: "text", text: accum }] };
        });
      } else if (kind === "reply") {
        const text = String(data.text ?? "");
        setLive((p) => ({
          reply: text,
          steps: [...p.steps.filter((s) => s.type !== "text" || !s.id.startsWith("l-t-")), { id: nextId("l-t"), type: "text", text }],
        }));
      }
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sessionId, streaming]);

  const strip = (x: string) => (x.startsWith(HIDDEN_SEED_MARKER) ? x.slice(HIDDEN_SEED_MARKER.length) : x);

  return (
    <Dialog
      open
      wide
      title={title}
      onClose={onClose}
      actions={<Button variant="secondary" onClick={onClose}>{t("common.close")}</Button>}
    >
      {status && (
        <div className={`ad-run-status ad-run-status-${status}`}>
          {streaming && <span className="ad-spin" aria-hidden />}
          {statusLabel[status]}
        </div>
      )}
      <div className="ad-activity">
        {loading && live.steps.length === 0 ? (
          <p className="ad-hint">{t("common.loading")}</p>
        ) : live.steps.length === 0 ? (
          <p className="ad-hint">{t("apps.activity.empty")}</p>
        ) : (
          live.steps.map((s) =>
            s.type === "text" ? (
              <Md key={s.id} sessionId={sessionId}>{strip(s.text)}</Md>
            ) : (
              <details key={s.id} className={`ad-tool ad-tool-${s.status}`}>
                <summary>
                  {s.status === "pending" && <span className="ad-spin" aria-hidden />}
                  <code>{s.tool}</code>
                </summary>
                {s.args !== undefined && <pre className="ad-pre">{short(s.args)}</pre>}
                {s.result && <pre className="ad-pre">{short(s.result, 1500)}</pre>}
              </details>
            ),
          )
        )}
      </div>
    </Dialog>
  );
}
