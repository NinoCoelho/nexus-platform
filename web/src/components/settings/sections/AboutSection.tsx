// Sobre: versão da plataforma e do engine do seu worker.

import { useEffect, useState } from "react";

import { api } from "../../../api";
import { SectionFrame } from "../common";

interface Me { email: string; role: string; plan: string | null }

export function AboutSection() {
  const [me, setMe] = useState<Me | null>(null);
  const [check, setCheck] = useState<{ current: string; latest: string; update_available: boolean } | null>(null);

  useEffect(() => {
    api<Me>("GET", "/auth/me").then(setMe).catch(() => {});
    api<{ current: string; latest: string; update_available: boolean }>("GET", "/api/update/check")
      .then(setCheck).catch(() => {});
  }, []);

  return (
    <SectionFrame
      title="Sobre"
      help="Atualizações do servidor são feitas pelo administrador da plataforma."
    >
      <dl className="set-kv">
        <dt>Produto</dt><dd>Nexus Platform</dd>
        {check && (<><dt>Engine</dt><dd>{check.current}</dd></>)}
        {check?.update_available && (<><dt>Mais recente</dt><dd>{check.latest}</dd></>)}
        {me?.email && (<><dt>Conta</dt><dd>{me.email}</dd></>)}
        {me && (<><dt>Papel</dt><dd>{me.role}</dd></>)}
        {me?.plan && (<><dt>Plano</dt><dd>{me.plan}</dd></>)}
      </dl>
    </SectionFrame>
  );
}
