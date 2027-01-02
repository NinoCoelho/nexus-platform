// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import {
  Background, BaseEdge, ConnectionMode, Controls, EdgeLabelRenderer, Handle, MiniMap, Panel, Position,
  ReactFlow, ReactFlowProvider, getBezierPath, useEdgesState, useNodesState, useReactFlow,
  type Connection, type Edge, type FinalConnectionState, type EdgeProps, type Node, type NodeProps,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { createContext, useContext, useEffect, useMemo, useRef, useState } from "react";
import {
  BookOpen, Boxes, Brain, Calendar, Clock, Cloud, CreditCard, Database, FileText, Folder, Frame, GitBranch, Globe,
  Hourglass, Image, Kanban, Mail, MessageSquare, Monitor, Plug, Search, ShieldCheck, Sparkles, Workflow, Wrench, Zap,
  type LucideIcon,
} from "lucide-react";
import { useT } from "../../../i18n";
import { toast } from "../../ui";
import type { Connector, RunStatus, TriggerDef } from "../api";
import { type Link, type WfDoc, type LinkError, errorBranch, linkError, moveDep, moveError, removeDep, stagesOf, toggleDep, unlinkError, wouldCycle } from "../canvasModel.ts";
import { connectorOf } from "./catalogModel.ts";
import { stageSessionId } from "./agentSession.ts";
import {
  NODE_H, NODE_W, arrange, positions, removeStageClean, removeTrigger, setPos, stageSummary,
  triggerKey, triggerSummary, triggersOf,
} from "./editorModel.ts";
import "../../../styles/editor.css";

const ICONS: Record<string, LucideIcon> = {
  sparkles: Sparkles, shield: ShieldCheck, hourglass: Hourglass, "git-branch": GitBranch, workflow: Workflow,
  folder: Folder, kanban: Kanban, calendar: Calendar, brain: Brain, globe: Globe, clock: Clock, book: BookOpen,
  wrench: Wrench, plug: Plug, zap: Zap, mail: Mail, message: MessageSquare, boxes: Boxes, "credit-card": CreditCard,
  frame: Frame, image: Image, monitor: Monitor, search: Search, cloud: Cloud, database: Database, "file-text": FileText,
};
export const iconFor = (name: string | undefined): LucideIcon => ICONS[name ?? ""] ?? Wrench;

export type Selection = { kind: "stage"; id: string } | { kind: "trigger"; index: number } | null;

interface Ctx {
  onAddAfter: (id: string | null) => void;
  onInsert: (from: string, to: string | null) => void;
  onAnswer: (ok: boolean) => void;
  /** "Execute step" (▶): id is a stage id or a trigger key (`@trigger:<i>`). */
  onExecute: (id: string) => void;
  canExecute: (id: string) => { ok: boolean; reason: "trigger" | "steps" | null; missing: string[] };
  /** An execution is in flight: every ▶ waits. */
  busy: boolean;
  /** Opens the read-only viewer for an agent step's hidden session. */
  onViewSession: (stageId: string) => void;
  /** Edge under the pointer: its buttons show. */
  hoverEdge: string | null;
  /** Delete button of a connection (same confirmation path as the Delete key). */
  onRemoveEdge: (edgeId: string) => void;
}
const CanvasCtx = createContext<Ctx>({ onAddAfter: () => {}, onInsert: () => {}, onAnswer: () => {}, onExecute: () => {}, canExecute: () => ({ ok: false, reason: null, missing: [] }), busy: false, onViewSession: () => {}, hoverEdge: null, onRemoveEdge: () => {} });

function ExecButton({ id, running }: { id: string; running?: boolean }) {
  const { t } = useT();
  const ctx = useContext(CanvasCtx);
  const st = ctx.canExecute(id);
  const enabled = st.ok && !ctx.busy && !running;
  const label = id.startsWith("@trigger:") ? t("workflows.ed.canvas.execTrigger") : t("workflows.ed.canvas.exec");
  const why = st.reason === "steps" ? t("workflows.ed.canvas.execBlocked", { steps: st.missing.join(", ") })
    : st.reason === "trigger" ? t("workflows.ed.canvas.execNeedTrigger") : "";
  // aria-disabled (not `disabled`) keeps the button focusable so the reason stays reachable by keyboard/hover
  return (
    <button type="button" className={`wfx-exec nodrag nopan ${running ? "running" : ""}`} aria-label={enabled || !why ? label : `${label}: ${why}`}
      title={enabled ? label : why || label} aria-disabled={!enabled || undefined} data-exec={id}
      onPointerDown={(e) => e.stopPropagation()}
      onClick={(e) => { e.stopPropagation(); if (enabled) ctx.onExecute(id); }}>
      {running ? <span className="wfx-spin" aria-hidden /> : "▶"}
    </button>
  );
}

type NodeData = Record<string, unknown> & { title?: string; sub?: string; icon?: string; status?: string; problem?: boolean; id?: string; error?: string };

function StepNode({ data, selected }: NodeProps<Node<NodeData>>) {
  const { t } = useT();
  const ctx = useContext(CanvasCtx);
  const I = iconFor(data.icon);
  return (
    <div className={`wfx-node ${selected ? "sel" : ""} ${data.status ? `st-${data.status}` : ""} ${data.problem ? "prob" : ""}`}
      style={{ width: NODE_W, minHeight: NODE_H }} data-stage={data.id}>
      <Handle type="target" position={Position.Left} />
      <div className="wfx-node-head"><I size={16} aria-hidden /><span className="wfx-node-title">{data.title}</span>
        {data.pinned ? <span className="wfx-pin" title={t("workflows.ed.step.pin.on")}>📌</span> : null}
        {data.status && <span className="wfx-status" title={data.status}>{data.status === "COMPLETED" ? "✓" : data.status === "FAILED" ? "✕" : data.status === "RUNNING" ? "…" : data.status === "PAUSED" ? "⏸" : "·"}</span>}
        {data.problem && <span className="wfx-prob" title={t("workflows.ed.canvas.problem")}>!</span>}</div>
      <div className="wfx-node-id">{data.id}</div>
      {data.sub && <div className="wfx-node-sub">{data.sub}</div>}
      {data.catchAll ? <div className="wfx-node-catch">{t("workflows.ed.canvas.catchAll")}</div> : null}
      {data.handled ? <div className="wfx-node-catch">{t("workflows.ed.canvas.handled")}</div> : null}
      {data.error && <div className="wfx-node-err" title={data.error}>{data.error}</div>}
      {data.sessionId ? (
        <button type="button" className="link-btn wfx-session nodrag nopan" data-session={String(data.id)}
          onPointerDown={(e) => e.stopPropagation()} onClick={(e) => { e.stopPropagation(); ctx.onViewSession(String(data.id)); }}>
          {t("workflows.ed.session.view")}
        </button>
      ) : null}
      {data.status === "PAUSED" && (
        <div className="wfx-gate nodrag">
          <button type="button" className="btn btn-primary compact" onClick={(e) => { e.stopPropagation(); ctx.onAnswer(true); }}>{t("workflows.approve")}</button>
          <button type="button" className="btn btn-secondary compact" onClick={(e) => { e.stopPropagation(); ctx.onAnswer(false); }}>{t("workflows.reject")}</button>
        </div>
      )}
      <Handle type="source" position={Position.Right} />
      {data.canFail ? <Handle type="source" id="error" position={Position.Bottom} className="wfx-handle-error" title={t("workflows.ed.canvas.onError")} /> : null}
      <ExecButton id={String(data.id)} running={data.status === "RUNNING"} />
      <button type="button" className="wfx-add nodrag" aria-label={t("workflows.ed.canvas.addAfter")} title={t("workflows.ed.canvas.addAfter")}
        onClick={(e) => { e.stopPropagation(); ctx.onAddAfter(String(data.id)); }}>+</button>
    </div>
  );
}

function TriggerNode({ data, selected }: NodeProps<Node<NodeData>>) {
  return (
    <div className={`wfx-node wfx-trigger ${selected ? "sel" : ""}`} style={{ width: NODE_W, minHeight: NODE_H }}>
      <div className="wfx-node-head"><Zap size={16} aria-hidden /><span className="wfx-node-title">{data.title}</span></div>
      {data.sub && <div className="wfx-node-sub">{data.sub}</div>}
      <Handle type="source" position={Position.Right} />
      <ExecButton id={String(data.id)} />
    </div>
  );
}

function AddNode() {
  const { t } = useT();
  const ctx = useContext(CanvasCtx);
  return (
    <button type="button" className="wfx-node wfx-addfirst nodrag" style={{ width: NODE_W, minHeight: NODE_H }} onClick={() => ctx.onAddAfter(null)}>
      <Handle type="target" position={Position.Left} /><span>+ {t("workflows.ed.canvas.addFirst")}</span>
    </button>
  );
}

type PlusData = { from: string; to: string | null; label?: string; error?: boolean };
function PlusEdge({ id, sourceX, sourceY, targetX, targetY, sourcePosition, targetPosition, data, markerEnd, selected }: EdgeProps<Edge<PlusData>>) {
  const { t } = useT();
  const ctx = useContext(CanvasCtx);
  const [path, lx, ly] = getBezierPath({ sourceX, sourceY, targetX, targetY, sourcePosition, targetPosition });
  return (
    <>
      <BaseEdge path={path} markerEnd={markerEnd} className={`wfx-edge ${data?.error ? "err" : ""} ${selected ? "sel" : ""}`} />
      <EdgeLabelRenderer>
        <div className={`wfx-edge-label nodrag nopan ${selected || ctx.hoverEdge === id ? "show" : ""}`} data-edge={id} style={{ transform: `translate(-50%,-50%) translate(${lx}px,${ly}px)` }}>
          {data?.label && <span className="wfx-edge-if" title={data.label}>{data.label}</span>}
          {data && !data.error && <button type="button" className="wfx-edge-plus" aria-label={t("workflows.ed.canvas.insert")} title={t("workflows.ed.canvas.insert")}
            onClick={() => ctx.onInsert(data.from, data.to)}>+</button>}
          {data?.to && !data.from.startsWith("@") && <button type="button" className="wfx-edge-del" aria-label={t("workflows.ed.canvas.removeLink")} title={t("workflows.ed.canvas.removeLink")}
            onClick={(e) => { e.stopPropagation(); ctx.onRemoveEdge(id); }}>×</button>}
        </div>
      </EdgeLabelRenderer>
    </>
  );
}

const nodeTypes = { step: StepNode, trigger: TriggerNode, add: AddNode };
const edgeTypes = { plus: PlusEdge };

interface Props {
  doc: WfDoc;
  catalog: Connector[];
  triggerCatalog: Record<string, TriggerDef>;
  selection: Selection;
  run: RunStatus | null;
  /** Validator messages; those starting with "stage <id>:" mark the node. */
  problems: string[];
  onSelect: (s: Selection) => void;
  onChange: (doc: WfDoc) => void;
  /** Asked before nodes or connections are removed; false keeps them. */
  confirmRemove: (nodeIds: string[], links: Link[]) => Promise<boolean>;
  onAddAfter: (stageId: string | null) => void;
  onInsert: (from: string, to: string | null) => void;
  onAnswer: (ok: boolean) => void;
  onExecute: (id: string) => void;
  canExecute: Ctx["canExecute"];
  busy: boolean;
  onViewSession: (stageId: string) => void;
}

function Inner({ doc, catalog, triggerCatalog, selection, run, problems, onSelect, onChange, confirmRemove, onAddAfter, onInsert, onAnswer, onExecute, canExecute, busy, onViewSession }: Props) {
  const { t } = useT();
  const rf = useReactFlow();
  const stages = stagesOf(doc);
  const trigs = triggersOf(doc);
  const bad = useMemo(() => new Set(problems.map((p) => /^stage ([a-z0-9_-]+):/.exec(p)?.[1]).filter(Boolean) as string[]), [problems]);

  const derived = useMemo(() => {
    const pos = positions(doc);
    const out: Node<NodeData>[] = trigs.map((tr, i) => ({
      id: triggerKey(i), type: "trigger", position: pos[triggerKey(i)], deletable: true,
      selected: selection?.kind === "trigger" && selection.index === i,
      data: { id: triggerKey(i), title: triggerCatalog[tr.type]?.label ?? tr.type, sub: triggerSummary(tr) },
    }));
    const branch = errorBranch(stages);
    for (const s of stages) {
      const c = connectorOf(catalog, s);
      out.push({
        id: s.id, type: "step", position: pos[s.id] ?? { x: 0, y: 0 },
        selected: selection?.kind === "stage" && selection.id === s.id,
        data: { id: s.id, title: c.label, icon: c.connector?.icon, sub: stageSummary(s), status: run?.stages[s.id]?.status, error: run?.stages[s.id]?.error ?? undefined, problem: bad.has(s.id), canFail: !branch.has(s.id), catchAll: s.on_error === "*", handled: run?.stages[s.id]?.handled, pinned: !!s.pin, sessionId: s.type === "agent" ? stageSessionId(run?.stages[s.id]) : undefined },
      });
    }
    if (stages.length === 0) out.push({ id: "@add", type: "add", position: { x: NODE_W + 96, y: 0 }, data: {}, selectable: false, draggable: false, deletable: false });
    return out;
  }, [doc, catalog, triggerCatalog, selection, run, bad]); // eslint-disable-line react-hooks/exhaustive-deps

  const [nodes, setNodes, onNodesChange] = useNodesState<Node<NodeData>>(derived);
  useEffect(() => setNodes(derived), [derived, setNodes]);

  const derivedEdges = useMemo<Edge<PlusData>[]>(() => {
    const out: Edge<PlusData>[] = [];
    for (const s of stages) {
      for (const d of Array.isArray(s.on_error) ? s.on_error : []) {
        if (stages.some((x) => x.id === d)) out.push({ id: `${d}!>${s.id}`, source: d, sourceHandle: "error", target: s.id, type: "plus", data: { from: d, to: s.id, error: true } });
      }
    }
    const roots = stages.filter((s) => !s.run_after?.length && s.on_error === undefined);
    for (const s of stages) {
      const label = s.run_if ? String(s.run_if).replace(/payload\.outputs\./g, "").slice(0, 28) : undefined;
      for (const d of s.run_after ?? []) {
        if (stages.some((x) => x.id === d)) out.push({ id: `${d}->${s.id}`, source: d, target: s.id, type: "plus", data: { from: d, to: s.id, label } });
      }
    }
    for (const r of roots) {
      const label = r.run_if ? String(r.run_if).replace(/payload\.outputs\./g, "").slice(0, 28) : undefined;
      trigs.forEach((_, i) => out.push({ id: `${triggerKey(i)}->${r.id}`, source: triggerKey(i), target: r.id, type: "plus", data: { from: triggerKey(i), to: r.id, label }, deletable: false, reconnectable: false }));
    }
    if (stages.length === 0) trigs.forEach((_, i) => out.push({ id: `${triggerKey(i)}->@add`, source: triggerKey(i), target: "@add", type: "plus", data: { from: triggerKey(i), to: null }, selectable: false, deletable: false, reconnectable: false }));
    return out;
  }, [doc]); // eslint-disable-line react-hooks/exhaustive-deps

  // selection lives in React Flow's edge state: without onEdgesChange a line cannot be selected
  const [edges, setEdges, onEdgesChange] = useEdgesState<Edge<PlusData>>(derivedEdges);
  useEffect(() => setEdges(derivedEdges), [derivedEdges, setEdges]);
  const [hoverEdge, setHoverEdge] = useState<string | null>(null);

  const refused = (why: LinkError) => toast(t(why === "cycle" ? "workflows.ed.canvas.cycle" : `workflows.ed.canvas.err.${why}`), "error");
  const apply = (next: WfDoc | LinkError) => { if (typeof next === "string") refused(next); else if (next !== doc) onChange(next); };
  const connect = async (c: { source: string | null; target: string | null; sourceHandle?: string | null }) => {
    if (!c.source || !c.target || c.source === c.target || c.target.startsWith("@")) return;
    const target = stages.find((s) => s.id === c.target);
    if (!target) return;
    if (c.sourceHandle === "error") { apply(linkError(doc, c.source, c.target)); return; }
    if (target.on_error !== undefined) { refused("deps"); return; } // a handler is only reached by a failure
    if (c.source.startsWith("@trigger:")) { // trigger -> stage: that stage becomes a first step
      if (!target.run_after?.length) return;
      if (!(await confirmRemove([], target.run_after.map((from) => ({ from, to: target.id }))))) return;
      let next = doc;
      for (const from of target.run_after) next = removeDep(next, from, target.id);
      onChange(next);
      return;
    }
    if (target.run_after?.includes(c.source)) return;
    const next = toggleDep(doc, c.source, c.target);
    if (next) onChange(next); else if (wouldCycle(stages, c.source, c.target)) refused("cycle");
  };

  const move = (edge: Edge, source: string, target: string) => {
    if (source.startsWith("@") || target.startsWith("@") || source === target) return;
    const old = { from: edge.source, to: edge.target }, next = { from: source, to: target };
    if (edge.sourceHandle === "error") { apply(moveError(doc, old, next)); return; }
    if (stages.find((s) => s.id === target)?.on_error !== undefined) { refused("deps"); return; }
    apply(moveDep(doc, old, next) ?? "cycle");
  };

  /** A line released over a node's body (not on its dot) still links to that node. */
  const droppedOn = (event: MouseEvent | TouchEvent, state: FinalConnectionState): Connection | null => {
    if (state.toHandle || !state.fromNode) return null;
    const p = "changedTouches" in event ? event.changedTouches[0] : event;
    const id = document.elementFromPoint(p.clientX, p.clientY)?.closest(".react-flow__node")?.getAttribute("data-id");
    if (!id || id === state.fromNode.id) return null;
    const back = state.fromHandle?.type === "target";
    const [source, target] = back ? [id, state.fromNode.id] : [state.fromNode.id, id];
    return { source, target, sourceHandle: back ? null : state.fromHandle?.id ?? null, targetHandle: null };
  };
  const moving = useRef(false);

  const onDelete = ({ nodes: ns, edges: es }: { nodes: Node[]; edges: Edge[] }) => {
    let next = doc;
    const gone = new Set(ns.map((n) => n.id));
    // triggers highest index first so the remaining indexes stay valid
    ns.filter((n) => n.id.startsWith("@trigger:")).map((n) => Number(n.id.split(":")[1])).sort((a, b) => b - a)
      .forEach((i) => { next = removeTrigger(next, i); });
    ns.filter((n) => !n.id.startsWith("@")).forEach((n) => { next = removeStageClean(next, n.id); });
    for (const e of es) { // edges whose ends survive: drop only the dependency (never toggle it back on)
      if (gone.has(e.source) || gone.has(e.target) || e.source.startsWith("@")) continue;
      next = e.sourceHandle === "error" ? unlinkError(next, e.source, e.target) : removeDep(next, e.source, e.target);
    }
    if (next !== doc) { onChange(next); onSelect(null); }
  };

  const savePositions = (ns: Node[]) => {
    const next = ns.filter((n) => !n.id.startsWith("@add")).reduce((d, n) => setPos(d, n.id, n.position), doc);
    if (next !== doc) onChange(next);
  };

  // a newly selected stage that is off-screen scrolls into view (no re-fit: the user's pan/zoom stays)
  const selId = selection?.kind === "stage" ? selection.id : null;
  useEffect(() => {
    if (!selId) return;
    const raf = requestAnimationFrame(() => {
      const n = rf.getNode(selId);
      const box = document.querySelector(".wfx")?.getBoundingClientRect();
      if (!n || !box) return;
      const v = rf.getViewport();
      const x = n.position.x * v.zoom + v.x, y = n.position.y * v.zoom + v.y;
      const w = NODE_W * v.zoom, h = NODE_H * v.zoom;
      // the right 420px are covered by the drawer, so "visible" means left of that
      if (x < 0 || y < 0 || x + w > box.width - 420 || y + h > box.height) void rf.setCenter(n.position.x + NODE_W / 2 + 200, n.position.y + NODE_H / 2, { zoom: v.zoom, duration: 250 });
    });
    return () => cancelAnimationFrame(raf);
  }, [selId]); // eslint-disable-line react-hooks/exhaustive-deps

  const fit = () => requestAnimationFrame(() => void rf.fitView({ padding: 0.2, duration: 200 }));
  const didFit = useRef(false);
  useEffect(() => { if (!didFit.current && nodes.length) { didFit.current = true; fit(); } }, [nodes.length]); // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <CanvasCtx.Provider value={{ onAddAfter, onInsert, onAnswer, onExecute, canExecute, busy, onViewSession, hoverEdge, onRemoveEdge: (id) => void rf.deleteElements({ edges: [{ id }] }) }}>
      <ReactFlow
        nodes={nodes} edges={edges} nodeTypes={nodeTypes} edgeTypes={edgeTypes} onNodesChange={onNodesChange}
        onEdgesChange={onEdgesChange}
        onNodeDragStop={(_, __, ns) => savePositions(ns)} onSelectionDragStop={(_, ns) => savePositions(ns)}
        onEdgeClick={() => onSelect(null)}
        onEdgeMouseEnter={(_, e) => setHoverEdge(e.id)} onEdgeMouseLeave={() => setHoverEdge(null)}
        onReconnect={(edge, c) => move(edge, c.source, c.target)} reconnectRadius={16}
        onReconnectStart={() => { moving.current = true; }}
        onReconnectEnd={(ev, edge, _, state) => { moving.current = false; const c = droppedOn(ev, state); if (c) move(edge, c.source, c.target); }}
        onConnectEnd={(ev, state) => { if (moving.current) return; const c = droppedOn(ev, state); if (c) void connect(c); }}
        onNodeClick={(_, n) => { if (n.id.startsWith("@trigger:")) onSelect({ kind: "trigger", index: Number(n.id.split(":")[1]) }); else if (!n.id.startsWith("@")) onSelect({ kind: "stage", id: n.id }); }}
        onPaneClick={() => onSelect(null)}
        onConnect={(c) => void connect(c)} onDelete={onDelete}
        onBeforeDelete={async ({ nodes: ns, edges: es }) => (ns.length
          ? confirmRemove(ns.map((n) => n.id), [])
          : !es.length || confirmRemove([], es.map((e) => ({ from: e.source, to: e.target, error: e.sourceHandle === "error" }))))}
        isValidConnection={(c) => !!c.source && !!c.target && c.source !== c.target && !c.target.startsWith("@")}
        connectionMode={ConnectionMode.Strict}
        deleteKeyCode={["Backspace", "Delete"]} minZoom={0.3} maxZoom={1.6} proOptions={{ hideAttribution: true }}
        aria-label={t("workflows.graph")}
      >
        <Background gap={20} />
        <Controls showInteractive={false} />
        <MiniMap pannable zoomable ariaLabel={t("workflows.ed.canvas.minimap")} />
        <Panel position="top-right">
          <button type="button" className="btn btn-secondary compact" onClick={() => { onChange(arrange(doc)); fit(); }}>{t("workflows.ed.canvas.arrange")}</button>
        </Panel>
      </ReactFlow>
    </CanvasCtx.Provider>
  );
}

export default function FlowCanvas(props: Props) {
  return <div className="wfx"><ReactFlowProvider><Inner {...props} /></ReactFlowProvider></div>;
}
