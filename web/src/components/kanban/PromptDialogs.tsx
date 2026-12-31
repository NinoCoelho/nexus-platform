// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useEffect, useState } from "react";
import { ChevronDown, UserRound } from "lucide-react";
import { Button } from "../Button";
import { Input } from "../Input";
import { Dialog } from "../ui";
import { api } from "../../api";
import { errorMessage, useT } from "../../i18n";
import { kanban, type Board, type Lane } from "./api";
import { LANE_COLORS, colorLabel, type LaneMeta } from "./meta";
import { IconByName, type BotItem } from "../chat/bots";
import { useConfirm } from "../../hooks/useConfirm";

/** Board prompt: context common to all card agent runs, plus renaming the board. */
/** Safe file name derived from the title (same folder); null if it can't be derived. */
function renamedPath(path: string, title: string): string | null {
  const slug = title.normalize("NFD").replace(/[\u0300-\u036f]/g, "").replace(/[^\w\s-]/g, "").trim().replace(/\s+/g, "-");
  if (!slug) return null;
  const i = path.lastIndexOf("/");
  return `${i >= 0 ? path.slice(0, i + 1) : ""}${slug}.md`;
}

export function BoardDialog({ board, onClose, onSaved, onMoved }: {
  board: Board;
  onClose: () => void;
  onSaved: () => void | Promise<void>;
  /** Called when the file was renamed along with the title. */
  onMoved: (newPath: string) => void;
}) {
  const { t } = useT();
  const [title, setTitle] = useState(board.title);
  const [prompt, setPrompt] = useState(board.board_prompt ?? "");
  const [retries, setRetries] = useState(board.card_max_retries != null ? String(board.card_max_retries) : "");
  const [iters, setIters] = useState(board.card_max_iterations != null ? String(board.card_max_iterations) : "");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");

  async function save() {
    setBusy(true);
    setErr("");
    try {
      const newTitle = title.trim() || board.title;
      await kanban.patchBoard(board.path, { title: newTitle, board_prompt: prompt.trim() || null,
        card_max_retries: retries.trim() === "" ? null : Math.max(0, Math.min(10, Number(retries) || 0)),
        card_max_iterations: iters.trim() === "" ? null : Math.max(1, Math.min(1000, Number(iters) || 1)),
      });
      // Title changed: rename the file too, if the target is free.
      const target = newTitle !== board.title ? renamedPath(board.path, newTitle) : null;
      if (target && target.toLowerCase() !== board.path.toLowerCase()) {
        const taken = (await kanban.listBoards()).some((b) => b.path.toLowerCase() === target.toLowerCase());
        if (!taken) {
          try { await kanban.moveBoard(board.path, target); onMoved(target); onClose(); return; } catch { /* keep the file */ }
        }
      }
      await onSaved();
      onClose();
    } catch (e) {
      setErr(errorMessage(e));
      setBusy(false);
    }
  }

  return (
    <Dialog open wide title={t("kanban.dialog.boardTitle")} onClose={onClose} actions={
      <>
        <Button variant="ghost" disabled={busy} onClick={onClose}>{t("kanban.action.cancel")}</Button>
        <Button variant="primary" loading={busy} onClick={() => void save()}>{t("kanban.action.save")}</Button>
      </>
    }>
      {err && <p className="banner kbx-err" role="alert">{err}</p>}
      <div className="kbx-form">
        <label className="kbx-field"><span>{t("kanban.dialog.name")}</span><Input value={title} onChange={(e) => setTitle(e.target.value)} /></label>
        <label className="kbx-field">
          <span>{t("kanban.dialog.boardPrompt")}</span>
          <textarea className="input kbx-textarea" rows={6} value={prompt} onChange={(e) => setPrompt(e.target.value)}
            placeholder={t("kanban.dialog.boardPromptPlaceholder")} />
        </label>
        <p className="kbx-help">{t("kanban.dialog.boardPromptHelp")}</p>
        <label className="kbx-field">
          <span>{t("kanban.dialog.cardMaxRetries")}</span>
          <Input type="number" min={0} max={10} value={retries} onChange={(e) => setRetries(e.target.value)} />
        </label>
        <p className="kbx-help">{t("kanban.dialog.cardMaxRetriesHelp")}</p>
        <label className="kbx-field">
          <span>{t("kanban.dialog.cardMaxIterations")}</span>
          <Input type="number" min={1} max={1000} value={iters} onChange={(e) => setIters(e.target.value)} />
        </label>
        <p className="kbx-help">{t("kanban.dialog.cardMaxIterationsHelp")}</p>
        <p className="kbx-help mono">{board.path}</p>
      </div>
    </Dialog>
  );
}

/** Column settings: name, automation (prompt + model), WIP limit, color and webhook. */
export function LaneDialog({ boardPath, lane, meta, onClose, onSaved }: {
  boardPath: string;
  lane: Lane;
  meta: LaneMeta;
  onClose: () => void;
  onSaved: () => void | Promise<void>;
}) {
  const { t } = useT();
  const [title, setTitle] = useState(lane.title);
  const [prompt, setPrompt] = useState(lane.prompt ?? "");
  const [model, setModel] = useState(lane.model ?? "");
  const [bot, setBot] = useState(lane.bot ?? "");
  const [bots, setBots] = useState<BotItem[]>([]);
  const [botOpen, setBotOpen] = useState(false);
  const [wip, setWip] = useState(meta.wip ? String(meta.wip) : "");
  const [color, setColor] = useState(meta.color ?? "");
  const [isDone, setIsDone] = useState(!!lane.done);
  const [models, setModels] = useState<string[]>([]);
  const [hook, setHook] = useState<{ enabled: boolean; url: string | null } | null>(null);
  const [copied, setCopied] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");

  useEffect(() => {
    void kanban.models().then(setModels).catch(() => {});
    void api<BotItem[]>("GET", "/api/bots").then((l) => setBots(Array.isArray(l) ? l : [])).catch(() => setBots([]));
    void kanban.getWebhook(boardPath, lane.id).then(setHook).catch(() => setHook({ enabled: false, url: null }));
  }, [boardPath, lane.id]);

  const guard = async (fn: () => Promise<void>) => {
    setBusy(true);
    setErr("");
    try { await fn(); } catch (e) { setErr(errorMessage(e)); } finally { setBusy(false); }
  };

  const save = () => guard(async () => {
    if (prompt.trim() && !bot.trim()) { setErr(t("kanban.dialog.botRequired")); return; }
    await kanban.patchLane(boardPath, lane.id, {
      title: title.trim() || lane.title,
      prompt: prompt.trim() || null,
      model: model.trim() || null,
      // No prompt: clear any legacy bot so the lane never keeps bot-without-prompt.
      bot: prompt.trim() ? (bot.trim() || null) : null,
      wip_limit: parseInt(wip, 10) > 0 ? parseInt(wip, 10) : null,
      color: color || null,
      done: isDone,
    });
    await onSaved();
    onClose();
  });

  const toggleHook = () => guard(async () => {
    setHook(await kanban.setWebhook(boardPath, lane.id, !hook?.enabled));
  });
  const [confirm, confirmEl] = useConfirm();
  const removeHook = async () => {
    if (!(await confirm({ title: t("kanban.dialog.revoke"), message: t("kanban.dialog.revokeConfirm", { name: lane.title }), confirmLabel: t("kanban.dialog.revoke") }))) return;
    await guard(async () => {
      await kanban.deleteWebhook(boardPath, lane.id);
      setHook({ enabled: false, url: null });
    });
  };
  const copy = () => {
    if (!hook?.url) return;
    void navigator.clipboard.writeText(hook.url).then(() => { setCopied(true); window.setTimeout(() => setCopied(false), 1800); }).catch(() => {});
  };

  const selectedBot = bots.find((b) => b.handle === bot) ?? null;
  // Bot picker only applies when a prompt exists; without one the lane runs the main agent.
  const canPickBot = prompt.trim() !== "";
  const shownBot = canPickBot ? selectedBot : null;
  const botIcon = (b: BotItem) => <IconByName name={b.icon || "Sparkles"} size={16} color={b.color || "#6d4acb"} />;

  return (
    <Dialog open wide title={t("kanban.dialog.laneTitle", { title: lane.title })} onClose={onClose} actions={
      <>
        <Button variant="ghost" disabled={busy} onClick={onClose}>{t("kanban.action.cancel")}</Button>
        <Button variant="primary" loading={busy} onClick={() => void save()}>{t("kanban.action.save")}</Button>
      </>
    }>
      {err && <p className="banner kbx-err" role="alert">{err}</p>}
      <div className="kbx-form">
        <label className="kbx-field"><span>{t("kanban.dialog.name")}</span><Input value={title} onChange={(e) => setTitle(e.target.value)} /></label>
        <div className="kbx-grid">
          <label className="kbx-field">
            <span>{t("kanban.dialog.wip")}</span>
            <input className="input" type="number" min={1} placeholder={t("kanban.dialog.noLimit")} value={wip} onChange={(e) => setWip(e.target.value)} />
          </label>
          <div className="kbx-field">
            <span>{t("kanban.dialog.color")}</span>
            <div className="kbx-swatch-row" role="group" aria-label={t("kanban.dialog.color")}>
              {LANE_COLORS.map((c) => (
                <button type="button" key={c || "none"} className={`kbx-swatch${c ? ` c-${c}` : " c-none"}`}
                  aria-pressed={color === c} title={colorLabel(c)} onClick={() => setColor(c)} />
              ))}
            </div>
          </div>
        </div>
        <p className="kbx-help">{t("kanban.dialog.wipHelp")}</p>
        <label className="kbx-check">
          <input type="checkbox" checked={isDone} onChange={(e) => setIsDone(e.target.checked)} /> {t("kanban.dialog.doneLane")}
        </label>
        <p className="kbx-help">{t("kanban.dialog.doneLaneHelp")}</p>

        <label className="kbx-field">
          <span>{t("kanban.dialog.automationPrompt")}</span>
          <textarea className="input kbx-textarea" rows={4} value={prompt} onChange={(e) => setPrompt(e.target.value)}
            placeholder={t("kanban.dialog.automationPlaceholder")} />
        </label>
        <label className="kbx-field">
          <span>{t("kanban.dialog.model")}</span>
          {models.length > 0 ? (
            <select className="input" value={model} onChange={(e) => setModel(e.target.value)}>
              <option value="">{t("kanban.dialog.modelDefault")}</option>
              {model && !models.includes(model) && <option value={model}>{model}</option>}
              {models.map((m) => <option key={m} value={m}>{m}</option>)}
            </select>
          ) : (
            <Input value={model} onChange={(e) => setModel(e.target.value)} placeholder={t("kanban.dialog.modelPlaceholder")} />
          )}
        </label>
        <div className="kbx-field">
          <span>{t("kanban.dialog.bot")}</span>
          <div className="kbx-botpick">
            <button type="button" className="kbx-botpick-btn" aria-haspopup="listbox" aria-expanded={botOpen && canPickBot}
              disabled={!canPickBot}
              title={t("kanban.dialog.bot")} onClick={() => setBotOpen(!botOpen)}>
              {shownBot ? botIcon(shownBot) : <UserRound size={16} aria-hidden />}
              <span className="kbx-botpick-name">
                {shownBot ? shownBot.name : canPickBot && bot.trim() ? bot.trim() : t("kanban.dialog.botDefault")}
              </span>
              <ChevronDown size={15} aria-hidden />
            </button>
            {botOpen && canPickBot && (
              <>
                <div className="kbx-botpick-scrim" onMouseDown={() => setBotOpen(false)} />
                <div className="kbx-botpick-pop" role="listbox">
                  <button type="button" className={`kbx-botpick-item${!bot ? " active" : ""}`} role="option"
                    aria-selected={!bot} onClick={() => { setBot(""); setBotOpen(false); }}>
                    <UserRound size={16} aria-hidden />
                    <span className="kbx-botpick-meta">
                      <span className="kbx-botpick-label">{t("kanban.dialog.botDefault")}</span>
                    </span>
                  </button>
                  {!selectedBot && bot.trim() && (
                    <button type="button" className="kbx-botpick-item active" role="option" aria-selected
                      onClick={() => setBotOpen(false)}>
                      <UserRound size={16} aria-hidden />
                      <span className="kbx-botpick-meta">
                        <span className="kbx-botpick-label">{bot}</span>
                      </span>
                    </button>
                  )}
                  {bots.map((b) => (
                    <button type="button" key={b.id} className={`kbx-botpick-item${b.handle === bot ? " active" : ""}`}
                      role="option" aria-selected={b.handle === bot}
                      onClick={() => { setBot(b.handle); setBotOpen(false); }}>
                      {botIcon(b)}
                      <span className="kbx-botpick-meta">
                        <span className="kbx-botpick-label">{b.name}</span>
                        <span className="kbx-botpick-handle">{b.handle}</span>
                      </span>
                    </button>
                  ))}
                </div>
              </>
            )}
          </div>
        </div>
        {!canPickBot && <p className="kbx-help">{t("kanban.dialog.botNeedsPrompt")}</p>}
        <p className="kbx-help">{t("kanban.dialog.automationHelp")}</p>

        {confirmEl}
        <div className="kbx-hook">
          <div className="kbx-hook-head">
            <strong>{t("kanban.dialog.webhook")}</strong>
            <Button size="compact" variant="secondary" disabled={busy || !hook} onClick={() => void toggleHook()}>
              {hook?.enabled ? t("kanban.dialog.disable") : t("kanban.dialog.enable")}
            </Button>
            {hook?.url && <Button size="compact" variant="ghost" disabled={busy} onClick={() => void removeHook()}>{t("kanban.dialog.revoke")}</Button>}
          </div>
          <p className="kbx-help">{t("kanban.dialog.webhookHelp")}</p>
          {hook?.enabled && hook.url && (
            <div className="kbx-hook-url">
              <code>{hook.url}</code>
              <Button size="compact" variant="ghost" onClick={copy}>{copied ? t("kanban.dialog.copied") : t("kanban.dialog.copy")}</Button>
            </div>
          )}
        </div>
      </div>
    </Dialog>
  );
}
