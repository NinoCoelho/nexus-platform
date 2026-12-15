/**
 * Links `kb://…` nas respostas do assistente (citações da Base de Conhecimento).
 * Como `vault://`: não navegam — abrem um popup com o documento, buscado com a
 * sessão do usuário (o gateway aplica grant/ACL; sem acesso = "não encontrado").
 */
import { useEffect, useState, type ReactNode } from "react";
import { BookOpen } from "lucide-react";
import { api } from "../../api";
import { Button } from "../Button";
import { Dialog } from "../ui";
import "../../styles/vault-link.css";
import "../../styles/knowledge.css";
import { RichMarkdown } from "../markdown/RichMarkdown";

export const OPEN_KB_EVENT = "nxp-open-kb";

export function isKbHref(href: string | undefined): href is string {
  return !!href && /^kb:\/\//i.test(href);
}

type KbDoc = { title: string; content: string; url: string; source: string };

export function KbLink({ href, children }: { href: string; children?: ReactNode }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button type="button" className="vault-link" onClick={() => setOpen(true)} title={`Abrir ${href}`}>
        <BookOpen size={13} aria-hidden="true" />
        <span>{children}</span>
      </button>
      {open && <KbPreview uri={href} onClose={() => setOpen(false)} />}
    </>
  );
}

function KbPreview({ uri, onClose }: { uri: string; onClose: () => void }) {
  const [doc, setDoc] = useState<KbDoc | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let alive = true;
    api<KbDoc>("GET", `/kb/doc?uri=${encodeURIComponent(uri)}`)
      .then((d) => alive && setDoc(d))
      .catch(() => alive && setError("Documento não encontrado ou sem acesso."));
    return () => {
      alive = false;
    };
  }, [uri]);
  return (
    <Dialog
      open
      wide
      title={doc?.title ?? "Base de Conhecimento"}
      onClose={onClose}
      actions={
        <>
          {doc?.url && (
            <a className="link" href={doc.url} target="_blank" rel="noopener noreferrer">
              Abrir no SharePoint
            </a>
          )}
          <Button
            variant="secondary"
            onClick={() => {
              window.dispatchEvent(new CustomEvent(OPEN_KB_EVENT, { detail: uri }));
              onClose();
            }}
          >
            Abrir em Conhecimento
          </Button>
          <Button variant="ghost" onClick={onClose}>Fechar</Button>
        </>
      }
    >
      <p className="kb-preview-meta">{uri}</p>
      {error && <p className="error">{error}</p>}
      {doc && (
        <div className="vault-content">
          <RichMarkdown text={doc.content} />
        </div>
      )}
    </Dialog>
  );
}
