import { useEffect, useState } from "react";
import { MessageCircleQuestion } from "lucide-react";
import { Dialog } from "../ui";
import { Button } from "../Button";
import { Textarea } from "../Input";
import FormRenderer from "../apps/form/FormRenderer";
import type { UserRequest } from "./chatUtils";

type Props = {
  request: UserRequest | null;
  minimized: boolean;
  busy: boolean;
  onMinimize: (v: boolean) => void;
  onAnswer: (answer: string | Record<string, unknown>) => void;
  onCancel: () => void;
};

/** Diálogo do `ask_user`: confirmar / escolher / texto / formulário (com campos secretos). */
export function HitlDialog({ request, minimized, busy, onMinimize, onAnswer, onCancel }: Props) {
  const [text, setText] = useState("");
  const id = request?.request_id;
  useEffect(() => { setText(request?.default ?? ""); }, [id, request?.default]);

  if (!request) return null;
  const title = request.kind === "form" ? request.form_title || "O assistente precisa de dados" : "O assistente pergunta";
  const minutes = request.timeout_seconds ? Math.max(1, Math.round(request.timeout_seconds / 60)) : 0;

  const minimize = <Button variant="ghost" onClick={() => onMinimize(true)} disabled={busy}>Minimizar</Button>;
  const cancel = <Button variant="ghost" onClick={onCancel} disabled={busy}>Cancelar operação</Button>;
  let actions: React.ReactNode;
  let body: React.ReactNode = null;

  if (request.kind === "confirm") {
    actions = (
      <>
        {minimize}
        {cancel}
        <Button variant="ghost" onClick={() => onAnswer("no")} disabled={busy}>Não</Button>
        <Button variant="primary" onClick={() => onAnswer("yes")} disabled={busy}>Sim</Button>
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
        <Button variant="primary" onClick={() => onAnswer(text)} disabled={busy || !text.trim()}>Enviar</Button>
      </>
    );
    body = (
      <Textarea
        rows={3}
        autoFocus
        value={text}
        onChange={(e) => setText(e.target.value)}
        placeholder={request.default ?? "Sua resposta…"}
      />
    );
  } else {
    // formulário: o FormRenderer traz o próprio botão de envio
    actions = undefined;
    body = (
      <FormRenderer
        key={request.request_id}
        fields={request.fields ?? []}
        submitLabel="Enviar"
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
          <span>O assistente aguarda sua resposta</span>
          <button className="linkish" onClick={() => onMinimize(false)}>Responder</button>
        </div>
      )}
      <Dialog open={!minimized} title={title} onClose={() => onMinimize(true)} actions={actions} dismissible={false}>
        <p className="hitl-prompt">{request.prompt}</p>
        {request.kind === "form" && request.form_description && <p className="muted">{request.form_description}</p>}
        {body}
        {minutes > 0 && <p className="muted hitl-timeout">O assistente espera até {minutes} min pela resposta.</p>}
      </Dialog>
    </>
  );
}
