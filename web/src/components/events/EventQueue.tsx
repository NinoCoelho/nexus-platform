// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// The event queue of the workflow triggers. `admin` shows everyone's, read-only and
// without the content of the events.

import { Fragment, useCallback, useEffect, useState } from "react";
import { api } from "../../api";
import { errorMessage, fmtDate, hasKey, useT, type I18nKey } from "../../i18n";
import "../../styles/events.css";
import { Button } from "../Button";
import { Badge, ConfirmDialog, EmptyState, toast } from "../ui";
import {
  canDiscard, canRetry, canRunAgain, parseBlock, selectable, STATES, tone, type Item, type Queue,
  type State,
} from "./model";
import { useConfirm } from "../../hooks/useConfirm";

const REFRESH_MS = 5000;
const when = (s: number) => fmtDate(s * 1000, { dateStyle: "short", timeStyle: "short" });

export default function EventQueue({ admin = false }: { admin?: boolean }) {
  const { t } = useT();
  const [data, setData] = useState<Queue | null>(null);
  const [state, setState] = useState<State | "">("");
  const [block, setBlock] = useState("");
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [open, setOpen] = useState<string | null>(null);
  const [again, setAgain] = useState<Item | null>(null);
  const [error, setError] = useState("");
  const base = admin ? "/admin/event-queue" : "/api/event-queue";

  const refresh = useCallback(async () => {
    const q = new URLSearchParams({ limit: "200", ...(state && { state }), ...(block && { block_key: block }) });
    try {
      setData(await api<Queue>("GET", `${base}?${q}`));
      setError("");
    } catch (e) {
      setError(errorMessage(e));
    }
  }, [base, state, block]);
  useEffect(() => {
    void refresh();
    const timer = setInterval(() => void refresh(), REFRESH_MS);
    return () => clearInterval(timer);
  }, [refresh]);

  const act = async (verb: "retry" | "discard", body: Record<string, unknown>) => {
    try {
      const { count } = await api<{ count: number }>("POST", `${base}/${verb}`, body);
      toast(t(verb === "retry" ? "workflows.queue.retried" : "workflows.queue.discarded", { n: count }));
      setPicked(new Set());
      await refresh();
    } catch (e) {
      toast(errorMessage(e), "error");
    }
  };

  const [confirm, confirmEl] = useConfirm();
  const discard = async (ids: string[]) => {
    const one = ids.length === 1 ? data?.items.find((i) => i.id === ids[0]) : undefined;
    const message = one
      ? t("workflows.queue.discardConfirm", { name: one.title || `${one.source} · ${one.event}` })
      : t("workflows.queue.discardManyConfirm", { n: ids.length });
    if (!(await confirm({ title: t("workflows.queue.discard"), message, confirmLabel: t("workflows.queue.discard") }))) return;
    await act("discard", { ids });
  };

  const blockLabel = (key: string) => {
    const { kind, target } = parseBlock(key);
    const label = `workflows.queue.block.${kind}`;
    return hasKey(label) ? t(label as I18nKey, { target }) : key;
  };
  const stateLabel = (s: State) => t(`workflows.queue.state.${s}` as I18nKey);
  const toggle = (id: string) =>
    setPicked((p) => {
      const n = new Set(p);
      if (!n.delete(id)) n.add(id);
      return n;
    });

  const items = data?.items ?? [];
  const retryIds = selectable(items, picked, canRetry);
  const discardIds = selectable(items, picked, canDiscard);
  const filtered = { ...(state && { state }), ...(block && { block_key: block }) };

  return (
    <div className="evq">
      {confirmEl}
      {error && <p className="wf-banner err" role="alert">{error}</p>}
      <div className="evq-filters" role="group" aria-label={t("workflows.queue.filter")}>
        <Button size="compact" variant={state === "" ? "primary" : "ghost"} onClick={() => setState("")}>
          {t("workflows.queue.all")}
        </Button>
        {STATES.filter((s) => data?.states[s] || s === state).map((s) => (
          <Button key={s} size="compact" variant={state === s ? "primary" : "ghost"} onClick={() => setState(s)}>
            {stateLabel(s)} ({data?.states[s] ?? 0})
          </Button>
        ))}
      </div>

      {!!data?.blocks.length && (
        <ul className="evq-blocks">
          {data.blocks.map((b) => (
            <li key={b.block_key}>
              <button type="button" className="evq-link" aria-pressed={block === b.block_key}
                onClick={() => setBlock(block === b.block_key ? "" : b.block_key)}>
                {blockLabel(b.block_key)}
              </button>
              <span>{t("workflows.queue.waitingOn", { n: b.count })}</span>
              {!admin && (
                <Button size="compact" onClick={() => void act("retry", { block_key: b.block_key })}>
                  {t("workflows.queue.retryNow")}
                </Button>
              )}
            </li>
          ))}
        </ul>
      )}

      {!admin && items.length > 0 && (
        <div className="evq-bulk">
          <Button size="compact" disabled={!retryIds.length} onClick={() => void act("retry", { ids: retryIds })}>
            {t("workflows.queue.retrySelected", { n: retryIds.length })}
          </Button>
          <Button size="compact" disabled={!discardIds.length} onClick={() => void discard(discardIds)}>
            {t("workflows.queue.discardSelected", { n: discardIds.length })}
          </Button>
          <Button size="compact" variant="ghost" onClick={() => void act("retry", filtered)}>
            {t("workflows.queue.retryAll")}
          </Button>
        </div>
      )}

      {data && items.length === 0 ? (
        <EmptyState message={t("workflows.queue.empty")} />
      ) : (
        <table className="table">
          <thead>
            <tr>
              {!admin && <th />}
              <th>{t("workflows.queue.col.when")}</th>
              {admin && <th>{t("workflows.queue.col.user")}</th>}
              <th>{t("workflows.queue.col.event")}</th>
              <th>{t("workflows.queue.col.workflow")}</th>
              <th>{t("workflows.queue.col.state")}</th>
              <th>{t("workflows.queue.col.reason")}</th>
              {!admin && <th />}
            </tr>
          </thead>
          <tbody>
            {items.map((i) => (
              <Fragment key={i.id}>
                <tr>
                  {!admin && (
                    <td>
                      <input type="checkbox" checked={picked.has(i.id)} onChange={() => toggle(i.id)}
                        aria-label={t("workflows.queue.select")} />
                    </td>
                  )}
                  <td>{when(i.created_at)}</td>
                  {admin && <td>{i.email}</td>}
                  <td>
                    {i.source} · {i.event}
                    {i.title && <div className="evq-sub">{i.title}</div>}
                  </td>
                  <td>{i.workflow_id}</td>
                  <td><Badge tone={tone(i.state)}>{stateLabel(i.state)}</Badge></td>
                  <td>
                    {i.block_key ? blockLabel(i.block_key) : i.error_code}
                    {i.attempts > 0 && <div className="evq-sub">{t("workflows.queue.attempts", { n: i.attempts })}</div>}
                  </td>
                  {!admin && (
                    <td>
                      <div className="evq-actions">
                        <Button size="compact" variant="ghost" aria-expanded={open === i.id}
                          onClick={() => setOpen(open === i.id ? null : i.id)}>
                          {t("workflows.queue.details")}
                        </Button>
                        {canRetry(i.state) && (
                          <Button size="compact" onClick={() => void act("retry", { ids: [i.id] })}>
                            {t("workflows.queue.retry")}
                          </Button>
                        )}
                        {canRunAgain(i.state) && (
                          <Button size="compact" variant="ghost" onClick={() => setAgain(i)}>
                            {t("workflows.queue.fromStart")}
                          </Button>
                        )}
                        {canDiscard(i.state) && (
                          <Button size="compact" variant="ghost" onClick={() => void discard([i.id])}>
                            {t("workflows.queue.discard")}
                          </Button>
                        )}
                      </div>
                    </td>
                  )}
                </tr>
                {!admin && open === i.id && (
                  <tr>
                    <td colSpan={7}>
                      {i.error && <p className="wf-banner err">{i.error}</p>}
                      <pre className="wf-code">{JSON.stringify(i.details, null, 2)}</pre>
                    </td>
                  </tr>
                )}
              </Fragment>
            ))}
          </tbody>
        </table>
      )}

      <ConfirmDialog
        open={again !== null}
        title={t("workflows.queue.fromStart")}
        message={t("workflows.queue.fromStartWarning")}
        onConfirm={() => again && void act("retry", { ids: [again.id], fresh: true })}
        onClose={() => setAgain(null)}
      />
    </div>
  );
}
