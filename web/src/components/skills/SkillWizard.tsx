// Assistente de criação: descrever → gerar (agente) ou montar modelo → revisar.
//
// "Gerar" usa as rotas do motor: discover (candidatos) → build (sessão do
// agente, acompanhada por SSE). "Modelo" cria um esqueleto no editor. O passo
// de revisão abre a skill criada no detalhe/editor do chamador.

import { useEffect, useRef, useState } from "react";

import { Button } from "../Button";
import { Textarea } from "../Input";
import { Dialog } from "../ui";
import { errText, skillsApi, watchBuild, type Candidate } from "./api";
import { scaffoldFromAsk, type SkillForm } from "./frontmatter";

type Step = "ask" | "searching" | "choose" | "build" | "failed";

const STAGE: Record<string, string> = {
  starting: "Iniciando o agente…",
  reviewing: "Analisando as fontes…",
  saving: "Gravando a skill…",
};
const COST: Record<string, string> = { free: "grátis", low: "baixo custo", medium: "custo médio", high: "custo alto" };

type Props = {
  onClose: () => void;
  /** Skill criada pelo agente — o chamador recarrega e abre para revisão. */
  onBuilt: (name: string) => void;
  /** Esqueleto para o editor (revisão manual). */
  onScaffold: (form: SkillForm) => void;
};

export function SkillWizard({ onClose, onBuilt, onScaffold }: Props) {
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
      title="Criar skill"
      onClose={onClose}
      actions={
        <>
          {step === "choose" && <Button variant="ghost" onClick={() => setStep("ask")}>Voltar</Button>}
          {step === "failed" && <Button variant="ghost" onClick={() => setStep("choose")}>Escolher outra</Button>}
          <Button variant="ghost" onClick={onClose}>{busy ? "Fechar" : "Cancelar"}</Button>
        </>
      }
    >
      <div className="sk-wiz">
        {err && <div className="banner" role="alert">{err}</div>}

        {(step === "ask" || step === "searching") && (
          <>
            <p className="sk-muted">1 · Descreva o que a skill deve ensinar o agente a fazer.</p>
            <Textarea
              autoFocus
              aria-label="Descrição da skill"
              rows={5}
              maxLength={500}
              placeholder="Ex.: resumir PDFs de contratos e listar prazos e multas"
              value={ask}
              disabled={step === "searching"}
              onChange={(e) => setAsk(e.target.value)}
            />
            <div className="sk-wiz-row">
              <Button variant="primary" disabled={!ready} loading={step === "searching"} onClick={() => void search()}>
                Gerar com o agente
              </Button>
              <Button disabled={!ready || step === "searching"} onClick={() => onScaffold(scaffoldFromAsk(ask))}>
                Montar um modelo
              </Button>
            </div>
            <p className="sk-muted">O agente busca fontes e sintetiza a skill; o modelo abre o editor com um esqueleto para você preencher.</p>
          </>
        )}

        {step === "choose" && (
          <>
            <p className="sk-muted">2 · Escolha a base para gerar. Você revisa o resultado antes de usar.</p>
            {cands.length === 0 && <p className="sk-muted">Nada encontrado. Volte e reformule, ou monte um modelo.</p>}
            <ul className="sk-cands">
              {cands.map((c) => (
                <li key={c.id} className="sk-cand">
                  <div className="sk-cand-head">
                    <strong>{c.title}</strong>
                    <span className="sk-chip">{COST[c.cost_tier] ?? c.cost_tier}</span>
                    <span className="sk-chip">complexidade {c.complexity}/5</span>
                  </div>
                  <p>{c.summary}</p>
                  {c.requires_keys.length > 0 && (
                    <p className="sk-muted">Exige: {c.requires_keys.map((k) => k.name).join(", ")}</p>
                  )}
                  {c.risks.length > 0 && <p className="sk-muted">Riscos: {c.risks.join("; ")}</p>}
                  <Button size="compact" variant="primary" onClick={() => void build(c)}>Gerar esta</Button>
                </li>
              ))}
            </ul>
          </>
        )}

        {step === "build" && (
          <div className="sk-progress" role="status" aria-live="polite">
            <span className="sk-spinner" aria-hidden />
            <span>{STAGE[stage] ?? STAGE.starting}</span>
            <p className="sk-muted">Pode levar um minuto. Ao terminar, a skill abre para revisão.</p>
          </div>
        )}

        {step === "failed" && <p className="sk-muted">A geração não terminou. Tente outra base ou monte um modelo.</p>}
      </div>
    </Dialog>
  );
}
