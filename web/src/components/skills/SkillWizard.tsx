// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Creation wizard: describe → generate (agent) or build template → review.
//
// "Generate" uses the engine routes: discover (candidates) → build (agent
// session, followed via SSE). "Template" creates a skeleton in the editor. The
// review step opens the created skill in the caller's detail/editor.

import { useEffect, useRef, useState } from "react";

import { Button } from "../Button";
import { Textarea } from "../Input";
import { Dialog } from "../ui";
import { useT } from "../../i18n";
import { errText, skillsApi, watchBuild, type Candidate } from "./api";
import { scaffoldFromAsk, type SkillForm } from "./frontmatter";

type Step = "ask" | "searching" | "choose" | "build" | "failed";

const STAGES = ["starting", "reviewing", "saving"];
const COSTS = ["free", "low", "medium", "high"];

type Props = {
  onClose: () => void;
  /** Skill created by the agent — the caller reloads and opens it for review. */
  onBuilt: (name: string) => void;
  /** Skeleton for the editor (manual review). */
  onScaffold: (form: SkillForm) => void;
};

export function SkillWizard({ onClose, onBuilt, onScaffold }: Props) {
  const { t } = useT();
  const [step, setStep] = useState<Step>("ask");
  const [ask, setAsk] = useState("");
  const [cands, setCands] = useState<Candidate[]>([]);
  const [stage, setStage] = useState("starting");
  const [err, setErr] = useState("");
  const abort = useRef<AbortController | null>(null);

  useEffect(() => () => abort.current?.abort(), []);

  const ready = ask.trim().length >= 2;

  async function search() {
    setErr("");
    setStep("searching");
    try {
      const list = await skillsApi.discover(ask.trim());
      setCands(list);
      setStep("choose");
    } catch (e) {
      setErr(errText(e));
      setStep("ask");
    }
  }

  async function build(c: Candidate) {
    setErr("");
    setStage("starting");
    setStep("build");
    const ctl = new AbortController();
    abort.current = ctl;
    try {
      const { session_id } = await skillsApi.build(c.id, ask.trim());
      const out = await watchBuild(session_id, setStage, ctl.signal);
      if (ctl.signal.aborted) return;
      if (out.kind === "success") onBuilt(out.skillName);
      else { setErr(out.reason); setStep("failed"); }
    } catch (e) {
      if (ctl.signal.aborted) return;
      setErr(errText(e));
      setStep("failed");
    }
  }

  const busy = step === "searching" || step === "build";

  return (
    <Dialog
      open
      wide
      title={t("skills.wizard.title")}
      onClose={onClose}
      actions={
        <>
          {step === "choose" && <Button variant="ghost" onClick={() => setStep("ask")}>{t("skills.wizard.back")}</Button>}
          {step === "failed" && <Button variant="ghost" onClick={() => setStep("choose")}>{t("skills.wizard.pickAnother")}</Button>}
          <Button variant="ghost" onClick={onClose}>{busy ? t("skills.common.close") : t("skills.common.cancel")}</Button>
        </>
      }
    >
      <div className="sk-wiz">
        {err && <div className="banner" role="alert">{err}</div>}

        {(step === "ask" || step === "searching") && (
          <>
            <p className="sk-muted">{t("skills.wizard.step1")}</p>
            <Textarea
              autoFocus
              aria-label={t("skills.wizard.askAria")}
              rows={5}
              maxLength={500}
              placeholder={t("skills.wizard.askPh")}
              value={ask}
              disabled={step === "searching"}
              onChange={(e) => setAsk(e.target.value)}
            />
            <div className="sk-wiz-row">
              <Button variant="primary" disabled={!ready} loading={step === "searching"} onClick={() => void search()}>
                {t("skills.wizard.generate")}
              </Button>
              <Button disabled={!ready || step === "searching"} onClick={() => onScaffold(scaffoldFromAsk(ask))}>
                {t("skills.wizard.scaffold")}
              </Button>
            </div>
            <p className="sk-muted">{t("skills.wizard.askHint")}</p>
          </>
        )}

        {step === "choose" && (
          <>
            <p className="sk-muted">{t("skills.wizard.step2")}</p>
            {cands.length === 0 && <p className="sk-muted">{t("skills.wizard.noResults")}</p>}
            <ul className="sk-cands">
              {cands.map((c) => (
                <li key={c.id} className="sk-cand">
                  <div className="sk-cand-head">
                    <strong>{c.title}</strong>
                    <span className="sk-chip">{COSTS.includes(c.cost_tier) ? t(`skills.wizard.cost.${c.cost_tier}` as never) : c.cost_tier}</span>
                    <span className="sk-chip">{t("skills.wizard.complexity", { n: c.complexity })}</span>
                  </div>
                  <p>{c.summary}</p>
                  {c.requires_keys.length > 0 && (
                    <p className="sk-muted">{t("skills.wizard.requires", { list: c.requires_keys.map((k) => k.name).join(", ") })}</p>
                  )}
                  {c.risks.length > 0 && <p className="sk-muted">{t("skills.wizard.risks", { list: c.risks.join("; ") })}</p>}
                  <Button size="compact" variant="primary" onClick={() => void build(c)}>{t("skills.wizard.generateThis")}</Button>
                </li>
              ))}
            </ul>
          </>
        )}

        {step === "build" && (
          <div className="sk-progress" role="status" aria-live="polite">
            <span className="sk-spinner" aria-hidden />
            <span>{t(`skills.wizard.stage.${STAGES.includes(stage) ? stage : "starting"}` as never)}</span>
            <p className="sk-muted">{t("skills.wizard.buildHint")}</p>
          </div>
        )}

        {step === "failed" && <p className="sk-muted">{t("skills.wizard.failed")}</p>}
      </div>
    </Dialog>
  );
}
