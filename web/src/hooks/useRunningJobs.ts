// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/**
 * Tarefas em segundo plano: `GET /api/jobs` (carga inicial), eventos
 * `job_started`/`job_done` do canal global e `POST /api/jobs/{id}/kill`
 * (routes/jobs.py). Também mantém um feed curto de eventos para o sino e
 * dispara toasts.
 */
import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../api";
import { toast } from "../components/ui";
import { t } from "../i18n";
import { useGlobalEvents } from "./useGlobalEvents";

export interface RunningJob {
  id: string;
  type: string;
  label: string;
  session_id: string | null;
  started_at: number;
  extra?: { index?: number; total?: number; child_session_id?: string; model?: string; prompt?: string } | null;
}

export interface JobFeedItem {
  key: string;
  kind: "job_started" | "job_done";
  label: string;
  sessionId: string | null;
  at: number;
}

const FEED_MAX = 30;

export function useRunningJobs() {
  const [jobs, setJobs] = useState<RunningJob[]>([]);
  const [feed, setFeed] = useState<JobFeedItem[]>([]);
  const known = useRef(new Map<string, RunningJob>());

  const refresh = useCallback(() => {
    api<{ jobs: RunningJob[] }>("GET", "/api/jobs")
      .then((r) => {
        // Mescla com o que os eventos já trouxeram: o servidor é a verdade para o
        // que ele lista, mas um job_started que chegou durante o fetch não some.
        const list = r.jobs ?? [];
        const ids = new Set(list.map((j) => j.id));
        const startedAfter = Date.now() / 1000 - 30;
        const kept = [...known.current.values()].filter((j) => !ids.has(j.id) && j.started_at > startedAfter);
        const merged = [...list, ...kept];
        known.current = new Map(merged.map((j) => [j.id, j]));
        setJobs(merged);
      })
      .catch(() => {});
  }, []);

  useEffect(() => {
    refresh();
    // rede de segurança: eventos perdidos numa reconexão do SSE
    const id = window.setInterval(refresh, 30000);
    return () => window.clearInterval(id);
  }, [refresh]);

  const pushFeed = (item: Omit<JobFeedItem, "key" | "at">) =>
    setFeed((prev) => [{ ...item, key: `${Date.now()}-${Math.random()}`, at: Date.now() }, ...prev].slice(0, FEED_MAX));

  useGlobalEvents((e) => {
    if (e.kind === "job_started") {
      const d = e.data;
      const id = String(d.id ?? "");
      if (!id || known.current.has(id)) return;
      const job: RunningJob = {
        id,
        type: String(d.type ?? ""),
        label: String(d.label ?? "tarefa"),
        session_id: typeof d.session_id === "string" ? d.session_id : null,
        started_at: typeof d.started_at === "number" ? d.started_at : Date.now() / 1000,
      };
      known.current.set(id, job);
      setJobs((prev) => [...prev, job]);
      pushFeed({ kind: "job_started", label: job.label, sessionId: job.session_id });
      toast(t("notifications.jobs.started", { label: job.label }));
    } else if (e.kind === "job_done") {
      const id = String(e.data.job_id ?? "");
      const job = known.current.get(id);
      known.current.delete(id);
      setJobs((prev) => prev.filter((j) => j.id !== id));
      const label = job?.label ?? String(e.data.type ?? t("notifications.jobs.defaultLabel"));
      pushFeed({ kind: "job_done", label, sessionId: job?.session_id ?? null });
      toast(t("notifications.jobs.done", { label }), "success");
    }
  });

  const killJob = useCallback(async (id: string) => {
    try {
      await api("POST", `/api/jobs/${encodeURIComponent(id)}/kill`);
      known.current.delete(id);
      setJobs((prev) => prev.filter((j) => j.id !== id));
      toast(t("notifications.jobs.killed"));
    } catch {
      toast(t("notifications.jobs.killFailed"), "error");
      refresh();
    }
  }, [refresh]);

  return { jobs, feed, killJob };
}
