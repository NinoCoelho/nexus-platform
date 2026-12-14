import { useEffect, useState } from "react";
import type { Paused } from "./useChatStream";

/** Turno pausado por cooldown do provedor: contagem regressiva + "Retomar". */
export function PausedBanner({ paused, onResume }: { paused: Paused; onResume: () => void }) {
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, []);
  const remaining = Math.max(0, Math.ceil((paused.retryAt - now) / 1000));
  return (
    <div className="banner">
      Turno pausado pelo limite do provedor
      {remaining > 0 ? ` — pode retomar em ${remaining}s.` : " — já pode ser retomado."}
      <button className="banner-btn" onClick={onResume} disabled={remaining > 0}>Retomar</button>
    </div>
  );
}
