/**
 * Links `vault://…` nas respostas do assistente: em vez de navegar, abrem um
 * popup com a nota (markdown em serifa, imagem, PDF ou download). Porta
 * enxuta de `nexus/ui/src/components/vaultLink.tsx`.
 *
 * O caminho vem do modelo e às vezes é a forma curta de uma nota gravada no
 * escopo da conversa (`research/x.md` → `sessions/{sid}/research/x.md`); por
 * isso o popup manda o `session_id` e mostra o caminho efetivo que o servidor
 * devolve.
 */

import { createContext, useContext, useEffect, useState, type ReactNode } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { FileText } from "lucide-react";
import { api, fetchVaultBlob } from "../../api";
import { Button } from "../Button";
import { Dialog } from "../ui";
import { errorMessage, useT } from "../../i18n";
import "../../styles/vault.css";
import "../../styles/vault-link.css";

/** Caminho do vault normalizado, ou null se o href não aponta para o vault. */
export function asVaultPath(href: string | undefined): string | null {
  if (!href) return null;
  const decode = (s: string) => {
    try { return decodeURIComponent(s); } catch { return s; }
  };
  const m = href.match(/^vault:\/\/(.+)$/i) ?? href.match(/^vault:(.+)$/i);
  if (m) return decode(m[1].replace(/^\/+/, ""));
  if (/^[a-z][a-z0-9+.-]*:/i.test(href) || href.startsWith("#") || href.startsWith("//")) return null;
  if (/\.(?:mdx?|csv|tsv)$/i.test(href)) return decode(href.replace(/^\/+/, ""));
  return null;
}

/** urlTransform do ReactMarkdown: preserva `vault:` e `kb:` (citações da KB), bloqueia esquemas perigosos. */
export function vaultUrlTransform(url: string): string {
  if (/^(?:vault|kb):/i.test(url)) return url;
  if (/^\s*(?:javascript|data|vbscript):/i.test(url)) return "";
  return url;
}

type Ctx = { sessionId: string | null; onOpenInVault?: (path: string) => void };
const VaultLinkContext = createContext<Ctx>({ sessionId: null });

export function VaultLinkProvider({ value, children }: { value: Ctx; children: ReactNode }) {
  return <VaultLinkContext.Provider value={value}>{children}</VaultLinkContext.Provider>;
}

/** Fixa o `session_id` da mensagem mantendo o resto do contexto de fora. */
export function VaultSessionScope({ sessionId, children }: { sessionId?: string | null; children: ReactNode }) {
  const outer = useContext(VaultLinkContext);
  return (
    <VaultLinkContext.Provider value={{ ...outer, sessionId: sessionId ?? outer.sessionId }}>
      {children}
    </VaultLinkContext.Provider>
  );
}

type Kind = "markdown" | "text" | "image" | "pdf" | "other";

function kindOf(path: string): Kind {
  const ext = path.split(".").pop()?.toLowerCase() ?? "";
  if (["md", "mdx", "markdown"].includes(ext)) return "markdown";
  if (["txt", "csv", "tsv", "json", "log", "yaml", "yml", "toml"].includes(ext)) return "text";
  if (["png", "jpg", "jpeg", "gif", "webp", "svg"].includes(ext)) return "image";
  if (ext === "pdf") return "pdf";
  return "other";
}

/** Componente `a` do ReactMarkdown: vault → botão com popup; resto → nova aba. */
export function MarkdownLink({ href, children }: { href?: string; children?: ReactNode }) {
  const { t } = useT();
  const path = asVaultPath(href);
  const [open, setOpen] = useState(false);
  if (!path) {
    return <a href={href} target="_blank" rel="noopener noreferrer">{children}</a>;
  }
  return (
    <>
      <button type="button" className="vault-link" onClick={() => setOpen(true)} title={t("chat.vault.open", { path })}>
        <FileText size={13} aria-hidden="true" />
        <span>{children}</span>
      </button>
      {open && <VaultPreview path={path} onClose={() => setOpen(false)} />}
    </>
  );
}

export function VaultPreview({ path, onClose }: { path: string; onClose: () => void }) {
  const { t } = useT();
  const { sessionId, onOpenInVault } = useContext(VaultLinkContext);
  const [effective, setEffective] = useState(path);
  const [text, setText] = useState<string | null>(null);
  const [blobUrl, setBlobUrl] = useState<string | null>(null);
  const [error, setError] = useState("");
  const kind = kindOf(path);

  useEffect(() => {
    let alive = true;
    let url: string | null = null;
    const sid = sessionId ? `&session_id=${encodeURIComponent(sessionId)}` : "";
    (async () => {
      try {
        if (kind === "markdown" || kind === "text") {
          const data = await api<{ path?: string; content?: string; binary?: boolean }>(
            "GET",
            `/api/vault/file?path=${encodeURIComponent(path)}${sid}`,
          );
          if (!alive) return;
          if (data.path) setEffective(data.path);
          setText(typeof data.content === "string" ? data.content : "");
        } else {
          const blob = await fetchVaultBlob(path, sessionId);
          if (!alive) return;
          url = URL.createObjectURL(blob);
          setBlobUrl(url);
        }
      } catch (e) {
        if (alive) {
          const msg = String(e);
          setError(/404|not found/i.test(msg)
            ? t("chat.vault.notFound")
            : errorMessage(e));
        }
      }
    })();
    return () => {
      alive = false;
      if (url) URL.revokeObjectURL(url);
    };
  }, [path, sessionId, kind]);

  const name = effective.split("/").pop() ?? effective;
  const title = name.replace(/\.mdx?$/i, "");
  const dir = effective.includes("/") ? effective.slice(0, effective.lastIndexOf("/")) : "";

  return (
    <Dialog
      open
      wide
      title={title}
      onClose={onClose}
      actions={
        <>
          {onOpenInVault && !error && (
            <Button variant="secondary" onClick={() => { onClose(); onOpenInVault(effective); }}>
              {t("chat.vault.openInVault")}
            </Button>
          )}
          {blobUrl && kind === "other" && (
            <a className="btn btn-secondary" href={blobUrl} download={name}>{t("chat.vault.download")}</a>
          )}
          <Button variant="primary" onClick={onClose}>{t("chat.vault.close")}</Button>
        </>
      }
    >
      {dir && <p className="vault-preview-path">{dir}/</p>}
      <div className="vault-preview">
        {error ? (
          <p className="vault-preview-error" role="alert">{error}</p>
        ) : kind === "markdown" ? (
          text === null ? <p className="vault-preview-loading">{t("chat.vault.loading")}</p> : (
            <article className="vault-content markdown">
              <ReactMarkdown remarkPlugins={[remarkGfm]}>{text}</ReactMarkdown>
            </article>
          )
        ) : kind === "text" ? (
          text === null ? <p className="vault-preview-loading">{t("chat.vault.loading")}</p> : <pre className="vault-preview-text">{text}</pre>
        ) : !blobUrl ? (
          <p className="vault-preview-loading">{t("chat.vault.loading")}</p>
        ) : kind === "image" ? (
          <img className="vault-preview-img" src={blobUrl} alt={name} />
        ) : kind === "pdf" ? (
          <iframe className="vault-preview-pdf" src={blobUrl} title={name} />
        ) : (
          <p className="vault-preview-loading">{t("chat.vault.noPreview")}</p>
        )}
      </div>
    </Dialog>
  );
}
