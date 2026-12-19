// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/**
 * AI assistant to create dashboard widgets and actions: the user
 * describes the goal, the agent converses (max. 2 questions) and returns a
 * proposal as JSON in a fenced block (`nexus-widget-proposal` /
 * `nexus-operation-proposal`). Widgets have a live preview with SQL
 * autocorrection; approving writes to `_data.md`.
 */
import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  previewWidget,
  startWizard,
  type DashboardWidget,
  type DashboardOperation,
  type VizType,
  type WidgetRefresh,
  type WidgetSize,
  type VizConfig,
  type WidgetQueryResult,
  type OperationKind,
  type WizardKind,
} from "../api/dashboard";
import { Button } from "../../Button";
import { Textarea } from "../../Input";
import { Dialog, toast } from "../../ui";
import { getVizComponent } from "../widgets/viz";
import type { VizConfig as VizVizConfig } from "../widgets/viz/types";
import Md from "./Md";
import { getSession, runChatTurn } from "./session";
import { useT, errorMessage } from "../../../i18n";

const MAX_RETRIES = 3;

interface Props {
  folder: string;
  kind: WizardKind;
  editing?: DashboardWidget | null;
  initialGoal?: string | null;
  onApproveWidget?: (widget: DashboardWidget) => void | Promise<void>;
  onApproveOperation?: (op: DashboardOperation) => void | Promise<void>;
  onCancel: () => void;
}

interface ChatMessage {
  role: "user" | "assistant";
  content: string;
  streaming?: boolean;
  autoRetry?: boolean;
}

const PROPOSAL_FENCE: Record<WizardKind, string> = {
  widget: "nexus-widget-proposal",
  operation: "nexus-operation-proposal",
};

function slug(s: string): string {
  return s
    .toLowerCase()
    .replace(/[^a-z0-9_-]+/g, "_")
    .replace(/^_+|_+$/g, "")
    .slice(0, 60);
}

function extractProposal(text: string, fenceTag: string): { json: unknown; stripped: string } | null {
  const re = new RegExp("```" + fenceTag + "\\s*\\n([\\s\\S]*?)```", "g");
  let lastMatch: RegExpExecArray | null = null;
  let m: RegExpExecArray | null;
  while ((m = re.exec(text)) !== null) lastMatch = m;
  if (!lastMatch) return null;
  try {
    const json = JSON.parse(lastMatch[1].trim());
    const stripped = text.replace(re, "").trim();
    return { json, stripped };
  } catch {
    return null;
  }
}

interface WidgetProposal extends DashboardWidget {
  summary?: string;
  alternatives?: VizType[];
}

function coerceWidget(raw: unknown): WidgetProposal | null {
  if (!raw || typeof raw !== "object") return null;
  const r = raw as Record<string, unknown>;
  const title = typeof r.title === "string" ? r.title.trim() : "";
  const query = typeof r.query === "string" ? r.query.trim() : "";
  if (!title) return null;
  const vizTypeRaw = String(r.viz_type ?? r.kind ?? "bar");
  const validVizTypes: VizType[] = ["bar", "line", "area", "pie", "donut", "table", "kpi"];
  const viz_type: VizType = validVizTypes.includes(vizTypeRaw as VizType)
    ? (vizTypeRaw as VizType)
    : "bar";
  const refreshRaw = String(r.refresh ?? "daily");
  const refresh: WidgetRefresh = refreshRaw === "manual" ? "manual" : "daily";
  const sizeRaw = String(r.size ?? "");
  const size: WidgetSize | undefined = (["sm", "md", "lg"] as WidgetSize[]).includes(sizeRaw as WidgetSize)
    ? (sizeRaw as WidgetSize)
    : undefined;
  const queryTables = Array.isArray(r.query_tables)
    ? r.query_tables.filter((t: unknown) => typeof t === "string")
    : undefined;
  const viz_config = (r.viz_config && typeof r.viz_config === "object")
    ? (r.viz_config as VizConfig)
    : undefined;
  const prompt = typeof r.prompt === "string" ? r.prompt.trim() : undefined;
  const summary = typeof r.summary === "string" ? r.summary.trim() : undefined;
  const alternatives = Array.isArray(r.alternatives)
    ? r.alternatives.filter(
        (v: unknown): v is VizType => typeof v === "string" && validVizTypes.includes(v as VizType) && v !== viz_type,
      )
    : undefined;
  return {
    id: typeof r.id === "string" && r.id ? r.id : `w_${slug(title)}`,
    title,
    viz_type,
    query,
    ...(queryTables?.length ? { query_tables: queryTables as string[] } : {}),
    ...(viz_config ? { viz_config } : {}),
    ...(prompt ? { prompt } : {}),
    refresh,
    last_refreshed_at: null,
    ...(size ? { size } : {}),
    ...(summary ? { summary } : {}),
    ...(alternatives?.length ? { alternatives } : {}),
  };
}

function coerceOperation(raw: unknown): DashboardOperation | null {
  if (!raw || typeof raw !== "object") return null;
  const r = raw as Record<string, unknown>;
  const label = typeof r.label === "string" ? r.label.trim() : "";
  if (!label) return null;
  const kindRaw = String(r.kind ?? "chat");
  const kind: OperationKind = kindRaw === "form" ? "form" : "chat";
  const op: DashboardOperation = {
    id: typeof r.id === "string" && r.id ? r.id : `op_${slug(label)}`,
    label,
    kind,
    prompt: kind === "chat" ? String(r.prompt ?? "").trim() : "",
  };
  if (kind === "form") {
    const table = typeof r.table === "string" ? r.table.trim() : "";
    if (!table) return null;
    op.table = table;
    if (r.prefill && typeof r.prefill === "object") {
      op.prefill = r.prefill as Record<string, unknown>;
    }
  } else if (!op.prompt) {
    return null;
  }
  return op;
}

export default function Wizard({
  folder,
  kind,
  editing,
  initialGoal,
  onApproveWidget,
  onApproveOperation,
  onCancel,
}: Props) {
  const { t } = useT();
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [draft, setDraft] = useState("");
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [committing, setCommitting] = useState(false);
  const [bootstrapped, setBootstrapped] = useState(false);
  const scrollRef = useRef<HTMLDivElement>(null);
  const fence = PROPOSAL_FENCE[kind];

  const [previewResult, setPreviewResult] = useState<WidgetQueryResult | null>(null);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [activeVizType, setActiveVizType] = useState<VizType | null>(null);

  const retryCountRef = useRef(0);
  const [autoRetrying, setAutoRetrying] = useState(false);
  const lastWidgetProposalRef = useRef<WidgetProposal | null>(null);
  const initialGoalSent = useRef(false);

  useEffect(() => {
    const el = scrollRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [messages]);

  const pollFirstReply = useCallback(async (sid: string) => {
    const deadline = Date.now() + 60_000;
    while (Date.now() < deadline) {
      try {
        const detail = await getSession(sid);
        const lastAssistant = [...detail.messages].reverse().find((m) => m.role === "assistant");
        if (lastAssistant?.content) {
          setMessages((m) => {
            const userTurns = m.filter((x) => x.role === "user");
            return [...userTurns, { role: "assistant", content: lastAssistant.content }];
          });
          setBootstrapped(true);
          setBusy(false);
          return;
        }
      } catch {
        /* tenta de novo */
      }
      await new Promise((r) => setTimeout(r, 800));
    }
    setBusy(false);
    toast(t("apps.wizard.timeout"), "error");
  }, []);

  const resetPreview = () => {
    setPreviewResult(null);
    setPreviewError(null);
    setPreviewLoading(false);
    setActiveVizType(null);
  };

  const sendInitialGoal = useCallback(async (goal: string) => {
    setBusy(true);
    resetPreview();
    retryCountRef.current = 0;
    setAutoRetrying(false);
    setMessages([{ role: "user", content: goal }]);
    try {
      const { session_id } = await startWizard(folder, kind, goal);
      setSessionId(session_id);
      void pollFirstReply(session_id);
    } catch (e) {
      setBusy(false);
      toast(t("apps.wizard.startFailed", { error: errorMessage(e) }), "error");
    }
  }, [folder, kind, pollFirstReply]);

  const sendFollowup = useCallback(async (text: string, opts?: { autoRetry?: boolean }) => {
    if (!sessionId || !text.trim()) return;
    setBusy(true);
    resetPreview();
    setMessages((m) => [
      ...m,
      { role: "user", content: text, autoRetry: opts?.autoRetry },
      { role: "assistant", content: "", streaming: true },
    ]);
    try {
      let buffer = "";
      const setLast = (content: string, streaming: boolean) =>
        setMessages((m) => {
          const next = [...m];
          const last = next[next.length - 1];
          if (last && last.role === "assistant") next[next.length - 1] = { role: "assistant", content, streaming };
          return next;
        });
      await runChatTurn(sessionId, text, (k, d) => {
        if (k === "delta") {
          buffer += String(d.text ?? "");
          setLast(buffer, true);
        } else if (k === "done") {
          setLast((d.reply as string) || buffer, false);
        }
      });
    } catch (e) {
      toast(t("apps.wizard.turnFailed", { error: errorMessage(e) }), "error");
      setMessages((m) => {
        if (m.length && m[m.length - 1].role === "assistant" && !m[m.length - 1].content) return m.slice(0, -1);
        return m;
      });
    } finally {
      setBusy(false);
    }
  }, [sessionId]);

  const handleSend = useCallback(() => {
    const text = draft.trim();
    if (!text || busy) return;
    setDraft("");
    retryCountRef.current = 0;
    setAutoRetrying(false);
    if (!sessionId) void sendInitialGoal(text);
    else void sendFollowup(text);
  }, [draft, busy, sessionId, sendInitialGoal, sendFollowup]);

  useEffect(() => {
    if (initialGoal && !initialGoalSent.current) {
      initialGoalSent.current = true;
      void sendInitialGoal(initialGoal);
    }
  }, [initialGoal, sendInitialGoal]);

  type Proposal =
    | { kind: "widget"; widget: WidgetProposal; prose: string }
    | { kind: "operation"; operation: DashboardOperation; prose: string };
  const proposal = useMemo<Proposal | null>(() => {
    for (let i = messages.length - 1; i >= 0; i--) {
      const m = messages[i];
      if (m.role !== "assistant") continue;
      if (m.streaming) return null;
      const extracted = extractProposal(m.content, fence);
      if (!extracted) return null;
      if (kind === "widget") {
        const w = coerceWidget(extracted.json);
        return w ? { kind: "widget", widget: w, prose: extracted.stripped } : null;
      }
      const op = coerceOperation(extracted.json);
      return op ? { kind: "operation", operation: op, prose: extracted.stripped } : null;
    }
    return null;
  }, [messages, fence, kind]);

  useEffect(() => {
    if (proposal?.kind === "widget") lastWidgetProposalRef.current = proposal.widget;
  }, [proposal]);

  // Live preview; if the SQL fails, asks the agent for a fix (up to MAX_RETRIES).
  useEffect(() => {
    if (proposal?.kind !== "widget") return;
    const w = proposal.widget;
    const viz = activeVizType ?? w.viz_type;
    if (!w.query) return;

    let cancelled = false;
    setPreviewLoading(true);
    setPreviewError(null);

    const retryOrFail = (message: string, hint: string) => {
      if (retryCountRef.current < MAX_RETRIES) {
        retryCountRef.current++;
        setAutoRetrying(true);
        setPreviewLoading(true);
        void sendFollowup(
          `The query execution failed with this error:\n${message}\n\n` +
            "Please fix the SQL and output a corrected nexus-widget-proposal." + hint,
          { autoRetry: true },
        );
      } else {
        setAutoRetrying(false);
        setPreviewError(message);
        setPreviewLoading(false);
      }
    };

    void (async () => {
      try {
        const result = await previewWidget(folder, {
          query: w.query,
          viz_type: viz,
          viz_config: w.viz_config,
          query_tables: w.query_tables,
        });
        if (cancelled) return;
        if (result.error) {
          retryOrFail(
            result.error,
            " Common issues: table 't' doesn't exist (use the actual table name, not 't'), " +
              "unsupported strftime specifiers, column name typos.",
          );
        } else {
          retryCountRef.current = 0;
          setAutoRetrying(false);
          setPreviewResult(result);
          setPreviewLoading(false);
        }
      } catch (e) {
        if (!cancelled) retryOrFail(errorMessage(e), "");
      }
    })();
    return () => { cancelled = true; };
  }, [proposal, activeVizType, folder, sendFollowup]);

  const handleApprove = useCallback(async () => {
    if (!proposal || committing) return;
    setCommitting(true);
    try {
      if (proposal.kind === "widget" && onApproveWidget) {
        await onApproveWidget({ ...proposal.widget, viz_type: activeVizType ?? proposal.widget.viz_type });
      } else if (proposal.kind === "operation" && onApproveOperation) {
        await onApproveOperation(proposal.operation);
      }
    } finally {
      setCommitting(false);
    }
  }, [proposal, committing, onApproveWidget, onApproveOperation, activeVizType]);

  const widgetProposal = proposal?.kind === "widget"
    ? proposal.widget
    : autoRetrying
      ? lastWidgetProposalRef.current
      : null;

  const vizOptions = useMemo<VizType[]>(() => {
    if (!widgetProposal) return [];
    return [widgetProposal.viz_type, ...(widgetProposal.alternatives ?? [])];
  }, [widgetProposal]);
  const currentViz = activeVizType ?? widgetProposal?.viz_type ?? null;
  const title = editing ? t("apps.wizard.editTitle", { title: editing.title }) : kind === "widget" ? t("apps.wizard.createWidget") : t("apps.wizard.createAction");
  const placeholder = editing ? t("apps.wizard.editPh") : kind === "widget" ? t("apps.wizard.createWidgetPh") : t("apps.wizard.createActionPh");
  const vizLabels: Record<string, string> = {
    bar: t("apps.viz.bar"), line: t("apps.viz.line"), area: t("apps.viz.area"), pie: t("apps.viz.pie"),
    donut: t("apps.viz.donut"), table: t("apps.viz.table"), kpi: t("apps.viz.kpi"),
  };

  return (
    <Dialog open wide title={title} onClose={onCancel}>
      <div className="ad-wz-transcript" ref={scrollRef}>
        {messages.length === 0 && !busy && <p className="ad-hint ad-prewrap">{placeholder}</p>}
        {messages.map((m, i) => {
          const extracted = m.role === "assistant" && !m.streaming ? extractProposal(m.content, fence) : null;
          const content = extracted ? extracted.stripped : m.content;
          const cls = m.autoRetry ? "system" : m.role;
          return (
            <div key={i} className={`ad-wz-msg ad-wz-msg-${cls}`}>
              <Md>{content || (m.streaming ? "…" : "")}</Md>
            </div>
          );
        })}
        {busy && !bootstrapped && messages.length === 1 && (
          <div className="ad-wz-msg ad-wz-msg-assistant"><span className="ad-hint">{t("apps.wizard.thinking")}</span></div>
        )}
      </div>

      {widgetProposal && (
        <div className="ad-wz-proposal">
          <div className="ad-wz-proposal-title">{widgetProposal.title}</div>
          {widgetProposal.summary && !autoRetrying && <p className="ad-hint">{widgetProposal.summary}</p>}

          {vizOptions.length > 1 && !autoRetrying && (
            <div className="ad-pills" role="group">
              {vizOptions.map((vt) => (
                <button
                  key={vt}
                  type="button"
                  className={`ad-pill${vt === currentViz ? " active" : ""}`}
                  onClick={() => setActiveVizType(vt === widgetProposal.viz_type ? null : vt)}
                  disabled={previewLoading}
                >
                  {vizLabels[vt] ?? vt}
                </button>
              ))}
            </div>
          )}

          <div className="ad-wz-preview">
            {(previewLoading || autoRetrying) && !previewError && (
              <p className="ad-hint ad-center">
                {autoRetrying ? t("apps.wizard.fixing", { n: retryCountRef.current, max: MAX_RETRIES }) : t("apps.wizard.loadingPreview")}
              </p>
            )}
            {!previewLoading && !autoRetrying && previewError && (
              <div className="ad-error">
                <strong>{t("apps.wizard.queryFailed")}</strong>
                <div className="ad-mono">{previewError}</div>
              </div>
            )}
            {!previewLoading && !autoRetrying && !previewError && previewResult && previewResult.rows.length > 0 && currentViz && (
              <Suspense fallback={<p className="ad-hint ad-center">{t("common.chart.loading")}</p>}>
                <WidgetPreviewRenderer
                  vizType={currentViz}
                  result={previewResult}
                  config={(widgetProposal.viz_config as VizVizConfig) ?? {}}
                />
              </Suspense>
            )}
            {!previewLoading && !autoRetrying && !previewError && previewResult && previewResult.rows.length === 0 && (
              <p className="ad-hint">{t("apps.wizard.zeroRows")}</p>
            )}
          </div>

          <div className="ad-wz-proposal-actions">
            <Button
              variant="primary"
              size="compact"
              onClick={() => void handleApprove()}
              loading={committing}
              disabled={previewLoading || autoRetrying || !!previewError || (!!previewResult && previewResult.error !== undefined)}
            >
              {t("apps.wizard.addToDashboard")}
            </Button>
            <span className="ad-hint">{t("apps.wizard.refine")}</span>
          </div>
        </div>
      )}

      {proposal?.kind === "operation" && (
        <div className="ad-wz-proposal">
          <div className="ad-wz-proposal-title">{t("apps.wizard.proposedAction")}</div>
          <pre className="ad-pre">{JSON.stringify(proposal.operation, null, 2)}</pre>
          <div className="ad-wz-proposal-actions">
            <Button variant="primary" size="compact" onClick={() => void handleApprove()} loading={committing}>
              {t("apps.wizard.createActionBtn")}
            </Button>
            <span className="ad-hint">{t("apps.wizard.refine")}</span>
          </div>
        </div>
      )}

      <div className="ad-wz-input">
        <Textarea
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          placeholder={messages.length === 0 ? placeholder : t("apps.wizard.replyPh")}
          rows={3}
          disabled={busy}
          onKeyDown={(e) => {
            if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
              e.preventDefault();
              handleSend();
            }
          }}
        />
        <div className="ad-wz-input-actions">
          <Button variant="ghost" onClick={onCancel} disabled={committing}>{t("common.cancel")}</Button>
          <Button variant="primary" onClick={handleSend} disabled={!draft.trim()} loading={busy} title={t("apps.wizard.sendTitle")}>
            {sessionId ? t("apps.chat.send") : t("apps.wizard.start")}
          </Button>
        </div>
      </div>
    </Dialog>
  );
}

function WidgetPreviewRenderer({ vizType, result, config }: { vizType: VizType; result: WidgetQueryResult; config: VizVizConfig }) {
  const Component = getVizComponent(vizType);
  return <Component columns={result.columns} rows={result.rows} config={config} />;
}
