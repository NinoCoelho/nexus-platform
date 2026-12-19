// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { ArrowRight } from "lucide-react";

import { useT } from "../../i18n";

/**
 * Linha de passagem de bastão em chat de time ("→ @handle"): renderize no
 * lugar do balão do usuário quando a mensagem traz `team_pass` e o conteúdo é
 * igual a ele (o servidor já tira o marcador sintético).
 */
export function TeamPassRow({ handle }: { handle: string }) {
  const { t } = useT();
  return (
    <div className="team-pass-row" role="note">
      <span className="team-pass-chip"><ArrowRight size={12} aria-hidden /> {t("skills.bots.pass", { handle: handle.replace(/^@/, "") })}</span>
    </div>
  );
}

/** Mensagem de passagem de vez? (`content === team_pass` na listagem do histórico). */
export function isTeamPass(m: { content: string; team_pass?: string }): boolean {
  return Boolean(m.team_pass && m.content === m.team_pass);
}
