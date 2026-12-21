// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useEffect, useState } from "react";
import { MessageCircleQuestion } from "lucide-react";
import { Dialog } from "../ui";
import { Button } from "../Button";
import { Textarea } from "../Input";
import FormRenderer from "../apps/form/FormRenderer";
import type { UserRequest } from "./chatUtils";
import { useT } from "../../i18n";

type Props = {
  request: UserRequest | null;
  minimized: boolean;
  busy: boolean;
  onMinimize: (v: boolean) => void;
  onAnswer: (answer: string | Record<string, unknown>) => void;
  onCancel: () => void;
  /** Extra read-only content under the prompt (e.g. session context in the notifications popup). */
  children?: React.ReactNode;
};

/** `ask_user` dialog: confirm / choose / text / form (with secret fields). */
export function HitlDialog({ request, minimized, busy, onMinimize, onAnswer, onCancel, children }: Props) {
  const { t } = useT();
  const [text, setText] = useState("");
  const id = request?.request_id;
  useEffect(() => { setText(request?.default ?? ""); }, [id, request?.default]);

  if (!request) return null;
  const title = request.kind === "form" ? request.form_title || t("chat.hitl.needData") : t("chat.hitl.asks");
  const minutes = request.timeout_seconds ? Math.max(1, Math.round(request.timeout_seconds / 60)) : 0;

  const minimize = <Button variant="ghost" onClick={() => onMinimize(true)} disabled={busy}>{t("chat.hitl.minimize")}</Button>;
  const cancel = <Button variant="ghost" onClick={onCancel} disabled={busy}>{t("chat.hitl.cancelOp")}</Button>;
  let actions: React.ReactNode;
  let body: React.ReactNode = null;

  if (request.kind === "confirm") {
    actions = (
      <>
        {minimize}
        {cancel}
        <Button variant="ghost" onClick={() => onAnswer("no")} disabled={busy}>{t("chat.hitl.no")}</Button>
        <Button variant="primary" onClick={() => onAnswer("yes")} disabled={busy}>{t("chat.hitl.yes")}</Button>
      </>
    );
  } else if (request.kind === "choice") {
    actions = cancel;
    body = (
      <div className="hitl-choices">
        {(request.choices ?? []).map((c) => (
          <button key={c} className="hitl-choice" disabled={busy} onClick={() => onAnswer(c)}>{c}</button>
        ))}
      </div>
    );
  } else if (request.kind === "text") {
    actions = (
      <>
        {cancel}
        <Button variant="primary" onClick={() => onAnswer(text)} disabled={busy || !text.trim()}>{t("chat.hitl.send")}</Button>
      </>
    );
    body = (
      <Textarea
        rows={3}
        autoFocus
        value={text}
        onChange={(e) => setText(e.target.value)}
        placeholder={request.default ?? t("chat.hitl.answerPlaceholder")}
      />
    );
  } else {
    // form: FormRenderer brings its own submit button
    actions = undefined;
    body = (
      <FormRenderer
        key={request.request_id}
        fields={request.fields ?? []}
        submitLabel={t("chat.hitl.send")}
        onSubmit={(v) => onAnswer(v)}
        onCancel={onCancel}
      />
    );
  }

  return (
    <>
      {minimized && (
        <div className="hitl-chip" role="status">
          <MessageCircleQuestion size={14} />
          <span>{t("chat.hitl.waiting")}</span>
          <button className="linkish" onClick={() => onMinimize(false)}>{t("chat.hitl.reply")}</button>
        </div>
      )}
      <Dialog open={!minimized} title={title} onClose={() => onMinimize(true)} actions={actions} dismissible={false}>
        <p className="hitl-prompt">{request.prompt}</p>
        {request.kind === "form" && request.form_description && <p className="muted">{request.form_description}</p>}
        {body}
        {children}
        {minutes > 0 && <p className="muted hitl-timeout">{t("chat.hitl.timeout", { n: minutes })}</p>}
      </Dialog>
    </>
  );
}
