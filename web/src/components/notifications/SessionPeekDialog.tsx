// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError } from "../../api";
import { Button } from "../Button";
import { Dialog, toast } from "../ui";
import { HitlDialog } from "../chat/HitlDialog";
import type { UserRequest } from "../chat/chatUtils";
import { RichMarkdown } from "../markdown/RichMarkdown";
import { kanban, type SessionMsg } from "../kanban/api";
import { errorMessage, useT } from "../../i18n";
import "../kanban/kanban.css";

type Pending = UserRequest & { session_id?: string };

const short = (v: unknown) => {
  const s = typeof v === "string" ? v : JSON.stringify(v ?? "");
  return s.length > 160 ? `${s.slice(0, 160)}…` : s;
};

/** Read-only transcript of any session (including automatic, bot-less ones). */
function Transcript({ sessionId }: { sessionId: string }) {
  const { t } = useT();
  const [msgs, setMsgs] = useState<SessionMsg[]>([]);
  const [err, setErr] = useState("");
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let stop = false;
    kanban.session(sessionId)
      .then((d) => { if (!stop) setMsgs(d.messages ?? []); })
      .catch((e) => { if (!stop) setErr(errorMessage(e)); })
      .finally(() => { if (!stop) setLoading(false); });
    return () => { stop = true; };
  }, [sessionId]);

  const visible = msgs.filter((m) => m.role === "assistant" || m.role === "user");
  const toolResult = (id?: string) => msgs.find((m) => m.role === "tool" && m.tool_call_id === id)?.content ?? "";
  return (
    <div className="kbx-activity">
      {err && <p className="banner kbx-err" role="alert">{err}</p>}
      {loading && <p className="kbx-empty">{t("notifications.peek.loading")}</p>}
      {!loading && !err && visible.length === 0 && <p className="kbx-empty">{t("notifications.peek.empty")}</p>}
      {visible.map((m, i) => (
        <div key={i} className={`kbx-msg ${m.role}`}>
          <span className="kbx-msg-role">{m.role === "user" ? t("notifications.peek.request") : t("notifications.peek.agent")}</span>
          {m.content?.trim() && <div className="kbx-md"><RichMarkdown text={m.content.replace(/^<!-- nx:hidden-seed -->\n/, "")} /></div>}
          {m.tool_calls?.map((tc, j) => (
            <details key={j} className="kbx-tool">
              <summary><code>{tc.name}</code> <span>{short(tc.arguments)}</span></summary>
              <pre>{short(toolResult(tc.id)) || "—"}</pre>
            </details>
          ))}
        </div>
      ))}
    </div>
  );
}

/**
 * Popup for a session's HITL, usable for sessions that no bot owns (kanban,
 * workflows, schedulers): shows the pending question (answerable) and the
 * conversation behind a "Show conversation" toggle, read-only.
 */
export function SessionPeekDialog({
  sessionId, requestId, showConversation = false, onClose, onOpenChat,
}: {
  sessionId: string;
  requestId?: string;
  /** Opens with the transcript visible (a link to what a run did, not to a question). */
  showConversation?: boolean;
  onClose: () => void;
  onOpenChat: (sessionId: string) => void;
}) {
  const { t } = useT();
  const [queue, setQueue] = useState<Pending[] | null>(null);
  const [title, setTitle] = useState("");
  const [hasBot, setHasBot] = useState(false);
  const [showConv, setShowConv] = useState(showConversation);
  const [busy, setBusy] = useState(false);
  const inflight = useRef(false);

  const loadPending = useCallback(async () => {
    try {
      const r = await api<{ pending: Pending[] }>("GET", "/api/notifications/pending");
      const mine = (r.pending ?? []).filter((p) => p.session_id === sessionId);
      // the one the user clicked first
      mine.sort((a, b) => (a.request_id === requestId ? -1 : b.request_id === requestId ? 1 : 0));
      setQueue(mine);
    } catch {
      setQueue([]);
    }
  }, [sessionId, requestId]);

  useEffect(() => {
    void loadPending();
    api<{ title?: string | null; project_id?: string | null }>("GET", `/api/sessions/${sessionId}?limit=1`)
      .then((d) => { setTitle(d.title ?? ""); setHasBot(!!d.project_id); })
      .catch(() => {});
  }, [sessionId, loadPending]);

  const current = queue?.[0] ?? null;
  // Answered/cancelled/expired: advance to the next request; close when that was the last one.
  const drop = (rid: string) => {
    const rest = (queue ?? []).filter((x) => x.request_id !== rid);
    if (rest.length === 0) onClose();
    else setQueue(rest);
  };

  const answer = async (value: string | Record<string, unknown>) => {
    if (!current || inflight.current) return;
    inflight.current = true;
    setBusy(true);
    try {
      await api("POST", `/api/chat/${sessionId}/respond`, {
        request_id: current.request_id,
        answer: typeof value === "string" ? value : JSON.stringify(value),
      });
      drop(current.request_id);
    } catch (e) {
      if (e instanceof ApiError && (e.status === 404 || e.status === 409)) {
        toast(t("chat.hitl.expired"), "error");
        drop(current.request_id);
      } else {
        toast(t("chat.hitl.sendFailed"), "error");
      }
    } finally {
      inflight.current = false;
      setBusy(false);
    }
  };

  const cancel = async () => {
    if (!current) return;
    setBusy(true);
    try { await api("POST", `/api/chat/${sessionId}/hitl/${current.request_id}/cancel`); } catch { /* already resolved */ }
    drop(current.request_id);
    setBusy(false);
  };

  const convToggle = (
    <div className="nt-peek-conv">
      <Button variant="ghost" onClick={() => setShowConv((v) => !v)}>
        {showConv ? t("notifications.peek.hideConversation") : t("notifications.peek.showConversation")}
      </Button>
      {hasBot && <Button variant="ghost" onClick={() => onOpenChat(sessionId)}>{t("notifications.peek.openInChat")}</Button>}
      {showConv && <Transcript sessionId={sessionId} />}
    </div>
  );

  if (current) {
    return (
      <HitlDialog request={current} minimized={false} busy={busy} onMinimize={() => onClose()} onAnswer={(a) => void answer(a)} onCancel={() => void cancel()}>
        {title && <p className="muted nt-peek-where">↳ {title}</p>}
        {convToggle}
      </HitlDialog>
    );
  }
  return (
    <Dialog
      open
      wide={showConv}
      title={title || t("notifications.peek.title")}
      onClose={onClose}
      actions={<Button variant="ghost" onClick={onClose}>{t("notifications.peek.close")}</Button>}
    >
      {queue !== null && !showConversation && <p className="muted">{t("notifications.peek.noPending")}</p>}
      {convToggle}
    </Dialog>
  );
}
