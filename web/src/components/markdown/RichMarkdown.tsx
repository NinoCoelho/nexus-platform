// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/**
 * RichMarkdown — markdown + GFM com diagramas mermaid, gráficos (```chart),
 * blocos de código com botão de copiar e links `[[wiki]]` / `vault://`.
 * Mermaid e recharts são carregados sob demanda.
 */
import { Children, Suspense, isValidElement, lazy, useMemo, useRef, useState, type ReactElement, type ReactNode } from "react";
import ReactMarkdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";
import { ChartColumn, Check, Copy } from "lucide-react";
import { parseTables, tableBefore, type MdTable } from "./chartSpec";
import { asVaultPath, vaultUrlTransform } from "../chat/VaultLink";
import { KbLink, isKbHref } from "../kb/KbLink";
import "./markdown.css";
import { useT } from "../../i18n";

const MermaidBlock = lazy(() => import("./MermaidBlock"));
const ChartBlock = lazy(() => import("./ChartBlock"));

const FENCE = /^ {0,3}(`{3,}|~{3,})/;

/** Converte `[[nota]]`/`[[nota|rótulo]]` em links vault://, fora de código. */
function wikiToLinks(text: string): string {
  if (!text.includes("[[")) return text;
  const lines = text.split("\n");
  let fence: string | null = null;
  return lines
    .map((line) => {
      const m = FENCE.exec(line);
      if (m) {
        if (!fence) fence = m[1];
        else if (m[1][0] === fence[0] && m[1].length >= fence.length && !line.slice(m[0].length).trim()) fence = null;
        return line;
      }
      if (fence || !line.includes("[[")) return line;
      // preserva spans de `código` inline
      return line
        .split(/(`[^`]*`)/)
        .map((part, i) =>
          i % 2 ? part : part.replace(/\[\[([^\]|\n]+?)(?:\|([^\]\n]+?))?\]\]/g, (_, target: string, label?: string) => {
            const t = target.trim().split("#")[0];
            const path = /\.[a-z0-9]+$/i.test(t) ? t : `${t}.md`;
            return `[${(label ?? target).trim()}](vault://${encodeURI(path)})`;
          }),
        )
        .join("");
    })
    .join("\n");
}

/** Offset (no texto) do início de um fence ainda aberto no fim do texto, ou -1. */
function openFenceStart(text: string): number {
  let fence: string | null = null;
  let start = -1;
  let offset = 0;
  for (const line of text.split("\n")) {
    const m = FENCE.exec(line);
    if (m) {
      if (!fence) { fence = m[1]; start = offset; }
      else if (m[1][0] === fence[0] && m[1].length >= fence.length && !line.slice(m[0].length).trim()) { fence = null; start = -1; }
    }
    offset += line.length + 1;
  }
  return fence ? start : -1;
}

function CodeBlock({ children }: { children?: ReactNode }) {
  const { t } = useT();
  const [copied, setCopied] = useState(false);
  const ref = useRef<HTMLPreElement>(null);
  return (
    <div className="codeblock-wrap">
      <button
        type="button"
        className="code-copy"
        title={t("common.code.copy")}
        aria-label={t("common.code.copy")}
        onClick={() => {
          void navigator.clipboard.writeText(ref.current?.textContent ?? "");
          setCopied(true);
          setTimeout(() => setCopied(false), 1500);
        }}
      >
        {copied ? <Check size={13} /> : <Copy size={13} />}
      </button>
      <pre ref={ref}>{children}</pre>
    </div>
  );
}

function textOf(node: ReactNode): string {
  return Children.toArray(node).map((c) => (typeof c === "string" || typeof c === "number" ? String(c) : isValidElement(c) ? textOf((c as ReactElement<{ children?: ReactNode }>).props.children) : "")).join("");
}

/** Inverte `[ ]`↔`[x]` na linha (0-based) indicada; devolve o texto inalterado se não for tarefa. */
export function toggleTaskLine(md: string, line: number): string {
  const lines = md.split("\n");
  const l = lines[line];
  if (l === undefined) return md;
  const next = l.replace(/^(\s*(?:[-*+]|\d+[.)])\s+)\[([ xX])\]/, (_, pre: string, mark: string) => `${pre}[${mark === " " ? "x" : " "}]`);
  if (next === l) return md;
  lines[line] = next;
  return lines.join("\n");
}

export function RichMarkdown({ text, onVaultLink, onProposeCharts, onToggleTask }: {
  text: string;
  onVaultLink?: (path: string) => void;
  onProposeCharts?: (table: MdTable) => void;
  /** Quando presente, os checkboxes de tarefa ficam clicáveis; recebe a linha (0-based) do item. */
  onToggleTask?: (line: number) => void;
}) {
  const { t, lang } = useT();
  const source = useMemo(() => wikiToLinks(text), [text]);
  const openAt = useMemo(() => openFenceStart(source), [source]);
  const tables = useMemo(() => parseTables(source), [source]);
  const lines = useMemo(() => source.split("\n"), [source]);

  const components = useMemo<Components>(() => ({
    a: ({ href, children }) => {
      if (isKbHref(href)) return <KbLink href={href}>{children}</KbLink>;
      const path = onVaultLink ? asVaultPath(href) : null;
      if (path && onVaultLink) {
        return (
          <a href={href} className="rm-vault-link" onClick={(e) => { e.preventDefault(); onVaultLink(path); }}>
            {children}
          </a>
        );
      }
      const external = !!href && /^https?:/i.test(href);
      return <a href={href} {...(external ? { target: "_blank", rel: "noopener noreferrer" } : {})}>{children}</a>;
    },
    input: ({ node, type, checked, disabled: _d, ...rest }) => {
      if (type !== "checkbox") return <input type={type} {...rest} />;
      const line = (node?.position?.start.line ?? 1) - 1;
      return (
        <input
          type="checkbox"
          checked={!!checked}
          readOnly={!onToggleTask}
          disabled={!onToggleTask}
          className={onToggleTask ? "rm-task" : undefined}
          aria-label={t("vault.md.task.title")}
          onChange={() => onToggleTask?.(line)}
        />
      );
    },
    table: ({ node, children }) => {
      const tbl = tables.find((x) => x.startLine === (node?.position?.start.line ?? 0) - 1);
      return (
        <div className="rm-table-wrap">
          {onProposeCharts && tbl && (
            <button type="button" className="rm-table-viz" title={t("vault.chart.propose")} aria-label={t("vault.chart.propose")} onClick={() => onProposeCharts(tbl)}>
              <ChartColumn size={14} />
            </button>
          )}
          <table>{children}</table>
        </div>
      );
    },
    pre: ({ node, children }) => {
      const child = Children.toArray(children)[0];
      const props = isValidElement(child) ? (child as ReactElement<{ className?: string; children?: ReactNode }>).props : null;
      const lang = /language-([\w-]+)/.exec(props?.className ?? "")?.[1]?.toLowerCase();
      const plain = <CodeBlock>{children}</CodeBlock>;
      if (!lang || !props) return plain;
      // fence ainda aberto (streaming): mostra como código até fechar
      if (openAt >= 0 && node?.position?.start.offset === openAt) return plain;
      const code = textOf(props.children).replace(/\n$/, "");
      if (lang === "mermaid") {
        return (
          <Suspense fallback={<div className="rm-mermaid rm-loading">{t("common.diagram.rendering")}</div>}>
            <MermaidBlock code={code} fallback={plain} />
          </Suspense>
        );
      }
      if (lang === "chart" || lang === "nexus-chart") {
        return (
          <Suspense fallback={<div className="rm-chart rm-loading">{t("common.chart.loading")}</div>}>
            <ChartBlock code={code} table={tableBefore(tables, lines, (node?.position?.start.line ?? 1) - 1) ?? undefined} />
          </Suspense>
        );
      }
      return plain;
    },
  }), [onVaultLink, onProposeCharts, onToggleTask, openAt, tables, lines, t, lang]);

  return (
    <ReactMarkdown remarkPlugins={[remarkGfm]} urlTransform={vaultUrlTransform} components={components}>
      {source}
    </ReactMarkdown>
  );
}
