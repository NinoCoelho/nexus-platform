// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { ArrowRight } from "lucide-react";

import { useT } from "../../i18n";

/**
 * Hand-off row in a team chat ("→ @handle"): render it in
 * place of the user bubble when the message carries `team_pass` and the content is
 * equal to it (the server already strips the synthetic marker).
 */
export function TeamPassRow({ handle }: { handle: string }) {
  const { t } = useT();
  return (
    <div className="team-pass-row" role="note">
      <span className="team-pass-chip"><ArrowRight size={12} aria-hidden /> {t("skills.bots.pass", { handle: handle.replace(/^@/, "") })}</span>
    </div>
  );
}

/** Turn hand-off message? (`content === team_pass` in the history listing). */
export function isTeamPass(m: { content: string; team_pass?: string }): boolean {
  return Boolean(m.team_pass && m.content === m.team_pass);
}
