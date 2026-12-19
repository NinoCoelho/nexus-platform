// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/**
 * `vault://…` links in assistant answers: instead of navigating, they open a
 * popup with the note (markdown in serif, image, PDF or download). Lean
 * port of `nexus/ui/src/components/vaultLink.tsx`.
 *
 * The path comes from the model and is sometimes the short form of a note saved in the
 * conversation scope (`research/x.md` → `sessions/{sid}/research/x.md`);
 * that is why the popup sends the `session_id` and shows the effective path the server
 * returns.
 */

import { createContext, useContext, useEffect, useState, type ReactNode } from "react";
import { FileText } from "lucide-react";
import { api, fetchVaultBlob } from "../../api";
import { Button } from "../Button";
import { Dialog } from "../ui";
import { RichMarkdown } from "../markdown/RichMarkdown";
import VaultAppView from "../vault/VaultAppView";
import { APP_KINDS, detectVaultKind, kindByExtension, splitFrontmatter, type VaultKind } from "../vault/kind";
import { errorMessage, useT } from "../../i18n";
import "../../styles/vault.css";
import "../../styles/vault-link.css";

/** Normalized vault path, or null if the href does not point to the vault. */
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

/** ReactMarkdown urlTransform: preserves `vault:` and `kb:` (KB citations), blocks dangerous schemes. */
export function vaultUrlTransform(url: string): string {
  if (/^(?:vault|kb):/i.test(url)) return url;
  if (/^\s*(?:javascript|data|vbscript):/i.test(url)) return "";
  return url;
}

type Ctx = { sessionId: string | null; onOpenInVault?: (path: string) => void };
const VaultLinkContext = createContext<Ctx>({ sessionId: null });

/** Navigates to a file in the vault (undefined outside the full chat). */
export function useOpenInVault(): ((path: string) => void) | undefined {
  return useContext(VaultLinkContext).onOpenInVault;
}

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

/** ReactMarkdown `a` component: vault → button with popup; rest → new tab. */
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
  const [effectiveKind, setEffectiveKind] = useState<VaultKind>(() => kindByExtension(path));
  const kind = effectiveKind;

  useEffect(() => {
    let alive = true;
    let url: string | null = null;
    const sid = sessionId ? `&session_id=${encodeURIComponent(sessionId)}` : "";
    (async () => {
      try {
        const base = kindByExtension(path);
        if (base === "csv") return; // CsvEditor carrega sozinho
        if (base === "markdown" || base === "text") {
          const data = await api<{ path?: string; content?: string; binary?: boolean }>(
            "GET",
            `/api/vault/file?path=${encodeURIComponent(path)}${sid}`,
          );
          if (!alive) return;
          const content = typeof data.content === "string" ? data.content : "";
          if (data.path) setEffective(data.path);
          setEffectiveKind(detectVaultKind(data.path ?? path, content));
          setText(content);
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
  }, [path, sessionId]);

  const name = effective.split("/").pop() ?? effective;
  const title = name.replace(/\.(mdx?|csv|tsv)$/i, "");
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
        ) : APP_KINDS.includes(kind) ? (
          kind !== "csv" && text === null ? <p className="vault-preview-loading">{t("chat.vault.loading")}</p> : (
            <div className="vault-preview-app">
              <VaultAppView kind={kind} path={effective} onNavigate={setEffective} onClose={onClose} onGone={onClose} onOpenVaultPath={onOpenInVault ? (p) => { onClose(); onOpenInVault(p); } : setEffective} />
            </div>
          )
        ) : kind === "markdown" ? (
          text === null ? <p className="vault-preview-loading">{t("chat.vault.loading")}</p> : (
            <article className="vault-content markdown">
              <RichMarkdown text={splitFrontmatter(text).body} />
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
