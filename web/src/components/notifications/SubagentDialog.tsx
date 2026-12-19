// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useEffect, useRef, useState } from "react";
import { sseStream } from "../../api";
import { Dialog } from "../ui";
import type { RunningJob } from "../../hooks/useRunningJobs";
import { useT } from "../../i18n";

interface ToolStep { key: string; name: string; args?: string; result?: string; done: boolean }

/** Acompanhamento ao vivo de um subagente: texto que ele escreve e ferramentas que chama. */
export function SubagentDialog({ job, onClose }: { job: RunningJob; onClose: () => void }) {
  const { t } = useT();
  const [text, setText] = useState("");
  const [steps, setSteps] = useState<ToolStep[]>([]);
  const [error, setError] = useState<string | null>(null);
  const endRef = useRef<HTMLDivElement>(null);
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, []);
  const secs = Math.max(0, Math.floor(now / 1000 - job.started_at));
  const child = job.extra?.child_session_id;

  useEffect(() => {
    if (!job.session_id || !child) return;
    const ac = new AbortController();
    (async () => {
      try {
        for await (const ev of sseStream("GET", `/api/chat/${encodeURIComponent(job.session_id!)}/events`, undefined, ac.signal)) {
          let d: Record<string, unknown>;
          try { d = JSON.parse(ev.data) as Record<string, unknown>; } catch { continue; }
          if (d.child_session_id !== child) continue;
          if (ev.event === "subagent_delta") setText((t) => t + String(d.text ?? ""));
          else if (ev.event === "subagent_tool") {
            const id = String(d.call_id ?? d.name ?? "");
            setSteps((prev) => {
              const i = d.status === "done" ? prev.findIndex((s) => !s.done && s.name === d.name) : -1;
              if (i >= 0) {
                const next = [...prev];
                next[i] = { ...next[i], done: true, result: String(d.result_preview ?? "") };
                return next;
              }
              return [...prev, { key: `${id}-${prev.length}`, name: String(d.name ?? ""), args: String(d.args_preview ?? ""), done: d.status === "done", result: String(d.result_preview ?? "") }];
            });
          } else if (ev.event === "subagent_done") {
            if (d.error) setError(String(d.error));
            else onClose();
          }
        }
      } catch {
        /* aborto ao fechar */
      }
    })();
    return () => ac.abort();
  }, [job.session_id, child, onClose]);

  useEffect(() => { endRef.current?.scrollIntoView({ block: "end" }); }, [text, steps]);

  return (
    <Dialog open title={t("notifications.sub.title", { label: job.label || t("notifications.sub.noLabel") })} onClose={onClose} wide
      actions={<button className="nt-stop" onClick={onClose}>{t("notifications.sub.close")}</button>}>
      <div className="nt-sub-meta">
        <span title={t("notifications.sub.model")}>{t("notifications.sub.model")}: <b>{job.extra?.model || t("notifications.sub.modelDefault")}</b></span>
        {job.extra?.index != null && (job.extra.total ?? 1) > 1 && <span>{t("notifications.sub.task", { i: job.extra.index + 1, n: job.extra.total ?? 1 })}</span>}
        <span>{t("notifications.sub.time")}: <b>{Math.floor(secs / 60)}min {secs % 60}s</b></span>
        <span>{t("notifications.sub.tools")}: <b>{steps.length}</b></span>
      </div>
      {job.extra?.prompt && (
        <details className="nt-sub-prompt"><summary>{t("notifications.sub.received")}</summary><pre className="nt-sub-text">{job.extra.prompt}</pre></details>
      )}
      <div className="nt-sub">
        <p className="nt-sub-note">{t("notifications.sub.note")}</p>
        {steps.map((s) => (
          <div key={s.key} className={`nt-sub-step ${s.done ? "done" : ""}`}>
            <strong>{s.done ? "✓" : "…"} {s.name}</strong>
            {s.args && <code>{s.args}</code>}
            {s.done && s.result && <em>{s.result}</em>}
          </div>
        ))}
        {text && <pre className="nt-sub-text">{text}</pre>}
        {!text && steps.length === 0 && !error && <p className="nt-sub-note">{t("notifications.sub.waiting")}</p>}
        {error && <p className="nt-sub-err">{t("notifications.sub.error", { error })}</p>}
        <div ref={endRef} />
      </div>
    </Dialog>
  );
}
