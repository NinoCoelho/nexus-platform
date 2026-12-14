// Preferências de notificação deste navegador + permissão do sistema.

import { useState } from "react";

import { Button } from "../../Button";
import { SectionFrame, Toggle } from "../common";
import { getNotifPrefs, setNotifPrefs, type NotifPrefs } from "../prefs";

const LABEL: Record<string, string> = {
  granted: "permitidas", denied: "bloqueadas no navegador", default: "ainda não solicitadas",
};

export function NotificationsSection() {
  const [prefs, setPrefs] = useState<NotifPrefs>(getNotifPrefs);
  const supported = typeof Notification !== "undefined";
  const [perm, setPerm] = useState<string>(supported ? Notification.permission : "unsupported");

  function update(p: NotifPrefs) {
    setPrefs(p);
    setNotifPrefs(p);
  }

  return (
    <SectionFrame
      title="Notificações"
      help="Preferências guardadas neste navegador, para avisos de pedidos do agente, alarmes do calendário e tarefas concluídas."
    >
      <Toggle
        label="Notificações do sistema"
        help="Mostra um aviso nativo quando a aba não está em foco."
        checked={prefs.desktop}
        onChange={(v) => update({ ...prefs, desktop: v })}
      />
      <Toggle label="Som ao notificar" checked={prefs.sound} onChange={(v) => update({ ...prefs, sound: v })} />
      <p className="muted settings-help" style={{ marginTop: "var(--space-3)" }}>
        Permissão do navegador: <strong>{supported ? LABEL[perm] ?? perm : "não suportada"}</strong>
      </p>
      {supported && perm === "default" && (
        <div className="set-actions">
          <Button size="compact" onClick={() => void Notification.requestPermission().then(setPerm)}>
            Permitir notificações
          </Button>
        </div>
      )}
    </SectionFrame>
  );
}
