import { useCallback, useEffect, useState } from "react";
import { Button } from "../Button";
import { call, errMsg } from "./http";

type State = "checking" | "unsupported" | "denied" | "off" | "on";

function keyBytes(b64: string): Uint8Array<ArrayBuffer> {
  const s = (b64 + "=".repeat((4 - (b64.length % 4)) % 4)).replace(/-/g, "+").replace(/_/g, "/");
  const raw = atob(s);
  const out = new Uint8Array(new ArrayBuffer(raw.length));
  for (let i = 0; i < raw.length; i++) out[i] = raw.charCodeAt(i);
  return out;
}

const supported = () => "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;

/** Assinatura Web Push deste navegador (engine: /push/*, via gateway). */
export default function PushPanel() {
  const [state, setState] = useState<State>("checking");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const refresh = useCallback(async () => {
    if (!supported()) return setState("unsupported");
    if (Notification.permission === "denied") return setState("denied");
    const reg = await navigator.serviceWorker.getRegistration("/");
    const sub = await reg?.pushManager.getSubscription();
    setState(sub ? "on" : "off");
  }, []);
  useEffect(() => { void refresh(); }, [refresh]);

  async function enable() {
    setBusy(true); setError("");
    try {
      if ((await Notification.requestPermission()) !== "granted") return await refresh();
      const reg = await navigator.serviceWorker.register("/sw.js", { scope: "/" });
      await navigator.serviceWorker.ready;
      const { public_key } = await call<{ public_key: string }>("GET", "/push/vapid-public-key");
      const sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: keyBytes(public_key) });
      await call("POST", "/push/subscribe", sub.toJSON());
      setState("on");
    } catch (e) { setError(errMsg(e)); }
    finally { setBusy(false); }
  }

  async function disable() {
    setBusy(true); setError("");
    try {
      const reg = await navigator.serviceWorker.getRegistration("/");
      const sub = await reg?.pushManager.getSubscription();
      if (sub) {
        await call("DELETE", "/push/subscribe", { endpoint: sub.endpoint }).catch(() => undefined);
        await sub.unsubscribe();
      }
      setState("off");
    } catch (e) { setError(errMsg(e)); }
    finally { setBusy(false); }
  }

  const text: Record<State, string> = {
    checking: "Verificando…",
    unsupported: "Este navegador não suporta notificações push (ou a página não está em HTTPS).",
    denied: "As notificações estão bloqueadas nas permissões do navegador para este site.",
    off: "Receba um aviso no sistema quando o agente precisar de você, mesmo com o Nexus fechado.",
    on: "Ativas neste navegador. Você será avisado quando o agente pedir uma confirmação.",
  };
  return (
    <div className="mind-push">
      <h3 className="mind-push-h">Notificações push</h3>
      <p className="mind-push-p">{text[state]}</p>
      {error && <p className="banner" role="alert">{error}</p>}
      {state === "off" && <Button variant="primary" size="compact" loading={busy} onClick={() => void enable()}>Ativar neste navegador</Button>}
      {state === "on" && <Button size="compact" loading={busy} onClick={() => void disable()}>Desativar</Button>}
    </div>
  );
}
