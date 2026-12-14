// Seletor compacto de modelo para o composer do chat.
//
// Lista vem de GET /api/models ({name, default} dos modelos habilitados
// visíveis ao grupo — sem segredos nem detalhes de upstream). "auto
// (roteador)" delega a escolha ao gateway; se a rota falhar ou vier vazia,
// o picker degrada para só "auto" sem quebrar o chat. O valor persiste em
// localStorage ("nxp-chat-model") — o Chat decide o que fazer com ele no
// envio (só inclui `model` no payload quando ≠ "auto").

import { useEffect, useState } from "react";
import { listUserModels, type UserModel } from "../apiModels";
import "../styles/models.css";

export const CHAT_MODEL_KEY = "nxp-chat-model";
export const AUTO_CHAT_MODEL = "auto";

/** Valor persistido do seletor — default "auto" (Storage indisponível não
 * quebra nada: o picker volta ao "auto" em memória). */
export function loadChatModel(): string {
  try {
    return localStorage.getItem(CHAT_MODEL_KEY) ?? AUTO_CHAT_MODEL;
  } catch {
    return AUTO_CHAT_MODEL;
  }
}

export function ModelPicker({
  value,
  onChange,
}: {
  value: string;
  onChange: (model: string) => void;
}) {
  const [models, setModels] = useState<UserModel[]>([]);

  useEffect(() => {
    let alive = true;
    listUserModels()
      .then((rows) => {
        if (!alive) return;
        setModels(rows);
        // Valor persistido que sumiu do catálogo (removido ou restrito ao
        // grupo) volta para "auto" — nome explícito falharia no gateway.
        if (rows.length > 0 && value !== AUTO_CHAT_MODEL && !rows.some((m) => m.name === value)) {
          onChange(AUTO_CHAT_MODEL);
        }
      })
      .catch(() => {
        /* sem catálogo visível: o picker fica só com "auto" */
      });
    return () => {
      alive = false;
    };
    // one-shot: avalia o valor do primeiro mount
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return (
    <label className="model-picker" title="Modelo desta conversa — “auto” deixa o roteador escolher">
      <span>modelo</span>
      <select
        value={value}
        aria-label="Modelo do chat"
        onChange={(e) => onChange(e.target.value)}
      >
        <option value={AUTO_CHAT_MODEL}>auto (roteador)</option>
        {models.map((m) => (
          <option key={m.name} value={m.name}>
            {m.name}
            {m.default ? " · padrão" : ""}
          </option>
        ))}
      </select>
    </label>
  );
}
