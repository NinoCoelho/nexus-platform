// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Plan card — DOM port of web/src/components/chat/PlanCard.tsx.
// Rendered from the latest `plan` tool result of a turn; the panel passes the
// actions (approve = approve + a `mode=execute` turn, cancel, resume).

import { t } from "./lib/i18n.js";
import { planProgress, activeStepId } from "./lib/plan.js";

// Literal keys (the i18n test greps for them).
const STATUS = {
  draft: () => t("plan.status.draft"),
  approved: () => t("plan.status.approved"),
  executing: () => t("plan.status.executing"),
  done: () => t("plan.status.done"),
  abandoned: () => t("plan.status.abandoned"),
};
const STEP = {
  open: () => t("plan.step.open"),
  done: () => t("plan.step.done"),
  skipped: () => t("plan.step.skipped"),
  failed: () => t("plan.step.failed"),
};
const MARK = { done: "✓", failed: "✕", skipped: "–", open: "○" };

function h(tag, cls, text) {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text !== undefined) n.textContent = text;
  return n;
}

/**
 * @param {{path:string, plan:object}} result
 * @param {{approve?:Function, cancel?:Function, resume?:Function, busy?:boolean, isLatest?:boolean}} ctx
 */
export function renderPlanCard(result, ctx = {}) {
  const { plan, path } = result;
  const { done, total } = planProgress(plan);
  const card = h("div", "plan-card");
  const stoppable = plan.status === "approved" || plan.status === "executing";
  const isLatest = ctx.isLatest !== false;
  const running = stoppable && !!ctx.busy && isLatest;
  const activeId = running ? activeStepId(plan) : null;

  const head = h("div", "plan-head");
  head.appendChild(h("span", "plan-title", plan.title));
  const st = STATUS[plan.status];
  head.appendChild(h("span", `plan-status ${plan.status}`, st ? st() : plan.status));
  card.appendChild(head);
  card.appendChild(h("div", "plan-progress", t("plan.progress", { done, total })));

  const phases = h("ol", "plan-phases");
  plan.phases.forEach((ph, i) => {
    const current = i + 1 === plan.current_phase;
    const li = h("li", "plan-phase" + (current ? " current" : ""));
    const open = plan.status === "draft" || current;
    const doneN = ph.steps.filter((s) => s.status === "done" || s.status === "skipped").length;
    const headBtn = h("button", "plan-phase-head");
    headBtn.type = "button";
    const caret = h("span", "plan-caret", "▸");
    headBtn.appendChild(caret);
    headBtn.appendChild(h("span", "plan-phase-name", `${i + 1}. ${ph.name}`));
    headBtn.appendChild(h("span", `plan-gate ${ph.gate}`, ph.gate === "auto" ? t("plan.gate.auto") : t("plan.gate.user")));
    headBtn.appendChild(h("span", "plan-phase-count", `${doneN}/${ph.steps.length}`));
    const body = h("div", "plan-phase-body");
    const steps = h("ul", "plan-steps");
    for (const s of ph.steps) {
      const active = s.id === activeId;
      const row = h("li", `plan-step ${s.status}${active ? " active" : ""}`);
      const mark = h("span", "plan-step-mark", active ? "◔" : MARK[s.status] || "○");
      mark.title = active ? t("plan.step.running") : (STEP[s.status] || STEP.open)();
      row.appendChild(mark);
      row.appendChild(h("span", "plan-step-text", s.text));
      if (s.note) row.appendChild(h("span", "plan-step-note", s.note));
      steps.appendChild(row);
    }
    body.appendChild(steps);
    if (ph.exit_check) {
      const ex = h("p", "plan-exit");
      ex.appendChild(h("span", "plan-exit-label", t("plan.exitCheck")));
      ex.appendChild(document.createTextNode(" " + ph.exit_check));
      body.appendChild(ex);
    }
    const setOpen = (v) => {
      body.hidden = !v;
      headBtn.setAttribute("aria-expanded", String(v));
      caret.classList.toggle("rot", v);
    };
    setOpen(open);
    headBtn.addEventListener("click", () => setOpen(body.hidden));
    li.appendChild(headBtn);
    li.appendChild(body);
    phases.appendChild(li);
  });
  card.appendChild(phases);

  const err = h("p", "plan-error");
  err.hidden = true;
  err.setAttribute("role", "alert");
  const canResume = stoppable && !ctx.busy && isLatest && !!ctx.resume;
  const canDecide = plan.status === "draft" && !!path;
  if ((canDecide && (ctx.approve || ctx.cancel)) || (canResume && path)) {
    const actions = h("div", "plan-actions");
    const buttons = [];
    const mk = (label, cls, fn) => {
      const b = h("button", cls, label);
      b.type = "button";
      b.addEventListener("click", async () => {
        buttons.forEach((x) => { x.disabled = true; });
        err.hidden = true;
        try {
          await fn(path);
          // Stays disabled after success: the card only changes when the agent
          // marks the first step, and the button must not come back before that.
        } catch (e) {
          err.textContent = t("plan.error", { detail: (e && e.message) || String(e) });
          err.hidden = false;
          buttons.forEach((x) => { x.disabled = false; });
        }
      });
      buttons.push(b);
      actions.appendChild(b);
    };
    if (canDecide && ctx.approve) mk(t("plan.approve"), "plan-btn primary", ctx.approve);
    if (canResume && path) mk(t("plan.resume"), "plan-btn primary", ctx.resume);
    if (canDecide && ctx.cancel) {
      mk(t("plan.cancel"), "plan-btn", async (p) => {
        await ctx.cancel(p);
        st && (card.querySelector(".plan-status").textContent = STATUS.abandoned());
        card.querySelector(".plan-status").className = "plan-status abandoned";
      });
    }
    card.appendChild(actions);
  }
  card.appendChild(err);
  return card;
}
